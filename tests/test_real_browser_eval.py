#!/usr/bin/env python3
"""The extension in a real Chrome, driven over CDP."""
import json
import shutil
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _deliveries import real_eval, real_ext_command  # noqa: E402
from _realbrowser_broken_worker import (  # noqa: E402
    BROKEN_WORKER_TOKEN, assert_broken_worker_is_a_failure)
from _realbrowser import (BrowserEnvironmentSkipped,  # noqa: E402
                          _devtools_targets, browser_requirements,
                          cdp_call, cdp_eval, declared_worker,
                          eval_page_server, hostile_eval_matrix,
                          ready_worker, real_extension_page)
from _realbrowser_workers import _worker_targets  # noqa: E402
from _repo import EXTENSION_ROOT  # noqa: E402
sys.path.insert(0, str(_util.ROOT))
import daedalus_cli.output as CLI_OUTPUT  # noqa: E402
from daedalus_mcp import timing_view  # noqa: E402

REQUIRES = 'Chromium and Node'
ALLOWED_SKIPS = (BrowserEnvironmentSkipped,)


def test_hostile_page_eval_matrix_has_descriptive_channels_only(tmp):
    # The last case routes a primitive through the poisoned Promise; poison on
    # the Promise prototype alone does not change a direct object.
    matrix = hostile_eval_matrix(tmp)
    for label, actual in matrix.items():
        assert 'result' in actual, (label, actual)
        world = actual.get('world')
        assert isinstance(world, str) and world, (label, actual)
        rendered = CLI_OUTPUT._format_eval_world(world)
        assert rendered == f'channel={world}', (label, actual, rendered)
        assert 'privileged' not in rendered, (label, actual, rendered)
        assert 'untrusted' not in rendered, (label, actual, rendered)
    assert matrix['page-promise'].get('result') == 'FORGED-BY-PAGE', matrix


def test_worker_configures_under_a_slow_boot_read(tmp):
    # loadConfig() is memoized, so a storage write reaches `config` only via
    # onChanged. A boot read that resolves after the fixture's write clobbers
    # `config.serverUrl` with a stale snapshot, and nothing changes it again.
    # The gate holds the boot generation until the fixture's onChanged lands.
    browser_requirements()  # skips honestly where no browser exists
    slow = Path(tmp) / 'slow-boot-extension'
    shutil.copytree(EXTENSION_ROOT, slow)
    config_js = slow / 'worker' / 'config.js'
    source = config_js.read_text(encoding='utf-8')
    before = "  ]);\n  config.token = stored['daedalus-token'] || '';"
    assert before in source, 'the boot config read moved'
    gate = (
        '  for (let i = 0; i < 300; i++) {\n'
        '    if (config.serverUrl) break;\n'
        '    await new Promise((r) => setTimeout(r, 10));\n'
        '  }\n'
    )
    after = ("  ]);\n" + gate
             + "  config.token = stored['daedalus-token'] || '';")
    config_js.write_text(
        source.replace(before, after), encoding='utf-8')

    token = 'slowbootcfg'
    with _util.bridge(
            tmp, env={'DAEDALUS_TOKEN_OVERRIDE': '', 'DAEDALUS_TOKEN': token,
                      'DAEDALUS_MCP_PORT': '0'}) as (bridge_url, _docroot):
        with eval_page_server() as pages:
            with real_extension_page(
                    tmp, bridge_url, token, pages + '/plain.html',
                    extension_root=slow) as (_node, _page, tab_id):
                assert tab_id


def test_main_world_transport_failure_and_genuine_null_are_distinct(tmp):
    token = 'mainworldtok'
    actual = {}
    with _util.bridge(
            tmp, env={'DAEDALUS_TOKEN_OVERRIDE': '', 'DAEDALUS_TOKEN': token,
                      'DAEDALUS_MCP_PORT': '0'}) as (bridge_url, _docroot):
        with eval_page_server() as pages:
            cases = (
                ('performance-poison', '/performance-poison.html', '2 + 2'),
                ('genuine-null', '/plain.html', 'null'),
            )
            for label, path, code in cases:
                case_tmp = Path(tmp) / label
                case_tmp.mkdir()
                with real_extension_page(
                        case_tmp, bridge_url, token,
                        pages + path) as (_node, _page, tab_id):
                    actual[label] = real_eval(
                        bridge_url, token, tab_id, label, code)

    poisoned = actual['performance-poison']
    assert poisoned.get('result') is None, poisoned
    assert 'page killed performance.now' in (poisoned.get('error') or ''), (
        poisoned)
    assert poisoned.get('world') == 'page-main', poisoned

    genuine_null = actual['genuine-null']
    assert 'result' in genuine_null, genuine_null
    assert genuine_null['result'] is None, genuine_null
    assert genuine_null.get('error') is None, genuine_null
    assert genuine_null.get('world') == 'page-main', genuine_null


