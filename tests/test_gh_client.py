#!/usr/bin/env python3
"""The gh_client transport: a gh run, its pages, and refusal waits."""
import contextlib
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _fake_gh  # noqa: E402
import _util  # noqa: E402
from _watcher_fixtures import RUNS_QUERY  # noqa: E402
from _watcher_fixtures import SHA  # noqa: E402
from _watcher_fixtures import runs_page  # noqa: E402
from _watcher_fixtures import suite  # noqa: E402

ROOT = _util.ROOT
SKILL = ROOT / '.claude' / 'skills' / 'changing-daedalus'

# The held clock instant makes every wait an exact number, not a band.
FROZEN = 1000.0

# `RateLimited` is deliberately not caught in this file: a pause is the
# classifier's verdict, not this client's.

# A ceiling on a hang, not a margin: only a call that never returns reaches it.
RELEASE_CEILING = 5.0


def _client(tmp, answer, gate=False):
    # Keyed on the selection, not the whole query: a query that dropped the
    # clause finds no fixture and is refused.
    fake = _fake_gh.FakeGh(tmp, {RUNS_QUERY: answer}, gate=gate)
    return _util.load(SKILL / 'gh_client.py', 'gh_client_answers'), fake


def _answered(client, fake, variables=None, env=None):
    # `env` is applied inside the activation so it overrides what the
    # activation would put back. `RateLimited` is not caught: it would let a
    # paused classifier pass every row.
    with fake.activate():
        before = {name: os.environ.get(name) for name in (env or {})}
        os.environ.update(env or {})
        try:
            return client.graphql(client.RUNS_QUERY, variables), None
        except client.QueryError as failure:
            return None, failure
        finally:
            # The activation restores only its own names; restore the rest.
            for name, value in before.items():
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value


def _failed(client, fake, variables=None, env=None):
    data, failure = _answered(client, fake, variables, env)
    if failure is None:
        raise AssertionError(f'nothing failed: {data!r}')
    return failure


def _launch_refusal(executable):
    # The text is the OS wording, which differs by platform: ask subprocess
    # itself so this pins which refusal was reported.
    try:
        subprocess.run([executable], input=b'', capture_output=True,
                       timeout=1)
    except OSError as refusal:
        return type(refusal), str(refusal)
    raise AssertionError(f'{executable} was launched')


@contextlib.contextmanager
def _gate_opened_off_thread(fake):
    # A POSIX launcher `exec`s so the killed process is python; a Windows
    # `.bat` leaves cmd.exe killed and python its surviving child. The gate
    # opens from a thread because the call may not return to do it.
    finished = threading.Event()

    def release():
        finished.wait(RELEASE_CEILING)
        fake.open_gate()

    watchdog = threading.Thread(target=release, daemon=True)
    watchdog.start()
    try:
        yield
    finally:
        finished.set()
        watchdog.join(RELEASE_CEILING)


def _the_data(client, fake):
    data, failure = _answered(client, fake)
    if data is None:
        raise AssertionError(f'nothing delivered: {failure!r}')
    return data


def _pid_gone(pid, bound=5.0):
    deadline = time.monotonic() + bound
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_a_response_with_no_header_block_is_not_an_answer(tmp):
    # `_parse` is driven directly: `_fake_gh` ends every run with a newline, so
    # no fixture reaches this arm. A whitespace-only line is a blank separator.
    del tmp
    client = _util.load(SKILL / 'gh_client.py', 'gh_client_answers')
    try:
        client._parse('HTTP/2.0 200 OK\nx-ratelimit-remaining: 4999')
    except client.QueryError as failure:
        assert str(failure) == 'no header block in the gh response', failure
    else:
        raise AssertionError('a run with no header block was answered')

    assert client._parse(
        'HTTP/2.0 200 OK\nx-ratelimit-remaining: 4999\n\n{"data": {}}'
    ) == (200, {'x-ratelimit-remaining': '4999'}, '{"data": {}}')
    assert client._parse('HTTP/2.0 200 OK\n\n') == (200, {}, '')
    assert client._parse(
        'HTTP/2.0 200 OK\r\nx-ratelimit-remaining: 4999\r\n\r\n{"data": {}}'
    ) == (200, {'x-ratelimit-remaining': '4999'}, '{"data": {}}')
    assert client._parse(
        'HTTP/2.0 200 OK\nx-ratelimit-remaining: 4999\n \n{"data": {}}'
    ) == (200, {'x-ratelimit-remaining': '4999'}, '{"data": {}}')

    # A re-translated ending carries two `\r`s: a reader that also ends a line
    # at a lone `\r` sees a blank line there and puts headers in the body.
    doubled = 'HTTP/2.0 200 OK\r\r\nx-ratelimit-remaining: 4999\r\r\n\r\r\n'
    doubled += '{"data": {}}'
    assert client._parse(doubled) == (
        200, {'x-ratelimit-remaining': '4999'}, '{"data": {}}'
    )


