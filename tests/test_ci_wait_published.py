#!/usr/bin/env python3
"""The published `gate freshness` verdict, a check-run and not a run."""
import contextlib
import io
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _fake_gh  # noqa: E402
import _util  # noqa: E402
from _ci_wait_fixtures import (  # noqa: E402
    _ci_wait_clock as _Clock,
    _frozen_ci_wait_clock as _frozen_wait_clock)
from _watcher_fixtures import SHA  # noqa: E402
from _watcher_fixtures import runs_page  # noqa: E402
from _watcher_fixtures import RUNS_QUERY  # noqa: E402
from _watcher_fixtures import suite  # noqa: E402

ROOT = _util.ROOT
SKILL = ROOT / '.claude' / 'skills' / 'changing-daedalus'
SOURCE = SKILL / 'ci_wait.py'
OTHER_REPO = 'example/other'
PUBLISHED = 'gate freshness'
VERDICT_URL = 'https://github.com/o/r/runs/7'


def _node(rid, name, conclusion: str | None = 'SUCCESS',
          status='COMPLETED'):
    return {'databaseId': rid, 'name': name, 'status': status,
            'conclusion': conclusion,
            'completedAt': '2026-09-20T10:10:00Z',
            'detailsUrl': f'https://github.com/o/r/runs/{rid}'}


def _check(name, conclusion: str | None = 'success', status='completed',
           rid=7):
    return {'id': rid, 'name': name, 'status': status,
            'conclusion': conclusion, 'html_url': VERDICT_URL,
            'completed_at': '2026-09-20T10:10:00Z'}


def _verdict_suite(conclusion: str | None = 'SUCCESS'):
    # The publisher POSTs a check run of its own, so this suite has no
    # `workflowRun` and the run list never sees it.
    return suite(7, conclusion=conclusion, workflow=None, check_runs=[
        _node(7, PUBLISHED, conclusion)])


def _answers(suites, pulls=()):
    return {
        RUNS_QUERY: runs_page(suites),
        'associatedPullRequests': {'data': {'repository': {'object': {
            'associatedPullRequests': {'nodes': list(pulls)}}}}}}


def _wait(tmp, argv, suites, limit=120):
    fake = _fake_gh.FakeGh(tmp, _answers(suites))
    done = subprocess.run(
        [sys.executable, '-u', str(SOURCE), SHA, '--interval', '1',
         '--timeout', '30', *argv],
        env=fake.env(), capture_output=True, text=True, encoding='utf-8',
        errors='replace', timeout=limit)
    return done, fake


def _green(*names):
    return [suite(rid, name=name, workflow=rid * 11)
            for rid, name in enumerate(names, start=1)]


def test_a_red_published_verdict_fails_a_head_of_green_runs(tmp):
    # The run concludes SUCCESS (publishing is its job); the check it
    # published is FAILURE, so reading runs alone would certify the head.
    done, _ = _wait(tmp, [], _green('tests', PUBLISHED)
                    + [_verdict_suite(conclusion='FAILURE')])
    text = done.stdout
    assert done.returncode == 1, (done.returncode, text, done.stderr)
    assert f'{PUBLISHED}: failure' in text, text
    assert VERDICT_URL in text, text
    assert 'acceptable' not in text, text
    assert 'failure' in text, text


def test_a_green_published_verdict_certifies_the_same_head(tmp):
    done, _ = _wait(tmp, [], _green('tests', PUBLISHED)
                    + [_verdict_suite()])
    text = done.stdout
    assert done.returncode == 0, (done.returncode, text, done.stderr)
    assert 'acceptable' in text, text


def test_a_red_verdict_outranks_a_missing_required_run(tmp):
    # The `tests` run is absent, so exit 4 is reachable; it must not
    # swallow a real failure.
    done, _ = _wait(tmp, ['--grace', '1'], _green(PUBLISHED)
                    + [_verdict_suite(conclusion='FAILURE')])
    text = done.stdout
    assert done.returncode == 1, (done.returncode, text, done.stderr)
    assert f'{PUBLISHED}: failure' in text, text
    assert 'not certified' not in text, text


