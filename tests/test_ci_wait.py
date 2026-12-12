#!/usr/bin/env python3
"""ci_wait.py's verdicts: the newest-run rule, and exit 2."""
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
    _frozen_ci_wait_clock as _frozen_wait_clock,
    _ci_wait_verdict)

ROOT = _util.ROOT
SOURCE = ROOT / '.claude' / 'skills' / 'changing-daedalus' / 'ci_wait.py'


def _ci_wait():
    return _util.load(SOURCE, 'ci_wait_contract')


def _filter_verdict(runs):
    """`verdict` with the published check off (see
    test_ci_wait_published.py)."""
    return _ci_wait_verdict(runs, required_checks=frozenset())


def _filter_wait(mod, repo, sha, interval, bound, out, grace=300):
    """`wait` with the published check off.

    Parameters are named, not `**kwargs`: a mapping unpack hid a `timeout=`.
    """
    return mod.wait(repo, sha, interval, bound, out, grace=grace,
                    required_checks=frozenset())


def test_superseded_cancelled_run_is_ignored(tmp):
    del tmp
    # Named as the gating workflow: an acceptable verdict needs it to have a
    # run.
    runs = [
        _run(1, 'cancelled', '2026-09-07T10:00:00Z'),
        _run(2, 'success', '2026-09-07T10:05:00Z', name='tests'),
    ]
    assert _filter_verdict(runs) == ('acceptable', [])
    assert _filter_verdict(list(reversed(runs))) == ('acceptable', [])


def test_a_deliberate_cancel_is_still_unacceptable(tmp):
    del tmp
    state, offenders = _filter_verdict(
        [_run(1, 'cancelled', '2026-09-07T10:00:00Z')])
    assert state == 'unacceptable'
    assert [run['id'] for run in offenders] == [1]


def test_a_newer_run_of_another_workflow_does_not_supersede(tmp):
    del tmp
    runs = [
        _run(1, 'cancelled', '2026-09-07T10:00:00Z', workflow=11),
        _run(2, 'success', '2026-09-07T10:05:00Z', workflow=22),
    ]
    state, offenders = _filter_verdict(runs)
    assert state == 'unacceptable'
    assert [run['id'] for run in offenders] == [1]


def test_the_ignored_run_cannot_complete_the_wait_either(tmp):
    del tmp
    runs = [
        _run(1, 'cancelled', '2026-09-07T10:00:00Z'),
        _run(2, None, '2026-09-07T10:05:00Z', status='in_progress'),
    ]
    assert _filter_verdict(runs) == ('waiting', [])


def test_a_superseded_open_run_does_not_hold_the_verdict(tmp):
    del tmp
    runs = [
        _run(1, None, '2026-09-07T10:00:00Z', status='in_progress',
             name='tests'),
        _run(2, 'success', '2026-09-07T10:05:00Z', name='tests'),
    ]
    assert _filter_verdict(runs) == ('acceptable', [])


def test_the_newest_run_decides_even_when_it_is_still_queued(tmp):
    """A re-run leaves its predecessor's green; the queued newest run
    decides."""
    del tmp
    runs = [
        _run(1, 'success', '2026-09-07T10:00:00Z', name='tests'),
        _run(2, None, '2026-09-07T10:05:00Z', status='in_progress',
             name='tests'),
    ]
    assert _filter_verdict(runs) == ('waiting', [])


def test_a_superseded_failure_beside_a_newer_green_run_is_acceptable(tmp):
    """A close/reopen dispatches a second run against a new merge ref while
    the first run's failure stays on the SHA; the required-check status
    GitHub reports is the newest run's."""
    del tmp
    runs = [
        _run(1, 'failure', '2026-09-07T10:00:00Z', name='tests'),
        _run(2, 'success', '2026-09-07T10:05:00Z', name='tests'),
    ]
    assert _filter_verdict(runs) == ('acceptable', [])
    assert _filter_verdict(list(reversed(runs))) == ('acceptable', [])


