#!/usr/bin/env python3
"""The CLI's hotfix subcommands, against a recorded extension."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _cli_dispatch  # noqa: E402
import _cli_parse  # noqa: E402
import _util  # noqa: E402

sys.path.insert(0, str(_util.ROOT))

run_cli = _cli_dispatch.run_cli
refused = _cli_parse.refused

SCOPE = '*://*.example.com/*'
STORED = {'stored': 'fix', 'total': 1, 'permanent': False, 'match': None}


def test_store_hotfix_sends_the_scope_it_was_given(tmp):
    del tmp
    recorded, _out = run_cli(
        ['store-hotfix', 'fix', '--code', 'console.log(1)',
         '--match', SCOPE], [dict(STORED, match=SCOPE)])

    assert recorded.calls == [
        ('_store_hf', 'store-hotfix',
         {'fixId': 'fix', 'code': 'console.log(1)', 'match': SCOPE}),
    ], recorded.calls


def test_store_hotfix_can_ask_for_the_scope_to_be_removed(tmp):
    # The extension alone validates match patterns, so the CLI sends the clear
    # instruction rather than a pattern.
    del tmp
    recorded, _out = run_cli(
        ['store-hotfix', 'fix', '--code', 'console.log(1)', '--clear-scope'],
        [STORED])

    assert recorded.calls == [
        ('_store_hf', 'store-hotfix',
         {'fixId': 'fix', 'code': 'console.log(1)', 'clearScope': True}),
    ], recorded.calls


def test_store_hotfix_refuses_a_clear_alongside_a_scope(tmp):
    # Honouring either flag would drop a scope the operator believes is set.
    del tmp
    code, err = refused(['store-hotfix', 'fix', '--code', 'console.log(1)',
                         '--match', SCOPE, '--clear-scope'])

    assert code == 2, err
    assert '--clear-scope' in err, err
    # Each flag alone is accepted, so the refusal is for the pair.
    assert _cli_parse.accepted(
        ['store-hotfix', 'fix', '--code', 'x', '--match', SCOPE])
    assert _cli_parse.accepted(
        ['store-hotfix', 'fix', '--code', 'x', '--clear-scope'])


def test_store_hotfix_prints_the_scope_the_fix_ended_up_with(tmp):
    # Both arms are asserted: a print with one shape for both outcomes would
    # pass either alone.
    del tmp
    _recorded, cleared = run_cli(
        ['store-hotfix', 'fix', '--code', 'console.log(1)', '--clear-scope'],
        [dict(STORED, match=None)])

    assert 'unscoped' in cleared, repr(cleared)
    assert SCOPE not in cleared, repr(cleared)

    _recorded, scoped = run_cli(
        ['store-hotfix', 'fix', '--code', 'console.log(1)',
         '--match', SCOPE], [dict(STORED, match=SCOPE)])

    assert SCOPE in scoped, repr(scoped)
    assert 'unscoped' not in scoped, repr(scoped)


def test_list_hotfixes_prints_an_absent_scope_as_absent(tmp):
    # One scoped and one bare fix, so a listing that renders both alike fails.
    del tmp
    _recorded, out = run_cli(['list-hotfixes'], [{'version': '1.0', 'fixes': [
        {'id': 'scoped', 'ts': 1750000000000, 'code': 'console.log(1)',
         'match': SCOPE},
        {'id': 'bare', 'ts': 1750000000000, 'code': 'console.log(2)'},
    ]}])

    rows = [line for line in out.splitlines() if 'scoped' in line
            or ' bare ' in line]
    assert len(rows) == 2, repr(out)
    scoped = [line for line in rows if 'scoped' in line][0]
    bare = [line for line in rows if ' bare ' in line][0]
    assert SCOPE in scoped, repr(out)
    assert '(none)' in bare, repr(out)
    assert 'None' not in bare and 'null' not in bare, repr(out)


def test_list_hotfixes_names_the_last_run_and_the_last_error(tmp):
    del tmp
    fix = {'ts': 1750000000000, 'code': '1'}
    _recorded, out = run_cli(['list-hotfixes'], [{'version': '1.0', 'fixes': [
        {**fix, 'id': 'bad', 'lastRun': 1750000000000,
         'lastError': 'one\ntwo', 'lastErrorAt': 1750000000000},
        {**fix, 'id': 'new'}]}])
    lines = out.splitlines()
    assert lines[2].strip().startswith('last ran 2025-06-1'), repr(out)
    assert lines[3].strip().startswith('last error 2025-06-1'), repr(out)
    assert lines[3].endswith(': one\\ntwo'), repr(out)
    assert lines[5].strip() == 'no run known since the browser started', \
        repr(out)
