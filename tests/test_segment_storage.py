#!/usr/bin/env python3
"""Where a segment lands, and the quotas its job records at mint time."""
import concurrent.futures
import http.client
import json
import os
import re
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _segments import (BRIDGE_ENV, TMP_SEG_ROOT, TOK, alt,  # noqa: E402
                       isolated_env, mint_job, post_segment, seg_job)

# `[SEGMENT-TIMING] <job> stored=<n> <phase>=<ms>... parts=<ms> total=<ms>`
TIMING_LINE = re.compile(
    r'\[SEGMENT-TIMING\] (?P<job>\S+) stored=(?P<stored>\d+) '
    r'(?P<phases>acquire=[\d.]+ usage=[\d.]+ replaced=[\d.]+ '
    r'write=[\d.]+ record=[\d.]+) '
    r'parts=(?P<parts>[\d.]+) total=(?P<total>[\d.]+)')


def test_legacy_segment_job_migrates_with_existing_usage(tmp):
    env = {
        **BRIDGE_ENV,
        'DAEDALUS_MAX_SEGMENT_INDEX': '10',
        'DAEDALUS_MAX_SEGMENTS_PER_JOB': '3',
        'DAEDALUS_MAX_SEGMENT_JOB_SIZE': '5',
    }
    with _util.bridge(tmp, env=env) as (base, docroot):
        job = seg_job()
        sig = 'legacy-capability'
        seg_root = Path(docroot) / 'segments'
        seg_dir = seg_root / job
        seg_dir.mkdir()
        (seg_dir / '000000.ts').write_bytes(b'abc')
        record_path = seg_root / f'{job}.json'
        legacy = {'token': TOK, 'sig': sig}
        record_path.write_text(json.dumps(legacy))

        status, body = mint_job(base, 'othertok', job)
        assert status == 401 and json.loads(
            record_path.read_text(encoding='utf-8')) == legacy, (
            status, body)

        status, body = mint_job(base, TOK, job)
        assert status == 200 and body['sig'] == sig, (status, body)
        # Exact equality: the migration adds only what it needs, and seeds
        # the totals so the first write need not recount.
        assert json.loads(record_path.read_text(encoding='utf-8')) == {
            'token': TOK,
            'sig': sig,
            'max_segment_index': 10,
            'max_segment_count': 3,
            'max_bytes': 5,
            'stored_count': 1,
            'stored_bytes': 3,
        }

        status, body = post_segment(base, job, sig, '1', payload=b'de')
        assert status == 200, (status, body)
        status, body = post_segment(base, job, sig, '2', payload=b'x')
        assert status == 413, (status, body)
        assert sorted(path.read_bytes() for path in seg_dir.glob('*.ts')) == [
            b'abc', b'de']


def test_a_segment_write_reads_its_totals_instead_of_recounting(tmp):
    # Recounting scans the directory twice and stats every segment per POST:
    # 6.6 requests/s at 5,000 stored against 110 on an empty job. Pinned
    # without a clock: the record claims the job is full while the directory
    # is empty, so a recounting handler admits and a record-reading one
    # refuses.
    env = {**BRIDGE_ENV, 'DAEDALUS_MAX_SEGMENTS_PER_JOB': '4'}
    with _util.bridge(tmp, env=env) as (base, docroot):
        job = seg_job()
        status, body = mint_job(base, TOK, job)
        assert status == 200, (status, body)
        sig = body['sig']
        record_path = Path(docroot) / 'segments' / f'{job}.json'
        record = json.loads(record_path.read_text(encoding='utf-8'))
        assert record['stored_count'] == 0, record
        record['stored_count'] = 4
        record_path.write_text(json.dumps(record), encoding='utf-8')

        seg_dir = Path(docroot) / 'segments' / job
        assert not list(seg_dir.glob('*.ts')), sorted(seg_dir.iterdir())
        status, body = post_segment(base, job, sig, '0')
        assert status == 413, (status, body)
        assert json.loads(body) == {
            'error': 'segment count limit exceeded'}, body
        assert not list(seg_dir.glob('*.ts')), sorted(seg_dir.iterdir())


