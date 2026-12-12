#!/usr/bin/env python3
"""The eval handler that reads a result (split from test_cli_eval_handlers.py
for the file-size gate)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _cli_dispatch  # noqa: E402
from _cli_handler_wire import _answered_result, _api_get  # noqa: E402
import _util  # noqa: E402

sys.path.insert(0, str(_util.ROOT))

from daedalus_cli import commands_eval  # noqa: E402

run_cli = _cli_dispatch.run_cli

IN = '←'

TOK = 'clitok'


def _rendered(out):
    # `output._output_markers` picks one of two spellings per glyph; a third
    # would reach the assertions unfolded.
    return out.replace('<-', IN)


def test_do_result_asks_for_the_broadcast_result_when_no_tab_is_set(tmp):
    # No tab: the path carries no query at all, not an empty one.
    del tmp
    _recorded, out = run_cli(
        ['result'], [_answered_result()], module=commands_eval,
        plan=[_api_get('/result')],
        target_tab='', token=TOK)

    assert _rendered(out) == f'{IN} job1\nok\n', repr(out)


def test_do_result_adds_the_consume_flag_only_when_it_was_asked(tmp):
    # `-c` changes the query only; the rendered line equals the unconsumed
    # arm's.
    del tmp
    _recorded, out = run_cli(
        ['result', '-c'], [_answered_result(tabId='tab0')],
        module=commands_eval, plan=[_api_get('/result?tab=tab0&consume=1')],
        target_tab='tab0', token=TOK)

    assert _rendered(out) == f'{IN} job1  tab=tab0\nok\n', repr(out)


def test_do_result_says_so_when_nothing_is_pending(tmp):
    del tmp
    _recorded, out = run_cli(
        ['result'], [{'pending': True}], module=commands_eval,
        plan=[_api_get('/result?tab=tab0')], target_tab='tab0', token=TOK)

    assert out == 'No result pending\n', repr(out)


def test_do_result_prints_raw_json_when_asked(tmp):
    del tmp
    _recorded, out = run_cli(
        ['result', '--raw'], [_answered_result()], module=commands_eval,
        plan=[_api_get('/result?tab=tab0')], target_tab='tab0', token=TOK)

    assert out == (
        '{\n  "id": "job1",\n  "result": "ok",\n  "error": null,\n'
        '  "ts": 1\n}\n'), repr(out)


def test_do_result_renders_an_undefined_result_as_a_word(tmp):
    del tmp
    _recorded, out = run_cli(
        ['result'], [_answered_result(result=None, tabId='tab0')],
        module=commands_eval,
        plan=[_api_get('/result?tab=tab0')], target_tab='tab0', token=TOK)

    assert _rendered(out) == f'{IN} job1  tab=tab0\n(undefined)\n', repr(out)
