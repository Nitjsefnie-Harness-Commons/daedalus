#!/usr/bin/env python3
"""Every branch of every handler in daedalus_cli/commands_eval.py (do_result:
test_cli_result_handlers.py)."""
import contextlib
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _cli_dispatch  # noqa: E402
from _cli_handler_wire import (  # noqa: E402
    _answered_result, _api_get, _api_put)
import _util  # noqa: E402

sys.path.insert(0, str(_util.ROOT))

from daedalus_cli import commands_eval  # noqa: E402

run_cli = _cli_dispatch.run_cli
run_cli_exit = _cli_dispatch.run_cli_exit

# Marker glyphs are spelled out: a value read from `daedalus_cli.output` would
# pin nothing about it. `_rendered` folds the ASCII fallback onto them.
IN = '←'
OUT = '→'
TOK = 'clitok'


def _rendered(out):
    # Only the two spellings `output._output_markers` documents are folded.
    return out.replace('<-', IN).replace('->', OUT)


def _wait(cmd_id, target_tab, delivery, timeout, interval=0.5):
    return {'via': 'wait_for_result', 'id': cmd_id, 'tab': target_tab,
            'delivery': delivery, 'timeout': timeout, 'interval': interval}


def _source(directory, code='document.title'):
    path = Path(directory) / 'job.js'
    path.write_text(code, encoding='utf-8')
    return str(path)


@contextlib.contextmanager
def _stdin(text):
    # Swapped by hand and restored whatever the handler does.
    original = sys.stdin
    sys.stdin = io.StringIO(text)
    try:
        yield
    finally:
        sys.stdin = original


TABS = '/tabs?browser=1'


def test_do_tabs_renders_one_row_per_tab_in_age_order(tmp):
    # The listing sorts by age, so the older tab must arrive first, or a
    # handler that kept the bridge's order would pass.
    del tmp
    tabs = [
        {'tabId': 'tab1', 'age': 120, 'url': 'https://two.example.com/',
         'title': 'One'},
        {'tabId': 'tab9', 'age': 5, 'url': 'https://one.example.com/',
         'title': 'Nine'},
    ]
    recorded, out = run_cli(
        ['tabs'], [tabs], module=commands_eval, plan=[_api_get(TABS)],
        token=TOK)

    assert recorded.api_calls == [('GET', TABS, None)], recorded.api_calls
    # 48 and 49 spaces: the 50-wide title cell's padding plus two before the
    # url.
    assert out == (
        '  tab9     5s  Nine' + ' ' * 48 + 'https://one.example.com/\n'
        '  tab1   120s  One' + ' ' * 49 + 'https://two.example.com/\n'), \
        repr(out)


def test_do_tabs_truncates_a_title_at_fifty_columns(tmp):
    del tmp
    _recorded, out = run_cli(
        ['tabs'],
        [[{'tabId': 'tab4', 'age': 1, 'url': 'https://three.example.com/',
           'title': 'T' * 60}]],
        module=commands_eval, plan=[_api_get(TABS)], token=TOK)

    assert out == (
        '  tab4     1s  ' + 'T' * 50
        + '  https://three.example.com/\n'), repr(out)
    assert 'T' * 51 not in out, repr(out)


def test_do_tabs_json_prints_the_list_it_was_given(tmp):
    del tmp
    tabs = [{'tabId': 'tab9', 'age': 5}]
    _recorded, out = run_cli(
        ['tabs', '--json'], [tabs], module=commands_eval,
        plan=[_api_get(TABS)], token=TOK)

    assert out == '[\n  {\n    "tabId": "tab9",\n    "age": 5\n  }\n]\n', \
        repr(out)

    _recorded, out = run_cli(
        ['tabs', '--json'], [None], module=commands_eval,
        plan=[_api_get(TABS)], token=TOK)

    assert out == '[]\n', repr(out)

    _recorded, out = run_cli(
        ['tabs'], [[{'tabId': 'tab3'}]], module=commands_eval,
        plan=[_api_get(TABS)], token=TOK)

    assert out == '  tab3     ?s  ' + ' ' * 52 + '\n', repr(out)

    for answer in ([], {'browser': 'connected', 'tabs': []}):
        _recorded, out = run_cli(
            ['tabs'], [answer], module=commands_eval, plan=[_api_get(TABS)],
            token=TOK)
        assert out == 'No active tabs\n', repr(out)


def test_do_tabs_fails_with_no_browser_to_have_tabs(tmp):
    del tmp
    tabs = [{'tabId': 'tab9', 'age': 5}]
    for browser, listed in (('absent', tabs), ('reconnecting', [])):
        code, out = run_cli_exit(
            ['tabs'], [{'browser': browser, 'tabs': listed}],
            module=commands_eval, plan=[_api_get(TABS)], token=TOK)
        assert (code, out) == (commands_eval.NO_BROWSER, ''), (browser, code)
    _recorded, out = run_cli(
        ['tabs'], [{'browser': 'reconnecting', 'tabs': tabs}],
        module=commands_eval, plan=[_api_get(TABS)], token=TOK)
    assert out.startswith('  tab9'), out


