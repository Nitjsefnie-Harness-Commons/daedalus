#!/usr/bin/env python3
"""Segment storage locks: one job's stripe, and never two jobs'."""
import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _segment_job_record import _job_record  # noqa: E402
from _seg_lock_seam import SITE_CUSTOMIZE  # noqa: E402
from _segments import (BRIDGE_ENV, TOK, mint_job,  # noqa: E402
                       post_segment, seg_job)


def _recording_setup(tmp, held_job='', park_job='', park_convert=''):
    patch_dir = Path(tmp) / 'segstripe-patch'
    patch_dir.mkdir()
    gate_dir = Path(tmp) / 'segstripe-gate'
    gate_dir.mkdir()
    (patch_dir / 'sitecustomize.py').write_text(
        SITE_CUSTOMIZE.lstrip(), encoding='utf-8')
    return gate_dir, {
        **BRIDGE_ENV, 'PYTHONPATH': str(patch_dir),
        'SEG_GATE_DIR': str(gate_dir), 'SEG_HELD_JOB': held_job,
        'SEG_PARK_JOB': park_job,
        'SEG_PARK_CONVERT': park_convert}


def _lock_calls(gate_dir):
    path = gate_dir / 'lock-calls'
    if not path.is_file():
        return []
    return [tuple(line.split('\t', 1))
            for line in path.read_text(encoding='utf-8').splitlines()
            if line]


def _job_lock_ids(gate_dir, job):
    return [lock_id for name, lock_id in _lock_calls(gate_dir) if name == job]


def _holder_lock(gate_dir):
    text = (gate_dir / 'holder-lock').read_text(encoding='utf-8')
    parts = text.strip().split('\t', 1)
    assert len(parts) == 2, parts
    return parts


def _await_lock_call(gate_dir, job, count):
    deadline = time.time() + 30
    while len(_job_lock_ids(gate_dir, job)) < count:
        assert time.time() < deadline, (
            f'{job!r} never selected a segment stripe: '
            f'{_lock_calls(gate_dir)!r}')
        time.sleep(0.01)


def _await_file(gate_dir, name, what):
    # Bounded: a bridge that never starts is a broken fixture, not a property
    # under test.
    deadline = time.time() + 30
    while not (gate_dir / name).exists():
        assert time.time() < deadline, f'{what} never happened'
        time.sleep(0.01)


def _holder_failure(gate_dir):
    path = gate_dir / 'holder-error'
    return path.read_text(encoding='utf-8') if path.is_file() else None


def _require_holder_holding(gate_dir):
    # A holder that failed or let go early would pass "the other job was not
    # blocked" with nothing in the way.
    # `holder-error` outranks `holding`: a holder that died without cleanup
    # leaves a stale `holding`.
    failed = _holder_failure(gate_dir)
    if failed is not None:
        _util.skip(
            'the injected holder failed, so the property was never '
            'exercised: ' + failed)
    # `holding` is the holder's own announcement, on disk even if it never took
    # the lock;
    # `holding-acquired` is written by the acquire path when a real acquire
    # completes under it.
    if not (gate_dir / 'holding-acquired').exists():
        _util.skip(
            'the injected holder announced a hold but no acquire completed '
            'under it, so the stripe was never held and the property was not '
            'exercised')


def _shared_lock_witness(gate_dir, held_job, unrelated):
    # Lock identity answers "the host or the lock?" independent of machine
    # speed.
    held = _job_lock_ids(gate_dir, held_job)
    other = _job_lock_ids(gate_dir, unrelated)
    return sorted(set(held) & set(other)), held, other


def _await_blocked(gate_dir, count):
    # Waits on a recorded failed acquire: a timeout would release before the
    # write reached the lock.
    path = gate_dir / 'blocked'
    deadline = time.time() + 30
    while True:
        seen = (len(path.read_text(encoding='utf-8').splitlines())
                if path.is_file() else 0)
        if seen >= count:
            return
        assert time.time() < deadline, (
            f'only {seen} of {count} requests were recorded BLOCKED; the '
            'write reached its own lock, so nothing held it out')
        time.sleep(0.01)


