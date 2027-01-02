#!/usr/bin/env python3
"""Every branch of the net-capture trio in daedalus_cli/commands_content.py."""
import json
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
# truthiness test, and two rows show that the table neither sorts nor keeps
# only the last one.
TOK = 'clitok'
SHORT = 'https://a.example.com/one'
LONG_URL = 'https://a.example.com/' + 'p' * 120
# The 120 characters the handler keeps, spelled out so the bound is a literal
# here, not a copy of the handler's expression.
KEPT_URL = 'https://a.example.com/' + 'p' * 98
ROWS = [
    {'status': 200, 'method': 'GET', 'type': 'XHR', 'url': SHORT},
    {'status': 302, 'method': 'POST', 'type': 'Document',
     'url': 'https://a.example.com/two'},
    {'status': 500, 'method': 'HEAD', 'type': 'Other', 'url': LONG_URL},
    {'url': SHORT}]
TABLE = (f'  200 GET XHR          {SHORT}\n'
         '  302 POST Document     https://a.example.com/two\n'
         f'  500 HEAD Other        {KEPT_URL}\n'
         f'  ??? ?              {SHORT}\n')
DROPPED = ('4 older requests were dropped; --max of net-capture sets how '
           'many are kept\n')
DEFAULT = {'maxRequests': 1000}
IDS = {'net-capture': ('_net_cap', 15), 'net-capture-stop': ('_net_stop', 30),
       'net-capture-get': ('_net_get', 30)}


def _plan(command, fields):
    cmd_id, timeout = IDS[command]
    return [{'via': 'ext_cmd', 'id': cmd_id, 'type': command,
             'fields': fields, 'timeout': timeout}]


def _says(command, options, answer, fields, expected):
    recorded, out = run_cli([command, *options], [answer],
                            plan=_plan(command, fields), token=TOK)
    assert recorded.calls == [(IDS[command][0], command, fields)], \
        recorded.calls
    assert recorded.timeouts == [IDS[command][1]], recorded.timeouts
    assert out == expected, repr(out)


def test_do_net_capture_sends_its_options_and_names_the_tab(tmp):
    del tmp
    for options, answer, fields, expected in (
            (['--max', '5'], {'tabId': 4}, {'maxRequests': 5},
             'Capturing network on tab 4\n'),
            (['--chrome-tab', '0'], {'tabId': 0}, {**DEFAULT, 'tabId': 0},
             'Capturing network on tab 0\n'),
            ([], {}, DEFAULT, 'Capturing network on tab ?\n')):
        _says('net-capture', options, answer, fields, expected)


def test_do_net_capture_says_so_when_the_tab_is_already_capturing(tmp):
    del tmp
    for answer, expected in (
            ({'tabId': 6, 'buffered': 12}, '6 (12 requests buffered)'),
            ({'tabId': 6}, '6 (0 requests buffered)'),
            ({'buffered': 12}, '? (12 requests buffered)'),
            ({'tabId': 6, 'buffered': 3, 'maxRequests': 3},
             '6 (3 requests buffered, at most 3)')):
        _says('net-capture', [], {'already': True, **answer}, DEFAULT,
              f'Already capturing on tab {expected}\n')


def test_do_net_capture_stop_prints_what_it_captured(tmp):
    del tmp
    for options, answer, fields, expected in (
            ([], {'tabId': 4, 'requests': ROWS}, {},
             'Captured 4 requests from tab 4\n' + TABLE),
            ([], {'tabId': 4, 'requests': ROWS, 'dropped': 4}, {},
             'Captured 4 requests from tab 4\n' + DROPPED + TABLE),
            ([], {}, {}, 'Captured 0 requests from tab ?\n'),
            (['--chrome-tab', '0', '--bodies'], {'tabId': 0},
             {'tabId': 0, 'bodies': True},
             'Captured 0 requests from tab 0\n')):
        _says('net-capture-stop', options, {'stopped': True, **answer},
              fields, expected)


def test_do_net_capture_stop_says_so_when_the_tab_was_not_capturing(tmp):
    del tmp
    for answer, reason in (({'stopped': False, 'reason': 'no capture'},
                            'no capture'), ({}, '?')):
        ended = run_cli_exit(
            ['net-capture-stop'], [answer],
            plan=_plan('net-capture-stop', {}), token=TOK)
        assert ended == (f'Not capturing: {reason}', ''), ended


def test_do_net_capture_get_prints_what_is_buffered(tmp):
    del tmp
    for options, answer, fields, expected in (
            ([], {'tabId': 4, 'requests': ROWS}, {},
             '4 requests on tab 4\n' + TABLE),
            ([], {'tabId': 4, 'requests': ROWS, 'dropped': 4}, {},
             '4 requests on tab 4\n' + DROPPED + TABLE),
            ([], {}, {}, '0 requests on tab ?\n'),
            (['--chrome-tab', '0', '--filter', 'seg-', '--bodies'],
             {'tabId': 0, 'requests': []},
             {'tabId': 0, 'filter': 'seg-', 'bodies': True},
             '0 requests on tab 0\n')):
        _says('net-capture-get', options, answer, fields, expected)


def test_raw_prints_the_whole_result_in_the_order_it_came(tmp):
    # The dump keeps the url the table cuts.
    del tmp
    for command, answer in (
            ('net-capture-stop', {'stopped': True, 'tabId': 4,
                                  'requests': ROWS}),
            ('net-capture-get', {'requests': ROWS, 'tabId': 4})):
        _says(command, ['--raw'], answer, {},
              json.dumps(answer, indent=2) + '\n')