def test_a_job_check_is_not_a_published_verdict(tmp):
    # The gate is selected by name: a red matrix job check beside a green
    # published verdict is the run's own business.
    del tmp
    mod = _ci_wait()
    checks = [_check('tests (3.13, ubuntu-24.04)', 'failure'),
              _check(PUBLISHED, 'success')]
    assert mod.verdict([_head_run('tests')], checks) == (
        'acceptable', []), checks


def test_a_bare_verdict_call_still_demands_the_published_check(tmp):
    # Every other case passes `checks` or opts out with
    # `required_checks=frozenset()`, so only this one holds the default.
    del tmp
    mod = _ci_wait()
    assert mod.verdict([_head_run('tests')]) == ('incomplete', [])


def test_a_red_verdict_outranks_a_missing_run_at_the_predicate(tmp):
    # The subprocess control proves the order end to end; this asks
    # `verdict` alone, so plumbing in the wait loop cannot make it right.
    del tmp
    mod = _ci_wait()
    state, offenders = mod.verdict(
        [_head_run('CodeQL')],
        [_check(PUBLISHED, 'failure'), _check('CodeQL (Code Quality)')])
    assert state == 'unacceptable', state
    assert [check['name'] for check in offenders] == [PUBLISHED], offenders


def test_the_offenders_are_the_runs_or_the_checks_never_both(tmp):
    # Both surfaces fail here so "never both" is a claim about something:
    # it catches appending the published offenders before the early
    # return. A placement after that return is unreachable, so no fixture
    # can catch it.
    del tmp
    mod = _ci_wait()
    runs = [_head_run('tests', 'failure')]
    state, offenders = mod.verdict(runs, [_check(PUBLISHED, 'failure')])
    assert state == 'unacceptable', state
    assert offenders == runs, offenders
    assert PUBLISHED not in [o['name'] for o in offenders], offenders


def test_an_absent_published_verdict_is_waited_out_and_then_refused(tmp):
    # A head whose publisher has not written yet is a wait, under the same
    # grace as an absent workflow. Asserts what the wait did on the frozen
    # clock, not a margin against a real one.
    mod = _ci_wait()
    clock = _Clock()
    fake = _fake_gh.FakeGh(tmp, _answers(_green('tests')))
    out, err = io.StringIO(), io.StringIO()
    with fake.activate(), _frozen_wait_clock(mod, clock), \
            contextlib.redirect_stderr(err):
        code = mod.wait(OTHER_REPO, SHA, 7, 600, out, grace=30)
    text = out.getvalue()
    assert code == 4, text
    assert 'no gate freshness check' in text, text
    assert '30s grace' in text, text
    assert 'not certified' in text, text
    # Polls at 1000, 1007, ... and the refusal at the first observation
    # 30s or more on.
    assert clock.now == 1035.0, clock.now


def test_the_bound_report_names_both_kinds_of_absence(tmp):
    # The exit-2 line a bound shorter than the grace prints, with both
    # gates absent.
    mod = _ci_wait()
    clock = _Clock()
    fake = _fake_gh.FakeGh(tmp, _answers(_green('CodeQL')))
    out, err = io.StringIO(), io.StringIO()
    with fake.activate(), _frozen_wait_clock(mod, clock), \
            contextlib.redirect_stderr(err):
        code = mod.wait(DEFAULT_REPO, SHA, 10, 30, out, grace=300)
    text = out.getvalue()
    assert code == 2, text
    assert 'no tests run and no gate freshness check and' in text, text


def test_the_conflict_refusal_names_the_check_it_publishes(tmp):
    # A conflicting pull request dispatches neither the workflow nor the
    # check it publishes.
    mod = _ci_wait()
    clock = _Clock()
    fake = _fake_gh.FakeGh(tmp, _answers(
        _green('CodeQL'),
        [{'number': 7, 'state': 'OPEN', 'mergeable': 'CONFLICTING',
          'mergeStateStatus': 'DIRTY', 'headRefOid': SHA}]))
    out, err = io.StringIO(), io.StringIO()
    with fake.activate(), _frozen_wait_clock(mod, clock), \
            contextlib.redirect_stderr(err):
        code = mod.wait(DEFAULT_REPO, SHA, 60, 600, out, grace=300)
    text = out.getvalue()
    assert code == 4, text
    assert 'no tests run and no gate freshness check on' in text, text
    assert 'nor any check it publishes is dispatched' in text, text


