#!/usr/bin/env python3
"""Suite for daedalus_cli: the media subcommands against a real bridge, run as
a subprocess."""
import base64
import json
import os
import subprocess
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _drain  # noqa: E402
import _util  # noqa: E402
from _cli_helpers import (BRIDGE_ENV, CLI, NAME, TOK,  # noqa: E402
                          cli_env, run_cli)
from _queueread import queued_command  # noqa: E402
from _segments import mint_job, post_segment  # noqa: E402


def test_uploads_list_and_delete(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        _util.post_json(base + '/upload', {
            'token': TOK, 'id': 'up9', 'filename': 'f.txt',
            'data': base64.b64encode(b'data').decode()})
        env = cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK)
        r = run_cli(['uploads'], env)
        assert r.returncode == 0, (r.returncode, r.stderr)
        assert 'up9/f.txt' in r.stdout and '1 files' in r.stdout, r.stdout
        r = run_cli(['uploads', '--delete', '--id', 'up9'], env)
        assert r.returncode == 0 and 'Deleted' in r.stdout, (
            r.returncode, r.stdout)
        assert not (Path(docroot) / 'uploads' / NAME / 'up9').exists()
        r = run_cli(['uploads'], env)
        assert r.returncode == 0 and 'No uploads' in r.stdout, r.stdout


def test_upload_listing_encodes_delimiter_and_unicode_id(tmp):
    upload_id = 'upload&branch#café'
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        status, body = _util.post_json(base + '/upload', {
            'token': TOK,
            'id': upload_id,
            'filename': 'payload.txt',
            'data': base64.b64encode(b'query-safe').decode(),
        })
        assert status == 200, (status, body)
        result = run_cli(
            ['uploads', '--id', upload_id],
            cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK))
        assert result.returncode == 0, (result.returncode, result.stderr)
        wanted = f'{upload_id}/payload.txt'
        assert wanted in result.stdout, (
            repr(wanted), repr(result.stdout))


def test_screenshot_download_encodes_delimiter_and_unicode_id(tmp):
    screenshot_id = 'shot&branch#café'
    output = Path(tmp) / 'captured.png'
    # The bridge log goes into the failure message: this test times out on
    # Windows, and only the log shows whether the bridge saw the request.
    served = []
    with _util.bridge(tmp, output=served, env=BRIDGE_ENV) as (base, docroot):
        env = cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK)
        proc = subprocess.Popen(
            CLI + ['screenshot', '--id', screenshot_id,
                   '--output', str(output), '--timeout', '20'],
            cwd=str(_util.ROOT), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf-8')
        try:
            qdir = Path(docroot) / 'commands' / f'{NAME}_extension'
            command = queued_command(qdir, 'the screenshot command')
            assert command['id'] == screenshot_id, command
            status, body = _util.post_json(base + '/upload', {
                'token': TOK,
                'id': screenshot_id,
                'filename': 'screenshot.png',
                'data': base64.b64encode(b'encoded-screenshot').decode(),
            })
            assert status == 200, (status, body)
            status, body = _util.post_json(base + '/result', {
                'token': TOK,
                'tabId': 'extension',
                'id': screenshot_id,
                'result': {'path': f'{TOK}/{screenshot_id}/screenshot.png',
                           'size': len(b'encoded-screenshot')},
                'error': None,
                'ts': 1,
                '_did': command['_did'],
            })
            assert status == 200, (status, body)
            stdout, stderr = proc.communicate(timeout=30)
        finally:
            _drain.kill_and_drain(proc)
        assert proc.returncode == 0, (
            proc.returncode, repr(stdout), repr(stderr),
            repr(screenshot_id), ''.join(served))
        assert output.read_bytes() == b'encoded-screenshot'


def test_a_screenshot_download_ignores_a_later_capture_under_its_id(tmp):
    # `_ss` is the default screenshot id, so overlapping captures share an
    # upload directory; fetching by id alone returned the newest file.
    output = Path(tmp) / 'captured.png'
    served = []
    with _util.bridge(tmp, output=served, env=BRIDGE_ENV) as (base, docroot):
        env = cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK)
        proc = subprocess.Popen(
            CLI + ['screenshot', '--output', str(output), '--timeout', '20'],
            cwd=str(_util.ROOT), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf-8')
        try:
            qdir = Path(docroot) / 'commands' / f'{NAME}_extension'
            command = queued_command(qdir, 'the screenshot command')
            assert command['id'] == '_ss', command
            for name, payload in (('mine.png', b'this-invocation'),
                                  ('later.png', b'the-next-invocation')):
                status, body = _util.post_json(base + '/upload', {
                    'token': TOK, 'id': '_ss', 'filename': name,
                    'data': base64.b64encode(payload).decode()})
                assert status == 200, (status, body)
            # Stamp mtimes explicitly: two writes can share a timestamp.
            shot_dir = Path(docroot) / 'uploads' / NAME / '_ss'
            os.utime(shot_dir / 'mine.png', (1_700_000_000, 1_700_000_000))
            os.utime(shot_dir / 'later.png', (1_700_000_100, 1_700_000_100))
            status, body = _util.post_json(base + '/result', {
                'token': TOK, 'tabId': 'extension', 'id': '_ss',
                'result': {'path': f'{TOK}/_ss/mine.png',
                           'size': len(b'this-invocation')},
                'error': None, 'ts': 1, '_did': command['_did'],
            })
            assert status == 200, (status, body)
            stdout, stderr = proc.communicate(timeout=30)
        finally:
            _drain.kill_and_drain(proc)
    assert proc.returncode == 0, (
        proc.returncode, repr(stdout), repr(stderr), ''.join(served))
    assert output.read_bytes() == b'this-invocation', output.read_bytes()


def test_a_missing_stored_screenshot_names_what_the_bridge_said(tmp):
    # Only the follow-up fetch fails, so the bridge's body is the operator's
    # only clue beyond the status number.
    screenshot_id = 'shot-' + uuid.uuid4().hex[:8]
    output = Path(tmp) / 'captured.png'
    served = []
    with _util.bridge(tmp, output=served, env=BRIDGE_ENV) as (base, docroot):
        env = cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK)
        proc = subprocess.Popen(
            CLI + ['screenshot', '--id', screenshot_id,
                   '--output', str(output), '--timeout', '20'],
            cwd=str(_util.ROOT), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding='utf-8')
        try:
            qdir = Path(docroot) / 'commands' / f'{NAME}_extension'
            command = queued_command(qdir, 'the screenshot command')
            status, body = _util.post_json(base + '/result', {
                'token': TOK,
                'tabId': 'extension',
                'id': screenshot_id,
                'result': {'path': f'{TOK}/{screenshot_id}/screenshot.png',
                           'size': 18},
                'error': None,
                'ts': 1,
                '_did': command['_did'],
            })
            assert status == 200, (status, body)
            _stdout, stderr = proc.communicate(timeout=30)
        finally:
            _drain.kill_and_drain(proc)
    assert proc.returncode != 0, (proc.returncode, ''.join(served))
    assert 'HTTP 404' in stderr, (stderr, ''.join(served))
    assert 'no screenshot' in stderr, (stderr, ''.join(served))


