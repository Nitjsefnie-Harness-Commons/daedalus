#!/usr/bin/env python3
"""Suite for daedalus_cli: how the command resolves its configuration, run as a
subprocess."""
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _cli_helpers import cli_env, run_cli  # noqa: E402

sys.path.insert(0, str(_util.ROOT))
from daedalus_cli import __version__  # noqa: E402


def run_python(code, env, timeout=60):
    return subprocess.run([sys.executable, '-c', code], cwd=str(_util.ROOT),
                          env=env, capture_output=True, text=True,
                          encoding='utf-8', timeout=timeout)


def test_version_flag(tmp):
    r = run_cli(['--version'], cli_env())
    assert r.returncode == 0, (r.returncode, r.stderr)
    assert r.stdout.strip() == f'daedalus {__version__}', r.stdout


def test_help_exits_zero(tmp):
    r = run_cli(['--help'], cli_env())
    assert r.returncode == 0, (r.returncode, r.stderr)
    assert 'usage' in r.stdout.lower()


def test_url_default_and_override(tmp):
    code = 'from daedalus_cli.transport import URL; print(URL)'
    r = run_python(code, env := cli_env())
    assert r.returncode == 0, r.stderr
    assert urlsplit(r.stdout.strip()).port != 8081, 'harness default'
    del env['DAEDALUS_URL']
    r = run_python(code, env)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == 'http://127.0.0.1:8081', r.stdout
    r = run_python(code, cli_env(DAEDALUS_URL='http://127.0.0.1:9999/x'))
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == 'http://127.0.0.1:9999/x', r.stdout


def test_imports_cleanly_without_settings_module(tmp):
    # A public install has no `_settings` module; the env-var fallback must be
    # the whole configuration path and must import cleanly.
    code = ('import importlib.util, sys\n'
            'if importlib.util.find_spec("_settings") is not None:\n'
            '    sys.exit("ambient _settings present")\n'
            'import daedalus_cli.cli\n'
            'print("clean-import-ok")\n')
    r = run_python(code, cli_env())
    if r.returncode != 0 and 'ambient _settings' in r.stderr:
        _util.skip('an ambient _settings module is installed here')
    assert r.returncode == 0, (r.returncode, r.stderr)
    assert 'clean-import-ok' in r.stdout


def test_prefixed_token_and_tab_precede_legacy_environment(tmp):
    from unittest.mock import patch
    transport = _util.load(_util.ROOT / 'daedalus_cli/transport.py')
    del tmp
    for primary, legacy, want in (
            ('new', 'old', 'new'), (None, 'old', 'old'), ('', 'old', 'old'),
            ('new', None, 'new'), (None, None, '')):
        env = {'DAEDALUS_TOKEN': 'durable'}
        for name, value in (('DAEDALUS_TOKEN_OVERRIDE', primary),
                            ('DAEDALUS_ID', primary), ('TOKEN', legacy),
                            ('ID', legacy)):
            tag = 't-' if 'TOKEN' in name else 'i-'
            if value is not None: env[name] = (tag + value) if value else ''
        with patch.dict(os.environ, env, clear=True):
            assert transport.token() == ('t-' + want if want else 'durable')
            assert transport.tab() == ('i-' + want if want else '')


def test_only_stdout_pipe_errors_are_quiet(tmp):
    # Windows reports a closed pipe as EINVAL, even on a buffered flush.
    setup = """
import errno, sys
from unittest.mock import patch
from daedalus_cli import cli
sys.argv = ['daedalus', 'tabs']
def fail(*args):
    raise OSError(errno.EINVAL, 'command failure')
"""
    # argparse prints the help itself, and keeps an error of its write.
    for method, arg in (('write', 'tabs'), ('flush', 'tabs'),
                        ('write', '--help'), ('flush', '--help')):
        code = setup + f"""
sys.argv = ['daedalus', '{arg}']
cli.DISPATCH['tabs'] = lambda args: print('data')
with patch.object(sys.stdout, '{method}', fail):
    cli.main()
"""
        r = run_python(code, cli_env())
        assert (r.returncode, r.stderr) == (1, ''), (method, r)
        if (method, arg) == ('write', '--help'):
            continue
        # The same error from a stdout that is a file is reported.
        with open(Path(tmp) / method, 'wb') as sink:
            r = subprocess.run(
                [sys.executable, '-c', code], env=cli_env(), cwd=_util.ROOT,
                stdout=sink, stderr=subprocess.PIPE)
        assert r.returncode == 1 and b'command failure' in r.stderr, r
    code = setup + "cli.DISPATCH['tabs'] = fail\ncli.main()"
    r = run_python(code, cli_env())
    assert r.returncode == 1 and 'command failure' in r.stderr, r
