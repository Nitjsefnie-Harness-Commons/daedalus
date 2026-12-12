#!/usr/bin/env python3
"""Every branch of do_store_hotfix, do_clear_hotfix, do_clear_hotfixes and
do_set_permanent."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _cli_dispatch  # noqa: E402
from _cli_handler_wire import _ext_cmd  # noqa: E402
import _util  # noqa: E402

sys.path.insert(0, str(_util.ROOT))

run_cli = _cli_dispatch.run_cli
run_cli_exit = _cli_dispatch.run_cli_exit

# Scope forwarding and the list-hotfixes columns are pinned in
# tests/test_cli_hotfixes.py; segment origins in
# tests/test_cli_segment_origins.py.
# `--match ''` must be sent so the extension can refuse it: a truthiness test
# would drop it, and every front end would report a fix stored unscoped.
# `''` is the only value that tells that test from a presence test.
# do_list_hotfixes rows go through `time.strftime` on a local timestamp, so
# only the empty listing is pinned here.
TOK = 'clitok'
SCOPE = '*://*.example.com/*'
CODE = 'console.log(1)'


def _stored(**over):
    base = {'stored': 'fix', 'total': 1, 'permanent': False, 'match': None}
    return dict(base, **over)


def test_store_hotfix_sends_the_code_and_neither_flag_when_none_was_given(tmp):
    del tmp
    recorded, out = run_cli(
        ['store-hotfix', 'fix', '--code', CODE], [_stored()],
        plan=[_ext_cmd('_store_hf', 'store-hotfix',
                       {'fixId': 'fix', 'code': CODE})],
        token=TOK)

    assert recorded.calls == [('_store_hf', 'store-hotfix',
                               {'fixId': 'fix', 'code': CODE})], \
        recorded.calls
    assert out == 'Stored hotfix "fix" [unscoped] (1 total)\n', repr(out)

    cases = (
        (['--match', ''], _stored(), {'match': ''},
         'Stored hotfix "fix" [unscoped] (1 total)\n'),
        (['--permanent'], _stored(permanent=True), {'permanent': True},
         'Stored hotfix "fix" [PERM] [unscoped] (1 total)\n'),
        (['--permanent', '--match', SCOPE],
         _stored(permanent=True, match=SCOPE),
         {'permanent': True, 'match': SCOPE},
         f'Stored hotfix "fix" [PERM] [{SCOPE}] (1 total)\n'),
        ([], {}, {}, 'Stored hotfix "?" [unscoped] (? total)\n'),
    )
    for flags, answer, fields, expected in cases:
        wire = {'fixId': 'fix', 'code': CODE, **fields}
        recorded, out = run_cli(
            ['store-hotfix', 'fix', '--code', CODE, *flags], [answer],
            plan=[_ext_cmd('_store_hf', 'store-hotfix', wire)], token=TOK)
        assert recorded.calls == [('_store_hf', 'store-hotfix', wire)], \
            recorded.calls
        assert out == expected, (flags, answer, repr(out))


def test_store_hotfix_reads_its_source_out_of_the_file_it_was_given(tmp):
    # The whole file travels as the value; a stripped or truncated one would
    # store a fix that no longer parses.
    source = '(() => {\n  const x = 1;\n})();\n'
    path = Path(tmp) / 'fix.js'
    path.write_text(source, encoding='utf-8')
    recorded, out = run_cli(
        ['store-hotfix', 'fix', '--file', str(path)],
        [_stored(stored='fix', total=2)],
        plan=[_ext_cmd('_store_hf', 'store-hotfix',
                       {'fixId': 'fix', 'code': source})],
        token=TOK)

    assert recorded.calls == [('_store_hf', 'store-hotfix',
                               {'fixId': 'fix', 'code': source})], \
        recorded.calls
    assert out == 'Stored hotfix "fix" [unscoped] (2 total)\n', repr(out)


def test_do_clear_hotfix_reports_the_fix_it_cleared_and_what_remains(tmp):
    # `found` comes from the extension: the line is the only way an operator
    # learns the id was not there.
    del tmp
    recorded, out = run_cli(
        ['clear-hotfix', 'fix'], [{'cleared': 'fix', 'found': True,
                                   'remaining': 2}],
        plan=[_ext_cmd('_clear_hf', 'clear-hotfix', {'fixId': 'fix'})],
        token=TOK)

    assert recorded.calls == [('_clear_hf', 'clear-hotfix',
                               {'fixId': 'fix'})], recorded.calls
    assert out == 'Cleared hotfix "fix" (found=True, remaining=2)\n', \
        repr(out)

    _recorded, out = run_cli(
        ['clear-hotfix', 'ghost'], [{}],
        plan=[_ext_cmd('_clear_hf', 'clear-hotfix', {'fixId': 'ghost'})],
        token=TOK)

    assert out == 'Cleared hotfix "?" (found=False, remaining=0)\n', \
        repr(out)


def test_do_clear_hotfixes_sends_include_permanent_false_when_not_asked(tmp):
    # Unlike `permanent` on store-hotfix, `includePermanent` is sent
    # explicitly, `False` included.
    del tmp
    recorded, out = run_cli(
        ['clear-hotfixes'], [{'removed': 3, 'kept': 1}],
        plan=[_ext_cmd('_clear_all_hf', 'clear-all-hotfixes',
                       {'includePermanent': False})],
        token=TOK)

    assert recorded.calls == [('_clear_all_hf', 'clear-all-hotfixes',
                               {'includePermanent': False})], \
        recorded.calls
    assert out == 'Cleared 3 hotfix(es); 1 permanent kept\n', repr(out)

    _recorded, out = run_cli(
        ['clear-hotfixes'], [{}],
        plan=[_ext_cmd('_clear_all_hf', 'clear-all-hotfixes',
                       {'includePermanent': False})],
        token=TOK)

    assert out == 'Cleared 0 hotfix(es); 0 permanent kept\n', repr(out)


def test_do_clear_hotfixes_reports_the_wider_clear_without_the_counts(tmp):
    # kept=9 in the result pins that the wide sentence, not the counted one, is
    # printed.
    del tmp
    recorded, out = run_cli(
        ['clear-hotfixes', '--include-permanent'],
        [{'removed': 0, 'kept': 9}],
        plan=[_ext_cmd('_clear_all_hf', 'clear-all-hotfixes',
                       {'includePermanent': True})],
        token=TOK)

    assert recorded.calls == [('_clear_all_hf', 'clear-all-hotfixes',
                               {'includePermanent': True})], \
        recorded.calls
    assert out == 'All hotfixes cleared (incl. permanent)\n', repr(out)


def test_do_list_hotfixes_says_so_when_none_is_stored(tmp):
    # No other suite asserts this line, so a handler printing nothing for an
    # empty buffer would pass them all.
    del tmp
    recorded, out = run_cli(
        ['list-hotfixes'], [{'version': '1.0', 'fixes': []}],
        plan=[_ext_cmd('_list_hf', 'list-hotfixes', {})], token=TOK)

    assert recorded.calls == [('_list_hf', 'list-hotfixes', {})], \
        recorded.calls
    assert out == 'No hotfixes stored\n', repr(out)


def test_do_set_permanent_sends_the_flag_it_decoded_from_either_spelling(
        tmp):
    del tmp
    recorded, on = run_cli(
        ['set-permanent', 'fix1', 'yes'],
        [{'found': True}],
        plan=[_ext_cmd('_set_perm', 'set-permanent',
                       {'fixId': 'fix1', 'permanent': True})],
        token=TOK)

    assert recorded.calls == [('_set_perm', 'set-permanent',
                               {'fixId': 'fix1', 'permanent': True})], \
        recorded.calls
    assert on == 'Set permanent=True on "fix1"\n', repr(on)

    recorded, off = run_cli(
        ['set-permanent', 'fix1', 'off'],
        [{'found': True}],
        plan=[_ext_cmd('_set_perm', 'set-permanent',
                       {'fixId': 'fix1', 'permanent': False})],
        token=TOK)

    assert recorded.calls == [('_set_perm', 'set-permanent',
                               {'fixId': 'fix1', 'permanent': False})], \
        recorded.calls
    assert off == 'Set permanent=False on "fix1"\n', repr(off)


def test_do_set_permanent_exits_when_the_extension_found_no_such_fix(tmp):
    # The command still reaches the extension; the failure is the extension's
    # answer, not the CLI's.
    del tmp
    code, out = run_cli_exit(
        ['set-permanent', 'ghost', 'true'], [{'found': False}],
        plan=[_ext_cmd('_set_perm', 'set-permanent',
                       {'fixId': 'ghost', 'permanent': True})],
        token=TOK)

    assert code == 'No hotfix with id "ghost"', code
    assert out == '', repr(out)