def test_a_legacy_conversion_does_not_refuse_a_concurrent_write(tmp):
    # The conversion rewrites the record's `max_*` fields; a write reading it
    # mid-rewrite sees no quotas and answers 403 bad sig.
    # The conversion stays parked in its hold until the write is recorded
    # BLOCKED.
    job = 'legacy-conversion'
    gate_dir, env = _recording_setup(tmp, park_convert=job)
    with _util.bridge(tmp, env=env) as (base, docroot):
        _await_file(gate_dir, 'ready', 'the injected seams were installed')
        seg_dir = Path(docroot) / 'segments' / job
        seg_dir.mkdir(parents=True)
        (seg_dir / '000000.ts').write_bytes(b'abc')
        (Path(docroot) / 'segments' / f'{job}.json').write_text(
            json.dumps({'token': TOK, 'sig': 'legacy-capability'}),
            encoding='utf-8')

        answers = {}

        def ask(name, call):
            def run():
                try:
                    answers[name] = call()
                except Exception as exc:  # pylint: disable=broad-except
                    answers[name] = exc
            return run

        (gate_dir / 'arm-convert').write_text('arm', encoding='utf-8')
        mint_thread = threading.Thread(
            target=ask('convert', lambda: mint_job(base, TOK, job)))
        mint_thread.start()
        _await_file(gate_dir, 'conversion-parked',
                    'the conversion parked inside its own hold')
        write_thread = threading.Thread(target=ask(
            'write', lambda: post_segment(
                base, job, 'legacy-capability', '1', payload=b'abc')))
        write_thread.start()
        _await_blocked(gate_dir, 1)
        (gate_dir / 'release-conversion').write_text('release',
                                                     encoding='utf-8')
        for thread in (mint_thread, write_thread):
            thread.join(timeout=30)
            assert not thread.is_alive(), answers
        assert answers['convert'][0] == 200, answers
        assert answers['write'][0] == 200, (
            'a segment write was refused while a legacy conversion was in '
            f'flight: {answers["write"]!r}')


def test_a_held_job_stripe_blocks_only_that_job(tmp):
    held_job = 'stripe-held'
    gate_dir, env = _recording_setup(tmp, held_job)
    with _util.bridge(tmp, env=env) as (base, _docroot):
        _await_file(gate_dir, 'ready', 'the lock recorder was installed')
        unrelated = (gate_dir / 'unrelated-job').read_text(encoding='utf-8')
        # Minted before the holder arms: the mint takes a stripe too.
        for job in (held_job, unrelated):
            status, body = mint_job(base, TOK, job)
            assert status == 200, (job, status, body)
        sigs = {job: mint_job(base, TOK, job)[1]['sig']
                for job in (held_job, unrelated)}

        (gate_dir / 'arm').write_text('arm', encoding='utf-8')
        _await_file(gate_dir, 'held', 'the job stripe was held')

        held_box = {}

        def post_held():
            try:
                held_box['value'] = post_segment(
                    base, held_job, sigs[held_job], '0', payload=b'abcdef')
            except Exception as exc:  # pylint: disable=broad-except
                held_box['error'] = exc

        held_thread = threading.Thread(target=post_held)
        held_thread.start()
        # Recorded when the write selects the stripe, before it blocks on it.
        _await_lock_call(gate_dir, held_job, 1)

        try:
            status, body = post_segment(
                base, unrelated, sigs[unrelated], '0', payload=b'abcdef')
        except Exception as exc:  # pylint: disable=broad-except
            _require_holder_holding(gate_dir)
            shared, held_ids, other_ids = _shared_lock_witness(
                gate_dir, held_job, unrelated)
            assert shared, (
                'the unrelated write did not complete, but the two jobs were '
                'NOT given one lock object, so this is not the single-lock '
                f'defect: held={held_ids!r} unrelated={other_ids!r}\n'
                f'{exc!r}')
            raise AssertionError(
                'the unrelated job\'s segment write did not complete while '
                f'the {held_job!r} stripe was held: {exc!r}\n'
                f'witness: both jobs were handed the same lock object '
                f'{shared!r} — held={held_ids!r} unrelated={other_ids!r}, '
                'so this is the lock and not the host speed\n'
                f'lock-calls: {_lock_calls(gate_dir)!r}') from exc
        assert status == 200, (status, body)
        _require_holder_holding(gate_dir)
        holder = _holder_lock(gate_dir)
        unrelated_ids = _job_lock_ids(gate_dir, unrelated)
        assert unrelated_ids, (holder, _lock_calls(gate_dir))
        assert set(unrelated_ids).isdisjoint({holder[1]}), (
            holder, unrelated_ids, _lock_calls(gate_dir))
        (gate_dir / 'release').write_text('release', encoding='utf-8')
        held_thread.join(timeout=30)
        assert not held_thread.is_alive(), held_box
        assert held_box.get('error') is None, held_box
        assert held_box.get('value') == (200, b'{"ok": true}'), held_box

        # A holder that died mid-hold skips rather than fails, which would read
        # as a product defect.
        failed = _holder_failure(gate_dir)
        if failed is not None:
            _util.skip(
                'the injected holder failed while the request was waiting, '
                'so the property was never exercised end to end: ' + failed)
        # Read only after the join: before it, the only thread that could
        # record
        # `overlap-<held job>` is the held write, still blocked in acquire().
        # Corroborating only; the unrelated write's 200 and the lock-id witness
        # carry this test.
        assert not _overlap_report(gate_dir, held_job), \
            _overlap_report(gate_dir, held_job)
        held_ids = _job_lock_ids(gate_dir, held_job)
        assert held_ids, (holder, _lock_calls(gate_dir))
        assert all(lock_id == holder[1] for lock_id in held_ids), (
            holder, held_ids, _lock_calls(gate_dir))


