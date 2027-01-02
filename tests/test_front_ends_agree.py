#!/usr/bin/env python3
"""The command line and the MCP tools drive one extension: both are given the
same situations and held to the same rules."""
import asyncio
import contextlib
import http.client
import io
import json
import os
import sys
import threading
import time
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _mcp_load  # noqa: E402
import _mcp_tool_commands  # noqa: E402
import _util  # noqa: E402

sys.path.insert(0, str(_util.ROOT))

suite_scope = _mcp_load.token_env
TOK = _mcp_load.TOK
TAB = 1083024110
PAGE = 'https://example.com/'
SITE = PAGE[:-1]
CODE = {'cmd_id': 'x', 'code': '1'}
CSS = {'css': 'a{}'}
COOKIE = {'name': 'a', 'value': '1'}
FIX = {'fixId': 'f'}
# The rows are the command line, the tool (None: named alike) and its
# arguments, the command's type (None: an eval) and the fields it must carry.
# The first group works in a tab, the second changes what a person may be
# looking at, the third names no tab.
READS = (
    (['ping'], None, {}, None, {}),
    (['title'], None, {}, None, {}),
    (['url'], None, {}, None, {}),
    (['screenshot'], None, {}, 'screenshot', {}),
    (['cdp', 'Page.enable'], None, {'method': 'Page.enable'}, 'cdp',
     {'method': 'Page.enable', 'params': {}}),
    (['block-requests', '*x*'], None, {'pattern': '*x*'}, 'block-requests',
     {'pattern': '*x*'}),
    (['net-capture'], None, {}, 'net-capture', {'maxRequests': 1000}),
    (['net-capture-get'], None, {}, 'net-capture-get', {}),
    (['net-capture-stop'], None, {}, 'net-capture-stop', {}))
CHANGES = (
    (['exec', 'x', '1'], None, CODE, None, {}),
    (['navigate', PAGE], None, {'url': PAGE}, None, {}),
    (['reload'], None, {}, None, {}),
    (['ext-navigate', PAGE], None, {'url': PAGE}, 'navigate', {'url': PAGE}),
    (['ext-reload'], None, {}, 'reload', {}),
    (['inject-css', '--css', 'a{}'], None, CSS, 'inject-css', CSS),
    (['remove-css', '--css', 'a{}'], None, CSS, 'remove-css', CSS))
TABLESS = (
    (['open-tab', PAGE], None, {'url': PAGE}, 'open-tab', {'url': PAGE}),
    (['open-tabs', PAGE, SITE], None, {'urls': [PAGE, SITE]}, 'open-tabs',
     {'urls': [PAGE, SITE]}),
    (['focus-tab', '8'], None, {'chrome_tab': 8}, 'focus-tab', {'tabId': 8}),
    (['close-tab', '5'], None, {'chrome_tabs': [5]}, 'close-tab',
     {'tabId': 5}),
    (['close-tab', '5', '6'], None, {'chrome_tabs': [5, 6]}, 'close-tab',
     {'tabIds': [5, 6]}),
    (['ext-self-reload'], None, {}, 'ext-reload', {}),
    (['cookies', '-d', 'a.b'], 'get_cookies', {'domain': 'a.b'}, 'cookies',
     {'domain': 'a.b'}),
    (['set-cookie', PAGE, 'a', '1'], None, {'target_url': PAGE, **COOKIE},
     'set-cookie', {'url': PAGE, **COOKIE}),
    (['remove-cookie', PAGE, 'a'], None, {'target_url': PAGE, 'name': 'a'},
     'remove-cookie', {'url': PAGE, 'name': 'a'}),
    (['clear-cookies', '-d', 'a.b'], None, {'domain': 'a.b'}, 'clear-cookies',
     {'domain': 'a.b'}),
    (['unblock-requests'], None, {}, 'unblock-requests', {}),
    (['list-block-rules'], None, {}, 'list-block-rules', {}),
    (['store-hotfix', 'f', '--code', '1', '--match', '*://a.b/*'], None,
     {'fix_id': 'f', 'code': '1', 'match': '*://a.b/*'}, 'store-hotfix',
     {**FIX, 'code': '1', 'match': '*://a.b/*'}),
    (['clear-hotfix', 'f'], None, {'fix_id': 'f'}, 'clear-hotfix', FIX),
    (['clear-hotfixes'], None, {}, 'clear-all-hotfixes', {}),
    (['list-hotfixes'], None, {}, 'list-hotfixes', {}),
    (['set-permanent', 'f', 'true'], None, {'fix_id': 'f', 'permanent': True},
     'set-permanent', {**FIX, 'permanent': True}),
    (['fetch-timings'], None, {}, 'fetch-timings', {}),
    (['allow-segment-origin', SITE], None, {'origin': SITE},
     'allow-segment-origin', {'origin': SITE}),
    (['revoke-segment-origin', SITE], None, {'origin': SITE},
     'revoke-segment-origin', {'origin': SITE}),
    (['list-segment-origins'], None, {}, 'list-segment-origins', {}))
