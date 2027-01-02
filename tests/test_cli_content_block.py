#!/usr/bin/env python3
"""Every branch of do_block_requests, _positive_rule_id, do_unblock_requests
and do_list_block_rules."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _cli_dispatch  # noqa: E402
from _cli_handler_wire import _api_put  # noqa: E402
import _cli_parse  # noqa: E402
import _util  # noqa: E402

sys.path.insert(0, str(_util.ROOT))

run_cli = _cli_dispatch.run_cli
run_cli_exit = _cli_dispatch.run_cli_exit
refused = _cli_parse.refused

# `_positive_rule_id` runs at parse time, so it is reached through the real
# parser's refusal. `--rule-id 0` and `--chrome-tab 0` are pinned: both guards
# read `is not None`, and an `if x:` would silently drop the field.
TOK = 'clitok'
PATTERN = '*.cdn.example.com/vod/*/seg-*'


def _wait(cmd_id, delivery):
    return {'via': 'wait_for_result', 'id': cmd_id, 'tab': 'extension',
            'delivery': delivery, 'timeout': 10, 'interval': 0.5}


def _envelope(**over):
    base = {'id': '_x', 'result': {}, 'error': None, 'ts': 1}
    return dict(base, **over)


def test_a_rule_id_that_is_not_an_integer_is_refused_at_parse_time(tmp):
    del tmp
    code, message = refused(['unblock-requests', '--rule-id', 'seven'])

    assert code == 2, (code, message)
    assert "'seven' is not an integer" in message, message


def test_a_rule_id_of_zero_is_refused_because_rule_ids_are_positive(tmp):
    # The extension reads a present-but-zero id as absent, widening the removal
    # to every rule.
    del tmp
    code, message = refused(['unblock-requests', '--rule-id', '0'])

    assert code == 2, (code, message)
    assert 'rule ids are positive; got 0' in message, message


_BLOCK = ('_block', 'block-requests')
_UNBLOCK = ('_unblock', 'unblock-requests')
_LIST = ('_list_rules', 'list-block-rules')


def _run(call, arguments, fields, answer, run=run_cli):
    cmd_id, kind = call
    body = {'id': cmd_id, 'type': kind, 'token': TOK, 'tab': 'extension',
            **fields}
    return body, run([kind, *arguments], [{'did': 'd1'}, answer],
                     plan=[_api_put(body), _wait(cmd_id, 'd1')], token=TOK)


def test_each_command_sends_what_it_was_given_and_prints_the_answer(tmp):
    # A missing field prints an empty cell, never `None`.
    del tmp
    for call, arguments, fields, result, said in (
            (_BLOCK, [PATTERN], {'pattern': PATTERN},
             {'pattern': PATTERN, 'ruleId': 3, 'tabIds': 'all'},
             f'Blocked: {PATTERN}  ruleId=3  tabs=all\n'),
            (_BLOCK, [PATTERN, '--chrome-tab', '0'],
             {'pattern': PATTERN, 'tabId': 0},
             {'pattern': PATTERN, 'ruleId': 1, 'tabIds': [0]},
             f'Blocked: {PATTERN}  ruleId=1  tabs=[0]\n'),
            (_BLOCK, [PATTERN], {'pattern': PATTERN}, {},
             'Blocked:   ruleId=  tabs=?\n'),
            (_UNBLOCK, ['--rule-id', '7'], {'ruleId': 7}, {'removed': [7]},
             'Removed 1 rule(s): [7]\n'),
            (_UNBLOCK, [], {}, {'removed': [4, 9]},
             'Removed 2 rule(s): [4, 9]\n'),
            (_UNBLOCK, [], {}, {}, 'Removed 0 rule(s): []\n'),
            (_LIST, [], {},
             [{'id': 4, 'condition': {'urlFilter': '*.a.example.com/*',
                                      'tabIds': [1, 2]}},
              {'id': 2, 'condition': {'urlFilter': '*.b.example.com/*'}}],
             '  id=4  pattern=*.a.example.com/*  tabs=[1, 2]\n'
             '  id=2  pattern=*.b.example.com/*  tabs=all\n'
             '2 rule(s)\n'),
            (_LIST, [], {}, [{'id': 8}],
             '  id=8  pattern=  tabs=all\n1 rule(s)\n'),
            (_LIST, [], {}, [], 'No active block rules\n')):
        body, (recorded, out) = _run(
            call, arguments, fields, _envelope(result=result))
        assert recorded.api_calls == [('PUT', '/command', body)], \
            recorded.api_calls
        assert recorded.timeouts == [10], recorded.timeouts
        assert out == said, (call, arguments, out)


def test_each_command_exits_with_the_error_the_extension_reported(tmp):
    del tmp
    for call, arguments, fields in (
            (_BLOCK, [PATTERN], {'pattern': PATTERN}),
            (_UNBLOCK, [], {}), (_LIST, [], {})):
        _body, (code, out) = _run(
            call, arguments, fields,
            {'id': call[0], 'error': 'Extension asleep', 'ts': 1},
            run=run_cli_exit)
        assert code == 'Error: Extension asleep', (call, code)
        assert out == '', repr(out)