def test_a_missing_run_and_a_missing_check_are_named_together(tmp):
    mod = _ci_wait()
    clock = _Clock()
    fake = _fake_gh.FakeGh(tmp, _answers(_green('CodeQL')))
    out, err = io.StringIO(), io.StringIO()
    with fake.activate(), _frozen_wait_clock(mod, clock), \
            contextlib.redirect_stderr(err):
        code = mod.wait(DEFAULT_REPO, SHA, 7, 600, out, grace=1)
    text = out.getvalue()
    assert code == 4, text
    assert 'no tests run and no gate freshness check on' in text, text


def test_another_repository_requires_no_published_check(tmp):
    # On another repository the check name is a guess, like `tests`: that
    # repository's own gate is named by `--required`.
    done, _ = _wait(tmp, ['--repo', OTHER_REPO, '--required', 'ci'],
                    _green('ci'))
    text = done.stdout
    assert done.returncode == 0, (done.returncode, text, done.stderr)
    assert 'gate freshness check' not in text, text


def test_the_note_says_a_foreign_repository_checks_no_published_check(tmp):
    done, _ = _wait(tmp, ['--repo', OTHER_REPO, '--grace', '1'],
                    _green('ci'))
    text = done.stdout
    assert done.returncode == 4, (done.returncode, text, done.stderr)
    assert 'only tests is checked by default' in text, text
    assert 'no gate freshness check' not in text, text


def test_this_repository_cannot_switch_the_published_check_off(tmp):
    # `--required` only adds here, so the red check still refuses.
    done, _ = _wait(tmp, ['--required', 'ci'], _green('ci', 'tests')
                    + [_verdict_suite(conclusion='FAILURE')])
    text = done.stdout
    assert done.returncode == 1, (done.returncode, text, done.stderr)
    assert f'{PUBLISHED}: failure' in text, text


def test_either_spelling_of_this_repository_keeps_the_published_check(tmp):
    # The case-insensitive match is proven elsewhere only for the workflow
    # half (`test_every_spelling_of_this_repository_is_still_the_default`).
    # The published check is RED in both spellings, so only the published
    # half can produce exit 1.
    for spelling in (DEFAULT_REPO.lower(), DEFAULT_REPO.upper()):
        done, _ = _wait(tmp, ['--repo', spelling], _green('tests')
                        + [_verdict_suite(conclusion='FAILURE')])
        text = done.stdout
        assert done.returncode == 1, (
            spelling, done.returncode, text, done.stderr)
        assert f'{PUBLISHED}: failure' in text, (spelling, text)


def test_once_prints_the_published_check_run(tmp):
    done, _ = _wait(tmp, ['--once'], _green('tests')
                    + [_verdict_suite(conclusion='FAILURE')])
    assert done.returncode == 0, (done.returncode, done.stdout, done.stderr)
    assert f'{PUBLISHED}: completed/failure' in done.stderr, done.stderr
    assert 'state: unacceptable' in done.stderr, done.stderr


def test_red_published_names_only_an_exact_match(tmp):
    del tmp
    mod = _ci_gate()
    assert [c['name'] for c in mod.red_published(
        [_check(PUBLISHED, 'failure')])] == [PUBLISHED]
    for name in ('Gate freshness', 'gate freshness ', 'gate-freshness'):
        assert mod.red_published([_check(name, 'failure')]) == [], name
    assert mod.red_published([_check('pylint', 'failure')]) == []


def test_red_published_returns_whole_checks_for_the_offender_line(tmp):
    # The offender line prints conclusion and URL, so whole checks, not
    # names.
    del tmp
    mod = _ci_gate()
    offenders = mod.red_published([_check(PUBLISHED, 'failure')])
    assert [o['conclusion'] for o in offenders] == ['failure'], offenders
    assert [o['html_url'] for o in offenders] == [VERDICT_URL], offenders