# What the extension answers, as a result, when it did not do it.
UNDONE = {
    'close-tab': {'closed': [], 'errors': [{'id': 5, 'error': 'No tab'}]},
    'open-tabs': {'opened': [], 'errors': [{'url': PAGE, 'error': 'refused'}]},
    'clear-hotfix': {'cleared': 'f', 'found': False, 'remaining': 3},
    'set-permanent': {**FIX, 'found': False}}


class Extension(threading.Thread):
    """Answers every command on the bridge's stream with `answer`."""

    def __init__(self, base):
        super().__init__(daemon=True)
        self.base, self.got = base, []
        self.answer: tuple | None = (None, None)
        self.conn = http.client.HTTPConnection(base.split('//')[1])
        self.conn.request('GET', f'/stream?token={TOK}&tab=extension')
        self.stream = self.conn.getresponse()

    def run(self):
        with contextlib.suppress(OSError, ValueError, AttributeError,
                                 http.client.HTTPException):
            while line := self.stream.readline():
                if not line.startswith(b'data: '):
                    continue
                command = json.loads(line[6:])
                if 'id' not in command:
                    continue
                self.got.append(command)
                if self.answer is None:
                    continue
                result, error = self.answer
                # The worker's JSON drops a field that is undefined.
                given = {} if result is None else {'result': result}
                _util.post_json(self.base + '/result', {
                    'token': TOK, 'id': command['id'], 'error': error, 'ts': 1,
                    'tabId': command.get('chromeTab') or 'extension',
                    '_did': command['_did'], **given})