def test_a_gh_that_cannot_be_launched_is_a_failure(tmp):
    # `DAEDALUS_GH` makes this a real launch failing. Pins the class, the
    # message and `__cause__`, which tells it from the timeout row.
    client, fake = _client(tmp, runs_page([]))
    absent = os.path.join(fake.dir, 'gh-that-was-never-installed')
    refusal_type, message = _launch_refusal(absent)
    failure = _failed(client, fake, env={'DAEDALUS_GH': absent})
    assert isinstance(failure, client.QueryError), failure
    assert str(failure) == f'gh failed: {message}', failure
    assert isinstance(failure.__cause__, refusal_type), failure


def test_a_gh_that_never_answers_is_a_failure_too(tmp):
    # A hung gh raises SubprocessError, not OSError, so the except is a tuple.
    # The hold makes the timeout real; `entered` proves the call reached it.
    client, fake = _client(tmp, runs_page([]), gate=True)
    # `setattr`: the module is executed from a path, so a type checker cannot
    # see its names.
    setattr(client, 'GH_TIMEOUT', 1)
    with _gate_opened_off_thread(fake):
        failure = _failed(client, fake)
    assert fake.entered(), 'the call never reached the hold'
    assert str(failure).startswith('gh failed: '), failure
    assert 'timed out' in str(failure), failure
    assert isinstance(failure.__cause__, subprocess.TimeoutExpired), failure
    if os.name != 'nt':
        # On Windows the error arrives only after the release; here the kill
        # lands first.
        pid = fake.calls()[-1]['pid']
        assert _pid_gone(pid), f'the killed gh still runs: {pid}'
        assert not fake.releases(), 'the timeout drained before it killed'


def test_only_the_launch_becomes_a_failure(tmp):
    # Unwritable variables are a caller bug: TypeError before launch. A wider
    # `try` would report them as a gh failure.
    client = _util.load(SKILL / 'gh_client.py', 'gh_client_answers')
    try:
        client.graphql(client.RUNS_QUERY, {'unwritable': object()})
    except client.QueryError as failure:
        raise AssertionError(
            f'a caller bug was answered as a gh failure: {failure}') from None
    except TypeError:
        return
    raise AssertionError('a variable that cannot be JSON raised nothing')


def test_a_body_that_is_not_json_is_a_failure_naming_the_parse(tmp):
    # A cut-short body quotes the parser's complaint; a complete one is data.
    client, fake = _client(tmp, {
        'status': 200, 'exit': 0, 'headers': {}, 'stderr': '',
        'body': '{"data": {"repository": '})
    failure = _failed(client, fake)
    assert str(failure).startswith('unparseable gh output: '), failure
    assert len(str(failure)) > len('unparseable gh output: '), failure

    fake.write_answers({RUNS_QUERY: {
        'status': 200, 'exit': 0, 'headers': {}, 'stderr': '',
        'body': '{"data": {"repository": null}}'}})
    assert _the_data(client, fake) == {'repository': None}


def test_a_body_that_is_json_but_not_an_object_is_a_failure(tmp):
    # `[]` and `{}` are two different failures: a list is unreadable, an object
    # is read whole and holds no data.
    client, fake = _client(tmp, {'status': 200, 'exit': 0, 'headers': {},
                                 'stderr': '', 'body': 'null'})
    for body in ('[]', '["one"]', '"text"', '7', 'true', 'null'):
        fake.write_answers({RUNS_QUERY: {
            'status': 200, 'exit': 0, 'headers': {}, 'stderr': '',
            'body': body}})
        assert str(_failed(client, fake)) == (
            'the gh response is not a JSON object'), body

    fake.write_answers({RUNS_QUERY: {
        'status': 200, 'exit': 0, 'headers': {}, 'stderr': '',
        'body': '{}'}})
    assert str(_failed(client, fake)).startswith(
        'no data in the gh response: ')

    fake.write_answers({RUNS_QUERY: {
        'status': 200, 'exit': 0, 'headers': {}, 'stderr': '',
        'body': {'data': {}}}})
    assert _the_data(client, fake) == {}


