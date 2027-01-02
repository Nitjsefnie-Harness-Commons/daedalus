#!/usr/bin/env python3
"""The MCP tools against a real bridge and a scripted extension."""
import asyncio
import base64
import json
import os
import sys
import threading
import time
from functools import partial
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _mcp_load  # noqa: E402
# pylint: disable-next=reimported
import _mcp_load as mcp  # noqa: E402
import _util  # noqa: E402
from _queueread import queued_command, queued_commands  # noqa: E402

sys.path.insert(0, str(_util.ROOT))

from daedalus_cli.transport import CHECK_FIRST  # noqa: E402

TOK = mcp.TOK
NAME = _util.token_name(TOK)
BRIDGE_ENV = mcp.BRIDGE_ENV
_load_mcp = mcp._load_mcp
_need_deps = mcp._need_deps
_surface_responder_errors = mcp.surface_responder_errors
suite_scope = mcp.token_env


def test_a_waited_eval_round_trip_reaches_the_extension(tmp):
    _need_deps()
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        mod = _load_mcp(base)
        mod._token.set(TOK)
        qdir = Path(docroot) / 'commands' / f'{NAME}_7'
        failure = []

        def extension():
            try:
                command = queued_command(qdir, 'the waited command')
                status, body = _util.post_json(base + '/result', {
                    'token': TOK, 'tabId': '7', 'id': command['id'],
                    'result': 'waited value', 'error': None, 'ts': 1,
                    'world': 'page-main', '_did': command['_did']})
                if status != 200:
                    failure.append((status, body))
            except Exception as exc:  # test-thread diagnosis, surfaced below
                failure.append(exc)

        responder = threading.Thread(target=extension)
        responder.start()
        with _surface_responder_errors(responder, failure, 30):
            evaluated = asyncio.run(mod.exec(
                tab_id='7', cmd_id='_waited', code='1 + 1'))

    # The two per-run fields in the envelope are the bridge's own, not pinned.
    assert evaluated['id'] == '_waited', evaluated
    assert evaluated['tabId'] == '7', evaluated
    assert evaluated['world'] == 'page-main', evaluated
    assert evaluated['value'] == 'waited value', evaluated
    assert evaluated['error'] is None, evaluated


def test_an_image_returning_tool_reaches_the_caller_through_the_manager(tmp):
    # A return annotation gives a tool an output schema, and the server then
    # runs its answer through `dump_python(..., mode='json')`. `Image` has no
    # JSON form, so annotating an image-returning tool turns every call into
    # `UnexpectedToolError` while the bare function still reads green.
    _need_deps()
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        mod = _load_mcp(base)
        mod._token.set(TOK)
        qdir = Path(docroot) / 'commands' / f'{NAME}_extension'
        failure = []

        def extension():
            try:
                command = queued_command(qdir, 'the screenshot command')
                payload = b'this-invocation'
                status, body = _util.post_json(base + '/upload', {
                    'token': TOK, 'id': '_ss', 'filename': 'shot.png',
                    'data': base64.b64encode(payload).decode()})
                if status != 200:
                    failure.append(('upload', status, body))
                status, body = _util.post_json(base + '/result', {
                    'token': TOK, 'tabId': 'extension', 'id': command['id'],
                    'result': {'path': f'{TOK}/_ss/shot.png',
                               'size': len(payload)},
                    'error': None, 'ts': 1, '_did': command['_did']})
                if status != 200:
                    failure.append((status, body))
            except Exception as exc:  # test-thread diagnosis, surfaced below
                failure.append(exc)

        responder = threading.Thread(target=extension)
        responder.start()
        with _surface_responder_errors(responder, failure, 30):
            answer = asyncio.run(mod.mcp.call_tool(
                'screenshot', {'include_image': True, 'timeout': 25}))

        schemas = {tool.name: tool.output_schema
                   for tool in asyncio.run(mod.mcp.list_tools())}
        # Unannotated keeps the schema, and so the conversion, off.
        assert schemas['screenshot'] is None, schemas['screenshot']
        assert [item.type for item in answer.content] == ['text', 'image'], (
            answer.content)


