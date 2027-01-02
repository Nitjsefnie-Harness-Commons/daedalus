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


def test_do_result_asks_for_the_named_tab_and_prints_what_is_held(tmp):
    # No tab: the path carries no query at all, not an empty one.
    del tmp
    held = f'{IN} job1  tab=tab0\n'
    for flags, tab, path, answer, printed in (
            ([], '', '/result', _answered_result(), f'{IN} job1\nok\n'),
            (['-c'], 'tab0', '/result?tab=tab0&consume=1',
             _answered_result(tabId='tab0'), held + 'ok\n'),
            ([], 'tab0', '/result?tab=tab0',
             _answered_result(result=None, tabId='tab0'), held + 'null\n'),
            ([], 'tab0', '/result?tab=tab0', {'pending': True},
             'No result pending\n'),
            (['--raw'], 'tab0', '/result?tab=tab0', _answered_result(),
             '{\n  "id": "job1",\n  "result": "ok",\n  "error": null,\n'
             '  "ts": 1\n}\n')):
        _recorded, out = run_cli(
            ['result', *flags], [answer], module=commands_eval,
            plan=[_api_get(path)], target_tab=tab, token=TOK)
        assert _rendered(out) == printed, (flags, path, out)