def test_a_failure_nobody_re_ran_is_still_unacceptable(tmp):
    """A filter replaced by `runs[:1]` also passes this one-run fixture; this
    rules out the filters that return nothing."""
    del tmp
    state, offenders = _filter_verdict(
        [_run(1, 'failure', '2026-09-07T10:00:00Z', name='tests')])
    assert state == 'unacceptable'
    assert [run['id'] for run in offenders] == [1]


def test_equal_timestamps_tie_break_by_numeric_id(tmp):
    del tmp
    stamp = '2026-09-07T10:00:00Z'
    state, offenders = _filter_verdict([
        _run(9, 'cancelled', stamp),
        _run(10, 'success', stamp, name='tests'),
    ])
    assert state == 'acceptable'
    state, offenders = _filter_verdict([
        _run(10, 'cancelled', stamp),
        _run(9, 'success', stamp, name='tests'),
    ])
    assert state == 'unacceptable'
    assert [run['id'] for run in offenders] == [10]


def test_created_at_stands_in_for_a_missing_run_started_at(tmp):
    del tmp
    state, offenders = _filter_verdict([
        _run(1, 'cancelled', None, created_at='2026-09-07T10:00:00Z'),
        _run(2, 'success', None, name='tests',
             created_at='2026-09-07T10:05:00Z'),
    ])
    assert state == 'acceptable'
    state, offenders = _filter_verdict([
        _run(1, 'cancelled', None, created_at='2026-09-07T10:05:00Z'),
        _run(2, 'success', None, name='tests',
             created_at='2026-09-07T10:00:00Z'),
    ])
    assert state == 'unacceptable'
    assert [run['id'] for run in offenders] == [1]


def test_a_start_time_beats_a_creation_time_that_disagrees(tmp):
    """Other fixtures stamp both keys alike, so the `run_started_at` preference
    could be deleted unnoticed; here the two keys order the runs oppositely.

    No producer emits this shape (`_run_from_suites` sets both keys to
    `createdAt`); it guards the code that reads the two keys."""
    del tmp
    runs = [
        _run(1, 'cancelled', '2026-09-07T10:00:00Z', name='tests',
             created_at='2026-09-07T09:00:00Z'),
        _run(2, 'success', '2026-09-07T09:00:00Z',
             created_at='2026-09-07T10:00:00Z'),
    ]
    state, offenders = _filter_verdict(runs)
    assert state == 'unacceptable'
    assert [run['id'] for run in offenders] == [1]


def test_fractional_second_stamps_are_ordered_by_instant_not_text(tmp):
    del tmp
    runs = [
        _run(1, 'cancelled', '2026-09-07T10:00:00Z'),
        _run(2, 'success', '2026-09-07T10:00:00.500Z', name='tests'),
    ]
    assert _filter_verdict(runs) == ('acceptable', [])


def test_an_unidentifiable_run_is_never_superseded(tmp):
    """`gh_client` emits a run with no workflow id and no path when the
    workflow record and its file are both null. Grouping such runs would let
    the newer clear the older's failure, so each is judged as it stands."""
    del tmp
    runs = [
        _run(1, 'failure', '2026-09-07T10:00:00Z', name='Alpha',
             workflow=None),
        _run(2, 'success', '2026-09-07T10:05:00Z', name='Beta',
             workflow=None),
        _run(3, 'success', '2026-09-07T10:10:00Z', name='tests'),
    ]
    state, offenders = _filter_verdict(runs)
    assert state == 'unacceptable', state
    assert [run['id'] for run in offenders] == [1], offenders
    assert _filter_verdict([
        _run(1, 'cancelled', '2026-09-07T10:00:00Z', name='tests',
             workflow=11),
        _run(2, 'success', '2026-09-07T10:05:00Z', name='tests',
             workflow=11),
    ]) == ('acceptable', [])
    assert _filter_verdict([
        _run(1, 'cancelled', '2026-09-07T10:00:00Z', name='tests',
             path='.github/workflows/ci.yml'),
        _run(2, 'success', '2026-09-07T10:05:00Z', name='tests',
             path='.github/workflows/ci.yml'),
    ]) == ('acceptable', [])