def test_a_worker_that_loads_broken_is_a_failure_not_a_skip(tmp):
    # The Node tests run the source against fakes with no chrome.runtime.id, so
    # a fault conditioned on a real worker is invisible there. A worker that
    # answers fails; an unreachable one skips only if the control extension
    # fails to load too.
    with _util.bridge(
            tmp, env={'DAEDALUS_TOKEN_OVERRIDE': '',
                      'DAEDALUS_TOKEN': BROKEN_WORKER_TOKEN,
                      'DAEDALUS_MCP_PORT': '0'}) as (bridge_url, _docroot):
        with eval_page_server() as pages:
            assert_broken_worker_is_a_failure(tmp, bridge_url, pages)


def test_a_page_that_never_reports_ready_is_a_failure_not_a_skip(tmp):
    # Readiness is awaited after the browser, DevTools and worker are up, so a
    # skip raised at that step would hide a defect in repository files.
    token = 'readyboundarytok'
    with _util.bridge(
            tmp, env={'DAEDALUS_TOKEN_OVERRIDE': '', 'DAEDALUS_TOKEN': token,
                      'DAEDALUS_MCP_PORT': '0'}) as (bridge_url, _docroot):
        with eval_page_server() as pages:
            # A 404, so nothing sets __evalPageReady and the short timeout
            # waits only on a decided verdict.
            page_url = pages + '/never-ready.html'
            reported = None
            try:
                with real_extension_page(
                        tmp, bridge_url, token, page_url,
                        page_ready_timeout=2.0):
                    raise AssertionError(
                        'the fixture yielded a page that never reported ready')
            except BrowserEnvironmentSkipped:
                raise
            except _util.Skipped as skipped:
                raise AssertionError(
                    'page readiness was reported as an environment skip: '
                    + str(skipped)) from skipped
            except AssertionError as failure:
                reported = str(failure)
            assert reported and '__evalPageReady' in reported, reported


def test_the_fixture_reaches_its_own_worker_past_another_extension(tmp):
    # Ubuntu CI browsers carry their own extension, so DevTools lists another
    # service worker ending in /background.js first.
    browser_requirements()  # skips honestly where no browser exists
    decoy = Path(tmp) / 'decoy-extension'
    decoy.mkdir()
    (decoy / 'manifest.json').write_text(json.dumps({
        'manifest_version': 3,
        'name': 'decoy',
        'version': '1.0',
        'background': {'service_worker': 'background.js'},
    }), encoding='utf-8')
    (decoy / 'background.js').write_text(
        'globalThis.__decoyWorker = true;\n', encoding='utf-8')

    token = 'decoyworkertok'
    with _util.bridge(
            tmp, env={'DAEDALUS_TOKEN_OVERRIDE': '', 'DAEDALUS_TOKEN': token,
                      'DAEDALUS_MCP_PORT': '0'}) as (bridge_url, _docroot):
        with eval_page_server() as pages:
            with real_extension_page(
                    tmp, bridge_url, token, pages + '/plain.html',
                    extra_extensions=(decoy,)) as (_node, _page, tab_id):
                # The decoy has no stream to carry the command, so a result
                # proves the configured worker is ours.
                answer = real_eval(bridge_url, token, tab_id, 'decoy-eval',
                                   'return 1 + 1')
                assert answer.get('error') is None, answer
                assert answer.get('result') == 2, answer