def test_a_nonpositive_timeout_admits_no_command_on_either_send_path(tmp):
    # `poll_result` evaluates the deadline only after the command is submitted,
    # so a non-positive timeout would time out for a command the browser
    # already has. `ext_cmd` validates on the same terms.
    _need_deps()
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        mod = _load_mcp(base)
        mod._token.set(TOK)
        for name, send in (('exec', lambda timeout: mod.exec(
                cmd_id='_timeout', code='1', broadcast=True,
                timeout=timeout)),
                ('screenshot', lambda timeout: mod.screenshot(
                    timeout=timeout))):
            for timeout in (0, -1.0, float('nan'), float('inf')):
                try:
                    asyncio.run(send(timeout))
                except ValueError as error:
                    assert 'finite positive' in str(error), (
                        name, timeout, error)
                else:
                    raise AssertionError(
                        f'{name}: timeout {timeout!r} was accepted')
        for target in (f'{NAME}_extension', NAME):
            qdir = Path(docroot) / 'commands' / target
            queued = sorted(qdir.glob('*.json')) if qdir.is_dir() else []
            assert queued == [], (target, queued)


def test_list_tabs_tool_against_real_bridge(tmp):
    _mcp_load._need_deps()
    with _util.bridge(tmp, env=_mcp_load.BRIDGE_ENV) as (base, _docroot):
        _util.post_json(base + '/sync-tabs', {
            'token': _mcp_load.TOK, 'tabs': [
                {'tabId': '7', 'url': 'https://example.com/mcp',
                 'title': 'M'}]})
        mod = _mcp_load._load_mcp(base)
        # what daedalus_mcp.auth.BearerAuth does per request
        mod._token.set(_mcp_load.TOK)
        tabs = asyncio.run(mod.list_tabs())
        assert isinstance(tabs, list) and len(tabs) == 1, tabs
        assert tabs[0]['tabId'] == '7'
        assert tabs[0]['url'] == 'https://example.com/mcp'
        assert tabs[0]['title'] == 'M'


def test_ping_tool_round_trip(tmp):
    _mcp_load._need_deps()
    with _util.bridge(tmp, env=_mcp_load.BRIDGE_ENV) as (base, docroot):
        mod = _mcp_load._load_mcp(base)
        mod._token.set(_mcp_load.TOK)

        qdir = Path(docroot) / 'commands' / NAME
        answered = set()
        failure = []

        def extension(world):
            try:
                command = queued_command(
                    qdir, 'the ping command', exclude=answered)
                queued = sorted(path for path in qdir.glob('*.json')
                                if path.name not in answered)
                assert len(queued) == 1, queued
                answered.add(queued[0].name)
                status, _ = _util.post_json(base + '/result', {
                    'token': _mcp_load.TOK, 'id': command['id'],
                    'result': 'MCP Title',
                    'error': None, 'ts': 1, 'world': world,
                    '_did': command['_did']})
                assert status == 200, status
                queued[0].unlink()  # ping repeats one payload; drain it
            except Exception as exc:  # test-thread diagnosis, surfaced below
                failure.append(exc)

        # Execution channels round-trip verbatim.
        for world in ('cdp', 'page:scripting'):
            t = threading.Thread(target=extension, args=(world,))
            t.start()
            with _mcp_load.surface_responder_errors(t, failure, 20):
                res = asyncio.run(mod.ping())
            assert res['title'] == 'MCP Title', res
            assert res['world'] == world, res
            assert isinstance(res['ms'], int) and res['ms'] >= 0, res
        assert len(answered) == 2, answered


