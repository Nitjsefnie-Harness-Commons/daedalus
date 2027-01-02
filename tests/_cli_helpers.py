"""Running the real CLI against a fixture bridge, and answering what it
sent."""
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _drain  # noqa: E402
import _util  # noqa: E402
from _cmdqueue import clear_command_queue, wait_for_command  # noqa: E402

CLI = [sys.executable, '-c', 'from daedalus_cli.cli import main; main()']

TOK = 'clitok'
NAME = _util.token_name(TOK)
BRIDGE_ENV = {'DAEDALUS_TOKEN': TOK, 'DAEDALUS_TOKEN_OVERRIDE': ''}


def cli_env(**overrides):
    env = {name: value for name, value in os.environ.items()
           if not name.startswith('DAEDALUS_')}
    # PYTHONIOENCODING goes too so the CLI applies its own rule for a piped
    # stream.
    for k in ('TOKEN', 'ID', 'PYTHONIOENCODING'):
        env.pop(k, None)
    env['PYTHONDONTWRITEBYTECODE'] = '1'
    if 'DAEDALUS_URL' not in overrides:
        env['DAEDALUS_URL'] = f'http://127.0.0.1:{_util.free_port()}'
    env.update(overrides)
    return env


def run_cli(args, env, timeout=60):
    return subprocess.run(CLI + args, cwd=str(_util.ROOT), env=env,
                          capture_output=True, text=True, encoding='utf-8',
                          timeout=timeout)


def _answer_one_ext_command(base, docroot, argv, result, env):
    """Run one subcommand and answer the command it enqueues.

    Returns (returncode, stdout, stderr, the payload the bridge received); the
    payload pins the `type` and fields the extension reads. """
    # No extension drains this queue, so earlier commands may remain: exclude
    # them so the file waited for is this case's own.
    qdir = Path(docroot) / 'commands' / f'{NAME}_extension'
    ignored_names = clear_command_queue(qdir)
    proc = subprocess.Popen(
        CLI + argv, cwd=str(_util.ROOT), env=env, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, text=True, encoding='utf-8')
    try:
        queued = wait_for_command(qdir, 15, ignored_names=ignored_names)
        if queued is None:
            raise AssertionError(
                f'timed out waiting for the command {argv[0]} enqueues')
        status, _ = _util.post_json(base + '/result', {
            'token': TOK, 'tabId': 'extension', 'id': queued['id'],
            'result': result, 'error': None, 'ts': 1, '_did': queued['_did']})
        assert status == 200, (argv, status)
        out, err = proc.communicate(timeout=60)
    finally:
        _drain.kill_and_drain(proc)
    return proc.returncode, out, err, queued
