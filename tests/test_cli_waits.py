#!/usr/bin/env python3
"""Suite for daedalus_cli command waits."""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _drain  # noqa: E402
import _util  # noqa: E402
from _cli_helpers import cli_env  # noqa: E402
from _cmdqueue import clear_command_queue  # noqa: E402
from _frontend import (  # noqa: E402
    TruncatingFrontEndHandler, truncating_front_end)
from _queueread import queued_command  # noqa: E402

CLI = [sys.executable, '-c', 'from daedalus_cli.cli import main; main()']

# The marker is whichever glyph the console can encode.
IN_MARKS = ('←', '<-')
TOK = 'clitok'
BRIDGE_ENV = {'DAEDALUS_TOKEN': TOK, 'DAEDALUS_TOKEN_OVERRIDE': ''}


def _run(argv, env):
    return subprocess.run(argv, cwd=str(_util.ROOT), env=env,
                          capture_output=True, text=True, encoding='utf-8',
                          timeout=60)


def run_cli(args, env):
    return _run(CLI + args, env)


def run_python(code, env):
    return _run([sys.executable, '-c', code], env)


def _answer_ext(base, docroot, argv, env, result):
    qdir = Path(docroot) / 'commands' / f'{TOK}_extension'
    survivors = clear_command_queue(qdir)
    proc = subprocess.Popen(
        CLI + argv, cwd=str(_util.ROOT), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding='utf-8')
    try:
        queued = queued_command(
            qdir, f'the command {argv[0]} enqueues', exclude=survivors)
        status, _ = _util.post_json(base + '/result', {
            'token': TOK, 'tabId': 'extension', 'id': queued['id'],
            'result': result, 'error': None, 'ts': 1,
            '_did': queued['_did']})
        assert status == 200, status
        out, err = proc.communicate(timeout=60)
    finally:
        _drain.kill_and_drain(proc)
    return proc.returncode, out, err, queued


def test_store_hotfix_sends_permanent_only_when_it_was_asked_for(tmp):
    # The extension keeps a stored fix's flag only when the command has no
    # `permanent` field at all, and argparse always makes a bool.
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        env = cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK)
        stored = {'stored': 'fx', 'total': 1, 'permanent': True}
        code, out, err, queued = _answer_ext(
            base, docroot, ['store-hotfix', 'fx', '--code', '1'], env,
            stored)
        assert code == 0, (code, out, err)
        assert queued['type'] == 'store-hotfix', queued
        assert queued['fixId'] == 'fx' and queued['code'] == '1', queued
        assert 'permanent' not in queued, queued
        assert '[PERM]' in out, out
        code, out, err, queued = _answer_ext(
            base, docroot,
            ['store-hotfix', 'fx', '--code', '1', '--permanent'], env,
            stored)
        assert code == 0, (code, out, err)
        assert queued.get('permanent') is True, queued


def _answer_eval(base, docroot, argv, env, tab, result):
    # Nothing drains this queue, so an earlier case's entry may remain.
    qdir = Path(docroot) / 'commands' / f'{TOK}_{tab}'
    survivors = clear_command_queue(qdir)
    proc = subprocess.Popen(
        CLI + argv, cwd=str(_util.ROOT), env=env,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding='utf-8')
    try:
        queued = queued_command(
            qdir, 'the enqueued command file', exclude=survivors)
        status, _ = _util.post_json(base + '/result', {
            'token': TOK, 'tabId': tab, 'id': queued['id'],
            'result': result, 'error': None, 'ts': 1,
            'world': 'page:cdp', '_did': queued['_did']})
        assert status == 200, status
        out, err = proc.communicate(timeout=60)
    finally:
        _drain.kill_and_drain(proc)
    return proc.returncode, out, err


def test_a_zero_timeout_on_exec_and_put_reads_as_the_default(tmp):
    # A 0 handed straight to the waiter would report `Timeout (0s)` for a
    # command the browser still runs, and a retry would run it twice.
    source = Path(tmp) / 'job.js'
    source.write_text('document.title', encoding='utf-8')
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        env = cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK,
                      DAEDALUS_ID='tab0')
        cases = (
            ['exec', 'job0', 'document.title', '-t', '0'],
            ['put', 'job1', str(source), '--timeout', '0'],
        )
        for argv in cases:
            code, out, err = _answer_eval(
                base, docroot, argv, env, 'tab0', 'Zero Title')
            assert code == 0, (argv, code, out, err)
            assert 'Timeout' not in err, (argv, err)
            assert any(f'{m} {argv[1]}' in out for m in IN_MARKS), (argv, out)
            assert 'Zero Title' in out, (argv, out)


