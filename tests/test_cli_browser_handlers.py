#!/usr/bin/env python3
"""Every branch of the four cookie handlers in commands_browser.py."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _cli_dispatch  # noqa: E402
from _cli_handler_wire import _api_put, _wait_result  # noqa: E402
import _util  # noqa: E402

sys.path.insert(0, str(_util.ROOT))

from daedalus_cli import commands_browser  # noqa: E402

run_cli = _cli_dispatch.run_cli
run_cli_exit = _cli_dispatch.run_cli_exit

# Every flag-added field is pinned both present and absent, so a flag that
# stops working turns a test red.
# The shared harness plans each request; the older private run_cli copy in
# tests/test_fetch_timings_count.py would pass an undeclared body.
TOK = 'clitok'


def _envelope(**over):
    base = {'id': 'x', 'result': [], 'error': None, 'ts': 1}
    return dict(base, **over)


def test_do_cookies_asks_with_no_filter_and_sends_neither_field(tmp):
    # The extension filters on a field's presence, so an empty `domain` or
    # `url` would narrow the answer to nothing.
    del tmp
    body = {'id': '_cookies', 'type': 'cookies', 'token': TOK,
            'tab': 'extension'}
    plan = [_api_put(body), _wait_result('_cookies', 'd1', 10)]
    recorded, out = run_cli(
        ['cookies'], [{'did': 'd1'},
                      _envelope(id='_cookies', result=[
                          {'domain': 'a.example.com', 'name': 'sid',
                           'value': 'abc'},
                          {'domain': 'b.example.com', 'name': 'pref',
                           'value': 'dark'}])],
        module=commands_browser, plan=plan, token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert recorded.timeouts == [10], recorded.timeouts
    assert out == (
        '  a.example.com  sid=abc\n'
        '  b.example.com  pref=dark\n'
        '2 cookies\n'), repr(out)

    _recorded, out = run_cli(
        ['cookies'], [{'did': 'd1'}, _envelope(id='_cookies', result=[{}])],
        module=commands_browser, plan=plan, token=TOK)

    assert out == '    =\n1 cookies\n', repr(out)


def test_do_cookies_carries_the_domain_only_when_it_was_given(tmp):
    del tmp
    cases = (
        (['-d', 'example.com'], {'domain': 'example.com'}),
        (['-u', 'https://example.com/'], {'url': 'https://example.com/'}),
        (['-d', 'example.com', '-u', 'https://example.com/'],
         {'domain': 'example.com', 'url': 'https://example.com/'}),
    )
    for flags, fields in cases:
        body = {'id': '_cookies', 'type': 'cookies', 'token': TOK,
                'tab': 'extension', **fields}
        plan = [_api_put(body), _wait_result('_cookies', 'd1', 10)]
        recorded, out = run_cli(
            ['cookies', *flags],
            [{'did': 'd1'}, _envelope(id='_cookies', result=[])],
            module=commands_browser, plan=plan, token=TOK)

        assert recorded.api_calls == [('PUT', '/command', body)], \
            recorded.api_calls
        assert out == '0 cookies\n', repr(out)


def test_do_cookies_prints_the_whole_cookie_list_as_json_when_raw(tmp):
    del tmp
    body = {'id': '_cookies', 'type': 'cookies', 'token': TOK,
            'tab': 'extension'}
    plan = [_api_put(body), _wait_result('_cookies', 'd1', 10)]
    _recorded, out = run_cli(
        ['cookies', '--raw'],
        [{'did': 'd1'},
         _envelope(id='_cookies', result=[
             {'domain': 'a.example.com', 'name': 'sid', 'value': 'abc'}])],
        module=commands_browser, plan=plan, token=TOK)

    assert out == (
        '[\n'
        '  {\n'
        '    "domain": "a.example.com",\n'
        '    "name": "sid",\n'
        '    "value": "abc"\n'
        '  }\n'
        ']\n'
        '1 cookies\n'), repr(out)


def test_do_cookies_exits_when_no_result_arrives(tmp):
    del tmp
    body = {'id': '_cookies', 'type': 'cookies', 'token': TOK,
            'tab': 'extension'}
    plan = [_api_put(body), _wait_result('_cookies', 'd1', 10)]
    code, out = run_cli_exit(['cookies'], [{'did': 'd1'}, None],
                             module=commands_browser, plan=plan, token=TOK)

    assert code == 'Timeout (10s)', code
    assert out == '', repr(out)

    plan = [_api_put(body), _wait_result('_cookies', 'd1', 7)]
    code, out = run_cli_exit(['cookies', '-t', '7'], [{'did': 'd1'}, None],
                             module=commands_browser, plan=plan, token=TOK)

    assert code == 'Timeout (7s)', code
    assert out == '', repr(out)


def test_do_cookies_exits_with_the_error_the_extension_reported(tmp):
    del tmp
    body = {'id': '_cookies', 'type': 'cookies', 'token': TOK,
            'tab': 'extension'}
    plan = [_api_put(body), _wait_result('_cookies', 'd1', 10)]
    code, out = run_cli_exit(
        ['cookies'], [{'did': 'd1'},
                      {'id': '_cookies', 'error': 'no such tab', 'ts': 1}],
        module=commands_browser, plan=plan, token=TOK)

    assert code == 'Cookie error: no such tab', code
    assert out == '', repr(out)


def test_do_set_cookie_sends_the_three_required_fields_and_nothing_else(tmp):
    del tmp
    cases = (
        ([], {}),
        (['-d', 'example.com', '--path', '/app', '--http-only', '--secure',
          '--same-site', 'lax', '--expires', '1800000000'],
         {'domain': 'example.com', 'path': '/app', 'httpOnly': True,
          'secure': True, 'sameSite': 'lax', 'expirationDate': 1800000000.0}),
        (['--expires', '0'], {'expirationDate': 0.0}),
        (['--secure'], {'secure': True}),
    )
    for flags, fields in cases:
        body = {'id': '_set_cookie', 'type': 'set-cookie', 'token': TOK,
                'tab': 'extension', 'url': 'https://example.com/',
                'name': 'sid', 'value': 'abc123', **fields}
        plan = [_api_put(body), _wait_result('_set_cookie', 'd2', 10)]
        recorded, out = run_cli(
            ['set-cookie', 'https://example.com/', 'sid', 'abc123', *flags],
            [{'did': 'd2'}, _envelope(id='_set_cookie', result={})],
            module=commands_browser, plan=plan, token=TOK)

        assert recorded.api_calls == [('PUT', '/command', body)], \
            recorded.api_calls
        assert recorded.timeouts == [10], recorded.timeouts
        assert out == 'Set: sid=abc123 on https://example.com/\n', repr(out)

    long_value = 'x' * 70
    body = {'id': '_set_cookie', 'type': 'set-cookie', 'token': TOK,
            'tab': 'extension', 'url': 'https://example.com/', 'name': 'sid',
            'value': long_value}
    plan = [_api_put(body), _wait_result('_set_cookie', 'd2', 10)]
    recorded, out = run_cli(
        ['set-cookie', 'https://example.com/', 'sid', long_value],
        [{'did': 'd2'}, _envelope(id='_set_cookie', result={})],
        module=commands_browser, plan=plan, token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert out == (
        'Set: sid=' + 'x' * 60 + ' on https://example.com/\n'), repr(out)


def test_do_set_cookie_exits_when_no_result_arrives(tmp):
    # This handler takes no `-t`; the wait is a fixed ten.
    del tmp
    body = {'id': '_set_cookie', 'type': 'set-cookie', 'token': TOK,
            'tab': 'extension', 'url': 'https://example.com/', 'name': 'sid',
            'value': 'abc123'}
    plan = [_api_put(body), _wait_result('_set_cookie', 'd2', 10)]
    code, out = run_cli_exit(
        ['set-cookie', 'https://example.com/', 'sid', 'abc123'],
        [{'did': 'd2'}, None],
        module=commands_browser, plan=plan, token=TOK)

    assert code == 'Timeout (10s)', code
    assert out == '', repr(out)


def test_do_set_cookie_exits_with_the_error_the_extension_reported(tmp):
    del tmp
    body = {'id': '_set_cookie', 'type': 'set-cookie', 'token': TOK,
            'tab': 'extension', 'url': 'https://example.com/', 'name': 'sid',
            'value': 'abc123'}
    plan = [_api_put(body), _wait_result('_set_cookie', 'd2', 10)]
    code, out = run_cli_exit(
        ['set-cookie', 'https://example.com/', 'sid', 'abc123'],
        [{'did': 'd2'},
         {'id': '_set_cookie', 'error': 'Invalid cookie', 'ts': 1}],
        module=commands_browser, plan=plan, token=TOK)

    assert code == 'Error: Invalid cookie', code
    assert out == '', repr(out)


def test_do_remove_cookie_names_the_url_and_the_cookie_it_removes(tmp):
    del tmp
    body = {'id': '_rm_cookie', 'type': 'remove-cookie', 'token': TOK,
            'tab': 'extension', 'url': 'https://example.com/', 'name': 'sid'}
    plan = [_api_put(body), _wait_result('_rm_cookie', 'd3', 10)]
    recorded, out = run_cli(
        ['remove-cookie', 'https://example.com/', 'sid'],
        [{'did': 'd3'}, _envelope(id='_rm_cookie', result={})],
        module=commands_browser, plan=plan, token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert recorded.timeouts == [10], recorded.timeouts
    assert out == 'Removed: sid from https://example.com/\n', repr(out)


def test_do_remove_cookie_exits_when_no_result_arrives(tmp):
    del tmp
    body = {'id': '_rm_cookie', 'type': 'remove-cookie', 'token': TOK,
            'tab': 'extension', 'url': 'https://example.com/', 'name': 'sid'}
    plan = [_api_put(body), _wait_result('_rm_cookie', 'd3', 10)]
    code, out = run_cli_exit(
        ['remove-cookie', 'https://example.com/', 'sid'],
        [{'did': 'd3'}, None],
        module=commands_browser, plan=plan, token=TOK)

    assert code == 'Timeout (10s)', code
    assert out == '', repr(out)


def test_do_remove_cookie_exits_with_the_error_the_extension_reported(tmp):
    del tmp
    body = {'id': '_rm_cookie', 'type': 'remove-cookie', 'token': TOK,
            'tab': 'extension', 'url': 'https://example.com/', 'name': 'sid'}
    plan = [_api_put(body), _wait_result('_rm_cookie', 'd3', 10)]
    code, out = run_cli_exit(
        ['remove-cookie', 'https://example.com/', 'sid'],
        [{'did': 'd3'},
         {'id': '_rm_cookie', 'error': 'No such cookie', 'ts': 1}],
        module=commands_browser, plan=plan, token=TOK)

    assert code == 'Error: No such cookie', code
    assert out == '', repr(out)


def test_do_clear_cookies_sends_neither_filter_when_none_was_given(tmp):
    del tmp
    body = {'id': '_clear_cookies', 'type': 'clear-cookies', 'token': TOK,
            'tab': 'extension'}
    plan = [_api_put(body), _wait_result('_clear_cookies', 'd4', 10)]
    recorded, out = run_cli(
        ['clear-cookies'],
        [{'did': 'd4'}, _envelope(id='_clear_cookies', result={})],
        module=commands_browser, plan=plan, token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert recorded.timeouts == [10], recorded.timeouts
    assert out == 'Cleared 0 cookies\n', repr(out)

    body = {'id': '_clear_cookies', 'type': 'clear-cookies', 'token': TOK,
            'tab': 'extension', 'domain': 'example.com',
            'url': 'https://example.com/'}
    plan = [_api_put(body), _wait_result('_clear_cookies', 'd4', 10)]
    recorded, out = run_cli(
        ['clear-cookies', '-d', 'example.com', '-u', 'https://example.com/'],
        [{'did': 'd4'},
         _envelope(id='_clear_cookies', result={'removed': 2})],
        module=commands_browser, plan=plan, token=TOK)

    assert recorded.api_calls == [('PUT', '/command', body)], \
        recorded.api_calls
    assert out == 'Cleared 2 cookies\n', repr(out)


def test_do_clear_cookies_reports_the_cookies_it_could_not_remove(tmp):
    # Failures are not folded into the count: that would report a domain
    # cleared while its cookies remain.
    del tmp
    body = {'id': '_clear_cookies', 'type': 'clear-cookies', 'token': TOK,
            'tab': 'extension', 'domain': 'example.com'}
    plan = [_api_put(body), _wait_result('_clear_cookies', 'd4', 10)]
    answer = {'removed': 1,
              'failed': ['a.example.com', 'b.example.com']}
    _recorded, out = run_cli(
        ['clear-cookies', '-d', 'example.com'],
        [{'did': 'd4'}, _envelope(id='_clear_cookies', result=answer)],
        module=commands_browser, plan=plan, token=TOK)

    assert out == (
        'Cleared 1 cookies\n'
        'Could not remove 2: a.example.com, b.example.com\n'), repr(out)

    _recorded, out = run_cli(
        ['clear-cookies', '-d', 'example.com'],
        [{'did': 'd4'},
         _envelope(id='_clear_cookies', result={'removed': 3, 'failed': []})],
        module=commands_browser, plan=plan, token=TOK)

    assert out == 'Cleared 3 cookies\n', repr(out)


def test_do_clear_cookies_exits_when_no_result_arrives(tmp):
    del tmp
    body = {'id': '_clear_cookies', 'type': 'clear-cookies', 'token': TOK,
            'tab': 'extension'}
    plan = [_api_put(body), _wait_result('_clear_cookies', 'd4', 10)]
    code, out = run_cli_exit(['clear-cookies'], [{'did': 'd4'}, None],
                             module=commands_browser, plan=plan, token=TOK)

    assert code == 'Timeout (10s)', code
    assert out == '', repr(out)

    plan = [_api_put(body), _wait_result('_clear_cookies', 'd4', 4)]
    code, out = run_cli_exit(['clear-cookies', '-t', '4'],
                             [{'did': 'd4'}, None],
                             module=commands_browser, plan=plan, token=TOK)

    assert code == 'Timeout (4s)', code
    assert out == '', repr(out)


def test_do_clear_cookies_exits_with_the_error_the_extension_reported(tmp):
    del tmp
    body = {'id': '_clear_cookies', 'type': 'clear-cookies', 'token': TOK,
            'tab': 'extension'}
    plan = [_api_put(body), _wait_result('_clear_cookies', 'd4', 10)]
    code, out = run_cli_exit(
        ['clear-cookies'], [{'did': 'd4'},
                            {'id': '_clear_cookies',
                             'error': 'Extension asleep', 'ts': 1}],
        module=commands_browser, plan=plan, token=TOK)

    assert code == 'Error: Extension asleep', code
    assert out == '', repr(out)
