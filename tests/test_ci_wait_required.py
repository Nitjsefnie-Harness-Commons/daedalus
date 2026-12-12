#!/usr/bin/env python3
"""The gate a caller names for a repository of their own (`--required`)."""
import contextlib
import io
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _ci_wait_fixtures import (  # noqa: E402
    _ci_wait_run as _run,
    _ci_wait_clock as _Clock,
    _ci_wait_state as _state,
    _frozen_ci_wait_clock as _frozen_wait_clock)

ROOT = _util.ROOT
SOURCE = ROOT / '.claude' / 'skills' / 'changing-daedalus' / 'ci_wait.py'
OTHER_REPO = 'example/other'


def _ci_wait():
    return _util.load(SOURCE, 'ci_wait_required_contract')


def _green(*names):
    return [_run(rid, 'success', f'2026-09-20T10:0{rid}:00Z', name=name,
                 workflow=rid * 11)
            for rid, name in enumerate(names, start=1)]


def _published():
    # The check itself is tested in tests/test_ci_wait_published.py.
    return [{'id': 7, 'name': 'gate freshness', 'status': 'completed',
             'conclusion': 'success', 'completed_at':
             '2026-09-20T10:10:00Z',
             'html_url': 'https://github.com/o/r/runs/7'}]


def _conflicting(number):
    # An open pull request like this keeps any workflow from dispatching.
    return {'number': number, 'state': 'OPEN', 'mergeable': 'CONFLICTING',
            'mergeStateStatus': 'DIRTY'}


def _run_main(mod, clock, argv, runs, pulls=(), err=None):
    # Driven through `main`, not `wait`: the note turns on which `--repo`
    # and whether `--required` the caller named. `err` is filled when a
    # test needs stderr, where argument refusals are written.
    setattr(mod, 'ci_on', lambda repo, sha: _state(runs, _published()))
    setattr(mod, 'prs_on', lambda repo, sha: list(pulls))
    out = io.StringIO()
    err = err if err is not None else io.StringIO()
    with _frozen_wait_clock(mod, clock), contextlib.redirect_stderr(
            err), contextlib.redirect_stdout(out):
        try:
            code = mod.main(argv)
        except SystemExit as refusal:
            # The suite runner catches `Exception` only, so an escaping
            # SystemExit would end the file and hide every later result.
            raise AssertionError(
                f'main() ended the interpreter with {refusal.code} instead '
                f'of returning: {err.getvalue()}') from None
    return code, out.getvalue()


def test_a_gate_the_caller_names_certifies_a_green_head(tmp):
    del tmp
    mod = _ci_wait()
    code, text = _run_main(
        mod, _Clock(),
        ['b' * 40, '--repo', OTHER_REPO, '--required', 'ci'],
        _green('ci', 'gate freshness'))
    assert code == 0, text
    assert 'acceptable' in text, text


def test_a_foreign_repository_without_a_named_gate_is_told_the_default(tmp):
    # Without the note the refusal reads as "the gate never started",
    # which on that repository it is not.
    del tmp
    mod = _ci_wait()
    code, text = _run_main(
        mod, _Clock(),
        ['c' * 40, '--repo', OTHER_REPO, '--grace', '1', '--interval', '1'],
        _green('gate freshness', 'CodeQL'))
    assert code == 4, text
    assert 'so this head is not certified' in text, text
    # The whole line: `'--required'` alone also appears in the flag's help
    # text and would pass on a note that no longer says what it is for.
    note = ('  only tests is checked by default; --required NAME states '
            'the workflow that gates another repository\n')
    assert text.endswith(note), text
    # The literal above already pins the name; this holds that the note
    # carries every name in the live constant.
    for name in mod.REQUIRED_WORKFLOWS:
        assert name in text, (name, text)