def test_missing_published_names_the_absent_check(tmp):
    del tmp
    mod = _ci_gate()
    assert mod.missing_published([]) == [PUBLISHED]
    assert mod.missing_published([_check(PUBLISHED, 'failure')]) == []
    assert mod.missing_published([_check('pylint')]) == [PUBLISHED]


def test_the_predicate_ignores_which_conclusions_are_acceptable(tmp):
    # Identity within the one loaded world: separately loaded modules
    # would compare two equal constants and say nothing about a copy.
    del tmp
    mod = _ci_gate()
    wait = _ci_wait()
    assert wait.ACCEPTABLE is wait.ci_gate.ACCEPTABLE, (
        'ci_wait.ACCEPTABLE is a copy, so the two sets can drift')
    # `gh_client` spells its own set because a suite extracts that module
    # without its siblings and cannot import `ci_gate`, so equality is
    # held here instead. Dropping 'skipped' from its literal left the
    # other suites green.
    assert wait.gh_client.ACCEPTABLE == wait.ci_gate.ACCEPTABLE, (
        'gh_client.ACCEPTABLE has drifted, so the run filter and the '
        'check filter are judged by two different sets')
    assert mod.ACCEPTABLE == wait.ACCEPTABLE, (mod.ACCEPTABLE, wait.ACCEPTABLE)
    assert wait.ACCEPTABLE == frozenset({'success', 'neutral', 'skipped'})
    for conclusion in mod.ACCEPTABLE:
        assert mod.red_published([_check(PUBLISHED, conclusion)]) == [], (
            conclusion)
    assert mod.red_published([_check(PUBLISHED, 'failure')]), 'nothing red'


def test_ci_state_answers_both_questions_from_one_walk(tmp):
    client = _client()
    fake = _fake_gh.FakeGh(tmp, {RUNS_QUERY: runs_page([
        suite(1, name='tests', check_runs=[
            _node(2, 'tests (3.13, ubuntu-24.04)')]),
        _verdict_suite()])})
    with fake.activate():
        runs, checks = client.ci_state('o', 'r', SHA)
    assert len(fake.calls()) == 1, [call['request'][:60]
                                    for call in fake.calls()]
    assert [run['id'] for run in runs] == [1], runs
    # Keys match the run dicts so one offender loop prints either, and
    # values are lowercased because the API spells them in caps.
    assert [(c['name'], c['conclusion'], c['status'], c['html_url'])
            for c in checks] == [
                ('tests (3.13, ubuntu-24.04)', 'success', 'completed',
                 'https://github.com/o/r/runs/2'),
                (PUBLISHED, 'success', 'completed', VERDICT_URL)], checks
    assert [c['id'] for c in checks] == [2, 7], checks


def test_an_unconcluded_check_is_a_wait_not_a_red_verdict(tmp):
    # `conclusion: None` fails the acceptable-set test, so without the
    # status guard an unfinished check would print as a red verdict. The
    # shape is unreachable today (the publisher POSTs status and
    # conclusion together), but a reader must survive it.
    mod = _ci_wait()
    running = [_check(PUBLISHED, None, status='in_progress')]
    assert mod.verdict([_head_run('tests')], running) == (
        'waiting', []), running
    # Only checks this caller required can stall the wait, or every
    # matrix would stall on its own cells.
    other = [_check(PUBLISHED, 'success'),
             _check('pylint', None, status='in_progress')]
    assert mod.verdict([_head_run('tests')], other) == (
        'acceptable', []), other


def test_a_red_verdict_is_not_swallowed_by_a_running_one_of_its_name(tmp):
    # The status guard sits before the red-check limb, so a running check
    # of the same name would answer `waiting` and hide the red one. Not
    # reachable here (the publisher PATCHes rather than adding a run). The
    # remedy is in `red_published`: an unconcluded check cannot be red.
    del tmp
    mod = _ci_wait()
    checks = [_check(PUBLISHED, 'failure'), _check(PUBLISHED, None,
                                                   status='in_progress')]
    state, offenders = mod.verdict([_head_run('tests')], checks)
    assert state == 'unacceptable', state
    assert [c['conclusion'] for c in offenders] == ['failure'], offenders


