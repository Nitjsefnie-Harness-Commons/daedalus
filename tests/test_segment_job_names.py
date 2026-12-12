#!/usr/bin/env python3
"""Which job names the segment namespace spends, and which it refuses."""

# A job K owns `K`, `K.json`, the marker `.{K}.json.dirty` and the temp
# `.{K}.json.tmp`. Another job minted under either of the last two parks a
# directory where K's write path needs a file. The mint refuses those shapes by
# shape, not by lookup, with the collision's own 409 so it is no oracle.
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _segment_job_record import _job_record  # noqa: E402
from _segments import (BRIDGE_ENV, TOK, mint_job,  # noqa: E402
                       post_segment, seg_job)


def _store_one_segment(base, job, sig):
    return post_segment(base, job, sig, '0', payload=b'abc')


def _load_store():
    return _util.load(_util.ROOT / 'daedalus_bridge' / 'segment_store.py',
                      name='segname_store')


def test_a_bookkeeping_name_beside_its_job_is_refused(tmp):
    # `mark_dirty` writes the marker and `write_usage` replaces from the temp.
    # A directory parked on the marker makes every later write answer 500; on
    # the temp, the record never lands and every write rescans.
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        job = seg_job()
        status, body = mint_job(base, TOK, job)
        assert status == 200, (status, body)
        sig = body['sig']
        for reserved in (f'.{job}.json.dirty', f'.{job}.json.tmp'):
            status, body = mint_job(base, TOK, reserved)
            assert (status, body) == (
                409, {'error': 'job name unavailable'}), (status, body)
            assert not (Path(docroot) / 'segments' / reserved).exists()
        status, body = _store_one_segment(base, job, sig)
        assert status == 200, (status, body)
        record = _job_record(docroot, job)
        assert (record['stored_count'], record['stored_bytes']) == (1, 3), (
            record)
        mark = Path(docroot) / 'segments' / f'.{job}.json.dirty'
        assert not mark.exists(), 'the dirty mark was not cleared'


def test_a_bookkeeping_name_is_refused_with_no_owner_on_disk(tmp):
    # With no owner on disk a lookup would admit the name, and the owner's
    # later mint would succeed into a namespace the squatter holds. Only a
    # shape check cannot be raced by a concurrent mint.
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        job = seg_job()
        reserved = f'.{job}.json.dirty'
        assert not (Path(docroot) / 'segments' / job).exists()
        status, body = mint_job(base, TOK, reserved)
        assert (status, body) == (409, {'error': 'job name unavailable'}), (
            status, body)
        assert not (Path(docroot) / 'segments' / reserved).exists()
        status, body = mint_job(base, TOK, job)
        assert status == 200, (status, body)
        status, body = _store_one_segment(base, job, body['sig'])
        assert status == 200, (status, body)


def test_the_reservation_covers_exactly_the_names_the_layout_writes(tmp):
    # The spellings are written out on purpose: deriving them from the
    # constants would follow any drift.
    store = _load_store()
    root = Path(tmp) / 'segments'
    root.mkdir()
    for job in ('relay', 'a.b', 'K-1'):
        assert store._dirty_path(root, job).name == f'.{job}.json.dirty', job
        assert (store.record_temp_path(root, job).name
                == f'.{job}.json.tmp'), job
        for name in (f'.{job}.json.dirty', f'.{job}.json.tmp'):
            assert store.reserved_bookkeeping_name(name), (
                f'the layout writes {name!r} and the mint would accept it')
        assert not store.reserved_bookkeeping_name(f'{job}.json'), job
        assert not store.reserved_bookkeeping_name(job), job


def test_a_case_varied_bookkeeping_name_is_refused(tmp):
    # On a case-insensitive filesystem a varied spelling and
    # `.{job}.json.dirty` are one directory. The owner and suffix limbs are
    # varied separately so neither literal rides on the other's assertion.
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        job = seg_job()
        # NFKD folds the fullwidth stop U+FF0E to `.`, so on a normalising
        # filesystem the last name is `.{job}.json.dirty`; casefold alone would
        # miss it.
        for reserved in (f'.{job.upper()}.json.dirty',
                         f'.{job}.json.DIRTY', f'.{job}.json.TMP',
                         f'.{job}\uff0ejson.DIRTY'):
            status, body = mint_job(base, TOK, reserved)
            assert (status, body) == (
                409, {'error': 'job name unavailable'}), (
                    reserved, status, body)
            assert not (Path(docroot) / 'segments' / reserved).exists(), (
                f'{reserved!r} was refused but its directory was written')


def test_the_fold_does_not_over_refuse_harmless_names(tmp):
    # A fold applied to the length check rather than the comparison would
    # over-refuse the ownerless shapes.
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        for job in ('.json.dirty', '.JSON.DIRTY', '.json.tmp', '.JSON.TMP',
                    f'{seg_job()}.1', f'{seg_job().upper()}.Ts',
                    f'.{seg_job()}.dirty', f'{seg_job()}.json.tmp'):
            status, body = mint_job(base, TOK, job)
            assert status == 200, (job, status, body)
            status, body = _store_one_segment(base, job, body['sig'])
            assert status == 200, (job, status, body)


def test_a_job_whose_derived_names_exceed_the_ceiling_is_refused(tmp):
    # The marker is the longest derived form: job + 12 bytes.
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        status, body = mint_job(base, TOK, 'x' * 229)
        assert (status, body) == (400, {'error': 'bad job'}), (status, body)
        assert not (Path(docroot) / 'segments' / ('x' * 229)).exists()


def test_the_longest_job_with_safe_derived_names_is_accepted(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        status, body = mint_job(base, TOK, 'x' * 228)
        assert status == 200, (status, body)
        status, body = _store_one_segment(base, 'x' * 228, body['sig'])
        assert status == 200, (status, body)


def test_a_segment_write_for_an_over_derived_job_is_refused(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        status, body = post_segment(base, 'x' * 229, 'sig', '0')
        assert status == 400, (status, body)
        assert json.loads(body)['error'] == 'invalid param', body


def test_a_status_query_for_an_over_derived_job_is_refused(tmp):
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, _docroot):
        for target in (
                f'/segment-status?job={"x" * 229}&sig=sig',
                f'/segment-job?token={TOK}&job={"x" * 229}'):
            status, body = _util.get_json(base + target)
            assert (status, body) == (
                400, {'error': 'bad job'}), (status, body)