def test_a_hotfix_replays_on_a_page_that_forbids_eval_and_blob(tmp):
    # A CSP without `unsafe-eval` or `blob:` refuses page-side replay and the
    # blocked blob load reports nothing, so replay goes through the background.
    token = 'hotfixcsptok'
    with _util.bridge(
            tmp, env={'DAEDALUS_TOKEN_OVERRIDE': '', 'DAEDALUS_TOKEN': token,
                      'DAEDALUS_MCP_PORT': '0'}) as (bridge_url, _docroot):
        with eval_page_server() as pages:
            with real_extension_page(
                    tmp, bridge_url, token,
                    pages + '/plain.html') as (node, page, _tab_id):
                stored = real_ext_command(bridge_url, token, 'store-csp-fix', {
                    'type': 'store-hotfix',
                    'fixId': 'csp-fix',
                    'code': 'const ready = (() => { return true; })();\n'
                            'globalThis.__hotfixApplied = ready;',
                    'permanent': True,
                })
                assert stored.get('error') is None, stored
                stored = real_ext_command(bridge_url, token, 'store-return', {
                    'type': 'store-hotfix',
                    'fixId': 'returns-early',
                    'code': 'if (!globalThis.__hotfixApplied) return;\n'
                            'globalThis.__returnApplied = true;',
                    'permanent': True,
                })
                assert stored.get('error') is None, stored

                cdp_call(node, page, 'Page.navigate',
                         {'url': pages + '/strict.html'})
                deadline = time.time() + 20
                applied = None
                while time.time() < deadline:
                    if cdp_eval(node, page,
                                'globalThis.__evalPageReady === true') is True:
                        applied = cdp_eval(
                            node, page, 'globalThis.__returnApplied === true')
                        if applied is True:
                            break
                    time.sleep(0.1)
                assert applied is True, (
                    'the hotfix never applied on a page whose CSP forbids '
                    f'eval and blob scripts (last read: {applied!r})')


def test_strict_csp_page_uses_cdp_once_after_source_free_preflight(tmp):
    token = 'cspevaltok'
    with _util.bridge(
            tmp, env={'DAEDALUS_TOKEN_OVERRIDE': '', 'DAEDALUS_TOKEN': token,
                      'DAEDALUS_MCP_PORT': '0'}) as (bridge_url, _docroot):
        with eval_page_server() as pages:
            page_url = pages + '/strict.html'
            with real_extension_page(
                    tmp, bridge_url, token, page_url) as (node, page, tab_id):
                actual = real_eval(
                    bridge_url, token, tab_id, 'csp-eval',
                    'globalThis.__userSideEffects++; '
                    'return globalThis.__userSideEffects')
                state = cdp_eval(node, page, '({'
                                 'blocks: globalThis.__dataUrlBlocks,'
                                 'evalBlocks: globalThis.__evalBlocks,'
                                 'sideEffects: globalThis.__userSideEffects'
                                 '})')
                assert actual.get('error') is None, actual
                assert actual.get('result') == 1, actual
                assert actual.get('world') == 'cdp', actual
                # The constant probe is the only page evaluation CSP rejects;
                # submitted source goes to CDP once and no data URL is tried.
                assert state['blocks'] == 0, state
                assert state['evalBlocks'] == 1, state
                assert state['sideEffects'] == 1, state


def test_a_discarded_tab_is_loaded_again_and_a_closed_one_is_named(tmp):
    token = 'discardedtok'
    env = {'DAEDALUS_TOKEN_OVERRIDE': token, 'DAEDALUS_MCP_PORT': '0'}
    with _util.bridge(tmp, env=env) as (url, _docroot), \
            eval_page_server() as pages, \
            real_extension_page(tmp, url, token,
                                pages + '/plain.html') as (node, page, _tab):
        worker, _reached, error = ready_worker(node, _worker_targets(
            _devtools_targets(urllib.parse.urlsplit(page).port),
            declared_worker(EXTENSION_ROOT)))
        assert worker, error

        def run(kind, **fields):
            return real_ext_command(url, token, kind, {'type': kind, **fields})

        def registered():
            return [tab['tabId'] for tab in _util.get_json(
                f'{url}/tabs?token={token}')[1]]

        def discarded():
            tab = run('open-tab', url=pages + '/plain.html',
                      active=False)['result']['tabId']
            assert real_eval(url, token, str(tab), 'r', '1')['result'] == 1
            return tab, cdp_eval(
                node, worker, f'chrome.tabs.discard({tab}).then((t) => t.id)')

        before, now = discarded()
        # Past the 250 ms a sync waits, before the 30 s heartbeat repairs it.
        deadline = time.monotonic() + 10
        # Not every Chrome gives a discarded tab a new id.
        while (str(now) not in registered()
               or before != now and str(before) in registered()):
            assert time.monotonic() < deadline, (before, now, registered())
            time.sleep(0.1)
        actual = real_eval(url, token, str(now), 'e', 'location.pathname')
        assert actual['result'] == '/plain.html', actual
        for kind, fields in (
                ('cdp', {'method': 'Runtime.evaluate',
                         'params': {'expression': '1'}}),
                ('inject-css', {'css': 'body{}'}), ('net-capture', {})):
            actual = run(kind, tabId=discarded()[1], **fields)
            assert actual['error'] is None, (kind, actual)
        run('close-tab', tabId=now)
        actual = real_eval(url, token, str(now), 'e', '1')
        assert f'No tab with id: {now}' in actual['error'], actual


