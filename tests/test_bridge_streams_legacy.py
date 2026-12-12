#!/usr/bin/env python3
"""Legacy command files delivered through the SSE stream."""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _bridge import (  # noqa: E402
    BRIDGE_ENV, TOK, _patch_env, _REDELIVERY_BUDGET_SECONDS,
    frame_reader, framer,
    prove_scan, put_command, stub_stream, stream_response)

# A failed removal of a delivered file is swallowed, so the next scan
# redelivers it.
# Injected because whether a real unlink takes is platform-dependent.
_REFUSES_LEGACY_UNLINK = f'''\
import pathlib

_real_unlink = pathlib.Path.unlink


def _refusing(self, *args, **kwargs):
    if self.name == f'{TOK}.json':
        raise PermissionError('planted: the removal failed')
    return _real_unlink(self, *args, **kwargs)


pathlib.Path.unlink = _refusing
'''


def _frame(command_id, did):
    return ('data: ' + json.dumps(
        {'id': command_id, 'code': '1', '_did': did}) + '\n\n').encode('utf-8')


def _refuses_legacy_unlink(tmp):
    fault_dir = Path(tmp) / 'fault'
    fault_dir.mkdir(exist_ok=True)
    (fault_dir / 'sitecustomize.py').write_text(
        _REFUSES_LEGACY_UNLINK, encoding='utf-8')
    return _patch_env(str(fault_dir))


def test_legacy_publication_never_deletes_an_in_progress_write(tmp):
    served = []
    with _util.bridge(tmp, output=served, env=BRIDGE_ENV) as (base, docroot):
        commands = Path(docroot) / 'commands'
        legacy = commands / f'{TOK}.json'
        writer = open(legacy, 'w', encoding='utf-8')
        conn = response = None
        try:
            writer.write('{"id":"held-open"')
            writer.flush()
            os.fsync(writer.fileno())
            conn, response = stream_response(base, TOK, tab='extension')
            assert response.status == 200, response.status
            frame = frame_reader(response, served)
            prove_scan(base, frame, 'first', TOK)
            prove_scan(base, frame, 'second', TOK)
            assert legacy.exists(), (
                'the reader unlinked a visible file while its writer was open')
            writer.write(',"code":"first"}')
            writer.flush()
            os.fsync(writer.fileno())
            writer.close()
            delivered = frame('the completed legacy file')
            assert delivered.get('id') == 'held-open', delivered

            in_progress = commands / f'.{TOK}.json.tmp'
            in_progress.write_text(
                '{"id":"atomic","code":"second"}', encoding='utf-8')
            prove_scan(base, frame, 'third', TOK)
            prove_scan(base, frame, 'fourth', TOK)
            assert in_progress.exists(), (
                'the reader deleted a sibling temp file')
            os.replace(in_progress, legacy)
            renamed = frame('the renamed legacy file')
            assert renamed.get('id') == 'atomic', renamed
        finally:
            if not writer.closed:
                writer.close()
            if response is not None:
                response.close()
            if conn is not None:
                conn.close()


def test_the_reader_skips_a_delivery_it_has_already_seen(tmp):
    """The reader skips a frame whose `_did` it already returned; no bridge
    involved."""
    del tmp
    frames = [
        _frame('kept', 'legacy-1-0'),
        _frame('kept', 'legacy-1-0'),      # the repeat: skipped
        _frame('after', 'legacy-1-1'),     # a new delivery: handed back
        _frame('kept', 'legacy-1-0'),      # a repeat of the first: skipped
        _frame('other', 'legacy-1-2'),     # a new delivery: handed back
        _frame('after', 'legacy-1-1'),     # a repeat of the third: skipped
    ]
    read = frame_reader(stub_stream(frames), [])

    first = read('the first delivery')
    second = read('the delivery past one repeat')
    third = read('the delivery past two repeats')

    assert [f['id'] for f in (first, second, third)] == [
        'kept', 'after', 'other'], (first, second, third)
    assert [f['_did'] for f in (first, second, third)] == [
        'legacy-1-0', 'legacy-1-1', 'legacy-1-2'], (first, second, third)


def test_the_reader_delivers_a_frame_the_extension_would_also_run(tmp):
    """A redelivery carrying a new id is delivered, not skipped.

    The bridge's id is device, inode and a generation that advances only when a
    removal succeeded, so one name can carry a new id; skipping it could lose a
    command.
    """
    del tmp
    frames = [
        _frame('kept', 'legacy-1-0'),
        _frame('kept', 'legacy-1-1'),   # the same file, a moved identity
        _frame('after', 'legacy-1-2'),
    ]
    read = frame_reader(stub_stream(frames), [])

    first = read('the first copy')
    second = read('the copy after the identity moved')
    third = read('the command after both')

    assert [f['id'] for f in (first, second, third)] == [
        'kept', 'kept', 'after'], (first, second, third)
    assert [f['_did'] for f in (first, second)] == [
        'legacy-1-0', 'legacy-1-1'], (first, second)


def test_a_legacy_file_the_bridge_cannot_remove_keeps_being_delivered(tmp):
    """A file the removal fault keeps is redelivered on every scan.

    Asserted by wire position, not by a count (a count misreads correct code on
    a
    loaded host): the last command enqueued is immediately followed by another
    copy
    of the file. The redelivery is read raw because the failed removal leaves
    the
    generation, and so `_did`, unchanged, and `frame_reader` skips repeated
    `_did`s.
    The id's stability is pinned by `test_stream_service_legacy_ids`.
    """
    env = _refuses_legacy_unlink(tmp)
    served = []
    with _util.bridge(tmp, output=served, env=env) as (base, docroot):
        legacy = Path(docroot) / 'commands' / f'{TOK}.json'
        conn, response = stream_response(base, TOK, tab='extension')
        try:
            assert response.status == 200, response.status
            read = frame_reader(response, served)
            prove_scan(base, read, 'first', TOK)
            legacy.write_text('{"id":"kept","code":"1"}', encoding='utf-8')
            delivered = read('the legacy command')
            assert delivered.get('id') == 'kept', delivered
            # Two commands, so one stray redelivery cannot satisfy the read.
            status, _ = put_command(
                base, {'token': TOK, 'id': 'after', 'code': '2'})
            assert status == 200, status
            status, _ = put_command(
                base, {'token': TOK, 'id': 'last', 'code': '3'})
            assert status == 200, status
            assert read('a command after the repeats').get('_did'), (
                'the reader returned nothing after the repeats')
            raw = framer(response, served)
            # Liveness escape: `next_stream_data` bounds silence only, so a
            # hunt
            # for a command that never comes would spin.
            give_up_at = time.monotonic() + _REDELIVERY_BUDGET_SECONDS
            skipped = 0
            while True:
                wanted = raw('the last command enqueued')
                if wanted.get('id') == 'last':
                    break
                skipped += 1
                assert time.monotonic() < give_up_at, (
                    f'{skipped} frames and no last command, the last of them '
                    f'{wanted}; the bridge said: {"".join(served[-400:])!r}')
            again = raw('the redelivery after the last command')
            assert again.get('id') == 'kept', (
                'the scan that delivered the last command did not redeliver '
                f'the file it could not remove: {again}')
            assert legacy.exists(), 'the file was removed after all'
        finally:
            response.close()
            conn.close()