def test_a_body_with_no_data_is_a_failure_quoting_the_server(tmp):
    # The server's `errors[]` text is quoted, cut at 300 characters so a stack
    # trace cannot fill the log. `{}` is data; a non-object `data` is not.
    answer = 'Could not resolve to a Repository with the name o/r.'
    client, fake = _client(tmp, {
        'status': 200, 'exit': 0, 'headers': {}, 'stderr': '',
        'body': {'errors': [{'message': answer}]}})
    failure = _failed(client, fake)
    assert str(failure).startswith('no data in the gh response: '), failure
    assert 'Could not resolve to a Repository' in str(failure), failure

    loud = 'x' * 400
    fake.write_answers({RUNS_QUERY: {
        'status': 200, 'exit': 0, 'headers': {}, 'stderr': '',
        'body': {'errors': [{'message': loud}]}}})
    quoted = str(_failed(client, fake))
    assert len(quoted) == len('no data in the gh response: ') + 300, quoted
    assert loud not in quoted, quoted

    for body in ({'data': []}, {'data': 'text'}):
        fake.write_answers({RUNS_QUERY: {
            'status': 200, 'exit': 0, 'headers': {}, 'stderr': '',
            'body': body}})
        assert str(_failed(client, fake)).startswith(
            'no data in the gh response: '), body
    fake.write_answers({RUNS_QUERY: {
        'status': 200, 'exit': 0, 'headers': {}, 'stderr': '',
        'body': {'data': {}}}})
    assert _the_data(client, fake) == {}


def test_a_suite_with_no_run_is_no_run_and_its_checks_are_still_read(tmp):
    # A verdict published through the Checks API arrives in a suite with no
    # workflow run: no run entry, but its check runs are still read.
    client, fake = _client(tmp, runs_page([]))
    verdict = {'databaseId': 7, 'name': 'gate freshness',
               'status': 'COMPLETED', 'conclusion': 'FAILURE',
               'completedAt': '2026-09-20T10:10:00Z',
               'detailsUrl': 'https://github.com/o/r/runs/7'}
    fake.write_answers({RUNS_QUERY: runs_page([
        suite(7, workflow=None, check_runs=[verdict])])})
    with fake.activate():
        runs, checks = client.ci_state('o', 'r', SHA)
    assert runs == [], runs
    assert [check['name'] for check in checks] == ['gate freshness'], checks

    empty = suite(7, workflow=11, check_runs=[verdict])
    empty['workflowRun'] = {}
    fake.write_answers({RUNS_QUERY: runs_page([empty])})
    with fake.activate():
        runs, checks = client.ci_state('o', 'r', SHA)
    assert runs == [], runs
    assert [check['name'] for check in checks] == ['gate freshness'], checks

    fake.write_answers({RUNS_QUERY: runs_page([
        suite(7, workflow=11, check_runs=[verdict])])})
    with fake.activate():
        runs, checks = client.ci_state('o', 'r', SHA)
    assert [run['id'] for run in runs] == [7], runs
    assert [check['name'] for check in checks] == ['gate freshness'], checks


def test_a_run_whose_jobs_have_not_started_is_the_first_one_outstanding(
        tmp):
    # A run reads as its first uncompleted suite in API order; the reversed
    # pair pins that.
    client, fake = _client(tmp, runs_page([]))
    for states, expected in ((('QUEUED', 'IN_PROGRESS'), 'queued'),
                             (('IN_PROGRESS', 'QUEUED'), 'in_progress')):
        fake.write_answers({RUNS_QUERY: runs_page([
            suite(1, workflow=11, status=states[0], conclusion=None),
            suite(1, workflow=11, status=states[1], conclusion=None)])})
        with fake.activate():
            runs, _ = client.ci_state('o', 'r', SHA)
        assert [run['status'] for run in runs] == [expected], (
            states, runs)


def test_a_refusal_naming_no_instant_is_the_plain_minute(tmp):
    # A pause with no instant becomes the default backoff exactly; the floor
    # and ceiling clamp either side.
    client = _util.load(SKILL / 'gh_client.py', 'gh_client_answers')
    watcher = client.Watcher('ci_wait')
    anonymous = client.RateLimited('gh: API rate limit exceeded', None)
    assert watcher._wait_seconds(anonymous, now=FROZEN) == (
        client.DEFAULT_BACKOFF)
    assert watcher._wait_seconds(anonymous, now=FROZEN) == 60.0

    for resume_at, expected in ((FROZEN + 3600, 3600.0),
                                (FROZEN - 30, client.MIN_BACKOFF),
                                (FROZEN + 10 ** 9, client.MAX_BACKOFF)):
        refusal = client.RateLimited('gh: API rate limit exceeded',
                                     resume_at)
        assert watcher._wait_seconds(refusal, now=FROZEN) == expected, (
            resume_at)
