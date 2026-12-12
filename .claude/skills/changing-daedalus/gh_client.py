#!/usr/bin/env python3
"""The rate-limit-aware `gh` GraphQL client; at the 500-line ceiling."""

import importlib
import json
import os
import re
import stat
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from gh_rate_limit import RateLimited  # noqa: E402
from gh_rate_limit import bare_complaint  # noqa: E402
from gh_rate_limit import delivered  # noqa: E402
from gh_rate_limit import exhausted  # noqa: E402
from gh_rate_limit import refusal_text  # noqa: E402

GH_TIMEOUT = 120
PAGE_SIZE = 100
# The floor stops a reset already past from becoming a hot loop; the ceiling
# bounds one pause, and the next refusal starts a new one.
MIN_BACKOFF = 2
MAX_BACKOFF = 6 * 3600
DEFAULT_BACKOFF = 60
SLEEP_SLICE = 1.0
STAMP = '%Y-%m-%dT%H:%M:%SZ'
# The pipe's own name, not the bridge's: a process may run both children.
PARENT_WATCH_ENV = 'DAEDALUS_WATCH_PARENT_FD'
# Duplicates `ci_gate.ACCEPTABLE`: a suite extracts this module alone.
ACCEPTABLE = frozenset({'success', 'neutral', 'skipped'})

# `checkRuns` nests inside the paginated `checkSuites`, which `paginate` pages
# at the outer level only: over PAGE_SIZE checks per suite is truncated
# silently.
RUNS_QUERY = f'''query WatchRuns(
    $owner: String!, $name: String!, $sha: GitObjectID!, $after: String) {{
  repository(owner: $owner, name: $name) {{
    object(oid: $sha) {{
      ... on Commit {{
        checkSuites(first: {PAGE_SIZE}, after: $after) {{
          pageInfo {{ hasNextPage endCursor }}
          nodes {{
            status conclusion createdAt
            workflowRun {{
              databaseId createdAt url
              file {{ path }}
              workflow {{ databaseId name }}
            }}
            checkRuns(first: {PAGE_SIZE}) {{
              nodes {{ databaseId name status conclusion completedAt
                      detailsUrl }}
            }}
          }}
        }}
      }}
    }}
  }}
}}'''


class QueryError(RuntimeError):
    """One failed API read; the caller decides what a failure means."""


class WaitExpired(RuntimeError):
    # `rate_limited`: the bound was reached on the wake from a pause, not
    # between two polls.

    def __init__(self, message, rate_limited=False):
        super().__init__(message)
        self.rate_limited = rate_limited


def _executable():
    # DAEDALUS_GH puts a fake `gh` in front of a watcher in the suites, where a
    # bare `gh` does not resolve.
    return os.environ.get('DAEDALUS_GH') or 'gh'


# The one `gh` in flight. The spawn registers under the lock; the EOF exit
# holds it across kill, reap and exit. REAP_LIMIT keeps an unkillable child
# from hanging that exit.
_INFLIGHT_LOCK = threading.Lock()
_INFLIGHT = None
REAP_LIMIT = 5


def _end_inflight():
    global _INFLIGHT
    child, _INFLIGHT = _INFLIGHT, None
    if child is None:
        return
    child.kill()
    try:
        child.wait(timeout=REAP_LIMIT)
    except subprocess.TimeoutExpired:
        pass


def _parse(text):
    # Line by line: a byte-pair split at the first blank line would cut inside
    # a re-translated ending and put header lines in the body.
    lines = text.split('\n')
    headers = {}
    status = 0
    for index, line in enumerate(lines):
        line = line.rstrip('\r')
        if index == 0:
            match = re.search(r'\s(\d{3})\s', line)
            status = int(match.group(1)) if match else 0
        elif not line.strip():
            body = '\n'.join(part.rstrip('\r') for part in lines[index + 1:])
            return status, headers, body
        else:
            name, _, value = line.partition(':')
            if name and value:
                headers[name.strip().lower()] = value.strip()
    raise QueryError('no header block in the gh response')


def _call(query, variables):
    # Payload on stdin keeps a GraphQL null a null (`-f` would send ''); `-i`
    # returns the headers, where the rate-limit reset lives. Both streams are
    # returned whole, as the evidence can be on either. Read as bytes: a
    # text-mode read translates line endings a second time on a Windows relay
    # and ends the header block early.
    global _INFLIGHT
    payload = json.dumps({'query': query,
                          'variables': variables or {}}).encode('utf-8')
    try:
        with _INFLIGHT_LOCK:
            proc = subprocess.Popen(
                [_executable(), 'api', '-i', 'graphql',
                 '-H', 'Cache-Control: no-cache', '--input', '-'],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE)
            _INFLIGHT = proc
    except (subprocess.SubprocessError, OSError) as exc:
        raise QueryError(f'gh failed: {exc}') from exc
    try:
        out, complained = proc.communicate(payload, timeout=GH_TIMEOUT)
    except (subprocess.TimeoutExpired, OSError) as exc:
        proc.kill()
        proc.communicate()
        raise QueryError(f'gh failed: {exc}') from exc
    finally:
        with _INFLIGHT_LOCK:
            if _INFLIGHT is proc:
                _INFLIGHT = None
    return (proc.returncode, out.decode('utf-8', 'replace'),
            complained.decode('utf-8', 'replace'))