def test_the_default_gate_does_not_move(tmp):
    # The second refusal must not grow the note, which is for callers who
    # named somewhere else.
    del tmp
    mod = _ci_wait()
    clock = _Clock()
    code, text = _run_main(mod, clock,
                           ['d' * 40, '--grace', '1', '--interval', '1'],
                           _green('tests', 'gate freshness'))
    assert code == 0, text
    code, text = _run_main(mod, clock,
                           ['e' * 40, '--grace', '1', '--interval', '1'],
                           _green('gate freshness', 'CodeQL'))
    assert code == 4, text
    assert 'so this head is not certified' in text, text
    assert '--required' not in text, text


def test_a_named_gate_that_is_still_absent_names_the_callers_own(tmp):
    del tmp
    mod = _ci_wait()
    code, text = _run_main(
        mod, _Clock(),
        ['7' * 40, '--repo', OTHER_REPO, '--required', 'ci',
         '--grace', '1', '--interval', '1'],
        _green('gate freshness', 'CodeQL'))
    assert code == 4, text
    assert 'no ci run on' in text, text
    assert 'no tests run' not in text, text
    assert '--required' not in text, text


def test_the_named_gate_set_is_all_of(tmp):
    # The same all-of reading `verdict` gives: satisfied by either would
    # be satisfied by neither.
    del tmp
    mod = _ci_wait()
    code, text = _run_main(
        mod, _Clock(),
        ['8' * 40, '--repo', OTHER_REPO, '--required', 'ci',
         '--required', 'lint', '--grace', '1', '--interval', '1'],
        _green('ci', 'gate freshness'))
    assert code == 4, text
    assert 'no lint run on' in text, text
    assert 'no ci run on' not in text, text


def test_the_conflict_refusal_carries_the_note(tmp):
    # The conflict refusal is permanent, so the one a caller is most
    # likely to read once and believe.
    del tmp
    mod = _ci_wait()
    code, text = _run_main(
        mod, _Clock(), ['a' * 40, '--repo', OTHER_REPO],
        _green('gate freshness'), pulls=[_conflicting(7)])
    assert code == 4, text
    assert 'pull request #7' in text, text
    assert '--required' in text, text


def test_the_bound_report_carries_the_note_too(tmp):
    # The `--timeout` exit reports the same absence as the exit-4 refusals.
    del tmp
    mod = _ci_wait()
    code, text = _run_main(
        mod, _Clock(),
        ['9' * 40, '--repo', OTHER_REPO, '--grace', '300',
         '--interval', '10', '--timeout', '10'],
        _green('gate freshness', 'CodeQL'))
    assert code == 2, text
    assert 'no tests run and' in text, text
    assert '--required' in text, text


def test_the_trial_call_reads_the_named_gate_too(tmp):
    # Another repository, because there a name REPLACES the default; on
    # this one names are unioned (held by the controls above).
    del tmp
    mod = _ci_wait()
    err = io.StringIO()
    code, _ = _run_main(mod, _Clock(),
                        ['f' * 40, '--repo', OTHER_REPO, '--once',
                         '--required', 'ci'],
                        _green('ci'), err=err)
    assert code == 0, (code, err.getvalue())
    assert 'state: acceptable' in err.getvalue(), err.getvalue()


def test_an_empty_or_blank_required_value_is_a_rejected_invocation(tmp):
    # Exit 3 with the refusal on stderr and nothing on stdout. The
    # conflicting pull request makes an unguarded path terminate here
    # rather than reach for the network.
    del tmp
    mod = _ci_wait()
    for value in ('', ' '):
        err = io.StringIO()
        code, text = _run_main(
            mod, _Clock(), ['3' * 40, '--repo', OTHER_REPO, '--required',
                            value],
            _green('ci'), pulls=[_conflicting(7)], err=err)
        assert code == 3, (value, code, text, err.getvalue())
        assert '--required' in err.getvalue(), (value, err.getvalue())
        assert text == '', (value, text)