def test_two_concurrent_mcp_callers_receive_only_their_own_results(tmp):
    # Both results land before either waiter consumes.
    _mcp_load._need_deps()
    owners = ('owner-a', 'owner-b')
    with _util.bridge(tmp, env=_mcp_load.BRIDGE_ENV) as (base, docroot):
        mod = _mcp_load._load_mcp(base)
        qdir = Path(docroot) / 'commands' / f'{NAME}_extension'
        release_waiters = threading.Event()
        original_poll = mod.bridge.poll_result
        held_ids, box = set(), {}

        async def gated_poll(*args, **kwargs):
            held_ids.add(kwargs['expect_delivery'])
            while not release_waiters.is_set():
                await asyncio.sleep(0.01)
            return await original_poll(*args, **kwargs)

        mod.bridge.poll_result = gated_poll

        def run_callers():
            mod._token.set(_mcp_load.TOK)

            async def callers():
                return await asyncio.gather(*(
                    mod.bridge.ext_cmd('_cookies', 'cookies', timeout=30,
                                       domain=owner)
                    for owner in owners))

            try:
                box['values'] = asyncio.run(callers())
            except Exception as exc:  # pylint: disable=broad-except
                box['error'] = exc

        worker = threading.Thread(target=run_callers)
        try:
            worker.start()
            deadline = time.time() + 20
            while time.time() < deadline:
                files = sorted(qdir.glob('*.json')) if qdir.is_dir() else []
                if len(files) == len(held_ids) == len(owners):
                    break
                time.sleep(0.05)
            files = sorted(qdir.glob('*.json')) if qdir.is_dir() else []
            assert len(files) == len(held_ids) == len(owners), (files, box)
            commands = queued_commands(
                qdir, 'the cookie commands', len(owners))
            by_owner = {command['domain']: command for command in commands}
            for owner in owners:
                command = by_owner[owner]
                status, body = _util.post_json(base + '/result', {
                    'token': _mcp_load.TOK, 'tabId': 'extension',
                    'id': command['id'],
                    'result': [{'domain': owner}], 'error': None, 'ts': 1,
                    '_did': command['_did']})
                assert status == 200 and body == {'ok': True}, (status, body)
            delivery_dir = Path(docroot) / 'results' / 'deliveries'
            files = list(
                (delivery_dir / f'{NAME}_extension').glob('*.json'))
            assert len(files) == len(owners), files
        finally:
            release_waiters.set()
            worker.join(timeout=60)
            mod.bridge.poll_result = original_poll
        assert not worker.is_alive(), box
        if 'error' in box:
            raise box['error']
        assert box['values'] == [[{'domain': owner}] for owner in owners], box


def test_segment_status_tool_fetches_sig_and_reports_foreign_jobs(tmp):
    # The alternative is a bare httpx 409 through raise_for_status.
    _mcp_load._need_deps()
    with _util.bridge(tmp, env=_mcp_load.BRIDGE_ENV) as (base, _docroot):
        mod = _mcp_load._load_mcp(base)
        mod._token.set(_mcp_load.TOK)
        status, _ = _util.post_json(base + '/segment-job',
                                    {'token': _mcp_load.TOK, 'job': 'mcpjob'})
        assert status == 200, status
        res = asyncio.run(mod.segment_status('mcpjob'))
        assert res == {'done': [], 'count': 0, 'gaps': []}, res
        # A record left by an earlier token is a foreign job after rotation.
        # Plant it directly: the live bridge does not let a request mint one.
        segment_root = Path(_docroot) / 'segments'
        (segment_root / 'mcpjob2').mkdir()
        (segment_root / 'mcpjob2.json').write_text(json.dumps({
            'token': 'earlierconfigured',
            'sig': 'persisted-capability',
            'max_segment_index': 10,
            'max_segment_count': 10,
            'max_bytes': 100,
        }))
        try:
            asyncio.run(mod.segment_status('mcpjob2'))
        except RuntimeError as e:
            assert 'owned by a different token' in str(e), e
        else:
            raise AssertionError(
                'segment_status on a foreign job did not raise')


def test_screenshot_returns_the_bytes_its_own_result_named(tmp):
    # Inline this capture, not a later file sharing its `_ss` directory.
    _mcp_load._need_deps()
    with _util.bridge(tmp, env=_mcp_load.BRIDGE_ENV) as (base, docroot):
        mod = _mcp_load._load_mcp(base)
        mod._token.set(_mcp_load.TOK)
        qdir = Path(docroot) / 'commands' / f'{NAME}_extension'
        failure = []

        def extension():
            try:
                command = queued_command(qdir, 'the screenshot command')
                for name, payload in (('mine.png', b'this-invocation'),
                                      ('later.png', b'the-next-invocation')):
                    status, body = _util.post_json(base + '/upload', {
                        'token': _mcp_load.TOK, 'id': '_ss', 'filename': name,
                        'data': base64.b64encode(payload).decode()})
                    assert status == 200, (status, body)
                # Stamp order because two writes can share a timestamp.
                shot_dir = Path(docroot) / 'uploads' / NAME / '_ss'
                os.utime(shot_dir / 'mine.png', (1_700_000_000, 1_700_000_000))
                os.utime(shot_dir / 'later.png',
                         (1_700_000_100, 1_700_000_100))
                status, body = _util.post_json(base + '/result', {
                    'token': _mcp_load.TOK, 'tabId': 'extension',
                    'id': '_ss',
                    'result': {'path': f'{_mcp_load.TOK}/_ss/mine.png',
                               'size': len(b'this-invocation')},
                    'error': None, 'ts': 1, '_did': command['_did'],
                })
                assert status == 200, (status, body)
            except Exception as exc:  # test-thread diagnosis, surfaced below
                failure.append(exc)

        responder = threading.Thread(target=extension, daemon=True)
        responder.start()
        with _mcp_load.surface_responder_errors(responder, failure, 30):
            answer = asyncio.run(
                mod.screenshot(include_image=True, timeout=25))
        meta, image = answer
        assert meta == {'path': '_ss/mine.png',
                        'size': len(b'this-invocation')}, meta
        assert image.data == b'this-invocation', image.data


