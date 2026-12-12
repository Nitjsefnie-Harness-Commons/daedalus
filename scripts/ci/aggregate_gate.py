#!/usr/bin/env python3
"""The aggregate job's verdict: which `needs` results gate this run."""
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[2]
                       / '.claude' / 'skills' / 'changing-daedalus'))
from ci_gate import _started_key, _workflow_of  # noqa: E402

# File names: the actions API's workflow selector answers `Not Found` to a
# path, which a fail-closed gate turns into a check that never passes.
WORKFLOW = 'tests.yml'
SECRETS_WORKFLOW = 'secrets.yml'
SECRETS_JOB = 'gitleaks'
POLL_BOUND_ENV = 'DAEDALUS_SECRETS_POLL_BOUND_S'
# A hung query must not outlive the poll bound it is counted against.
READ_TIMEOUT_S = 120
# The poll bound is the gitleaks job's own 10-minute backstop, with no
# queueing left in it. A poll can straddle the deadline and then read the
# scan's jobs, so the polling path takes bound + 4 * READ_TIMEOUT_S: 1080 s
# of the job's 1200 s at the default.
DEFAULT_POLL_BOUND_S = 600.0
POLL_INTERVAL_S = 20.0
# 660 s keeps that path at 1140 s, below the 1200 s ceiling, with room for
# poll-sleep overshoot and reporting.
MAX_POLL_BOUND_S = 660.0
STRICT = frozenset(
    {'changes', 'pycodestyle', 'pylint', 'pyright', 'eslint',
     'thresholds'})