_RECORD_WAITER_TIMEOUTS = """
import argparse, json, sys
from daedalus_cli import commands_eval
handed = []
commands_eval.send_and_wait = (
    lambda cmd_id, code, target_tab, wait, timeout:
    handed.append([cmd_id, timeout]))
for timeout in (0, 7):
    commands_eval.do_exec(argparse.Namespace(
        id='ex', code='1', broadcast=True, no_result=False,
        timeout=timeout))
    commands_eval.do_put(argparse.Namespace(
        id='pt', file=sys.argv[1], broadcast=True, no_result=False,
        timeout=timeout))
print(json.dumps(handed))
"""


def test_exec_and_put_hand_the_waiter_exactly_fifteen_seconds_for_zero(
        tmp):
    # The bridge test above cannot tell 15 from another fallback. The child
    # runs from the repository root so the package is this tree's.
    source = Path(tmp) / 'job.js'
    source.write_text('document.title', encoding='utf-8')
    run = _run([sys.executable, '-c', _RECORD_WAITER_TIMEOUTS, str(source)],
               cli_env(DAEDALUS_TOKEN=TOK))
    assert run.returncode == 0, (run.returncode, run.stdout, run.stderr)
    handed = json.loads(run.stdout.strip().splitlines()[-1])
    assert handed == [['ex', 15], ['pt', 15], ['ex', 7], ['pt', 7]], handed


def test_an_extension_command_with_no_result_times_out_exiting_nonzero(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        env = cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK)
        unanswered = run_cli(['ext-reload'], env)
    assert unanswered.returncode != 0, (
        unanswered.returncode, unanswered.stdout, unanswered.stderr)
    assert 'Timeout' in unanswered.stderr, unanswered.stderr


BAD_GATEWAY = b'<html>502 Bad Gateway</html>'
CUT_OFF = 'Connection failed: IncompleteRead(5 bytes read, 35 more expected)'
# Rows: a front end's fault, and what a wait meeting only that fault reports.
FAULTS = ((200, None, CUT_OFF), (502, None, CUT_OFF),
          (502, BAD_GATEWAY, f'HTTP 502: {BAD_GATEWAY.decode()}'),
          (200, b'[]',
           'Connection failed: the answer is JSON but not an object'),
          (200, b'[' * 200000 + b']' * 200000,
           'Connection failed: the answer nests too deep to decode'))


def test_the_result_wait_outlives_a_failed_peek(tmp):
    # The command is already queued, so the browser runs it whatever the wait
    # reports; the PUT is not idempotent and is never retried.
    del tmp
    for status, body, _ in FAULTS:
        with truncating_front_end(
                truncate=2, status=status, body=body) as base:
            env = cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK,
                          DAEDALUS_ID='tab4')
            r = run_cli(['exec', 'job4', 'document.title', '-t', '10'], env)
            seen = list(TruncatingFrontEndHandler.seen)
        shape = (status, body and body[:40])
        assert r.returncode == 0, (shape, r.returncode, r.stderr[-300:])
        assert 'Traceback' not in r.stderr, (shape, r.stderr[-300:])
        assert 'Survived' in r.stdout, (shape, r.stdout)
        puts = [path for verb, path in seen if verb == 'PUT']
        assert puts == ['/command'], seen
        peeks = [path for verb, path in seen
                 if verb == 'GET' and 'consume=1' not in path]
        assert peeks == ['/result?tab=tab4&delivery=d1'] * 3, seen


_WAIT_HARNESS = (
    'import inspect\nfrom daedalus_cli import transport\n'
    'class _Clock:\n'
    '    def __init__(self):\n'
    '        self.now, self.sleeps = 1000.0, []\n'
    '    def monotonic(self):\n'
    '        return self.now\n'
    '    def sleep(self, seconds):\n'
    '        self.sleeps.append(seconds)\n'
    '        self.now += seconds\n'
    'transport.time = _Clock()\n'
    'calls = []\n'
    'def fake_api(method, path, body=None, timeout=None, headers=None):\n'
    '    calls.append(path)\n'
    '    if "consume=1" in path:\n'
    '        return {"consumed": True, "resultGeneration": "g1"}\n'
    '    return {"id": "c1", "deliveryId": "d1", "resultGeneration": "g1",\n'
    '            "result": 7, "error": None}\n'
    'transport._request = fake_api\n'
    'res = transport.wait_for_result("c1", "extension", "d1", 2)\n'
    'sig = inspect.signature(transport.wait_for_result)\n'
    'print("SLEEPS", transport.time.sleeps)\n'
    'print("INTERVAL", sig.parameters["interval"].default)\n'
    'print("POLLS", len(calls))\n'
    'print("RESULT", res if res is None else res["result"])\n')