def test_the_bound_report_names_the_check_that_is_still_running(tmp):
    # An unconcluded required check makes `verdict` answer `waiting`, which
    # never sets `missing`, so the bound would print `still open:` with an
    # empty list; `_timeout_report` has a separate line for this case.
    mod = _ci_wait()
    clock = _Clock()
    suites = _green('tests') + [suite(7, workflow=None, check_runs=[
        _node(7, PUBLISHED, None, status='IN_PROGRESS')])]
    fake = _fake_gh.FakeGh(tmp, _answers(suites))
    out, err = io.StringIO(), io.StringIO()
    with fake.activate(), _frozen_wait_clock(mod, clock), \
            contextlib.redirect_stderr(err):
        code = mod.wait(DEFAULT_REPO, SHA, 10, 20, out, grace=300)
    text = out.getvalue()
    assert code == 2, text
    assert f'still open: {PUBLISHED} (in_progress)' in text, text
    assert not text.rstrip().endswith('still open:'), text


def test_a_check_run_still_running_normalises_to_no_conclusion(tmp):
    client = _client()
    fake = _fake_gh.FakeGh(tmp, {RUNS_QUERY: runs_page([
        suite(1, name='tests', check_runs=[
            _node(3, PUBLISHED, None, status='IN_PROGRESS')])])})
    with fake.activate():
        _runs, checks = client.ci_state('o', 'r', SHA)
    assert checks[0]['conclusion'] is None, checks
    assert checks[0]['status'] == 'in_progress', checks


def test_a_check_run_past_the_first_page_is_still_read(tmp):
    # The verdict is a suite of its own, so on a large matrix it can sit
    # on a later page than the runs.
    client = _client()
    fake = _fake_gh.FakeGh(tmp, {RUNS_QUERY: [
        _page([suite(1, name='tests')], has_next=True, cursor='CURSOR-1'),
        _page([_verdict_suite()])]})
    with fake.activate():
        runs, checks = client.ci_state('o', 'r', SHA)
    assert len(fake.calls()) == 2, len(fake.calls())
    assert [run['id'] for run in runs] == [1], runs
    assert [c['name'] for c in checks] == [PUBLISHED], checks


def test_a_suite_carrying_no_check_runs_reads_as_none(tmp):
    # A suite whose check-runs the query did not answer is no evidence of
    # an absent gate.
    client = _client()
    fake = _fake_gh.FakeGh(tmp, {RUNS_QUERY: runs_page(
        [suite(1, name='tests')])})
    with fake.activate():
        runs, checks = client.ci_state('o', 'r', SHA)
    assert [run['id'] for run in runs] == [1], runs
    assert checks == [], checks


def test_workflow_runs_is_the_first_answer_and_not_a_second_query(tmp):
    client = _client()
    fake = _fake_gh.FakeGh(tmp, {RUNS_QUERY: runs_page(
        [suite(1, name='tests'), _verdict_suite()])})
    with fake.activate():
        runs = client.workflow_runs('o', 'r', SHA)
        state_runs, _checks = client.ci_state('o', 'r', SHA)
    assert runs == state_runs, (runs, state_runs)
    assert len(fake.calls()) == 2, len(fake.calls())


def _page(suites, has_next=False, cursor=None):
    return {'data': {'repository': {'object': {'checkSuites': {
        'pageInfo': {'hasNextPage': has_next, 'endCursor': cursor},
        'nodes': list(suites)}}}}}


def _head_run(name, conclusion: str | None = 'success'):
    return {'id': 1, 'name': name, 'status': 'completed',
            'conclusion': conclusion,
            'html_url': 'https://github.com/o/r/actions/runs/1'}


def _client():
    return _util.load(SKILL / 'gh_client.py', 'gh_client_published_contract')


def _ci_gate():
    return _util.load(SKILL / 'ci_gate.py', 'ci_gate_published_contract')


def _ci_wait():
    return _util.load(SOURCE, 'ci_wait_published_contract')


DEFAULT_REPO = 'Nitjsefnie-Harness-Commons/daedalus'
