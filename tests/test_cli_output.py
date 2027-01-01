#!/usr/bin/env python3
"""Suite for daedalus_cli: what the result printer shows, run as a
subprocess."""
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _cli_helpers import BRIDGE_ENV, CLI, TOK, cli_env  # noqa: E402


def run_python(code, env, timeout=60):
    return subprocess.run([sys.executable, '-c', code], cwd=str(_util.ROOT),
                          env=env, capture_output=True, text=True,
                          encoding='utf-8', timeout=timeout)


def test_result_printer_labels_eval_world_as_a_channel(tmp):
    del tmp
    code = (
        'from daedalus_cli.output import print_result\n'
        'base = {"id":"channel", "result":4, "error":None, "ts":1, '
        '"token":"tok"}\n'
        'print_result({**base, "world":"cdp"})\n'
        'print_result({**base, "world":"page-main"})\n'
        'print_result({**base, "world":"page:example.com"})\n'
        'print_result({**base, "world":"module-main"})\n'
        # As JSON carries an undefined value: no `result` at all.
        'del base["result"]\n'
        'print_result(base)\n'
        'print_result({**base, "note":"the number NaN"})\n'
        'print_result({**base, "error":"boom"})\n')
    result = run_python(code, cli_env())
    assert result.returncode == 1, (
        result.returncode, result.stdout, result.stderr)
    assert '(undefined)' in result.stdout, result.stdout
    assert '(the number NaN)' in result.stdout, result.stdout
    assert 'ERROR: boom' in result.stderr, result.stderr
    assert 'Missing fields' not in result.stderr, result.stderr
    assert '@channel=cdp' in result.stdout, result.stdout
    assert '@channel=page-main' in result.stdout, result.stdout
    assert '@channel=page:example.com' in result.stdout, result.stdout
    assert '@channel=module-main' in result.stdout, result.stdout
    assert '[privileged]' not in result.stdout, result.stdout
    assert '[untrusted]' not in result.stdout, result.stdout


def test_the_printer_survives_a_console_that_cannot_encode_it(tmp):
    # Windows consoles default to cp1252, where `print` raises
    # UnicodeEncodeError. Markers fall back to ASCII; caller data such as a tab
    # title is replaced per character. Both are exercised.
    del tmp
    code = (
        'from daedalus_cli.output import print_result\n'
        'print_result({"id":"job7", "result":"caf\\u00e9 \\u4e16\\u754c", '
        '"error":None, "ts":1, "token":"tok", "world":"cdp"})\n')
    # Parent decodes with the child's code page, as a real console does.
    result = subprocess.run(
        [sys.executable, '-c', code], cwd=str(_util.ROOT),
        env=cli_env(PYTHONIOENCODING='cp1252'), capture_output=True,
        text=True, encoding='cp1252', timeout=60)
    assert result.returncode == 0, (
        result.returncode, result.stdout, result.stderr)
    assert 'UnicodeEncodeError' not in result.stderr, result.stderr
    assert '<- job7' in result.stdout, result.stdout
    assert '@channel=cdp' in result.stdout, result.stdout


def test_the_entry_point_leaves_an_explicit_encoding_alone(tmp):
    # Raw bytes: decoding with the encoding under test would pass either way.
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        _util.post_json(base + '/sync-tabs', {'token': TOK, 'tabs': [
            {'tabId': '11', 'url': 'https://example.com/a',
             'title': 'caf\u00e9'}]})
        result = subprocess.run(
            CLI + ['tabs'], cwd=str(_util.ROOT),
            env=cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK,
                        PYTHONIOENCODING='cp1252'),
            capture_output=True, timeout=60)
        assert result.returncode == 0, (result.returncode, result.stderr)
        assert b'caf\xe9' in result.stdout, result.stdout
        assert b'caf\xc3\xa9' not in result.stdout, result.stdout
