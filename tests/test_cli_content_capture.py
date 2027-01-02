#!/usr/bin/env python3
"""Every branch of the net-capture trio in daedalus_cli/commands_content.py."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _cli_dispatch  # noqa: E402
import _util  # noqa: E402

sys.path.insert(0, str(_util.ROOT))

run_cli = _cli_dispatch.run_cli
run_cli_exit = _cli_dispatch.run_cli_exit

# Output is pinned as whole strings: rows differ only in spacing, which a
# substring check would accept. `--chrome-tab 0` separates `is not None` from a
# truthiness test. The url column is cut at 120 characters while both dumps
# keep the whole buffer, so each half is pinned separately.
TOK = 'clitok'
SHORT = 'https://a.example.com/one'
LONG_URL = 'https://a.example.com/' + 'p' * 120
# The 120 characters the handler keeps, spelled out so the bound is a literal
# here, not a copy of the handler's expression.
KEPT_URL = 'https://a.example.com/' + 'p' * 98


def _ext(cmd_id, cmd_type, fields, timeout):
    return {'via': 'ext_cmd', 'id': cmd_id, 'type': cmd_type,
            'fields': fields, 'timeout': timeout}


def _first():
    return {'status': 200, 'method': 'GET', 'type': 'XHR', 'url': SHORT}


def _second():
    return {'status': 302, 'method': 'POST', 'type': 'Document',
            'url': 'https://a.example.com/two'}


def test_do_net_capture_sends_the_buffer_limit_it_was_given(tmp):
    del tmp
    recorded, out = run_cli(
        ['net-capture', '--max', '5'], [{'tabId': 4}],
        plan=[_ext('_net_cap', 'net-capture', {'maxRequests': 5}, 15)],
        token=TOK)

    assert recorded.calls == [('_net_cap', 'net-capture',
                               {'maxRequests': 5})], recorded.calls
    assert out == 'Capturing network on tab 4\n', repr(out)


def test_do_net_capture_names_the_tab_chrome_numbered_zero(tmp):
    del tmp
    recorded, out = run_cli(
        ['net-capture', '--chrome-tab', '0'], [{'tabId': 0}],
        plan=[_ext('_net_cap', 'net-capture',
                   {'maxRequests': 1000, 'tabId': 0}, 15)],
        token=TOK)

    assert recorded.calls == [('_net_cap', 'net-capture',
                               {'maxRequests': 1000, 'tabId': 0})], \
        recorded.calls
    assert out == 'Capturing network on tab 0\n', repr(out)


def test_do_net_capture_says_so_when_the_tab_is_already_capturing(tmp):
    # A nonzero `buffered` tells this arm's count apart from a fresh capture's
    # zero and from a placeholder.
    del tmp
    recorded, out = run_cli(
        ['net-capture'], [{'already': True, 'tabId': 6, 'buffered': 12}],
        plan=[_ext('_net_cap', 'net-capture', {'maxRequests': 1000}, 15)],
        token=TOK)

    assert recorded.calls == [('_net_cap', 'net-capture',
                               {'maxRequests': 1000})], recorded.calls
    assert out == 'Already capturing on tab 6 (12 requests buffered)\n', \
        repr(out)

    for reply, expected in (
            ({'already': True, 'tabId': 6},
             'Already capturing on tab 6 (0 requests buffered)\n'),
            ({'already': True, 'buffered': 12},
             'Already capturing on tab ? (12 requests buffered)\n')):
        _recorded, out = run_cli(
            ['net-capture'], [reply],
            plan=[_ext('_net_cap', 'net-capture',
                       {'maxRequests': 1000}, 15)], token=TOK)
        assert out == expected, repr(out)


def test_do_net_capture_names_a_tab_the_extension_left_out(tmp):
    # Pins the shared `get('tabId', '?')` default, which the already-arm test
    # above never reaches; `?` is the CLI-wide placeholder, never `None`.
    del tmp
    _recorded, out = run_cli(
        ['net-capture'], [{}],
        plan=[_ext('_net_cap', 'net-capture', {'maxRequests': 1000}, 15)],
        token=TOK)

    assert out == 'Capturing network on tab ?\n', repr(out)


def test_do_net_capture_stop_prints_a_row_per_request_in_the_order_given(tmp):
    # The table does not sort. Two rows, since one would satisfy a handler that
    # printed only the last request.
    del tmp
    recorded, out = run_cli(
        ['net-capture-stop'],
        [{'stopped': True, 'tabId': 4, 'requests': [_first(), _second()]}],
        plan=[_ext('_net_stop', 'net-capture-stop', {}, 30)], token=TOK)

    assert recorded.calls == [('_net_stop', 'net-capture-stop', {})], \
        recorded.calls
    assert recorded.timeouts == [30], recorded.timeouts
    assert out == (
        'Captured 2 requests from tab 4\n'
        f'  200 GET XHR          {SHORT}\n'
        '  302 POST Document     '
        'https://a.example.com/two\n'), repr(out)


def test_do_net_capture_stop_prints_only_the_count_when_none_were_captured(
        tmp):
    del tmp
    _recorded, out = run_cli(
        ['net-capture-stop'],
        [{'stopped': True, 'tabId': 4}],
        plan=[_ext('_net_stop', 'net-capture-stop', {}, 30)], token=TOK)

    assert out == 'Captured 0 requests from tab 4\n', repr(out)


def test_do_net_capture_stop_reads_a_tab_the_extension_left_out(tmp):
    # The tab and count defaults are separate lines of the handler; every
    # sibling supplies a `tabId`, so only this test pins the tab's.
    del tmp
    _recorded, out = run_cli(
        ['net-capture-stop'], [{'stopped': True}],
        plan=[_ext('_net_stop', 'net-capture-stop', {}, 30)], token=TOK)

    assert out == 'Captured 0 requests from tab ?\n', repr(out)


def test_do_net_capture_stop_says_so_when_the_tab_was_not_capturing(tmp):
    del tmp
    for answer, reason in (({'stopped': False, 'reason': 'no capture'},
                            'no capture'), ({}, '?')):
        ended = run_cli_exit(
            ['net-capture-stop'], [answer],
            plan=[_ext('_net_stop', 'net-capture-stop', {}, 30)], token=TOK)
        assert ended == (f'Not capturing: {reason}', ''), ended


def test_do_net_capture_stop_carries_the_tab_and_bodies_when_it_was_given(
        tmp):
    del tmp
    recorded, out = run_cli(
        ['net-capture-stop', '--chrome-tab', '0', '--bodies'],
        [{'stopped': True, 'tabId': 0}],
        plan=[_ext('_net_stop', 'net-capture-stop',
                   {'tabId': 0, 'bodies': True}, 30)],
        token=TOK)

    assert recorded.calls == [('_net_stop', 'net-capture-stop',
                               {'tabId': 0, 'bodies': True})], \
        recorded.calls
    assert out == 'Captured 0 requests from tab 0\n', repr(out)


def test_do_net_capture_stop_cuts_a_long_url_at_a_hundred_and_twenty(tmp):
    # The url is 142 characters, so the tail is dropped from the table.
    del tmp
    result = {'stopped': True, 'tabId': 4,
              'requests': [{'status': 200, 'method': 'GET', 'type': 'Document',
                            'url': LONG_URL}]}
    _recorded, out = run_cli(
        ['net-capture-stop'], [result],
        plan=[_ext('_net_stop', 'net-capture-stop', {}, 30)], token=TOK)

    assert out == (
        'Captured 1 requests from tab 4\n'
        f'  200 GET Document     {KEPT_URL}\n'), repr(out)


def test_do_net_capture_stop_renders_a_row_carrying_nothing_but_a_url(tmp):
    # The empty type is padded to its twelve-wide cell, so a dropped pad would
    # shift the url left.
    del tmp
    result = {'stopped': True, 'tabId': 4,
              'requests': [{'url': SHORT}]}
    _recorded, out = run_cli(
        ['net-capture-stop'], [result],
        plan=[_ext('_net_stop', 'net-capture-stop', {}, 30)], token=TOK)

    assert out == (
        'Captured 1 requests from tab 4\n'
        f'  ??? ?              {SHORT}\n'), repr(out)


def test_do_net_capture_stop_prints_the_whole_result_as_json_when_raw(tmp):
    # The dump is the whole result: the url stays untruncated although the
    # table cuts it.
    del tmp
    result = {'stopped': True, 'tabId': 4,
              'requests': [{'url': LONG_URL, 'status': 200}]}
    _recorded, out = run_cli(
        ['net-capture-stop', '--raw'], [result],
        plan=[_ext('_net_stop', 'net-capture-stop', {}, 30)], token=TOK)

    assert out == (
        '{\n'
        '  "stopped": true,\n'
        '  "tabId": 4,\n'
        '  "requests": [\n'
        '    {\n'
        f'      "url": "{LONG_URL}",\n'
        '      "status": 200\n'
        '    }\n'
        '  ]\n'
        '}\n'), repr(out)


def test_do_net_capture_get_prints_a_row_per_request_and_no_result_field(
        tmp):
    del tmp
    recorded, out = run_cli(
        ['net-capture-get'],
        [{'tabId': 4, 'requests': [_first(), _second()]}],
        plan=[_ext('_net_get', 'net-capture-get', {}, 30)], token=TOK)

    assert recorded.calls == [('_net_get', 'net-capture-get', {})], \
        recorded.calls
    assert recorded.timeouts == [30], recorded.timeouts
    assert out == (
        '2 requests on tab 4\n'
        f'  200 GET XHR          {SHORT}\n'
        '  302 POST Document     '
        'https://a.example.com/two\n'), repr(out)


def test_do_net_capture_get_prints_only_the_count_when_the_buffer_is_empty(
        tmp):
    del tmp
    _recorded, out = run_cli(
        ['net-capture-get'], [{'tabId': 4}],
        plan=[_ext('_net_get', 'net-capture-get', {}, 30)], token=TOK)

    assert out == '0 requests on tab 4\n', repr(out)


def test_do_net_capture_get_reads_a_tab_the_extension_left_out(tmp):
    # Both siblings supply a `tabId`, so only this test pins the `?` default.
    del tmp
    _recorded, out = run_cli(
        ['net-capture-get'], [{}],
        plan=[_ext('_net_get', 'net-capture-get', {}, 30)], token=TOK)

    assert out == '0 requests on tab ?\n', repr(out)


def test_do_net_capture_get_carries_every_option_it_was_given(tmp):
    del tmp
    recorded, out = run_cli(
        ['net-capture-get', '--chrome-tab', '0', '--filter', 'seg-',
         '--bodies'],
        [{'tabId': 0, 'requests': []}],
        plan=[_ext('_net_get', 'net-capture-get',
                   {'tabId': 0, 'filter': 'seg-', 'bodies': True}, 30)],
        token=TOK)

    assert recorded.calls == [('_net_get', 'net-capture-get',
                               {'tabId': 0, 'filter': 'seg-',
                                'bodies': True})], recorded.calls
    assert out == '0 requests on tab 0\n', repr(out)


def test_do_net_capture_get_cuts_a_long_url_at_a_hundred_and_twenty(tmp):
    # The stop and get tables are separate print statements, so the
    # 120-character bound is pinned on each.
    del tmp
    result = {'tabId': 4,
              'requests': [{'status': 500, 'method': 'HEAD',
                            'type': 'Other', 'url': LONG_URL}]}
    _recorded, out = run_cli(
        ['net-capture-get'], [result],
        plan=[_ext('_net_get', 'net-capture-get', {}, 30)], token=TOK)

    assert out == (
        '1 requests on tab 4\n'
        f'  500 HEAD Other        {KEPT_URL}\n'), repr(out)


def test_do_net_capture_get_renders_a_row_carrying_nothing_but_a_url(tmp):
    del tmp
    _recorded, out = run_cli(
        ['net-capture-get'], [{'tabId': 4, 'requests': [{'url': SHORT}]}],
        plan=[_ext('_net_get', 'net-capture-get', {}, 30)], token=TOK)

    assert out == (
        '1 requests on tab 4\n'
        f'  ??? ?              {SHORT}\n'), repr(out)


def test_do_net_capture_get_prints_the_whole_result_as_json_when_raw(tmp):
    # The dump keeps the extension's key order; a re-serialised reordered copy
    # would differ here only.
    del tmp
    result = {'requests': [{'url': SHORT, 'status': 200, 'type': 'XHR'}],
              'tabId': 4}
    _recorded, out = run_cli(
        ['net-capture-get', '--raw'], [result],
        plan=[_ext('_net_get', 'net-capture-get', {}, 30)], token=TOK)

    assert out == (
        '{\n'
        '  "requests": [\n'
        '    {\n'
        f'      "url": "{SHORT}",\n'
        '      "status": 200,\n'
        '      "type": "XHR"\n'
        '    }\n'
        '  ],\n'
        '  "tabId": 4\n'
        '}\n'), repr(out)


def test_a_capture_says_its_limit_and_how_many_requests_it_dropped(tmp):
    del tmp
    for command, answer, line in (
            ('net-capture', {'already': True, 'tabId': 6, 'buffered': 3,
                             'maxRequests': 3},
             'Already capturing on tab 6 (3 requests buffered, at most 3)'),
            ('net-capture-stop', {'stopped': True, 'tabId': 6, 'dropped': 4},
             '4 older requests were dropped; --max of net-capture sets how '
             'many are kept'),
            ('net-capture-get', {'tabId': 6, 'dropped': 4},
             '4 older requests were dropped; --max of net-capture sets how '
             'many are kept')):
        _recorded, out = run_cli([command], [answer], token=TOK)
        assert out.splitlines()[-1] == line, repr(out)