def test_the_workflow_path_groups_when_the_id_is_absent(tmp):
    del tmp
    same = [
        _run(1, 'cancelled', '2026-09-07T10:00:00Z',
             path='.github/workflows/ci.yml'),
        _run(2, 'success', '2026-09-07T10:05:00Z', name='tests',
             path='.github/workflows/ci.yml'),
    ]
    assert _filter_verdict(same) == ('acceptable', [])
    other = [
        _run(1, 'cancelled', '2026-09-07T10:00:00Z',
             path='.github/workflows/ci.yml'),
        _run(2, 'success', '2026-09-07T10:05:00Z',
             path='.github/workflows/tests.yml'),
    ]
    state, offenders = _filter_verdict(other)
    assert state == 'unacceptable'
    assert [run['id'] for run in offenders] == [1]


def test_only_the_newest_cancelled_run_of_a_workflow_survives(tmp):
    del tmp
    runs = [
        _run(1, 'cancelled', '2026-09-07T10:00:00Z'),
        _run(2, 'cancelled', '2026-09-07T10:05:00Z'),
        _run(3, 'success', '2026-09-07T10:10:00Z', name='tests'),
    ]
    assert _filter_verdict(runs) == ('acceptable', [])
    state, offenders = _filter_verdict(runs[:2])
    assert state == 'unacceptable'
    assert [run['id'] for run in offenders] == [2]


def test_the_zero_and_green_contracts_are_unchanged(tmp):
    del tmp
    assert _filter_verdict([]) == ('waiting', [])
    # One workflow per run, as the producer emits: runs sharing a workflow id
    # collapse to the newest.
    runs = [
        _run(1, 'success', '2026-09-07T10:00:00Z', name='tests',
             workflow=11),
        _run(2, 'neutral', '2026-09-07T10:05:00Z', name='gate freshness',
             workflow=22),
        _run(3, 'skipped', '2026-09-07T10:10:00Z', name='CodeQL', workflow=33),
    ]
    assert _filter_verdict(runs) == ('acceptable', [])


def test_the_acceptable_line_names_the_failure_it_discarded(tmp):
    del tmp
    mod = _ci_wait()
    runs = [
        _run(1, 'failure', '2026-09-07T10:00:00Z', name='tests'),
        _run(2, 'success', '2026-09-07T10:05:00Z', name='tests'),
    ]
    setattr(mod, 'ci_on', lambda repo, sha: _state(runs))
    out = io.StringIO()
    code = _filter_wait(mod, 'o/r', 'a' * 40, 60, 60, out)
    text = out.getvalue()
    assert code == 0, text
    assert 'all 1 run(s) on aaaaaaaaaaaa acceptable' in text, text
    assert '  tests (run 1): failure ' in text, text
    assert 'https://github.com/o/r/actions/runs/1' in text, text


def test_the_discarded_count_agrees_with_the_runs_it_names(tmp):
    """The count and the named lines derive from the filter's reported set.
    One superseded run concluded acceptably, so a count of non-acceptable
    conclusions would match the lines only by luck."""
    del tmp
    mod = _ci_wait()
    runs = [
        _run(1, 'success', '2026-09-07T10:00:00Z', name='tests'),
        _run(2, 'failure', '2026-09-07T10:05:00Z', name='tests'),
        _run(3, 'cancelled', '2026-09-07T10:10:00Z', name='tests'),
        _run(4, 'success', '2026-09-07T10:15:00Z', name='tests'),
    ]
    # Stated from the fixture: asking the function would let a broken filter
    # agree with itself.
    discarded = runs[:-1]
    named = ''.join(
        f'  {run["name"]} (run {run["id"]}): {run["conclusion"]} '
        f'{run["html_url"]}\n' for run in discarded)
    setattr(mod, 'ci_on', lambda repo, sha: _state(runs))
    out = io.StringIO()
    code = _filter_wait(mod, 'o/r', 'a' * 40, 60, 60, out)
    text = out.getvalue()
    assert code == 0, text
    counted = (f'all {len(runs) - len(discarded)} run(s) on aaaaaaaaaaaa '
               f'acceptable ({len(discarded)} superseded run(s) ignored)')
    assert counted in text, text
    assert text.endswith(named), text