class Pair:
    """Both front ends on one bridge; a call says (failed, text, commands)."""

    def __init__(self, base, extension):
        self.extension = extension
        self.server = _mcp_load._load_mcp(base)
        # The command line reads its address once, at import: a shell that
        # names a real bridge must not receive a test's commands.
        # pylint: disable-next=import-outside-toplevel
        from daedalus_cli import cli, commands_media, transport
        self.cli = cli
        self.addressed = [mock.patch.object(module, 'URL', base)
                          for module in (transport, commands_media)]

    def _taken(self):
        # A command sent without waiting may still be on its way.
        deadline = time.monotonic() + 0.2
        while not self.extension.got and time.monotonic() < deadline:
            time.sleep(0.01)
        taken, self.extension.got = self.extension.got, []
        return [{key: value for key, value in command.items()
                 if key not in ('_did', 'id', 'ts', '_ts')}
                for command in taken]

    def line(self, argv, tab: object = '') -> tuple[bool, str, list[dict]]:
        out = io.StringIO()
        code: object = 0
        env = {'DAEDALUS_TOKEN': TOK, 'DAEDALUS_ID': str(tab), 'ID': ''}
        with self.addressed[0], self.addressed[1], \
                mock.patch.dict(os.environ, env), \
                mock.patch.object(sys, 'argv', ['daedalus', *argv]), \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            try:
                self.cli.main()
            except SystemExit as end:
                code = end.code
                print(code if isinstance(code, str) else '')
        return bool(code), out.getvalue(), self._taken()

    def tool(self, name, arguments) -> tuple[bool, str, list[dict]]:
        self.server._token.set(TOK)
        try:
            answer = asyncio.run(self.server.mcp.call_tool(name, arguments))
        except Exception as why:  # pylint: disable=broad-exception-caught
            return True, str(why), self._taken()
        text = '\n'.join(getattr(item, 'text', '') for item in answer.content)
        told = None
        with contextlib.suppress(ValueError):
            told = json.loads(text)
        refused = isinstance(told, dict) and bool(told.get('error'))
        return bool(answer.is_error) or refused, text, self._taken()

    def both(self, row, tab: object = None) -> tuple[
            tuple[str, bool, str, list[dict]], ...]:
        """The row through each front end, in `tab` where one is given."""
        argv, name = row[0], _tool(row)
        named = {}
        if tab and row not in TABLESS:
            named = {'chrome_tab': tab} if row[3] else {'tab_id': str(tab)}
        return ((argv[0], *self.line(argv, tab or '')),
                (f'tool {name}', *self.tool(name, {**row[2], **named})))


def _tool(row):
    return row[1] or row[0][0].replace('-', '_')


@contextlib.contextmanager
def front_ends(tmp, connected=True, answer: tuple | None = ('ok', None)):
    _mcp_load._need_deps()
    with _util.bridge(tmp, env=_mcp_load.BRIDGE_ENV) as (base, _root):
        if not connected:
            yield Pair(base, mock.Mock(got=[]))
            return
        extension = Extension(base)
        extension.answer = answer
        extension.start()
        try:
            yield Pair(base, extension)
        finally:
            extension.conn.close()


def _report(wrong):
    assert not wrong, '\n' + '\n'.join(wrong)


def test_every_command_has_a_row(tmp):
    del tmp
    # pylint: disable-next=import-outside-toplevel
    from daedalus_cli.cli import DISPATCH
    rows = READS + CHANGES + TABLESS
    # These ask the bridge, not the extension; `put` is `exec` for a file.
    asks = {'tabs', 'result', 'uploads', 'segment-job', 'segment-status'}
    assert set(DISPATCH) - {row[0][0] for row in rows} == asks | {'put'}
    tools = {name.replace('-', '_') for name in asks - {'tabs'}}
    assert set(_mcp_tool_commands.TOOL_COMMANDS) - set(map(_tool, rows)) == (
        tools | {'list_tabs', 'delete_upload', 'put'})


def test_both_send_the_documented_command_to_the_tab_they_were_given(tmp):
    wrong = []
    with front_ends(tmp, answer=(None, 'refused')) as ends:
        for row in READS + CHANGES + TABLESS:
            _argv, _name, _arguments, kind, fields = row
            tab = None if row in TABLESS else TAB
            for who, _failed, _text, sent in ends.both(row, TAB):
                [command] = sent or [{}]
                seen = command.get('tabId') or command.get('chromeTab')
                if str(seen or '') != str(tab or fields.get('tabId', '')):
                    wrong.append(f'{who} went to the tab {seen}: {sent}')
                if kind and {**command, **fields, 'type': kind} != command:
                    wrong.append(f'{who} sent {sent}')
    _report(wrong)


def test_without_a_tab_nobody_loses_the_page_in_front(tmp):
    with front_ends(tmp) as ends:
        _report([f'{who} without a tab sent {sent}' for row in CHANGES
                 for who, failed, _text, sent in ends.both(row)
                 if sent or not failed])