def test_segment_totals_follow_writes_and_overwrites(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        job = seg_job()
        status, body = mint_job(base, TOK, job)
        assert status == 200, (status, body)
        sig = body['sig']
        record_path = Path(docroot) / 'segments' / f'{job}.json'

        def totals():
            record = json.loads(record_path.read_text(encoding='utf-8'))
            return record['stored_count'], record['stored_bytes']

        assert totals() == (0, 0), totals()
        assert post_segment(base, job, sig, '0', payload=b'abc')[0] == 200
        assert totals() == (1, 3), totals()
        assert post_segment(base, job, sig, '1', payload=b'de')[0] == 200
        assert totals() == (2, 5), totals()
        # An overwrite moves bytes without moving the count.
        assert post_segment(base, job, sig, '0', payload=b'wxyz')[0] == 200
        assert totals() == (2, 6), totals()

        seg_dir = Path(docroot) / 'segments' / job
        stored = sorted(seg_dir.glob('*.ts'))
        assert len(stored) == 2, stored
        assert sum(path.stat().st_size for path in stored) == 6, stored


def test_segment_replacement_reuses_count_and_byte_quota(tmp):
    env = {
        **BRIDGE_ENV,
        'DAEDALUS_MAX_SEGMENT_INDEX': '10',
        'DAEDALUS_MAX_SEGMENTS_PER_JOB': '1',
        'DAEDALUS_MAX_SEGMENT_JOB_SIZE': '5',
    }
    with _util.bridge(tmp, env=env) as (base, docroot):
        job = seg_job()
        _, minted = mint_job(base, TOK, job)
        sig = minted['sig']
        status, body = post_segment(base, job, sig, '0', payload=b'abcde')
        assert status == 200, (status, body)
        status, body = post_segment(base, job, sig, '0', payload=b'xy')
        assert status == 200, (status, body)
        seg_dir = Path(docroot) / 'segments' / job
        assert list(seg_dir.glob('*.ts')) == [seg_dir / '000000.ts']
        assert (seg_dir / '000000.ts').read_bytes() == b'xy'


def test_segment_index_is_bound_by_minted_job_quota(tmp):
    env = {
        **BRIDGE_ENV,
        'DAEDALUS_MAX_SEGMENT_INDEX': '10',
        'DAEDALUS_MAX_SEGMENTS_PER_JOB': '1',
        'DAEDALUS_MAX_SEGMENT_JOB_SIZE': '16',
    }
    with _util.bridge(tmp, env=env) as (base, docroot):
        job = seg_job()
        status, minted = mint_job(base, TOK, job)
        assert status == 200, (status, minted)
        sig = minted['sig']

        # The request claims total=1 but selects segment 999999; only the
        # server-minted record is authoritative.
        status, body = post_segment(base, job, sig, '999999', total='1')
        assert status == 400, (status, body)
        assert json.loads(body)['error'] == 'seg out of range', body
        assert not list((Path(docroot) / 'segments' / job).glob('*.ts'))

        record = json.loads(
            (Path(docroot) / 'segments' / f'{job}.json').read_text(
                encoding='utf-8'))
        assert record['max_segment_index'] == 10, record
        assert record['max_segment_count'] == 1, record
        assert record['max_bytes'] == 16, record


def test_segment_count_is_bound_by_minted_job_quota(tmp):
    env = {
        **BRIDGE_ENV,
        'DAEDALUS_MAX_SEGMENT_INDEX': '10',
        'DAEDALUS_MAX_SEGMENTS_PER_JOB': '2',
        'DAEDALUS_MAX_SEGMENT_JOB_SIZE': '100',
    }
    with _util.bridge(tmp, env=env) as (base, docroot):
        job = seg_job()
        _, minted = mint_job(base, TOK, job)
        sig = minted['sig']
        for segment in ('0', '10'):
            status, body = post_segment(
                base, job, sig, segment, payload=b'x', total='999999')
            assert status == 200, (segment, status, body)

        status, body = post_segment(
            base, job, sig, '1', payload=b'x', total='999999')
        assert status == 413, (status, body)
        assert json.loads(body)['error'] == 'segment count limit exceeded', (
            body)
        stored = list((Path(docroot) / 'segments' / job).glob('*.ts'))
        assert len(stored) == 2, stored


def test_segment_bytes_are_bound_by_minted_job_quota(tmp):
    env = {
        **BRIDGE_ENV,
        'DAEDALUS_MAX_SEGMENT_INDEX': '10',
        'DAEDALUS_MAX_SEGMENTS_PER_JOB': '10',
        'DAEDALUS_MAX_SEGMENT_JOB_SIZE': '5',
    }
    with _util.bridge(tmp, env=env) as (base, docroot):
        job = seg_job()
        _, minted = mint_job(base, TOK, job)
        sig = minted['sig']
        status, body = post_segment(base, job, sig, '0', payload=b'abc')
        assert status == 200, (status, body)

        status, body = post_segment(base, job, sig, '1', payload=b'def')
        assert status == 413, (status, body)
        assert json.loads(body)['error'] == 'job byte limit exceeded', body
        seg_dir = Path(docroot) / 'segments' / job
        assert (seg_dir / '000000.ts').read_bytes() == b'abc'
        assert not (seg_dir / '000001.ts').exists()


def test_concurrent_segment_writes_share_one_quota_snapshot(tmp):
    env = {
        **BRIDGE_ENV,
        'DAEDALUS_MAX_SEGMENT_INDEX': '10',
        'DAEDALUS_MAX_SEGMENTS_PER_JOB': '2',
        'DAEDALUS_MAX_SEGMENT_JOB_SIZE': '5',
    }
    with _util.bridge(tmp, env=env) as (base, docroot):
        job = seg_job()
        _, minted = mint_job(base, TOK, job)
        sig = minted['sig']
        barrier = threading.Barrier(3)

        def post(segment):
            barrier.wait(timeout=5)
            return post_segment(base, job, sig, segment, payload=b'abc')

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(post, segment) for segment in ('0', '1')]
            barrier.wait(timeout=5)
            replies = [future.result(timeout=10) for future in futures]

        assert sorted(status for status, _body in replies) == [200, 413], (
            replies)
        stored = list((Path(docroot) / 'segments' / job).glob('*.ts'))
        assert len(stored) == 1 and stored[0].read_bytes() == b'abc', stored