def test_segment_job_subcommand_prints_a_working_capability(tmp):
    job = 'clijob-' + uuid.uuid4().hex[:12]
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        env = cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK)
        r = run_cli(['segment-job', job], env)
        assert r.returncode == 0, (r.returncode, r.stderr)
        sig = r.stdout.strip()
        assert sig, 'segment-job printed nothing'
        status, _ = _util.request(
            base + f'/segment?job={job}&seg=0&total=1&sig={sig}', 'POST',
            body=b'\x47', headers={'Content-Type': 'application/octet-stream'})
        assert status == 200, status
        # Idempotent for the owner.
        r = run_cli(['segment-job', job], env)
        assert r.returncode == 0 and r.stdout.strip() == sig, (
            r.returncode, r.stdout)


def test_segment_status_subcommand(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        env = cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK)
        sig = mint_job(base, TOK, 'cliseg')[1]['sig']
        for segment, total, shown in (
                (3, '', '1\nStored: 3–3, total unknown'),
                (5, '3', '2 of 3\nGaps (1): [4]'),
                (4, '4', '3 of 4\nStored: 3–5, incomplete'),
                (4, '3', '3 of 3\nComplete: 3–5')):
            status, body = post_segment(base, 'cliseg', sig, segment,
                                        total=total)
            assert status == 200, body
            r = run_cli(['segment-status', 'cliseg'], env)
            assert (r.returncode, r.stdout) == (
                0, f'Job: cliseg  Segments: {shown}\n'), (shown, r)


def test_segment_status_subcommand_encodes_job_and_capability(tmp):
    job = 'cliseg & hash# caf\u00e9-' + uuid.uuid4().hex[:12]
    sig = 'sig&part#tail'
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        status, body = _util.post_json(base + '/segment-job',
                                       {'token': TOK, 'job': job})
        assert status == 200, (status, body)
        record_path = docroot / 'segments' / f'{job}.json'
        record = json.loads(record_path.read_text(encoding='utf-8'))
        record['sig'] = sig
        record_path.write_text(json.dumps(record))

        r = run_cli(['segment-status', job],
                    cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK))
        assert r.returncode == 0, (r.returncode, r.stderr)
        wanted = f'Job: {job}  Segments: 0'
        assert wanted in r.stdout, (repr(wanted), repr(r.stdout))


def test_segment_status_subcommand_reports_a_foreign_job_cleanly(tmp):
    job = 'cliforeign-' + uuid.uuid4().hex[:12]
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        segment_root = Path(docroot) / 'segments'
        (segment_root / job).mkdir()
        (segment_root / f'{job}.json').write_text(json.dumps({
            'token': 'earlierconfigured',
            'sig': 'persistedforeigncapability',
            'max_segment_index': 10,
            'max_segment_count': 10,
            'max_bytes': 100,
        }))
        r = run_cli(['segment-status', job],
                    cli_env(DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK))
        assert r.returncode != 0, (r.returncode, r.stdout)
        assert 'owned by a different token' in r.stderr, r.stderr
        assert 'HTTP 409' not in r.stderr, r.stderr
