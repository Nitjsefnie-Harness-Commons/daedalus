#!/usr/bin/env python3
"""The content commands' refusals and payloads, run as CLI subprocesses."""
import base64
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _drain  # noqa: E402
import _util  # noqa: E402
from _cli_helpers import (BRIDGE_ENV, CLI, NAME, TOK,  # noqa: E402
                          cli_env, run_cli)
from _queueread import queued_command  # noqa: E402


def run_python(code, env, timeout=60):
    return subprocess.run([sys.executable, '-c', code], cwd=str(_util.ROOT),
                          env=env, capture_output=True, text=True,
                          encoding='utf-8', timeout=timeout)


def _queued_extension_command(base, docroot, argv, what):
    # Started, not run: no extension posts a result, and the queued command is
    # decided before the wait begins.
    proc = subprocess.Popen(
        CLI + argv, cwd=str(_util.ROOT),
        env=cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        encoding='utf-8')
    try:
        qdir = Path(docroot) / 'commands' / f'{NAME}_extension'
        return queued_command(qdir, what)
    finally:
        _drain.kill_and_drain(proc)


def test_uploads_delete_refuses_a_filename_without_an_id(tmp):
    # Naming one file must not become deleting the token's whole namespace.
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        status, _ = _util.post_json(base + '/upload', {
            'token': TOK, 'id': 'alpha', 'filename': 'one.txt',
            'data': base64.b64encode(b'keep me').decode()})
        assert status == 200, status
        r = run_cli(['uploads', '--delete', '--filename', 'one.txt'],
                    cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK))
        assert r.returncode != 0, (r.returncode, r.stdout)
        assert '--id' in r.stderr, r.stderr
        assert (Path(docroot) / 'uploads' / NAME / 'alpha'
                '/one.txt').is_file()


def test_set_permanent_refuses_a_value_it_cannot_read(tmp):
    # A misspelling must not read as false and clear the flag; the refusal must
    # precede the send.
    missing = Path(tmp) / 'not-here.js'
    cases = (
        (['set-permanent', 'critical-fix', 'ture'], 'ture'),
        (['unblock-requests', '--rule-id', '0'], 'positive'),
        (['store-hotfix', 'typo', '--file', str(missing)],
         'File not found'),
        (['store-hotfix', 'legacy', 'console.log(1)'], None),
    )
    for index, (argv, needle) in enumerate(cases):
        case = Path(tmp) / str(index)
        with _util.bridge(case, env=BRIDGE_ENV) as (base, docroot):
            r = run_cli(argv,
                        cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK))
            assert r.returncode != 0, (r.returncode, r.stdout)
            if needle is not None:
                assert needle in r.stderr, r.stderr
            queue = Path(docroot) / 'commands' / f'{NAME}_extension'
            queued = sorted(queue.glob('*.json')) if queue.is_dir() else []
            assert queued == [], queued


def test_set_permanent_reads_every_documented_spelling(tmp):
    del tmp
    code = ('from daedalus_cli.commands_content import '
            '_boolean_argument as b\n'
            'print([b(v) for v in ("true", "1", "yes", "y", "on", "TRUE")])\n'
            'print([b(v) for v in ("false", "0", "no", "n", "off", "OFF")])\n')
    r = run_python(code, cli_env())
    assert r.returncode == 0, (r.returncode, r.stderr)
    lines = r.stdout.strip().splitlines()
    assert lines[0] == str([True] * 6), lines
    assert lines[1] == str([False] * 6), lines


def test_store_hotfix_sends_a_code_value_verbatim(tmp):
    # `--code` is source even when the string names an existing file.
    decoy = Path(tmp) / 'decoy.js'
    decoy.write_text('/* FROM THE FILE */\n', encoding='utf-8')
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        queued = _queued_extension_command(
            base, docroot,
            ['store-hotfix', 'ambiguous', '--code', str(decoy)],
            'the store-hotfix command')
    assert queued['code'] == str(decoy), queued
    assert queued['fixId'] == 'ambiguous', queued