def graphql(query, variables=None):
    code, answered, complained = _call(query, variables)
    if not answered.strip():
        # No transport response, so the complaint is the only carrier; one
        # naming no limit is the plain failure an empty stdout always was.
        found = bare_complaint(complained)
        if found is not None:
            raise found
        raise QueryError(complained.strip()[:400] or f'gh exited {code}')
    status, headers, body = _parse(answered)
    # The body is read before the code: on a throttled query it says all.
    try:
        payload = json.loads(body)
    except ValueError as exc:
        payload, unparseable = None, exc
    else:
        unparseable = None
    ok = delivered(code, payload)
    refused, resume = exhausted(status, headers, body, complained, payload,
                                ok)
    if refused:
        raise RateLimited(refusal_text(status, body, complained), resume)
    if code != 0 or status >= 400:
        detail = (complained or body).strip()[:400] or f'HTTP {status}'
        raise QueryError(detail)
    if unparseable is not None:
        raise QueryError(f'unparseable gh output: {unparseable}')
    if not isinstance(payload, dict):
        raise QueryError('the gh response is not a JSON object')
    data = payload.get('data')
    if not isinstance(data, dict):
        raise QueryError(f'no data in the gh response: '
                         f'{json.dumps(payload.get("errors"))[:300]}')
    return data


def nodes(page, path):
    return at(page, path).get('nodes') or []


def page_info(page, path):
    return at(page, path).get('pageInfo') or {}


def at(page, path):
    node = page
    for key in path:
        node = (node or {}).get(key)
    return node or {}


def paginate(query, variables, connections):
    # `connections`: (path, cursor variable) pairs; ends when none has more.
    variables = dict(variables or {})
    pages = []
    while True:
        page = graphql(query, variables)
        pages.append(page)
        more = False
        for path, cursor in connections:
            info = page_info(page, path)
            if info.get('hasNextPage'):
                variables[cursor] = info.get('endCursor')
                more = True
        if not more:
            return pages


def _suite_run(suite):
    return (suite or {}).get('workflowRun')


def _run_status(states):
    if all(state == 'COMPLETED' for state in states):
        return 'completed'
    return next(state.lower() for state in states if state != 'COMPLETED')


def _run_from_suites(suites):
    # A run has no status of its own in the schema; it is read off its suites.
    runs = [run for run in (_suite_run(suite) for suite in suites) if run]
    # `runs` is never empty: `ci_state`, this function's only caller,
    # groups a suite only where it had one.
    first = min(runs, key=lambda run: run.get('createdAt') or '')
    workflow = first.get('workflow') or {}
    states = [(suite.get('status') or '').upper() for suite in suites]
    conclusions = [(suite.get('conclusion') or '').lower()
                   for suite in suites]
    return {
        'id': first.get('databaseId'),
        'name': workflow.get('name'),
        'status': _run_status(states),
        'conclusion': next((value for value in conclusions
                            if value not in ACCEPTABLE), 'success'),
        'run_started_at': first.get('createdAt'),
        'created_at': first.get('createdAt'),
        'workflow_id': (workflow.get('databaseId')
                        or (first.get('file') or {}).get('path')),
        'html_url': first.get('url'),
    }


def _check_run(node):
    # Lowercased: the API spells the enum in caps and both callers compare
    # against `ACCEPTABLE`.
    conclusion = node.get('conclusion')
    return {
        'id': node.get('databaseId'),
        'name': node.get('name'),
        'status': (node.get('status') or '').lower(),
        'conclusion': conclusion.lower() if conclusion else None,
        'html_url': node.get('detailsUrl'),
        'completed_at': node.get('completedAt'),
    }


def ci_state(owner, name, sha):
    # Read through check suites; a run with no suite yet reads as no runs, a
    # wait, never a pass. Check runs come from EVERY suite: dropping those with
    # no workflow run hides a red gate.
    pages = paginate(
        RUNS_QUERY,
        {'owner': owner, 'name': name, 'sha': sha, 'after': None},
        [(('repository', 'object', 'checkSuites'), 'after')])
    by_suite = {}
    checks = []
    for page in pages:
        for suite in nodes(page, ('repository', 'object', 'checkSuites')):
            run = _suite_run(suite)
            if run:
                by_suite.setdefault(run.get('databaseId'), []).append(suite)
            checks.extend(_check_run(node)
                          for node in nodes(suite, ('checkRuns',)))
    runs = [_run_from_suites(suites) for suites in by_suite.values()]
    return [run for run in runs if run], checks