def test_the_flag_cannot_drop_this_repositories_own_gate(tmp):
    # Were the caller's names to replace the default, a head with no
    # `tests` run would be `acceptable` once a named workflow ran. The
    # refusal names `tests` only: the caller's workflow is present.
    del tmp
    mod = _ci_wait()
    code, text = _run_main(mod, _Clock(),
                           ['6' * 40, '--required', 'CodeQL'],
                           _green('gate freshness', 'CodeQL'))
    assert code == 4, text
    assert 'no tests run on' in text, text
    assert 'acceptable' not in text, text


def test_a_named_gate_that_did_not_run_still_refuses_naming_both(tmp):
    # The note's absence is half the assertion: the union rule and the
    # note's condition both ask whether this is the known repository, and
    # must not drift apart.
    del tmp
    mod = _ci_wait()
    code, text = _run_main(mod, _Clock(),
                           ['7' * 40, '--required', 'ci',
                            '--grace', '1', '--interval', '1'],
                           _green('gate freshness', 'CodeQL'))
    assert code == 4, text
    # Each absent gate is its own phrase, so a reader can tell which to
    # look for.
    assert 'no ci run and no tests run on' in text, text
    assert '--required' not in text, text


def test_naming_this_repositories_own_gate_is_unaffected(tmp):
    # A regression control, not a RED: it passes with or without the
    # direction rule.
    del tmp
    mod = _ci_wait()
    code, text = _run_main(mod, _Clock(),
                           ['8' * 40, '--required', 'tests'],
                           _green('tests', 'gate freshness'))
    assert code == 0, text
    assert 'acceptable' in text, text


def test_a_pr_gate_run_is_judged_like_any_other_run(tmp):
    # A `pr gate` run carries the pull request's head SHA.
    del tmp
    mod = _ci_wait()
    red = _run(9, 'failure', '2026-09-20T10:09:00Z', name='pr gate',
               workflow=99, event='pull_request_target')
    for named in ([], ['--required', 'pr gate']):
        code, text = _run_main(mod, _Clock(), ['a' * 40] + named,
                               _green('tests') + [red])
        assert code == 1, (named, text)
        assert text.endswith(f'  pr gate: failure {red["html_url"]}\n'), text
    newer = dict(red, id=10, conclusion='success',
                 run_started_at='2026-09-20T10:10:00Z')
    code, text = _run_main(mod, _Clock(), ['a' * 40],
                           _green('tests') + [red, newer])
    assert code == 0, text
    assert ('all 2 run(s) on aaaaaaaaaaaa acceptable (1 superseded run(s) '
            f'ignored)\n  pr gate (run 9): failure {red["html_url"]}\n'
            in text), text


def test_every_spelling_of_this_repository_is_still_the_default(tmp):
    # With `--required` the note's `named` disjunct short-circuits, so
    # only the last row, with no flag, proves the note's absence by the
    # repository alone. Its lower-case spelling is the only one that
    # discriminates: the exact one matches `DEFAULT_REPO` literally and
    # would pass with the helper deleted. The other rows document.
    del tmp
    mod = _ci_wait()
    rows = (
        ('Nitjsefnie-Harness-Commons/daedalus', ['--required', 'CodeQL']),
        ('Nitjsefnie-Harness-Commons/daedalus', []),
        ('nitjsefnie-harness-commons/daedalus', ['--required', 'CodeQL']),
        ('nitjsefnie-harness-commons/daedalus', []),
    )
    for spelled, named in rows:
        code, text = _run_main(mod, _Clock(),
                               ['9' * 40, '--repo', spelled] + named,
                               _green('gate freshness', 'CodeQL'))
        assert code == 4, (spelled, named, text)
        assert 'no tests run on' in text, (spelled, named, text)
        assert '--required' not in text, (spelled, named, text)