def _wait_harness_output(stdout):
    out = dict(  # ''.split(' ', 1) is ['']: a spaceless line must not parse
        line.split(' ', 1) for line in stdout.splitlines() if ' ' in line)
    return (json.loads(out['SLEEPS']), int(out['POLLS']), out['RESULT'],
            float(out['INTERVAL']))


def test_the_result_wait_records_the_ramp_opening_below_the_interval(tmp):
    # The virtual clock records the sleeps the loop requests. The interval
    # default is read off the signature so a flat-interval default goes red.
    del tmp
    r = run_python(_WAIT_HARNESS, cli_env(DAEDALUS_TOKEN=TOK))
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    sleeps, polls, result, interval = _wait_harness_output(r.stdout)
    assert result == '7', r.stdout
    assert polls == 2, r.stdout
    assert sleeps == [0.02], r.stdout
    # The polls assertion above keeps this index safe.
    assert sleeps[0] < interval, r.stdout


def test_the_result_wait_reports_an_unknown_outcome_after_failed_peeks(tmp):
    del tmp
    for status, body, failure in FAULTS:
        with truncating_front_end(
                truncate=None, status=status, body=body) as base:
            env = cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK,
                          DAEDALUS_ID='tab4')
            r = run_cli(['exec', 'job4', 'document.title', '-t', '1'], env)
            seen = list(TruncatingFrontEndHandler.seen)
        assert (r.returncode, r.stderr) == (1, (
            'Timeout (1s), outcome unknown: a result request failed '
            f'({failure}). The command was sent and may have run; check its '
            'effect before retrying.\n')), r
        puts = [path for verb, path in seen if verb == 'PUT']
        assert puts == ['/command'], seen


def test_a_truncated_answer_is_a_connection_failure_not_a_traceback(tmp):
    del tmp
    with truncating_front_end(truncate=None) as base:
        outcomes = _every_api_entry(base)
    _assert_connection_failed(outcomes, 'IncompleteRead')


def _every_api_entry(base):
    env = cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK)
    return {
        'api': run_cli(['tabs'], env),
        'api_delete': run_cli(['uploads', '--delete', '--id', 'x'], env),
        'api_raw': run_python(
            'from daedalus_cli.transport import api_raw\n'
            'api_raw("GET", "/screenshot?path=x")\n', env),
    }


def _assert_connection_failed(outcomes, cause):
    for name, r in outcomes.items():
        assert r.returncode != 0, (name, r.returncode, r.stdout)
        assert 'Traceback' not in r.stderr, (name, r.stderr)
        assert 'Connection failed' in r.stderr, (name, r.stderr)
        assert cause in r.stderr, (name, r.stderr)


def test_a_truncated_error_answer_is_a_connection_failure(tmp):
    del tmp
    with truncating_front_end(truncate=None, status=502) as base:
        outcomes = _every_api_entry(base)
    _assert_connection_failed(outcomes, 'IncompleteRead')


def test_a_complete_error_answer_is_still_reported_by_status(tmp):
    del tmp
    body = b'{"error": "bad gateway"}'
    with truncating_front_end(truncate=None, status=502, body=body) as base:
        outcomes = _every_api_entry(base)
    for name, r in outcomes.items():
        assert (r.returncode, r.stdout, r.stderr) == (
            1, '', "HTTP 502: {'error': 'bad gateway'}\n"), (name, r)


def test_a_refused_connect_is_reported_by_its_reason_alone(tmp):
    # URLError is an OSError: swapping the clauses reports the whole `<urlopen
    # error ...>` wrapper instead of its `.reason`.
    del tmp
    port = _util.free_port()  # nothing listens here
    env = cli_env(DAEDALUS_URL=f'http://127.0.0.1:{port}',
                  DAEDALUS_TOKEN=TOK)
    r = run_cli(['tabs'], env)
    assert r.returncode != 0, (r.returncode, r.stdout)
    assert 'Traceback' not in r.stderr, r.stderr
    assert 'Connection failed: ' in r.stderr, r.stderr
    assert 'urlopen error' not in r.stderr, r.stderr


WAIT_FAILURES = 3
WAIT_TIMEOUT = 30
WAIT_RESULT = {'id': 'c', 'deliveryId': 'd', 'resultGeneration': 7,
               'result': 'x'}