def test_a_tab_or_an_address_that_is_none_is_refused(tmp):
    bad = 'example.com'
    with front_ends(tmp) as ends:
        wrong = [
            f'{who} for the tab {tab!r} sent {sent}'
            for tab in ('extension', f'{TAB}x', '1.5')
            for who, failed, _text, sent in ends.both(CHANGES[0], tab)
            if sent or not failed]
        # A typed command is the extension's to refuse; code is not.
        wrong += [
            f'{who} with an address without a scheme sent {sent}'
            for who, _failed, _text, sent in ends.both(
                (['navigate', bad], None, {'url': bad}, None, {}), TAB)
            if any('code' in command for command in sent)]
    _report(wrong)


def test_what_was_not_done_is_reported_with_its_reason(tmp):
    wrong, reason = [], f'No tab with id: {TAB}.'
    with front_ends(tmp) as ends:
        for row in READS + CHANGES + TABLESS:
            ends.extension.answer = None, reason
            for who, failed, text, _sent in ends.both(row, TAB):
                # These two tools answer the command they queued and say so.
                if who in ('tool navigate', 'tool reload'):
                    continue
                if not failed or reason not in text:
                    wrong.append(f'{who} says {text[:90]!r}')
                if 'Missing fields' in text:
                    wrong.append(f'{who} warns of missing fields')
            if row[0][0] in UNDONE:
                ends.extension.answer = UNDONE[row[0][0]], None
                # A tool hands the extension's own answer on.
                failed, text, _sent = ends.line(row[0], TAB)
                if not failed:
                    wrong.append(f'{row[0][0]} says {text[:90]!r}')
    _report(wrong)


def test_the_bridges_refusal_reaches_both(tmp):
    with front_ends(tmp) as ends:
        _report([
            f'{who} says {text[-120:]!r}' for argv, name, arguments, why in (
                (['uploads', '--delete', '--id', 'nosuch'], 'delete_upload',
                 {'upload_id': 'nosuch'}, 'not found'),
                (['segment-job', '../x'], None, {'job': '../x'}, 'bad job'),
                (['segment-status', '../x'], None, {'job': '../x'},
                 'bad job'))
            for who, failed, text, _sent in ends.both(
                (argv, name, arguments, None, {}))
            if not failed or why not in text])


def test_a_pages_text_arrives_as_it_is(tmp):
    wrong = []
    with front_ends(tmp) as ends:
        for text in ('3.10', '1e5', 'NaN', '[NaN]', 'null', 'true', '0123',
                     ' x ', ''):
            ends.extension.answer = text, None
            (_who, _failed, printed, _sent), (_tool_name, _bad, told, _) = (
                ends.both(CHANGES[0], TAB))
            if text.strip() not in printed or 'Missing' in printed:
                wrong.append(f'exec prints {printed!r} for {text!r}')
            if json.loads(told).get('value') != text:
                wrong.append(f'tool exec answers {told[:120]!r} for {text!r}')
        # A script without a value is no fault.
        ends.extension.answer = None, None
        failed, text, _sent = ends.line(['exec', 'x', 'void 0'], TAB)
        if failed or 'issing' in text:
            wrong.append(f'exec without a value says {text!r}')
    _report(wrong)


def test_cookies_are_cleared_only_where_somebody_said(tmp):
    with front_ends(tmp) as ends:
        for who, failed, _text, sent in ends.both(
                (['clear-cookies'], None, {}, 'clear-cookies', {})):
            assert failed and not sent, (who, sent)


def test_a_command_nobody_answered_is_not_called_undone(tmp):
    # Without a browser, and with one that is asleep, it may still run later.
    row = (['exec', 'x', '1', '-t', '1'], None, {**CODE, 'timeout': 1}, None,
           {})
    wrong = []
    for connected, words in ((False, ('browser', 'not connected')),
                             (True, ('may ', 'later', 'still'))):
        with front_ends(Path(tmp) / str(connected), connected, None) as ends:
            wrong += [
                f'{who}, browser connected: {connected}, says {text[-160:]!r}'
                for who, failed, text, _sent in ends.both(row, TAB)
                if not failed or not any(w in text.lower() for w in words)]
    _report(wrong)