def _holder_thread(gate_dir):
    path = gate_dir / 'holder-thread'
    return path.read_text(encoding='utf-8').strip() if path.is_file() else ''


def _settlements(gate_dir):
    path = gate_dir / 'settled'
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding='utf-8').splitlines():
        parts = line.split()
        if len(parts) == 3:
            out.append(tuple(parts))
    return out


def _await_settlements(gate_dir, count, exclude):
    # One record per request, keyed by thread, so one request's two records
    # cannot stand in for two.
    # A site on its own stripe acquires and never records "blocked". The
    # release must not wait
    # on the overlap, which is the defect itself.
    deadline = time.time() + 60
    while True:
        idents = {ident for ident, _name, _outcome in _settlements(gate_dir)
                  if ident != exclude}
        if len(idents) >= count:
            return
        assert time.time() < deadline, (
            f'only {len(idents)} of {count} requests recorded an outcome: '
            f'{_settlements(gate_dir)!r}')
        time.sleep(0.01)


def _overlap_report(gate_dir, job=None):
    # With `job`, the per-job record: that job took a lock while its own stripe
    # was held.
    # Without, the global record: anything took a lock during a hold. An
    # unrelated job
    # legitimately takes its own stripe, so the held-stripe test passes `job`.
    # Read it only after every request finished: a stripe selection does not
    # show an acquire.
    path = gate_dir / ('overlap' if job is None else f'overlap-{job}')
    if not path.exists():
        return None
    if job is None:
        return ('a lock was taken while a hold was in place, by '
                f'{path.read_text(encoding="utf-8").split()!r}\n'
                f'lock-calls: {_lock_calls(gate_dir)!r}')
    return (f'{job!r} took a lock while that same job\'s stripe was held: '
            f'{path.read_text(encoding="utf-8")!r}\n'
            f'lock-calls: {_lock_calls(gate_dir)!r}')