def test_a_padded_required_name_is_the_name_it_pads(tmp):
    # `' ci '` survives a `not name.strip()` guard and would build a
    # requirement no run carries, rendered as `no  ci  run on <sha>`.
    # Exit 0 here, exit 3 for the two blank spellings above.
    del tmp
    mod = _ci_wait()
    code, text = _run_main(mod, _Clock(),
                           ['a' * 40, '--repo', OTHER_REPO,
                            '--required', ' ci ', '--grace', '1',
                            '--interval', '1'],
                           _green('ci'))
    assert code == 0, text
    clock = _Clock()
    code, text = _run_main(mod, clock,
                           ['b' * 40, '--repo', OTHER_REPO,
                            '--required', ' ci ', '--grace', '1',
                            '--interval', '1'],
                           _green('gate freshness'))
    assert code == 4, text
    assert 'no ci run on' in text, text


# A fixed string, so the comparison below is not against another run of
# this code.
_DEFAULT_REFUSAL = (
    '555555555555 2 run(s)\n'
    '  gate freshness: completed/success\n'
    '  CodeQL: completed/success\n'
) * 2 + (
    'no tests run on 555555555555 after the 1s grace, so this head is not '
    'certified: the 2 run(s) on this SHA are gate freshness, CodeQL\n'
)


def test_naming_this_repositories_own_gate_prints_identically(tmp):
    # SKILL.md claims naming the known gate leaves the output byte for
    # byte unchanged. Pinned to the literal because the plain run is both
    # reference and assertion. Every spelling is tried because the
    # deciding comparison is case-insensitive.
    del tmp
    mod = _ci_wait()
    argv = ['5' * 40, '--grace', '1', '--interval', '1']
    runs = _green('gate freshness', 'CodeQL')
    plain = _run_main(mod, _Clock(), argv, runs)
    assert plain == (4, _DEFAULT_REFUSAL), plain
    for spelled in ([], ['--repo', 'Nitjsefnie-Harness-Commons/daedalus'],
                    ['--repo', 'nitjsefnie-harness-commons/daedalus']):
        got = _run_main(mod, _Clock(),
                        argv + spelled + ['--required', 'tests'], runs)
        assert got == plain, (spelled, got)


def _exited_invocation(mod, clock, argv):
    # Unlike `_run_main`, a `SystemExit` here is the answer under
    # assertion (argparse's own refusal). Nothing is stubbed, so the
    # frozen clock keeps a regression a bounded failure.
    out, err = io.StringIO(), io.StringIO()
    with _frozen_wait_clock(mod, clock), \
            contextlib.redirect_stdout(out), \
            contextlib.redirect_stderr(err):
        try:
            code = mod.main(argv)
        except SystemExit as refusal:
            code = refusal.code
    return code, out.getvalue(), err.getvalue()


def test_a_flag_this_tool_does_not_have_is_a_rejected_invocation(tmp):
    # Distinguishes `RefusingParser` from a stock parser, which exits 2,
    # the code this tool spends on a TIMEOUT: a caller would wait out a
    # bound for an invocation never accepted.
    del tmp
    mod = _ci_wait()
    argv = ['a' * 40, '--no-such-flag']
    code, text, err = _exited_invocation(mod, _Clock(), argv)
    assert code == 3, (code, err)
    assert err.startswith('usage: '), err
    assert 'error: unrecognized arguments: --no-such-flag' in err, err
    assert text == '', text


def test_a_failed_query_refuses_at_once_with_its_reason(tmp):
    # Without a handler the exception would escape as a traceback with
    # exit 1, which this tool spends on an UNACCEPTABLE verdict. The
    # message is asserted because the reason is what a caller can act on.
    # Read through `--once` so the stubbed read is the only thing on the
    # path.
    del tmp
    mod = _ci_wait()

    def _refuse(repo, sha):
        raise mod.gh_client.QueryError('gh: not found (exit 1)')

    setattr(mod, 'ci_on', _refuse)
    code, text, err = _exited_invocation(mod, _Clock(), ['a' * 40, '--once'])
    assert code == 3, (code, err)
    assert err == 'query failed: gh: not found (exit 1)\n', err
    assert text == '', text