_RAISING_OPEN = """
import builtins, json, sys, urllib.error
from daedalus_cli import transport
family, where, entry = sys.argv[1:4]
exc = getattr(builtins, family)
attempts = []
peeks = 0
consumes = 0
FAILURES = %(failures)d
TIMEOUT = %(timeout)d
RESULT = %(result)s
CONSUMED = {'consumed': True,
            'resultGeneration': RESULT['resultGeneration']}
REFUSED = {'consumed': False,
           'resultGeneration': RESULT['resultGeneration']}


class Response:
    def __init__(self, body=None):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self):
        if self.body is None:
            raise exc(f'{family} from {where}')
        return self.body

    def close(self):
        pass


def open_url(req, timeout=None):
    global peeks, consumes
    attempts.append(req.full_url)
    if 'consume=1' in req.full_url:
        expected = f"expected={RESULT['resultGeneration']}"
        if expected not in req.full_url:
            raise AssertionError(f'unexpected consume: {req.full_url}')
        consumes += 1
        if consumes == 1:
            return Response(json.dumps(REFUSED).encode())
        return Response(json.dumps(CONSUMED).encode())
    peeks += 1
    if peeks > FAILURES:
        return Response(json.dumps(RESULT).encode())
    if where == 'open':
        raise exc(f'{family} from open')
    if where == 'error':
        raise urllib.error.HTTPError(
            req.full_url, 502, 'Bad Gateway', None, Response())
    return Response()


transport._open = open_url
if entry == 'wait':
    out = transport.wait_for_result('c', 't', 'd', TIMEOUT, interval=0)
    print('WAIT', json.dumps({'out': out, 'attempts': len(attempts)}))
else:
    transport.api('GET', '/tabs')
"""

# A literal % in the template breaks this interpolation at import time.
_RAISING_OPEN %= {
    'failures': WAIT_FAILURES,
    'timeout': WAIT_TIMEOUT,
    'result': repr(WAIT_RESULT),
}


def _check_transport_family(family):
    # The wait pin is causal, not a wall clock: WAIT_TIMEOUT is too long for
    # scheduler stalls to expire it. The stub answers a consume only when its
    # URL names the peeked generation.
    env = cli_env(DAEDALUS_TOKEN=TOK)
    for where in ('open', 'read', 'error'):
        r = _run([sys.executable, '-c', _RAISING_OPEN, family, where,
                  'api'], env)
        assert r.returncode != 0, (where, r.returncode, r.stdout)
        assert 'Traceback' not in r.stderr, (where, r.stderr)
        assert f'Connection failed: {family} from {where}' in r.stderr, (
            where, r.stderr)
        r = _run([sys.executable, '-c', _RAISING_OPEN, family, where,
                  'wait'], env)
        assert r.returncode == 0, (where, r.returncode, r.stderr)
        assert 'Traceback' not in r.stderr, (where, r.stderr)
        verdict, payload = r.stdout.strip().split(' ', 1)
        assert verdict == 'WAIT', (where, r.stdout)
        report = json.loads(payload)
        assert report['out'] == WAIT_RESULT, (where, r.stdout)
        assert report['attempts'] == WAIT_FAILURES + 4, (where, r.stdout)


def test_a_connection_reset_is_a_connection_failure_on_every_entry(tmp):
    del tmp
    _check_transport_family('ConnectionResetError')


def test_a_timeout_is_a_connection_failure_on_every_entry(tmp):
    del tmp
    _check_transport_family('TimeoutError')


def test_a_bare_oserror_is_a_connection_failure_on_every_entry(tmp):
    del tmp
    _check_transport_family('OSError')


def test_a_stalled_poll_cannot_outlast_the_requested_timeout(tmp):
    del tmp
    code = (
        'import time\n'
        'from daedalus_cli import transport\n'
        'seen = []\n'
        'def fake_api(method, path, body=None, timeout=None, headers=None):\n'
        '    seen.append(timeout)\n'
        '    time.sleep(0.3)\n'
        '    return {"pending": True}\n'
        'transport._request = fake_api\n'
        'start = time.monotonic()\n'
        'res = transport.wait_for_result("c1", "extension", "d1", 0.5)\n'
        'print("ELAPSED", round(time.monotonic() - start, 3))\n'
        'print("RESULT", res)\n'
        'print("FIRST_TIMEOUT", seen[0] if seen else None)\n')
    r = run_python(code, cli_env(DAEDALUS_TOKEN=TOK))
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    fields = dict(
        line.split(' ', 1) for line in r.stdout.splitlines() if ' ' in line)
    assert fields['RESULT'] == 'None', r.stdout
    # Either no poll started (deadline passed first) or one started with the
    # remaining budget; never a timeout larger than the wait.
    if fields['FIRST_TIMEOUT'] != 'None':
        first = float(fields['FIRST_TIMEOUT'])
        assert 0 < first <= 0.5, r.stdout
    # Generous ceiling: it asserts no 30-second poll, not scheduler precision.
    assert float(fields['ELAPSED']) < 3.0, r.stdout