def test_two_writes_to_one_job_stay_atomic_inside_the_critical_section(tmp):
    # The overlap is forced: the first write parks in the critical section
    # (quota checked,
    # unpublished) until the second is seen at a lock. Without the hold both
    # answer 200.
    # A mutation that only delays the park's release is caught by the `join`
    # timeout,
    # which moves with host speed.
    job = 'one-budget'
    gate_dir, env = _recording_setup(tmp, park_job=job)
    env.update({
        'DAEDALUS_MAX_SEGMENT_INDEX': '10',
        'DAEDALUS_MAX_SEGMENTS_PER_JOB': '2',
        'DAEDALUS_MAX_SEGMENT_JOB_SIZE': '5',
    })
    with _util.bridge(tmp, env=env) as (base, docroot):
        _await_file(gate_dir, 'ready', 'the injected seams were installed')
        status, body = mint_job(base, TOK, job)
        assert status == 200, (status, body)
        sig = body['sig']

        (gate_dir / 'arm-park').write_text('arm', encoding='utf-8')
        boxes = {}

        def post(name, segment):
            def run():
                try:
                    boxes[name] = post_segment(
                        base, job, sig, segment, payload=b'abc')
                except Exception as exc:  # pylint: disable=broad-except
                    boxes[name] = exc
            return run

        first = threading.Thread(target=post('first', '0'))
        first.start()
        _await_file(gate_dir, 'parked', 'the first write parked in the hold')
        second = threading.Thread(target=post('second', '1'))
        second.start()
        for thread in (first, second):
            thread.join(timeout=60)
            assert not thread.is_alive(), (
                'a segment write never finished: '
                f'{boxes!r} {_lock_calls(gate_dir)!r}')

        replies = sorted(
            value for value in boxes.values()
            if not isinstance(value, Exception))
        assert len(replies) == 2, boxes
        overlap = _overlap_report(gate_dir, job)
        assert sorted(status for status, _b in replies) == [200, 413], (
            f'both writes to one job were accepted, so two of them spent the '
            f'same remaining bytes: {replies!r}\n{overlap or ""}')
        stored = sorted((Path(docroot) / 'segments' / job).glob('*.ts'))
        assert len(stored) == 1, f'two segments were published: {stored}'
        record = _job_record(docroot, job)
        assert (record['stored_count'], record['stored_bytes']) == (1, 3), (
            f'the record does not match what is on disk: {record} {stored}')
        assert not overlap, overlap
        assert not (gate_dir / 'holder-error').exists(), _holder_failure(
            gate_dir)


def test_every_site_takes_one_stripe_for_a_job(tmp):
    # The holder parks inside one job's stripe; a site on any other stripe
    # acquires during the
    # hold and the seam records it. Release waits for each request to be
    # recorded BLOCKED.
    # The overlap assertion also catches the mint's accounting race: a mint on
    # another stripe
    # reconciles the record (recount, mark_dirty, write_usage) unserialised
    # against a write,
    # and no accounting assertion elsewhere fails for it.
    job = seg_job()
    gate_dir, env = _recording_setup(tmp, held_job=job)
    with _util.bridge(tmp, env=env) as (base, _docroot):
        _await_file(gate_dir, 'ready', 'the injected seams were installed')
        status, body = mint_job(base, TOK, job)
        assert status == 200, (status, body)
        sig = body['sig']
        (gate_dir / 'arm').write_text('arm', encoding='utf-8')
        _await_file(gate_dir, 'held', 'the job stripe was held')

        answers = {}

        def ask(name, call):
            def run():
                try:
                    answers[name] = call()
                except Exception as exc:  # pylint: disable=broad-except
                    answers[name] = exc
            return run

        threads = [
            threading.Thread(target=ask('write', lambda: post_segment(
                base, job, sig, '0', payload=b'abc'))),
            threading.Thread(target=ask('mint', lambda: mint_job(
                base, TOK, job))),
            threading.Thread(target=ask('lookup', lambda: _util.get_json(
                f'{base}/segment-job?token={TOK}&job={job}'))),
        ]
        for thread in threads:
            thread.start()
        exclude = _holder_thread(gate_dir)
        _await_settlements(gate_dir, 3, exclude)
        (gate_dir / 'release').write_text('release', encoding='utf-8')
        for thread in threads:
            thread.join(timeout=60)
            assert not thread.is_alive(), (
                f'a request never finished: {answers!r} '
                f'{_lock_calls(gate_dir)!r}')

        overlap = _overlap_report(gate_dir)
        failed = _holder_failure(gate_dir)
        assert failed is None, failed
        assert not overlap, (
            'a site took a different stripe for one job, so the hold never '
            f'covered it: {overlap}\nlock-calls: {_lock_calls(gate_dir)!r}')
        assert answers['write'][0] == 200, answers
        assert answers['mint'] == (200, {'ok': True, 'sig': sig}), answers
        assert answers['lookup'] == (200, {'ok': True, 'sig': sig}), answers
        # Exact by name, no hash: a site decorating the name to reach its own
        # stripe never appears under the job's name in lock ids.
        for ident, asked, outcome in _settlements(gate_dir):
            assert asked == job, (
                f'thread {ident} was handed {asked!r} for job {job!r} '
                f'({outcome}); every site must ask for the job by name')
        held_ids = set(_job_lock_ids(gate_dir, job))
        assert held_ids == {_holder_lock(gate_dir)[1]}, (held_ids, job)