def test_segment_write_failure_removes_temp_and_answers(tmp):
    fault_dir = Path(tmp) / 'fault-injection'
    fault_dir.mkdir()
    (fault_dir / 'sitecustomize.py').write_text(
        'import pathlib\n'
        '_real_write_bytes = pathlib.Path.write_bytes\n'
        'def _partial_segment_write(path, data):\n'
        '    if path.name.endswith(".ts.tmp"):\n'
        '        with path.open("wb") as stream:\n'
        '            stream.write(data[:2])\n'
        '        raise OSError("injected segment write failure")\n'
        '    return _real_write_bytes(path, data)\n'
        'pathlib.Path.write_bytes = _partial_segment_write\n',
        encoding='utf-8')
    env = {
        **BRIDGE_ENV,
        'PYTHONPATH': str(fault_dir),
        'DAEDALUS_MAX_SEGMENT_INDEX': '10',
        'DAEDALUS_MAX_SEGMENTS_PER_JOB': '2',
        'DAEDALUS_MAX_SEGMENT_JOB_SIZE': '5',
    }
    with _util.bridge(tmp, env=env) as (base, docroot):
        job = seg_job()
        _, minted = mint_job(base, TOK, job)
        sig = minted['sig']
        statuses = []
        for segment in ('0', '1', '2'):
            try:
                status, _body = post_segment(
                    base, job, sig, segment, payload=b'abc')
                statuses.append(status)
            except http.client.RemoteDisconnected:
                statuses.append('dropped')

        status, health = _util.get_json(base + '/health')
        assert status == 200 and health['ok'] is True, (status, health)
        seg_dir = Path(docroot) / 'segments' / job
        residue = sorted(
            (path.name, path.read_bytes()) for path in seg_dir.glob('*.tmp'))
        assert statuses == [500, 500, 500] and not residue, (statuses, residue)


def test_a_stale_temp_never_enters_the_accounting_and_is_swept_on_resume(tmp):
    # Sweeping on the write path would cost a full directory scan per
    # segment; the guarantee is that a temp is never charged to the budget.
    env = {
        **BRIDGE_ENV,
        'DAEDALUS_MAX_SEGMENT_INDEX': '10',
        'DAEDALUS_MAX_SEGMENTS_PER_JOB': '2',
        'DAEDALUS_MAX_SEGMENT_JOB_SIZE': '3',
    }
    with _util.bridge(tmp, env=env) as (base, docroot):
        job = seg_job()
        _, minted = mint_job(base, TOK, job)
        sig = minted['sig']
        seg_dir = Path(docroot) / 'segments' / job
        stale = seg_dir / '.000001.ts.tmp'
        stale.write_bytes(b'stale bytes outside finalized accounting')

        # 39 stale bytes against a 3-byte budget are admitted anyway; the
        # write path does not scan, so the temp stays.
        status, body = post_segment(base, job, sig, '0', payload=b'abc')
        assert status == 200, (status, body)
        assert (seg_dir / '000000.ts').read_bytes() == b'abc'
        record_path = Path(docroot) / 'segments' / (job + '.json')
        record = json.loads(record_path.read_text(encoding='utf-8'))
        assert (record['stored_count'], record['stored_bytes']) == (1, 3), (
            record)

        # The owner's re-mint is the resume, and it sweeps.
        status, again = mint_job(base, TOK, job)
        assert status == 200 and again['sig'] == sig, (status, again)
        assert not stale.exists()
        assert list(seg_dir.glob('*.tmp')) == []