def test_the_grouping_is_by_workflow_and_not_by_run_name(tmp):
    """On the producer's shape the name and workflow groupings agree. Two runs
    of one workflow with different names (never emitted) expose a filter
    grouping on `name`."""
    del tmp
    runs = [
        _run(1, 'cancelled', '2026-09-07T10:00:00Z', name='gate freshness'),
        _run(2, 'success', '2026-09-07T10:05:00Z', name='tests'),
    ]
    assert _filter_verdict(runs) == ('acceptable', [])


def test_the_success_line_counts_judged_runs_only(tmp):
    del tmp
    mod = _ci_wait()
    # One name for both runs of the workflow, as the producer emits; the
    # matrix prints it twice, as on a head a re-run left two runs on.
    runs = [
        _run(1, 'cancelled', '2026-09-07T10:00:00Z', name='tests'),
        _run(2, 'success', '2026-09-07T10:05:00Z', name='tests'),
    ]
    # Direct assignment, unlike setattr elsewhere: these two stubs are the
    # file's recorded type errors, and setattr would zero that count and
    # graduate the baseline entry.
    mod.ci_on = lambda repo, sha: _state(runs)
    out = io.StringIO()
    code = _filter_wait(mod, 'o/r', 'a' * 40, 60, 60, out)
    assert code == 0
    assert out.getvalue() == (
        'aaaaaaaaaaaa 2 run(s)\n'
        '  tests: completed/cancelled\n'
        '  tests: completed/success\n'
        'all 1 run(s) on aaaaaaaaaaaa acceptable'
        ' (1 superseded run(s) ignored)\n'
        '  tests (run 1): cancelled'
        ' https://github.com/o/r/actions/runs/1\n'
    )


def test_the_success_line_is_unchanged_without_ignored_runs(tmp):
    del tmp
    mod = _ci_wait()
    mod.ci_on = lambda repo, sha: _state(
        [_run(1, 'success', '2026-09-07T10:00:00Z', name='tests')])
    out = io.StringIO()
    code = _filter_wait(mod, 'o/r', 'b' * 40, 60, 60, out)
    assert code == 0
    assert out.getvalue() == (
        'bbbbbbbbbbbb 1 run(s)\n'
        '  tests: completed/success\n'
        'all 1 run(s) on bbbbbbbbbbbb acceptable\n'
    )


def test_a_timeout_names_the_runs_still_open(tmp):
    del tmp
    mod = _ci_wait()
    clock = _Clock()
    setattr(mod, 'ci_on', lambda repo, sha: _state([
        _run(1, 'success', '2026-09-07T10:00:00Z'),
        _run(2, None, '2026-09-07T10:05:00Z', status='in_progress')]))
    out = io.StringIO()
    err = io.StringIO()
    with _frozen_wait_clock(mod, clock), contextlib.redirect_stderr(err):
        code = _filter_wait(mod, 'o/r', 'c' * 40, 30, 30, out)
    text = out.getvalue()
    assert code == 2, text
    assert clock.now == 1030.0, clock.now
    assert 'rate limited' not in text, text
    assert text.endswith('wait exceeded 30s on cccccccccccc: still open: '
                         'run 2 (in_progress)\n'), text


def test_a_timeout_before_any_run_says_so(tmp):
    del tmp
    mod = _ci_wait()
    clock = _Clock()
    setattr(mod, 'ci_on', lambda repo, sha: _state([]))
    out = io.StringIO()
    err = io.StringIO()
    with _frozen_wait_clock(mod, clock), contextlib.redirect_stderr(err):
        code = _filter_wait(mod, 'o/r', 'd' * 40, 30, 30, out)
    text = out.getvalue()
    assert code == 2, text
    assert 'rate limited' not in text, text
    assert text.endswith('wait exceeded 30s on dddddddddddd: no workflow '
                         'run ever appeared\n'), text