def workflow_runs(owner, name, sha):
    return ci_state(owner, name, sha)[0]


def _exit_at_eof(descriptor):
    # The lock is held across kill, reap and exit, so no child is ever between
    # spawn and registration here.
    try:
        while os.read(descriptor, 1):
            pass
    finally:
        with _INFLIGHT_LOCK:
            _end_inflight()
            os._exit(0)


def spawn_watched(argv, env=None, **popen):
    # One pipe per child: the child holds the read end and this process the
    # only write end, so this process dying reads as end of file there (a
    # parent-id check is historical on Windows). The handle travels as a number
    # in the environment: a `pass_fds` descriptor on POSIX, the inherited
    # HANDLE's value on Windows. Returns the child and the write end to hold.
    read_fd, write_fd = os.pipe()
    child_env = dict(os.environ if env is None else env)
    if os.name == 'nt':
        msvcrt = importlib.import_module('msvcrt')
        read_handle = msvcrt.get_osfhandle(read_fd)
        inheritable = getattr(os, 'set_handle_inheritable')
        inheritable(read_handle, True)
        startup = subprocess.STARTUPINFO()
        startup.lpAttributeList = {'handle_list': [read_handle]}
        child_env[PARENT_WATCH_ENV] = str(read_handle)
    else:
        child_env[PARENT_WATCH_ENV] = str(read_fd)
    try:
        try:
            if os.name == 'nt':
                child = subprocess.Popen(argv, env=child_env,
                                         startupinfo=startup, **popen)
            else:
                child = subprocess.Popen(argv, env=child_env,
                                         pass_fds=(read_fd,), **popen)
        finally:
            try:
                if os.name == 'nt':
                    inheritable(read_handle, False)
            finally:
                os.close(read_fd)
    except BaseException:
        os.close(write_fd)
        raise
    return child, write_fd


def watch_parent():
    # A watcher asleep for a poll interval cannot notice anything, so a daemon
    # thread sits on the pipe. Started by hand there is no pipe and no thread.
    raw = os.environ.get(PARENT_WATCH_ENV)
    if raw is None:
        return
    try:
        descriptor = int(raw)
        if os.name == 'nt':
            msvcrt = importlib.import_module('msvcrt')
            descriptor = msvcrt.open_osfhandle(descriptor, os.O_RDONLY)
        if not stat.S_ISFIFO(os.fstat(descriptor).st_mode):
            raise ValueError('descriptor is not a pipe')
    except (OSError, ValueError) as exc:
        raise SystemExit(
            f'{PARENT_WATCH_ENV} must name an inherited pipe') from exc
    threading.Thread(target=_exit_at_eof, args=(descriptor,),
                     name='parent-watch', daemon=True).start()


class Watcher:
    # A refusal is a known wait: resume at the reset, bounded so a hostile
    # header or an absurd reset cannot hang the watcher.

    def __init__(self, label, out=None, deadline=None):
        self.label = label
        self.out = sys.stdout if out is None else out
        self.deadline = deadline

    def poll(self, call):
        # The deadline is a liveness escape: once passed, the wait ends instead
        # of buying one more request.
        paused = False
        while True:
            if (self.deadline is not None
                    and time.monotonic() >= self.deadline):
                raise WaitExpired('the wait deadline passed', paused)
            try:
                return call()
            except RateLimited as refusal:
                self._pause(refusal)
                paused = True

    def sleep(self, seconds):
        left = max(0.0, float(seconds))
        while left > 0:
            time.sleep(min(SLEEP_SLICE, left))
            left -= SLEEP_SLICE

    def _wait_seconds(self, refusal, now=None):
        moment = time.time() if now is None else now
        if refusal.resume_at is None:
            delay = DEFAULT_BACKOFF
        else:
            delay = refusal.resume_at - moment
        delay = min(max(delay, MIN_BACKOFF), MAX_BACKOFF)
        if self.deadline is not None:
            delay = min(delay, max(0.0, self.deadline - time.monotonic()))
        return delay

    def _pause(self, refusal):
        now = time.time()
        delay = self._wait_seconds(refusal, now)
        stamp = datetime.fromtimestamp(now + delay,
                                       timezone.utc).strftime(STAMP)
        print(f'{self.label}: rate limit reached; waiting {delay:.0f}s '
              f'until {stamp}', file=self.out, flush=True)
        self.sleep(delay)
