"""`POST /segment-job`: mint or resume an HLS relay job; quotas arrive as
`JobQuotas`, so the route reads no configuration."""
import contextlib
import json
import os
from typing import NamedTuple

from daedalus_bridge import atomic_file
from daedalus_bridge import path_safety
from daedalus_bridge import segment_store


class JobQuotas(NamedTuple):
    max_index: int
    max_count: int
    max_bytes: int


def mint_job(seg_dir_root, token, body, quotas):
    # Idempotent for the owning token (the relay is resumable): re-minting
    # returns the
    # same sig. A job owned by another token answers 409.
    job = body.get('job', '')
    if not job or segment_store.unsafe_job_name(job):
        return 400, {'error': 'bad job'}
    if segment_store.reserved_bookkeeping_name(job):
        # Same answer as a collision refusal, so the reservation is no oracle
        # for names in use.
        return 409, {'error': 'job name unavailable'}
    with segment_store.seg_lock_for(job):
        try:
            record = segment_store.load_record(seg_dir_root, job)
            job_dir = path_safety.under(seg_dir_root, job)
            tmp = segment_store.record_temp_path(seg_dir_root, job)
            record_path = segment_store.record_path(seg_dir_root, job)
        except ValueError:
            return 400, {'error': 'bad job'}
        except segment_store.SegmentRecordError:
            return 500, {'error': 'segment storage failure'}
        if record is not None:
            if record.get('token') != token:
                return 409, {'error': 'job owned by a different token'}
            sig = record.get('sig', '')
            if not isinstance(sig, str) or not sig or not sig.isascii():
                return 409, {'error': 'job record cannot resume'}
            quota = segment_store.quota(record)
            if quota is not None:
                # Reconcile on resume: recounting is O(files), so it belongs
                # here (once per
                # resume) and not on the per-segment path. It sweeps temps from
                # crashed
                # writes and heals a crash between publishing a segment and
                # recording it.
                reconciled = segment_store.recount(job_dir)
                if reconciled is not None and (
                        record.get('stored_count'),
                        record.get('stored_bytes')) != reconciled:
                    segment_store.mark_dirty(seg_dir_root, job)
                    segment_store.write_usage(seg_dir_root, job, *reconciled)
                with contextlib.suppress(OSError):  # a resume is activity
                    os.utime(record_path)
                return 200, {'ok': True, 'sig': sig}

            max_index, max_count, max_bytes = quotas
            quota_fields = (
                'max_segment_index', 'max_segment_count', 'max_bytes')
            if any(field in record for field in quota_fields):
                return 409, {'error': 'job record cannot resume'}
            if any(value < 0 for value in (
                    max_index, max_count, max_bytes)):
                return 409, {'error': 'job record cannot resume'}

            try:
                if not job_dir.is_dir():
                    return 409, {'error': 'job record cannot resume'}
                segment_files = [
                    path for path in job_dir.iterdir()
                    if path.is_file() and path.suffix == '.ts'
                ]
                stored_bytes = sum(
                    path.stat().st_size for path in segment_files)
            except OSError:
                return 500, {'error': 'segment storage failure'}
            stored_indices = [
                int(path.stem) for path in segment_files
                if path.stem.isascii() and path.stem.isdecimal()
            ]
            if (len(segment_files) > max_count
                    or stored_bytes > max_bytes
                    or any(index > max_index
                           for index in stored_indices)):
                return 409, {'error': 'legacy job exceeds current quotas'}

            record = {
                **record,
                'max_segment_index': max_index,
                'max_segment_count': max_count,
                'max_bytes': max_bytes,
                # Already counted above, so seeding the totals spares the first
                # write a recount.
                'stored_count': len(segment_files),
                'stored_bytes': stored_bytes,
            }
            try:
                atomic_file.write_text_retrying(tmp, json.dumps(record))
                atomic_file.replace_atomically(tmp, record_path)
            except OSError:
                try:
                    tmp.unlink()
                except OSError:
                    # The 500 is the answer; the next write to this job
                    # overwrites the temp.
                    pass
                return 500, {'error': 'segment storage failure'}
            return 200, {'ok': True, 'sig': sig}
        # Counted, not assumed empty: a record can be deleted while its
        # directory survives,
        # and seeding zero would hand the job a budget it already spent. Also
        # sweeps
        # temps left by a crashed write.
        seeded = segment_store.recount(job_dir)
        seeded_count, seeded_bytes = seeded if seeded is not None else (0, 0)
        record = segment_store.new_record(
            token, quotas, seeded_count, seeded_bytes)
        sig = record['sig']
        made_dir = not job_dir.exists()
        try:
            job_dir.mkdir(parents=True, exist_ok=True)
            atomic_file.write_text_retrying(tmp, json.dumps(record))
            atomic_file.replace_atomically(tmp, record_path)  # publish
        except OSError:
            # Job names may contain dots, so the flat namespace collides in
            # either minting
            # order ('a' then 'a.json': mkdir hits the 'a.json' record file;
            # 'a.json' then
            # 'a': os.replace targets the 'a.json' directory). Roll back the
            # half-publish:
            # the tmp record, and the job directory when this call created it.
            try:
                tmp.unlink()
            except OSError:
                # The 409 is the answer either way; the next mint overwrites
                # the temp.
                pass
            if made_dir:
                try:
                    job_dir.rmdir()
                except OSError:
                    # Only this call's own empty directory is removed.
                    pass
            return 409, {'error': 'job name unavailable'}
    return 200, {'ok': True, 'sig': sig}