def test_a_pause_that_ends_the_wait_still_reports_the_limit(tmp):
    del tmp
    mod = _ci_wait()
    clock = _Clock()
    polls = []

    def _refuse_first(repo, sha):
        polls.append(clock.now)
        if len(polls) == 1:
            raise mod.gh_client.RateLimited(
                'slow down', resume_at=clock.now + 3600)
        return _state([])

    setattr(mod, 'ci_on', _refuse_first)
    out, err = io.StringIO(), io.StringIO()
    with _frozen_wait_clock(mod, clock), contextlib.redirect_stderr(err):
        code = _filter_wait(mod, 'o/r', 'e' * 40, 30, 30, out)
    assert code == 2, out.getvalue()
    assert polls == [1000.0], polls
    assert clock.now == 1030.0, clock.now
    assert out.getvalue() == (
        'wait exceeded 30s on eeeeeeeeeeee: still rate limited, '
        'no verdict to report\n'), out.getvalue()
    assert len([line for line in err.getvalue().splitlines()
                if 'rate limit reached' in line]) == 1, err.getvalue()


def test_a_refusal_that_ended_early_still_answers_the_wait(tmp):
    del tmp
    mod = _ci_wait()
    clock = _Clock()
    polls = []

    def _refuse_first(repo, sha):
        polls.append(clock.now)
        if len(polls) == 1:
            raise mod.gh_client.RateLimited(
                'slow down', resume_at=clock.now + 5)
        return _state(
            [_run(1, 'success', '2026-09-07T10:00:00Z', name='tests')])

    setattr(mod, 'ci_on', _refuse_first)
    out, err = io.StringIO(), io.StringIO()
    with _frozen_wait_clock(mod, clock), contextlib.redirect_stderr(err):
        code = _filter_wait(mod, 'o/r', 'f' * 40, 30, 60, out)
    assert code == 0, out.getvalue()
    assert polls == [1000.0, 1005.0], polls
    assert 'acceptable' in out.getvalue(), out.getvalue()
    assert len([line for line in err.getvalue().splitlines()
                if 'rate limit reached' in line]) == 1, err.getvalue()


def test_a_pause_that_ended_early_does_not_label_the_next_timeout(tmp):
    """Polls after a pause that ended well before the bound are ordinary, so a
    timeout among them is ordinary. Recording that a refusal happened at all
    would make it report the rate limit again."""
    del tmp
    mod = _ci_wait()
    clock = _Clock()
    polls = []

    def _refuse_first(repo, sha):
        polls.append(clock.now)
        if len(polls) == 1:
            raise mod.gh_client.RateLimited(
                'slow down', resume_at=clock.now + 5)
        return _state(
            [_run(1, None, '2026-09-07T10:00:00Z', status='in_progress')])

    setattr(mod, 'ci_on', _refuse_first)
    out = io.StringIO()
    err = io.StringIO()
    with _frozen_wait_clock(mod, clock), contextlib.redirect_stderr(err):
        code = _filter_wait(mod, 'o/r', 'a' * 40, 10, 30, out)
    text = out.getvalue()
    assert code == 2, text
    assert polls == [1000.0, 1005.0, 1015.0, 1025.0], polls
    assert clock.now == 1030.0, clock.now
    assert 'rate limited' not in text, text
    assert text.endswith('wait exceeded 30s on aaaaaaaaaaaa: still open: '
                         'run 1 (in_progress)\n'), text


def _counting_watcher(mod, raised):
    """The real Watcher, counting WaitExpired raised by its poll loop.

    Both exit-2 routes print the same line; only a raised WaitExpired tells
    the handler route from the `remaining <= 0` exit.
    """
    real = mod.gh_client.Watcher

    class _Counting(real):
        def poll(self, call):
            try:
                return super().poll(call)
            except mod.gh_client.WaitExpired:
                raised.append(True)
                raise

    return _Counting