def test_navigations_and_closes_answer_with_what_the_page_did(tmp):
    token = 'navigatedtok'
    env = {'DAEDALUS_TOKEN_OVERRIDE': token, 'DAEDALUS_MCP_PORT': '0'}
    with _util.bridge(tmp, env=env) as (url, _docroot), \
            eval_page_server() as pages, \
            real_extension_page(tmp, url, token,
                                pages + '/plain.html') as (_node, _page, _tab):

        def run(kind, **fields):
            return real_ext_command(url, token, kind, {'type': kind, **fields})

        tab = run('open-tab', url=pages + '/plain.html')['result']['tabId']
        for page in ('/plain.html', '/strict.html'):
            # An eval in the page just left would answer its address.
            slow = f'{pages}/slow.html?{page[1:]}'
            sent = run('navigate', tabId=tab, url=slow)
            assert sent['result'] == {'tabId': tab, 'url': slow}, sent
            actual = real_eval(url, token, str(tab), 'e', 'location.href')
            assert actual['result'] == slow, actual
            run('navigate', tabId=tab, url=pages + page)
            actual = real_eval(
                url, token, str(tab), 'leave',
                f'location.href = {slow!r};'
                ' await new Promise((r) => setTimeout(r, 6000))')
            assert f'the page navigated to {slow}' in actual['error'], actual
        real_eval(url, token, str(tab), 'guard',
                  'addEventListener("beforeunload",'
                  ' (e) => e.preventDefault()); 1')
        for kind in ('mousePressed', 'mouseReleased'):
            # Chrome asks only on a page somebody has clicked.
            run('cdp', tabId=tab, method='Input.dispatchMouseEvent',
                params={'type': kind, 'x': 5, 'y': 5, 'button': 'left',
                        'clickCount': 1})
        [error] = run('close-tab', tabId=tab)['result']['errors']
        assert 'Leave site?' in error['error'], error


def test_cdp_eval_throw_is_terminal(tmp):
    token = 'cdpthrowtok'
    with _util.bridge(
            tmp, env={'DAEDALUS_TOKEN_OVERRIDE': '', 'DAEDALUS_TOKEN': token,
                      'DAEDALUS_MCP_PORT': '0'}) as (bridge_url, _docroot):
        with eval_page_server() as pages:
            page_url = pages + '/strict.html'
            with real_extension_page(
                    tmp, bridge_url, token, page_url) as (node, page, tab_id):
                actual = real_eval(
                    bridge_url, token, tab_id, 'cdp-throw',
                    'globalThis.__throwSideEffects = '
                    '(globalThis.__throwSideEffects || 0) + 1; '
                    'throw new Error("callable failed")')
                side_effects = cdp_eval(
                    node, page, 'globalThis.__throwSideEffects')
                assert 'callable failed' in (actual.get('error') or ''), actual
                assert actual.get('world') == 'cdp', actual
                assert side_effects == 1, side_effects


def test_a_result_nested_too_deep_for_the_bridge_still_answers(tmp):
    env = {'DAEDALUS_TOKEN_OVERRIDE': 'deeptok', 'DAEDALUS_MCP_PORT': '0'}
    with _util.bridge(tmp, env=env) as (url, _docroot):
        with eval_page_server() as pages:
            with real_extension_page(
                    tmp, url, 'deeptok',
                    pages + '/strict.html') as (_node, _page, tab_id):
                actual = real_eval(
                    url, 'deeptok', tab_id, 'deep',
                    'let deep = 1; for (let i = 0; i < 120; i++)'
                    ' deep = [deep]; return deep')
    assert 'too deeply nested' in str(actual['error']), actual


