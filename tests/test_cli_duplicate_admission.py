#!/usr/bin/env python3
"""What a retried command id admits, against a real bridge no extension
drains."""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _drain  # noqa: E402
import _util  # noqa: E402
from _cli_helpers import CLI, cli_env, run_cli  # noqa: E402

# The marker is whichever glyph the console can encode, so only that a marker
# precedes the id is pinned (see tests/test_cli_output.py).
IN_MARKS = ('←', '<-')
TOK = 'clitok'
NAME = _util.token_name(TOK)
BRIDGE_ENV = {'DAEDALUS_TOKEN': TOK, 'DAEDALUS_TOKEN_OVERRIDE': ''}


def test_a_retried_exec_announces_and_reuses_the_live_delivery(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        env = cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK)
        argv = ['exec', '-b', 'same-id', 'document.title', '-t', '1']
        first = run_cli(argv, env)
        assert first.returncode == 1, (
            first.returncode, first.stdout, first.stderr)
        assert 'Timeout (1s)' in first.stderr, first.stderr
        assert 'already queued' not in first.stdout, first.stdout
        qdir = Path(docroot) / 'commands' / NAME
        published = sorted(qdir.glob('*.json'))
        assert len(published) == 1, published
        first_did = json.loads(
            published[0].read_text(encoding='utf-8'))['_did']

        second = run_cli(argv, env)
        assert second.returncode == 1, (
            second.returncode, second.stdout, second.stderr)
        assert 'Timeout (1s)' in second.stderr, second.stderr
        assert 'already queued' in second.stdout, second.stdout
        published = sorted(qdir.glob('*.json'))
        assert len(published) == 1, published
        assert json.loads(
            published[0].read_text(encoding='utf-8'))['_did'] == first_did

        waiter = subprocess.Popen(
            CLI + ['exec', '-b', 'same-id', 'document.title', '-t', '20'],
            cwd=str(_util.ROOT), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf-8')
        try:
            status, _ = _util.post_json(base + '/result', {
                'token': TOK, 'id': 'same-id', 'result': 'Hello Title',
                'error': None, 'ts': 1, '_did': first_did})
            assert status == 200, status
            out, err = waiter.communicate(timeout=30)
        finally:
            _drain.kill_and_drain(waiter)
        assert waiter.returncode == 0, (waiter.returncode, out, err)
        assert any(f'{m} same-id' in out for m in IN_MARKS), out
        assert 'already queued' in out, out
        assert 'Hello Title' in out, out


def test_a_no_wait_retry_names_what_it_did_not_wait_on(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        env = cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK)
        argv = ['exec', '-b', 'same-id', 'document.title', '--no-result']
        first = run_cli(argv, env)
        assert first.returncode == 0, (
            first.returncode, first.stdout, first.stderr)
        assert 'already queued' not in first.stdout, first.stdout
        qdir = Path(docroot) / 'commands' / NAME
        published = sorted(qdir.glob('*.json'))
        assert len(published) == 1, published

        second = run_cli(argv, env)
        assert second.returncode == 0, (
            second.returncode, second.stdout, second.stderr)
        assert 'already queued' in second.stdout, second.stdout
        assert 'not waiting' in second.stdout, second.stdout
        assert 'waiting on that delivery' not in second.stdout, second.stdout