def test_a_poll_that_overruns_the_bound_reports_the_runs(tmp):
    """A poll longer than the whole budget leaves nothing to wait for, so the
    runs in hand are reported. `raised == []` pins the `remaining <= 0` exit:
    without that branch the next poll raises WaitExpired, printing the same
    line by the other route."""
    del tmp
    mod = _ci_wait()
    clock = _Clock()
    raised = []
    real_watcher = mod.gh_client.Watcher
    setattr(mod.gh_client, 'Watcher', _counting_watcher(mod, raised))

    def _overrunning(repo, sha):
        clock.now += 100
        return _state(
            [_run(1, None, '2026-09-07T10:00:00Z', status='in_progress')])

    setattr(mod, 'ci_on', _overrunning)
    out = io.StringIO()
    err = io.StringIO()
    try:
        with _frozen_wait_clock(mod, clock), contextlib.redirect_stderr(err):
            code = _filter_wait(mod, 'o/r', 'a' * 40, 10, 30, out)
    finally:
        setattr(mod.gh_client, 'Watcher', real_watcher)
    text = out.getvalue()
    assert code == 2, text
    assert clock.now == 1100.0, clock.now
    assert raised == [], raised
    assert 'rate limited' not in text, text
    assert text.endswith('wait exceeded 30s on aaaaaaaaaaaa: still open: '
                         'run 1 (in_progress)\n'), text


def test_a_bound_before_the_first_poll_reports_from_empty_runs(tmp):
    """main() refuses timeout <= 0, so only an in-process caller reaches
    this; it pins that the no-runs line is a report, not a crash."""
    del tmp
    mod = _ci_wait()
    clock = _Clock()
    out = io.StringIO()
    err = io.StringIO()
    with _frozen_wait_clock(mod, clock), contextlib.redirect_stderr(err):
        code = _filter_wait(mod, 'o/r', 'b' * 40, 5, 0, out)
    text = out.getvalue()
    assert code == 2, text
    assert clock.now == 1000.0, clock.now
    assert text == ('wait exceeded 0s on bbbbbbbbbbbb: no workflow run '
                    'ever appeared\n'), text


def test_a_non_positive_timeout_is_refused(tmp):
    """A bound firing before the first poll reports runs never asked for."""
    del tmp
    mod = _ci_wait()
    for value in ('0', '-5'):
        clock = _Clock()
        err = io.StringIO()
        with _frozen_wait_clock(mod, clock), contextlib.redirect_stderr(err):
            code = mod.main(['a' * 40, '--timeout', value])
        assert code == 3, (value, code, err.getvalue())
        assert err.getvalue() == (
            f'--timeout must be positive, got {value}\n'), err.getvalue()


def test_a_malformed_sha_is_refused(tmp):
    del tmp
    mod = _ci_wait()
    clock = _Clock()
    err = io.StringIO()
    # --timeout 0 stops a fall-through at the timeout refusal: with this
    # refusal deleted the test still dies finitely, with no request.
    with _frozen_wait_clock(mod, clock), contextlib.redirect_stderr(err):
        code = mod.main(['notasha', '--timeout', '0'])
    assert code == 3, (code, err.getvalue())
    assert err.getvalue() == (
        "not a 40-character commit SHA: 'notasha'\n"), err.getvalue()


def test_a_non_positive_interval_is_refused(tmp):
    del tmp
    mod = _ci_wait()
    clock = _Clock()
    err = io.StringIO()
    # --timeout 0 as above: without the refusal an interval of 0 would spin a
    # wait that never advances.
    with _frozen_wait_clock(mod, clock), contextlib.redirect_stderr(err):
        code = mod.main(['a' * 40, '--interval', '0', '--timeout', '0'])
    assert code == 3, (code, err.getvalue())
    assert err.getvalue() == (
        '--interval must be positive, got 0\n'), err.getvalue()