def test_a_timed_eval_carries_every_page_main_leg_and_untimed_none(tmp):
    token = 'timingtok'
    chain = ['srv_enqueue_us', 'srv_write_us', 'sw_recv', 'sw_probe_call',
             'pg_probe', 'sw_probe_done', 'sw_eval_call', 'pg_eval_start',
             'pg_eval_end', 'sw_eval_done', 'sw_post', 'srv_result_us',
             'mcp_read_us']
    actual = {}
    for flag in ('1', '0'):
        case_tmp = Path(tmp) / flag
        case_tmp.mkdir()
        with _util.bridge(case_tmp, env={
                'DAEDALUS_TOKEN_OVERRIDE': '', 'DAEDALUS_TOKEN': token,
                'DAEDALUS_MCP_PORT': '0', 'DAEDALUS_DEBUG_TIMING': flag
        }) as (bridge_url, _docroot), eval_page_server() as pages:
            with real_extension_page(
                    case_tmp, bridge_url, token,
                    pages + '/plain.html') as (_node, _page, tab_id):
                actual[flag] = real_eval(
                    bridge_url, token, tab_id, 'timed', '2 + 2')
    assert actual['0'].get('result') == 4, actual
    assert '_timing' not in actual['0'], actual
    timed = actual['1']
    assert (timed.get('result'), timed.get('world')) == (4, 'page-main'), (
        timed)
    view = timing_view.render(timed['_timing'], time.time_ns() // 1000,
                              timing_view.Window())
    assert [leg['leg'] for leg in view['legs']] == [
        f'{a} -> {b}' for a, b in zip(chain, chain[1:])], view
    assert (view['world'], view['missing']) == ('page-main', []), view


def _stop_worker(node, port):
    # The browser may hold another extension's worker of the same script name.
    worker, _reached, error = ready_worker(node, _worker_targets(
        _devtools_targets(port), declared_worker(EXTENSION_ROOT)))
    assert worker, error
    status, version = _util.get_json(f'http://127.0.0.1:{port}/json/version')
    assert status == 200, version
    cdp_call(node, version['webSocketDebuggerUrl'], 'Target.closeTarget',
             {'targetId': worker.rsplit('/', 1)[1]})


def test_a_tab_under_capture_stays_usable_after_the_worker_restarts(tmp):
    token = 'restartdbgtok'
    with _util.bridge(
            tmp, env={'DAEDALUS_TOKEN_OVERRIDE': '', 'DAEDALUS_TOKEN': token,
                      'DAEDALUS_MCP_PORT': '0'}) as (bridge_url, _docroot), \
            eval_page_server() as pages, \
            real_extension_page(tmp, bridge_url, token,
                                pages + '/strict.html') as (node, page, tab):

        def run(kind, **fields):
            return real_ext_command(bridge_url, token, kind, {
                'type': kind, 'tabId': int(tab), **fields})

        started = run('net-capture')
        assert started.get('error') is None, started
        _stop_worker(node, urllib.parse.urlsplit(page).port)
        # The old worker may answer once more before it ends; the page's
        # keepalive port then wakes a new one, which reconnects.
        deadline = time.time() + 60
        lost = {}
        while not lost.get('error'):
            assert time.time() < deadline, lost
            try:
                lost = run('net-capture-get')
            except AssertionError:
                continue
        assert 'worker restarted' in lost['error'], lost
        answers = [
            real_eval(bridge_url, token, tab, 'e', '1 + 1'),
            run('cdp', method='Runtime.evaluate',
                params={'expression': '1 + 1'}),
            run('net-capture')]
    assert [a.get('error') for a in answers] == [None] * 3, answers


def test_what_a_frame_of_another_site_loads_is_captured(tmp):
    token = 'framecaptok'
    with _util.bridge(
            tmp, env={'DAEDALUS_TOKEN_OVERRIDE': token,
                      'DAEDALUS_MCP_PORT': '0'}) as (url, _docroot), \
            eval_page_server() as pages, \
            real_extension_page(tmp, url, token,
                                pages + '/plain.html') as (_node, _page, tab):

        def run(kind, **fields):
            answer = real_ext_command(url, token, kind, {
                'type': kind, 'tabId': int(tab), **fields})
            assert answer.get('error') is None, answer
            return answer['result']

        run('net-capture')
        script = pages.replace('127.0.0.1', 'localhost') + '/plain.js'
        framed = real_eval(url, token, tab, 'frame', f"""
            const frame = document.createElement('iframe');
            frame.src = {script!r}.replace('.js', '.html');
            const loaded = new Promise((r) => {{ frame.onload = r; }});
            document.body.append(frame); await loaded; return 1""")
        assert framed.get('result') == 1, framed
        deadline = time.monotonic() + 10
        while not any(entry['url'] == script and entry.get('body')
                      for entry in run('net-capture-get',
                                       bodies=True)['requests']):
            assert time.monotonic() < deadline, run('net-capture-get')
            time.sleep(0.2)