ALLOWED = frozenset({'success', 'skipped'})
CANCELLED = 'cancelled'
REPOSITORY = re.compile(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\Z')
HEAD_SHA = re.compile(r'[0-9a-f]{40}\Z')

PASSED = 'passed'
FAILED = 'failed'
STRICT_SKIPPED = 'strict-skipped'
CANCEL_SUPERSEDED = 'cancelled-superseded'
CANCEL_UNSTARTED = 'cancelled-unstarted'
CANCEL_DELIBERATE = 'cancelled-deliberate'
QUERY_FAILED = 'query-failed'
SCAN_MISSING = 'secrets-missing'
SCAN_FAILED = 'secrets-failed'
SCAN_QUERY_FAILED = 'secrets-query-failed'
SCAN_UNREPORTED = 'secrets-unreported'
GREEN = frozenset({PASSED, CANCEL_SUPERSEDED})


class QueryError(RuntimeError):
    pass


def allowed_results(name):
    return frozenset({'success'}) if name in STRICT else ALLOWED


def classify_needs(needs):
    refused = [name for name, details in needs.items()
               if details['result'] not in allowed_results(name)]
    hard = [name for name in refused
            if needs[name]['result'] != CANCELLED]
    cancelled = [name for name in refused
                 if needs[name]['result'] == CANCELLED]
    return hard, cancelled


def superseding_run(mine, runs):
    newer = [run for run in runs
             if _workflow_of(run) == _workflow_of(mine)
             and _started_key(run) > _started_key(mine)]
    return max(newer, key=_started_key, default=None)


def superseded(mine, runs):
    return superseding_run(mine, runs) is not None


def decide(needs, mine=None, runs=None):
    # None for mine or runs means the supersession query failed.
    hard, cancelled = classify_needs(needs)
    if not hard and not cancelled:
        return PASSED, ('All dependencies succeeded: '
                        + ', '.join(sorted(needs)))
    named = ', '.join(f"{name}={needs[name]['result']}"
                      for name in hard + cancelled)
    if hard:
        verdict = (STRICT_SKIPPED
                   if all(needs[name]['result'] == 'skipped'
                          for name in hard) else FAILED)
        return verdict, f'Dependencies not successful: {named}'
    if mine is None or runs is None:
        return QUERY_FAILED, ('the supersession query failed, so the '
                              'cancel could not be proven superseded: '
                              f'{named}')
    newer = superseding_run(mine, runs)
    if newer is None:
        return CANCEL_DELIBERATE, ('no newer run of this workflow exists, '
                                   'so the cancel is deliberate: '
                                   f'{named}')
    return CANCEL_SUPERSEDED, (
        'the cancelled dependencies were superseded by run '
        f'{newer.get("id")} ({newer.get("html_url") or "?"}): {named}')


def _decode(payload):
    payload = payload.strip()
    if not payload:
        return []
    decoder = json.JSONDecoder()
    out = []
    index = 0
    while index < len(payload):
        try:
            chunk, index = decoder.raw_decode(payload, index)
        except json.JSONDecodeError as exc:
            raise QueryError(f'unparseable gh output: {exc}') from exc
        out.append(chunk)
        while index < len(payload) and payload[index].isspace():
            index += 1
    return out


def own_run(repository, run_id, read):
    if not (REPOSITORY.fullmatch(repository or '') and _is_run_id(run_id)):
        return None
    try:
        chunks = _decode(read([
            'gh', 'api', '-H', 'Cache-Control: no-cache',
            f'repos/{repository}/actions/runs/{run_id}']))
    except QueryError:
        return None
    return (chunks[0] if len(chunks) == 1 and isinstance(chunks[0], dict)
            else None)


def _is_run_id(run_id):
    return (str(run_id or '').isascii()
            and str(run_id or '').isdigit())


def branch_runs(repository, branch, read):
    if not (REPOSITORY.fullmatch(repository or '') and branch):
        return None
    runs = []
    try:
        for chunk in _decode(read([
                'gh', 'api', '-H', 'Cache-Control: no-cache', '--paginate',
                f'repos/{repository}/actions/workflows/{WORKFLOW}/runs'
                f'?branch={quote(branch, safe="")}&per_page=100'])):
            if isinstance(chunk, dict):
                runs.extend(chunk.get('workflow_runs') or [])
    except QueryError:
        return None
    return runs


def evaluate(needs, repository, run_id, branch, read):
    if not classify_needs(needs)[1]:
        return decide(needs)
    mine = own_run(repository, run_id, read)
    runs = branch_runs(repository, branch, read)
    verdict, message = decide(needs, mine, runs)
    if verdict != CANCEL_DELIBERATE:
        return verdict, message
    jobs = scan_jobs(repository, run_id, read)
    cancelled = classify_needs(needs)[1]
    unstarted = [job['name'] for job in jobs or []
                 if job.get('conclusion') == CANCELLED
                 and job.get('steps') == []
                 and isinstance(job.get('name'), str)
                 and any(job['name'] == key
                         or job['name'].startswith((key + ' (', key + ' / '))
                         for key in cancelled)]
    if unstarted:
        return CANCEL_UNSTARTED, (
            'cancelled dependency jobs have 0 recorded steps: '
            + ', '.join(unstarted)
            + f'; retry with gh run rerun --failed {run_id}')
    return verdict, message


def scan_runs(repository, head_sha, read):
    # Workflow-scoped by path, so no other workflow's run can answer this gate.
    if not (REPOSITORY.fullmatch(repository or '')
            and HEAD_SHA.fullmatch(str(head_sha or ''))):
        return None
    return _runs_page(read, [
        'gh', 'api', '-H', 'Cache-Control: no-cache', '--paginate',
        f'repos/{repository}/actions/workflows/{SECRETS_WORKFLOW}/runs'
        f'?head_sha={quote(str(head_sha), safe="")}&per_page=100'],
        'workflow_runs')


def scan_jobs(repository, run_id, read):
    if not (REPOSITORY.fullmatch(repository or '') and _is_run_id(run_id)):
        return None
    return _runs_page(read, [
        'gh', 'api', '-H', 'Cache-Control: no-cache', '--paginate',
        f'repos/{repository}/actions/runs/{run_id}/jobs?per_page=100'],
        'jobs')


def _runs_page(read, argv, field):
    # None keeps an unreadable query from reading as a repository with no
    # runs. Entries without a numeric id are dropped first because
    # `_started_key` reads the id as an integer; a page of only those is
    # unanswerable, not empty.
    items = []
    try:
        for chunk in _decode(read(argv)):
            if isinstance(chunk, dict):
                items.extend(chunk.get(field) or [])
    except QueryError:
        return None
    usable = [item for item in items
              if isinstance(item, dict) and _is_run_id(item.get('id'))]
    return usable or (None if items else [])


def _judge_scan(repository, run, read):
    # The verdict is the gitleaks job's conclusion, not the run's.
    where = (f'run {run.get("id")} of {SECRETS_WORKFLOW} '
             f'({run.get("html_url") or "?"})')
    jobs = scan_jobs(repository, run.get('id'), read)
    if jobs is None:
        return SCAN_QUERY_FAILED, (
            f'the jobs of {where} could not be read, so the secret scan '
            'could not be judged')
    found = [job for job in jobs if job.get('name') == SECRETS_JOB]
    if not found:
        return SCAN_MISSING, (
            f'{where} has no job named {SECRETS_JOB}; its jobs were: '
            + (', '.join(sorted(str(job.get('name')) for job in jobs))
               or 'none at all'))
    conclusion = found[0].get('conclusion')
    if conclusion == 'success':
        return PASSED, f'the {SECRETS_JOB} job of {where} concluded success'
    return SCAN_FAILED, (
        f'the {SECRETS_JOB} job of {where} concluded '
        f'{conclusion or "nothing at all"}, and a scan that did not run '
        'cleanly is not a clean scan')


def require_secret_scan(repository, head_sha, bound, read, clock, sleep):
    # The comparison never leaves the SHA: a re-push cancels the older run
    # through secrets.yml's concurrency group, and the cross-branch rule
    # would excuse that deliberate cancel.
    deadline = clock() + bound
    while True:
        runs = scan_runs(repository, head_sha, read)
        if runs is None:
            return SCAN_QUERY_FAILED, (
                f'the {SECRETS_WORKFLOW} runs on {head_sha or "(no head sha)"}'
                ' could not be read, so the secret scan could not be judged')
        run = max(runs, key=_started_key, default=None)
        if run is not None and run.get('status') == 'completed':
            return _judge_scan(repository, run, read)
        if clock() >= deadline:
            return SCAN_UNREPORTED, (
                f'no completed {SECRETS_WORKFLOW} run reported on {head_sha} '
                f'within {bound:g} s, so the secret scan never concluded')
        sleep(POLL_INTERVAL_S)


def poll_bound():
    # Refused, not clamped: a wait that never expires is the failure the
    # bound prevents, and one past the job's ceiling ends before reporting.
    raw = (os.environ.get(POLL_BOUND_ENV)
           or os.environ.get('SECRETS_POLL_BOUND_S'))
    if raw is None:
        return DEFAULT_POLL_BOUND_S
    try:
        bound = float(raw)
    except ValueError as exc:
        raise QueryError(f'{POLL_BOUND_ENV} is not a number: {raw!r}') from exc
    if not 0 < bound <= MAX_POLL_BOUND_S:
        raise QueryError(f'{POLL_BOUND_ENV} is out of range: {raw!r}')
    return bound


def gh_read(argv):
    try:
        proc = subprocess.run(
            argv, capture_output=True, text=True, timeout=READ_TIMEOUT_S)
    except (subprocess.SubprocessError, UnicodeDecodeError,
            OSError) as exc:
        raise QueryError(f'gh failed: {exc}') from exc
    if proc.returncode != 0:
        raise QueryError(proc.stderr.strip()[:400])
    return proc.stdout


def _secret_scan():
    try:
        bound = poll_bound()
    except QueryError as exc:
        return SCAN_QUERY_FAILED, str(exc)
    return require_secret_scan(
        os.environ.get('DAEDALUS_REPOSITORY')
        or os.environ.get('REPOSITORY', ''),
        os.environ.get('DAEDALUS_SECRETS_HEAD_SHA')
        or os.environ.get('SECRETS_HEAD_SHA', ''), bound, gh_read,
        time.monotonic, time.sleep)


def main():
    try:
        needs = json.loads(os.environ.get('DAEDALUS_NEEDS_JSON')
                           or os.environ['NEEDS_JSON'])
    except (KeyError, ValueError):
        print('DAEDALUS_NEEDS_JSON is missing or not JSON', file=sys.stderr)
        return 1
    verdict, message = evaluate(
        needs, os.environ.get('DAEDALUS_REPOSITORY')
        or os.environ.get('REPOSITORY', ''),
        os.environ.get('DAEDALUS_RUN_ID') or os.environ.get('RUN_ID', ''),
        os.environ.get('DAEDALUS_HEAD_BRANCH')
        or os.environ.get('HEAD_BRANCH', ''),
        gh_read)
    if verdict in GREEN:
        # Only on green dependencies: a failing suites job must not also
        # spend the scan's whole bound waiting.
        scan, detail = _secret_scan()
        message = f'{message}; {detail}'
        verdict = PASSED if scan in GREEN else scan
    print(message, file=sys.stdout if verdict in GREEN else sys.stderr)
    return 0 if verdict in GREEN else 1


if __name__ == '__main__':
    sys.exit(main())