def test_do_put_sends_the_file_it_read_and_waits_for_the_result(tmp):
    path = _source(tmp)
    body = {'token': TOK, 'id': 'job1', 'code': 'document.title',
            'tab': 'tab0'}
    plan = [_api_put(body), _wait('job1', 'tab0', 'd1', 15)]
    recorded, out = run_cli(
        ['put', 'job1', path], [{'target': 'tab0', 'did': 'd1'},
                                _answered_result(tabId='tab0',
                                                 world='page:cdp',
                                                 exec_ms=3)],
        module=commands_eval, plan=plan, target_tab='tab0', token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert recorded.timeouts == [15], recorded.timeouts
    assert _rendered(out) == (
        f'{OUT} job1 {OUT} tab0  (14 bytes)\n'
        f'{IN} job1  tab=tab0  @channel=page:cdp  3ms\n'
        'ok\n'), repr(out)

    body = {'token': TOK, 'id': 'job1', 'code': 'document.title'}
    recorded, out = run_cli(
        ['put', 'job1', path, '-b', '--no-result'], [{'target': 'bcast'}],
        module=commands_eval, plan=[_api_put(body)], target_tab='tab0',
        token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert _rendered(out) == f'{OUT} job1 {OUT} bcast  (14 bytes)\n', repr(out)

    body = {'token': TOK, 'id': 'job1', 'code': 'window.x = 1', 'tab': 'tab0'}
    with _stdin('window.x = 1\n'):
        recorded, out = run_cli(
            ['put', 'job1', '-', '--no-result'], [{'target': 'tab0'}],
            module=commands_eval, plan=[_api_put(body)], target_tab='tab0',
            token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    # The stdin newline is stripped, so the count is 12, not 13.
    assert _rendered(out) == f'{OUT} job1 {OUT} tab0  (12 bytes)\n', repr(out)


def test_do_put_strips_the_code_it_read_from_a_file(tmp):
    path = _source(tmp, '  document.title\n')
    body = {'token': TOK, 'id': 'job1', 'code': 'document.title',
            'tab': 'tab0'}
    recorded, out = run_cli(
        ['put', 'job1', path, '--no-result'], [{'target': 'tab0'}],
        module=commands_eval, plan=[_api_put(body)], target_tab='tab0',
        token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert _rendered(out) == f'{OUT} job1 {OUT} tab0  (14 bytes)\n', repr(out)


def test_do_put_refuses_a_file_that_is_not_there(tmp):
    # `run_cli_exit` also returns what was printed, so a handler that printed a
    # row and then refused fails.
    missing = str(Path(tmp) / 'absent.js')
    code, out = run_cli_exit(['put', 'job1', missing, '--no-result'], [],
                             module=commands_eval, plan=[], token=TOK)

    assert code == f'File not found: {missing}', code
    assert out == '', repr(out)


def test_do_put_waits_the_default_fifteen_seconds_and_not_the_zero(tmp):
    # `-t 0` must read as unset: passing the zero on would report `Timeout
    # (0s)` for a command the browser then runs.
    path = _source(tmp)
    body = {'token': TOK, 'id': 'job1', 'code': 'document.title',
            'tab': 'tab0'}
    plan = [_api_put(body), _wait('job1', 'tab0', 'd1', 15)]
    recorded, out = run_cli(
        ['put', 'job1', path, '-t', '0'],
        [{'target': 'tab0', 'did': 'd1'}, _answered_result()],
        module=commands_eval, plan=plan, target_tab='tab0', token=TOK)

    assert recorded.timeouts == [15], recorded.timeouts
    assert _rendered(out) == (
        f'{OUT} job1 {OUT} tab0  (14 bytes)\n'
        f'{IN} job1\nok\n'), repr(out)

    path = _source(tmp)
    body = {'token': TOK, 'id': 'job1', 'code': 'document.title',
            'tab': 'tab0'}
    plan = [_api_put(body), _wait('job1', 'tab0', 'd1', 7)]
    recorded, out = run_cli(
        ['put', 'job1', path, '--timeout', '7'],
        [{'target': 'tab0', 'did': 'd1'}, _answered_result()],
        module=commands_eval, plan=plan, target_tab='tab0', token=TOK)

    assert recorded.timeouts == [7], recorded.timeouts
    assert _rendered(out) == (
        f'{OUT} job1 {OUT} tab0  (14 bytes)\n'
        f'{IN} job1\nok\n'), repr(out)


def test_do_exec_sends_the_inline_code_stripped(tmp):
    body = {'token': TOK, 'id': 'job5', 'code': '1+1', 'tab': 'tab0'}
    plan = [_api_put(body), _wait('job5', 'tab0', 'd2', 15)]
    recorded, out = run_cli(
        ['exec', 'job5', '  1+1  '],
        [{'target': 'tab0', 'did': 'd2'},
         _answered_result(id='job5', tabId='tab0', world='page-main',
                          exec_ms=7)],
        module=commands_eval, plan=plan, target_tab='tab0', token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert _rendered(out) == (
        f'{OUT} job5 {OUT} tab0  (3 bytes)\n'
        f'{IN} job5  tab=tab0  @channel=page-main  7ms\n'
        'ok\n'), repr(out)

    body = {'token': TOK, 'id': 'job5', 'code': '1+1'}
    recorded, out = run_cli(
        ['exec', 'job5', '1+1', '-b', '--no-result'], [{'target': 'bcast'}],
        module=commands_eval, plan=[_api_put(body)], target_tab='tab0',
        token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert _rendered(out) == f'{OUT} job5 {OUT} bcast  (3 bytes)\n', repr(out)


def test_do_exec_without_a_result_never_waits(tmp):
    # The plan has no wait, so a handler that waited anyway is caught.
    del tmp
    body = {'token': TOK, 'id': 'job5', 'code': '1+1', 'tab': 'tab0'}
    recorded, out = run_cli(
        ['exec', 'job5', '1+1', '--no-result'], [{'target': 'tab0'}],
        module=commands_eval, plan=[_api_put(body)], target_tab='tab0',
        token=TOK)

    assert recorded.waits == [], recorded.waits
    assert _rendered(out) == f'{OUT} job5 {OUT} tab0  (3 bytes)\n', repr(out)


def test_do_ping_reports_the_round_trip_in_the_tab_it_named(tmp):
    del tmp
    body = {'token': TOK, 'id': '_ping', 'code': 'document.title',
            'tab': 'tab0'}
    plan = [_api_put(body), _wait('_ping', 'tab0', 'd9', 10, interval=0.3)]
    pong = {'id': '_ping', 'result': 'Hello', 'error': None, 'ts': 1,
            'world': 'page:main'}
    recorded, out = run_cli(
        ['ping'], [{'did': 'd9'}, pong],
        module=commands_eval, plan=plan, target_tab='tab0', token=TOK,
        clock=[1000.0, 1000.25])

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert recorded.timeouts == [10], recorded.timeouts
    assert out == 'Pong @channel=page:main: "Hello"  (250ms)\n', repr(out)

    body = {'token': TOK, 'id': '_ping', 'code': 'document.title'}
    plan = [_api_put(body), _wait('_ping', '', 'd9', 10, interval=0.3)]
    pong = {'id': '_ping', 'result': 'Hello', 'error': None, 'ts': 1}
    recorded, out = run_cli(
        ['ping'], [{'did': 'd9'}, pong],
        module=commands_eval, plan=plan, target_tab='', token=TOK,
        clock=[1000.0, 1000.0])

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert out == 'Pong : "Hello"  (0ms)\n', repr(out)


def test_do_ping_exits_when_no_result_arrives(tmp):
    # The empty-output assertion catches a handler that printed the `Pong` row
    # and then exited.
    del tmp
    body = {'token': TOK, 'id': '_ping', 'code': 'document.title',
            'tab': 'tab0'}
    plan = [_api_put(body), _wait('_ping', 'tab0', 'd9', 10, interval=0.3)]
    code, out = run_cli_exit(['ping'], [{'did': 'd9'}, None],
                             module=commands_eval, plan=plan,
                             target_tab='tab0', token=TOK)

    assert code == 'Ping timeout (10s)', code
    assert out == '', repr(out)


def test_do_ping_exits_with_the_error_the_page_raised(tmp):
    del tmp
    body = {'token': TOK, 'id': '_ping', 'code': 'document.title',
            'tab': 'tab0'}
    plan = [_api_put(body), _wait('_ping', 'tab0', 'd9', 10, interval=0.3)]
    failed = {'id': '_ping', 'result': None, 'ts': 1,
              'error': 'ReferenceError: x'}
    code, out = run_cli_exit(['ping'], [{'did': 'd9'}, failed],
                             module=commands_eval, plan=plan,
                             target_tab='tab0', token=TOK)

    assert code == 'Ping error: ReferenceError: x', code
    assert out == '', repr(out)


def test_do_navigate_sends_a_location_assignment_and_never_waits(tmp):
    # A navigation's result arrives too late to be worth waiting for, so the
    # plan has no wait.
    del tmp
    body = {'token': TOK, 'id': '_nav',
            'code': 'location.href = "https://example.com/"', 'tab': 'tab0'}
    recorded, out = run_cli(
        ['navigate', 'https://example.com/'], [{'target': 'tab0'}],
        module=commands_eval, plan=[_api_put(body)], target_tab='tab0',
        token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert recorded.waits == [], recorded.waits
    assert _rendered(out) == f'{OUT} _nav {OUT} tab0  (38 bytes)\n', repr(out)

    body = {'token': TOK, 'id': '_nav',
            'code': 'location.href = "https://example.com/a\\"b?x=1&y=2"',
            'tab': 'tab0'}
    recorded, out = run_cli(
        ['navigate', 'https://example.com/a"b?x=1&y=2'], [{'target': 'tab0'}],
        module=commands_eval, plan=[_api_put(body)], target_tab='tab0',
        token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert _rendered(out) == f'{OUT} _nav {OUT} tab0  (50 bytes)\n', repr(out)


def test_do_reload_sends_the_reload_expression_to_the_tab(tmp):
    del tmp
    body = {'token': TOK, 'id': '_reload', 'code': 'location.reload()',
            'tab': 'tab0'}
    recorded, out = run_cli(
        ['reload'], [{'target': 'tab0'}], module=commands_eval,
        plan=[_api_put(body)], target_tab='tab0', token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert _rendered(out) == (
        f'{OUT} _reload {OUT} tab0  (17 bytes)\n'), repr(out)

    body = {'token': TOK, 'id': '_reload', 'code': 'location.reload()'}
    recorded, out = run_cli(
        ['reload', '-b'], [{'target': 'bcast'}], module=commands_eval,
        plan=[_api_put(body)], target_tab='tab0', token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert _rendered(out) == (
        f'{OUT} _reload {OUT} bcast  (17 bytes)\n'), repr(out)


def test_do_title_asks_the_page_for_its_title_in_the_tab(tmp):
    # Unlike navigate and reload these wait: the 10 s bound and the default
    # poll interval are pinned.
    del tmp
    body = {'token': TOK, 'id': '_title', 'code': 'document.title',
            'tab': 'tab0'}
    plan = [_api_put(body), _wait('_title', 'tab0', 'd3', 10)]
    recorded, out = run_cli(
        ['title'], [{'target': 'tab0', 'did': 'd3'},
                    {'id': '_title', 'result': 'A page', 'error': None,
                     'ts': 1, 'tabId': 'tab0'}],
        module=commands_eval, plan=plan, target_tab='tab0', token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert recorded.timeouts == [10], recorded.timeouts
    assert _rendered(out) == (
        f'{OUT} _title {OUT} tab0  (14 bytes)\n'
        f'{IN} _title  tab=tab0\n'
        'A page\n'), repr(out)

    body = {'token': TOK, 'id': '_title', 'code': 'document.title'}
    plan = [_api_put(body), _wait('_title', '', 'd3', 10)]
    recorded, out = run_cli(
        ['title'], [{'target': 'bcast', 'did': 'd3'},
                    {'id': '_title', 'result': 'A page', 'error': None,
                     'ts': 1}],
        module=commands_eval, plan=plan, target_tab='', token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert _rendered(out) == (
        f'{OUT} _title {OUT} bcast  (14 bytes)\n'
        f'{IN} _title\nA page\n'), repr(out)


def test_do_url_asks_the_page_for_its_location_in_the_tab(tmp):
    del tmp
    body = {'token': TOK, 'id': '_url', 'code': 'location.href',
            'tab': 'tab0'}
    plan = [_api_put(body), _wait('_url', 'tab0', 'd4', 10)]
    recorded, out = run_cli(
        ['url'], [{'target': 'tab0', 'did': 'd4'},
                  {'id': '_url', 'result': 'https://example.com/a',
                   'error': None, 'ts': 1, 'tabId': 'tab0'}],
        module=commands_eval, plan=plan, target_tab='tab0', token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert _rendered(out) == (
        f'{OUT} _url {OUT} tab0  (13 bytes)\n'
        f'{IN} _url  tab=tab0\n'
        'https://example.com/a\n'), repr(out)

    body = {'token': TOK, 'id': '_url', 'code': 'location.href'}
    plan = [_api_put(body), _wait('_url', '', 'd4', 10)]
    recorded, out = run_cli(
        ['url'], [{'target': 'bcast', 'did': 'd4'},
                  {'id': '_url', 'result': 'https://example.com/a',
                   'error': None, 'ts': 1}],
        module=commands_eval, plan=plan, target_tab='', token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert _rendered(out) == (
        f'{OUT} _url {OUT} bcast  (13 bytes)\n'
        f'{IN} _url\nhttps://example.com/a\n'), repr(out)