def test_a_client_reads_why_a_tool_failed_and_never_a_crash(tmp):
    # A crash, including a library's error of a carried type or a subclass of
    # one, reaches the client bare.
    _need_deps()
    import httpx
    from mcp import Client
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        mod = _load_mcp(base)
        mod._token.set(TOK)

        async def read(*calls):
            async with Client(mod.mcp) as client:
                return [await client.call_tool(*call) for call in calls]

        answers = asyncio.run(read(
            ('exec', {'cmd_id': 't1', 'code': 'Date.now()',
                      'tab_id': '7', 'timeout': 0.5}),
            ('exec', {'cmd_id': 't2', 'code': '1', 'tab_id': '7',
                      'timeout': 0}),
            ('exec', {'cmd_id': 't3', 'code': '1', 'tab_id': '7x'}),
            ('delete_upload', {'upload_id': 'nosuch'}),
            ('segment_job', {'job': '../x'}),
            ('segment_status', {'job': 'absent'}),
            ('segment_status', {'job': '..'})))
        closed = httpx.AsyncClient()
        asyncio.run(closed.aclose())
        # httpx's RuntimeError, a ValueError subclass raised in our frame,
        # tab-opening waits whose clock leaps past their deadline, then an
        # extension that refuses the tab.
        for seam, double, *calls in (
                ('http_client', lambda: closed, ('result', {})),
                ('auth', partial(b'\xff'.decode, 'ascii'), ('result', {})),
                ('monotonic', mock.Mock(side_effect=range(0, 2**40, 2**30)),
                 ('open_tab', {'url': 'about:blank'}),
                 ('open_tabs', {'urls': ['about:blank']})),
                ('poll_result', mock.AsyncMock(return_value={'error': 'gone'}),
                 ('open_tab', {'url': 'about:blank'}))):
            with mock.patch.object(mod.bridge, seam, double):
                answers += asyncio.run(read(*calls))
        # A wait whose one result request fails before the deadline.
        with mock.patch.object(mod.bridge, '_result', mock.AsyncMock(
                side_effect=httpx.ReadError('connection reset'))), \
                mock.patch.object(mod.bridge, 'monotonic', mock.Mock(
                    side_effect=[0, 0, 0, 2**40])):
            answers += asyncio.run(read(('open_tab', {'url': 'about:blank'})))
    unseen = (' (no browser was connected to the bridge when the command was '
              'sent)')
    unknown = ('timed out: no result within {}s' + unseen
               + ', outcome unknown. ' + CHECK_FIRST).format
    failed = ('timed out: no result within 10.0s, outcome unknown: a '
              'result request failed (Connection failed: connection reset). '
              + CHECK_FIRST)
    expected = [
        ('exec', unknown(0.5)),
        ('exec',
         'timeout must be a finite positive number of seconds; got 0.0'),
        ('exec', "HTTP 400: tab is not a Chrome tab id, a number: '7x'"),
        ('delete_upload', 'HTTP 404: id not found'),
        ('segment_job', 'HTTP 400: bad job'),
        ('segment_status', "no job named 'absent'"),
        ('segment_status', 'HTTP 400: bad job'),
        ('result', None), ('result', None),
        ('open_tab', unknown(10.0)), ('open_tabs', unknown(30)),
        ('open_tab', 'ext open-tab: gone'), ('open_tab', failed)]
    for answer, (tool, reason) in zip(answers, expected, strict=True):
        [text] = [getattr(item, 'text', '') for item in answer.content]
        sdk = f'Error executing tool {tool}'
        # segment_status's raise site repeats the tool name: read past it.
        text = text.replace(f'{sdk}: segment_status: ', f'{sdk}: ')
        assert answer.is_error and text == (
            sdk if reason is None else f'{sdk}: {reason}'), text