def test_segment_rejection_writes_nothing(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        docroot = Path(docroot)

        def post(query):
            return _util.request(
                base + '/segment?' + query, 'POST', body=b'\x00',
                headers={'Content-Type': 'application/octet-stream'})

        status, body = post('seg=1&total=2')
        assert status == 400, (status, body)
        assert json.loads(body)['error'] == 'missing job or seg'
        status, body = post(f'job={seg_job()}')
        assert status == 400, status

        for query in ('job=../x&seg=1&total=2',
                      'job=a/b&seg=1&total=2',
                      'job=a\\b&seg=1&total=2',
                      f'job={seg_job()}&seg=..&total=2',
                      f'job={seg_job()}&seg=1/2&total=2',
                      f'job={seg_job()}&seg=1\\2&total=2',
                      f'job={seg_job()}&seg=1&total=..'):
            status, body = post(query)
            assert status == 400, (query, status, body)
            assert json.loads(body)['error'] == 'invalid param', (query, body)

        status, _ = mint_job(base, TOK, '../x')
        assert status == 400, status

        # Nothing was written inside or outside the docroot.
        assert os.listdir(tmp) == ['docroot'], os.listdir(tmp)
        segments = docroot / 'segments'
        created = [str(p.relative_to(segments)) for p in segments.rglob('*')] \
            if segments.is_dir() else []
        assert created == [], created


def test_segment_storage_never_touches_the_old_tmp_root(tmp):
    if os.name == 'nt':
        _util.skip('/tmp means something else on Windows')
    before = set(TMP_SEG_ROOT.iterdir()) if TMP_SEG_ROOT.is_dir() else set()
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        job = seg_job()
        _, minted = mint_job(base, TOK, job)
        sig = minted['sig']
        status, _ = _util.request(
            base + f'/segment?job={job}&seg=1&total=1&sig={sig}', 'POST',
            body=b'bytes',
            headers={'Content-Type': 'application/octet-stream'})
        assert status == 200, status
        status, body = _util.get_json(
            base + f'/segment-status?job={job}&sig={sig}')
        assert status == 200 and body['count'] == 1, (status, body)
        assert (Path(docroot) / 'segments' / job
                / '000001.ts').read_bytes() == b'bytes'
    after = set(TMP_SEG_ROOT.iterdir()) if TMP_SEG_ROOT.is_dir() else set()
    assert after == before, (
        f'the old world-shared root changed: {after - before}')


def test_a_failing_accounting_write_still_leaves_the_quota_enforced(tmp):
    # The record keeps reporting its mint-time zero, so only something other
    # than the record can notice two segments are already on disk.
    fault_dir = Path(tmp) / 'fault-injection'
    fault_dir.mkdir()
    (fault_dir / 'sitecustomize.py').write_text(
        'import os\n'
        '_real_replace = os.replace\n'
        '_json_replaces = [0]\n'
        'def _fail_record_replace(src, dst):\n'
        '    if str(dst).endswith(".json"):\n'
        '        _json_replaces[0] += 1\n'
        '        if _json_replaces[0] > 1:\n'
        '            raise OSError("injected accounting write failure")\n'
        '    return _real_replace(src, dst)\n'
        'os.replace = _fail_record_replace\n',
        encoding='utf-8')
    env = {
        **BRIDGE_ENV,
        'PYTHONPATH': str(fault_dir),
        'DAEDALUS_MAX_SEGMENT_INDEX': '10',
        'DAEDALUS_MAX_SEGMENTS_PER_JOB': '2',
        'DAEDALUS_MAX_SEGMENT_JOB_SIZE': '100',
    }
    with _util.bridge(tmp, env=env) as (base, docroot):
        job = seg_job()
        _, minted = mint_job(base, TOK, job)
        sig = minted['sig']
        status0, _ = post_segment(base, job, sig, '0', payload=b'abc')
        status1, _ = post_segment(base, job, sig, '1', payload=b'abc')
        status2, body2 = post_segment(base, job, sig, '2', payload=b'abc')
        assert (status0, status1) == (200, 200), (status0, status1)
        assert status2 == 413, (status2, body2)
        seg_dir = Path(docroot) / 'segments' / job
        assert len(list(seg_dir.glob('*.ts'))) == 2, list(seg_dir.iterdir())
        record_path = Path(docroot) / 'segments' / f'{job}.json'
        record = json.loads(record_path.read_text(encoding='utf-8'))
        assert record['stored_count'] == 0, record


def test_a_write_that_cannot_mark_itself_dirty_is_refused_not_published(tmp):
    # An unmarked write that then also failed to update the record would
    # leave neither a trace nor a correct total.
    fault_dir = Path(tmp) / 'fault-injection'
    fault_dir.mkdir()
    (fault_dir / 'sitecustomize.py').write_text(
        'import pathlib\n'
        '_real_write_text = pathlib.Path.write_text\n'
        'def _fail_dirty_write(self, *a, **kw):\n'
        '    if str(self).endswith(".dirty"):\n'
        '        raise OSError("injected marker write failure")\n'
        '    return _real_write_text(self, *a, **kw)\n'
        'pathlib.Path.write_text = _fail_dirty_write\n',
        encoding='utf-8')
    env = {**BRIDGE_ENV, 'PYTHONPATH': str(fault_dir)}
    with _util.bridge(tmp, env=env) as (base, docroot):
        job = seg_job()
        _, minted = mint_job(base, TOK, job)
        sig = minted['sig']
        status, body = post_segment(base, job, sig, '0', payload=b'abc')
        assert status == 500, (status, body)
        seg_dir = Path(docroot) / 'segments' / job
        assert not list(seg_dir.glob('*.ts')), list(seg_dir.iterdir())
        record_path = Path(docroot) / 'segments' / f'{job}.json'
        record = json.loads(record_path.read_text(encoding='utf-8'))
        assert record['stored_count'] == 0, record


def test_a_recount_reconciles_and_clears_the_mark_before_a_rejection(tmp):
    # A rejection must not leave the next request paying for the same scan.
    fault_dir = Path(tmp) / 'fault-injection'
    fault_dir.mkdir()
    (fault_dir / 'sitecustomize.py').write_text(
        'import os\n'
        '_real_replace = os.replace\n'
        '_json_replaces = [0]\n'
        'def _fail_one_record_replace(src, dst):\n'
        '    if str(dst).endswith(".json"):\n'
        '        _json_replaces[0] += 1\n'
        '        if _json_replaces[0] == 2:\n'
        '            raise OSError("injected accounting write failure")\n'
        '    return _real_replace(src, dst)\n'
        'os.replace = _fail_one_record_replace\n',
        encoding='utf-8')
    env = {
        **BRIDGE_ENV,
        'PYTHONPATH': str(fault_dir),
        'DAEDALUS_MAX_SEGMENT_INDEX': '10',
        'DAEDALUS_MAX_SEGMENTS_PER_JOB': '1',
        'DAEDALUS_MAX_SEGMENT_JOB_SIZE': '100',
    }
    with _util.bridge(tmp, env=env) as (base, docroot):
        job = seg_job()
        _, minted = mint_job(base, TOK, job)
        sig = minted['sig']
        status0, _ = post_segment(base, job, sig, '0', payload=b'abc')
        status1, body1 = post_segment(base, job, sig, '1', payload=b'abc')
        assert status0 == 200, status0
        assert status1 == 413, (status1, body1)
        record_path = Path(docroot) / 'segments' / f'{job}.json'
        record = json.loads(record_path.read_text(encoding='utf-8'))
        assert record['stored_count'] == 1, record
        dirty_path = Path(docroot) / 'segments' / f'.{job}.json.dirty'
        assert not dirty_path.exists(), 'mark should have cleared on reconcile'


def _await_lines(proc, drained, probe, what):
    # No deadline, by choice: one would fail loaded machines and prove
    # nothing on fast ones. A regression surfaces as a hung job.
    while True:
        value = probe()
        if value:
            return value
        assert proc.poll() is None, f'{what}:\n' + ''.join(drained)


def test_a_segment_write_reports_one_timing_line_per_write_when_enabled(tmp):
    # Shape only, never an elapsed value, which differs on a loaded runner.
    lines, child = [], []
    env = {**BRIDGE_ENV, 'DAEDALUS_DEBUG_TIMING': '1'}
    with _util.bridge(
            tmp, env=env, output=lines, proc_out=child) as (base, _docroot):
        job = seg_job()
        _, minted = mint_job(base, TOK, job)
        sig = minted['sig']
        indices = ('0', '1')
        for index in indices:
            status, body = post_segment(
                base, job, sig, index, payload=b'abc')
            assert status == 200, (index, status, body)

        def timing_lines():
            matches = [match for match in
                       (TIMING_LINE.fullmatch(line.strip()) for line in lines)
                       if match]
            return matches if len(matches) == len(indices) else []

        matches = _await_lines(
            child[0], lines, timing_lines,
            'the bridge printed no segment timing line')

    shape = ('prefix', 'job', 'stored count',
             'acquire', 'usage', 'replaced', 'write', 'record',
             'parts', 'total')
    observed = [match.groupdict() for match in matches]
    assert len(observed) == 2, (shape, lines)
    for row in observed:
        assert row['job'] == job, row
        names = [pair.split('=')[0] for pair in row['phases'].split()]
        assert names == ['acquire', 'usage', 'replaced', 'write',
                         'record'], row
        for name, value in row.items():
            assert value is not None, (name, row)
    # Each line reports the count its write read at its start.
    assert [row['stored'] for row in observed] == ['0', '1'], observed


@isolated_env
def test_two_writes_under_a_passed_root_never_count_the_directory(tmp):
    # Resolving the record or mark from configuration would find neither
    # under a passed root, so every write would recount. The first recounts
    # on purpose, proving the counter is live.
    jobs, routes, configured, passed = alt(tmp, 'recount')
    job = 'recount-job'
    status, minted = jobs.mint_job(
        passed, 'recounttok', {'job': job}, jobs.JobQuotas(9, 8, 256))
    assert status == 200, (status, minted)
    sig = minted['sig']
    (configured / f'.{job}.json.dirty').write_text('', encoding='utf-8')
    store = routes.segment_store
    real_recount = store.recount
    calls = []

    def counted(seg_dir):
        calls.append(seg_dir)
        return real_recount(seg_dir)

    def write(index):
        admitted = routes.admit_segment(
            passed, {'job': [job], 'seg': [str(index)]}, sig)
        assert isinstance(admitted, routes.Admission), admitted
        return routes.store_segment(b'abc', admitted)

    try:
        store.recount = counted
        store.mark_dirty(passed, job)
        assert write(0) == (200, {'ok': True})
        assert calls, 'the recount wrapper was never installed'
        calls.clear()
        assert write(1) == (200, {'ok': True})
        assert write(2) == (200, {'ok': True})
        assert calls == [], calls
    finally:
        store.recount = real_recount
    record = json.loads(
        (passed / f'{job}.json').read_text(encoding='utf-8'))
    assert record['stored_count'] == 3, record


@isolated_env
def test_a_refused_write_keeps_its_recount_in_the_passed_root(tmp):
    jobs, routes, configured, passed = alt(tmp, 'refused')
    job = 'refused-job'
    status, minted = jobs.mint_job(
        passed, 'refusedtok', {'job': job}, jobs.JobQuotas(9, 2, 256))
    assert status == 200, (status, minted)
    sig = minted['sig']
    # A crash: segments reached the directory but not the record.
    for index in (0, 1):
        (passed / job / f'{index:06d}.ts').write_bytes(b'abc')
    routes.segment_store.mark_dirty(passed, job)
    admitted = routes.admit_segment(
        passed, {'job': [job], 'seg': ['5']}, sig)
    assert isinstance(admitted, routes.Admission), admitted
    assert routes.store_segment(b'zz', admitted) == (
        413, {'error': 'segment count limit exceeded'})
    record = json.loads(
        (passed / f'{job}.json').read_text(encoding='utf-8'))
    assert (record['stored_count'], record['stored_bytes']) == (2, 6), record
    assert sorted(configured.iterdir()) == [], sorted(configured.iterdir())


_DAEDALUS_BASELINE = {k: os.environ[k] for k in os.environ
                      if k.startswith('DAEDALUS_')}


def test_z_the_decorated_controls_restore_the_environment(_tmp):
    # The baseline is taken at import; `test_z_` sorts last, so it sees a leak
    # from the decorated controls.
    now = {k: os.environ[k] for k in os.environ if k.startswith('DAEDALUS_')}
    assert now == _DAEDALUS_BASELINE, (
        f'leaked {sorted(now.items())} '
        f'!= {sorted(_DAEDALUS_BASELINE.items())}')
