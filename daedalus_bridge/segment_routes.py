"""The `/segment` and `/segment-status` routes and job lookup; `admit_segment`
returns an `Admission` (a tuple), so the handler must tell it from a `(status,
payload)` refusal with `isinstance`."""
import hmac
import pathlib
import threading
import time
from typing import NamedTuple
from urllib.parse import unquote

from daedalus_bridge import atomic_file
from daedalus_bridge.log_safe import log_safe
from daedalus_bridge import path_safety
from daedalus_bridge import segment_store

SEGMENT_DECIMAL_MAX_DIGITS = 20

# Parameters a POST may send as headers, so a job's uploads share one URL.
SEGMENT_PARAM_HEADERS = (('job', 'X-Daedalus-Segment-Job'),
                         ('seg', 'X-Daedalus-Segment-Seg'),
                         ('total', 'X-Daedalus-Segment-Total'))


class Admission(NamedTuple):
    job: str
    segment_index: int
    quota: tuple
    seg_dir: pathlib.Path
    seg_dir_root: pathlib.Path
    # Chosen once at admission: the usage read, quota check and record write
    # must hold ONE lock, and a second lookup could name a different stripe.
    lock: threading.Lock
    # The write refuses a record that no longer holds this sig.
    sig: str
    total: int | None


def header_params(headers, params):
    # Header values are percent-encoded UTF-8. A repeat, or a header beside its
    # query twin, is refused. Returns the merged params, or a refusal.
    names = [name.lower() for name in headers.keys()]
    merged = dict(params)
    for key, header in SEGMENT_PARAM_HEADERS:
        count = names.count(header.lower())
        if count > 1:
            return 400, {'error': f'duplicate {header} header'}
        if count and key in params:
            return 400, {'error': f'conflicting {key}'}
        if count:
            merged[key] = [unquote(headers[header])]
    return merged


def admit_segment(seg_dir_root, params, sig):
    # The poster is page JavaScript in a hostile page's MAIN world, so it holds
    # the job-scoped `sig` minted by POST /segment-job, never the bridge token.
    # The quota travels in the Admission because a record's limits are fixed at
    # mint, so re-reading them under the write lock would cost a file read and
    # settle nothing.
    job = params.get('job', [''])[0]
    seg = params.get('seg', [''])[0]
    total = params.get('total', [''])[0]
    if not job or not seg:
        return 400, {'error': 'missing job or seg'}
    if (seg.isascii() and seg.isdecimal()
            and len(seg) > SEGMENT_DECIMAL_MAX_DIGITS):
        return 400, {'error': 'seg must be a bounded ASCII decimal'}
    if segment_store.unsafe_job_name(job):
        return 400, {'error': 'invalid param'}
    for val in (seg, total):
        if path_safety.unsafe_component(val):
            return 400, {'error': 'invalid param'}
    if not seg.isascii() or not seg.isdecimal():
        return 400, {'error': 'seg must be a bounded ASCII decimal'}
    try:
        segment_index = int(seg)
    except (ValueError, OverflowError):
        return 400, {'error': 'seg must be a bounded ASCII decimal'}

    # `total` is untrusted page-supplied metadata, kept only for
    # `/segment-status`; the server-minted record controls storage.
    try:
        seg_dir = path_safety.under(seg_dir_root, job)
        # Holds the lock because a legacy record has no `max_*` fields until
        # the next mint writes them; a read in that window would get no quota
        # and answer `403 bad sig` for a valid capability.
        lock = segment_store.seg_lock_for(job)
        with lock:
            record = segment_store.record_for_sig(seg_dir_root, job, sig)
            quota = (segment_store.quota(record)
                     if record is not None else None)
    except ValueError:
        return 400, {'error': 'invalid param'}
    if quota is None:
        return 403, {'error': 'bad sig'}
    if segment_index > quota[0]:
        return 400, {'error': 'seg out of range'}
    # Decided once here so a refusal is a 400 about the request, not a storage
    # error later.
    return Admission(
        job, segment_index, quota, seg_dir, seg_dir_root, lock, sig,
        _stated_total(total))


def _stated_total(text):
    if (text.isascii() and text.isdecimal()
            and len(text) <= SEGMENT_DECIMAL_MAX_DIGITS):
        return int(text) or None
    return None


def _holds(record, sig):
    held = record.get('sig') if record is not None else None
    return (isinstance(held, str) and held.isascii()
            and hmac.compare_digest(held, sig))


def store_segment(raw, admission):
    # Admission settled the capability, shapes and quota. The listing, byte sum
    # and write are atomic under this job's own stripe, so two segments cannot
    # both spend the same remaining bytes.
    (job, segment_index, quota, seg_dir, seg_dir_root, lock, sig,
     total) = admission
    _, max_count, max_bytes = quota
    marks = segment_store.timing_marks()
    with lock:
        if marks is not None:
            marks.append(('acquire', time.perf_counter()))
        filename = f'{segment_index:06d}.ts'
        tmp = seg_dir / f'.{filename}.tmp'
        final = seg_dir / filename
        try:
            # Totals change with every write, unlike the quota, so they are
            # read under this lock.
            try:
                record = segment_store.load_record(seg_dir_root, job)
            except segment_store.SegmentRecordError:
                record = None
            else:
                if not _holds(record, sig):
                    # swept, or swept and re-minted, since admission
                    return 403, {'error': 'bad sig'}
            seg_dir.mkdir(parents=True, exist_ok=True)
            trusted = (record is not None
                       and not segment_store.needs_recount(seg_dir_root, job))
            usage = segment_store.usage(record) if trusted else None
            if usage is None:
                # A job minted before totals were kept, or whose last
                # write_usage never confirmed landing: the record is untrusted
                # and this is the path's only scan.
                usage = segment_store.recount(seg_dir)
                if usage is None:
                    return 500, {'error': 'segment storage failure'}
                # Persisted even if this write is rejected: a rejection skips
                # the write_usage below, so every later one would repeat the
                # full scan.
                segment_store.write_usage(seg_dir_root, job, *usage)
            stored_count, stored_bytes = usage
            if marks is not None:
                marks.append(('usage', time.perf_counter()))
            # One stat, for the one file this request may be replacing.
            try:
                replaced_bytes = final.stat().st_size
                replacing = True
            except FileNotFoundError:
                replaced_bytes = 0
                replacing = False
            if marks is not None:
                marks.append(('replaced', time.perf_counter()))
            if not replacing and stored_count >= max_count:
                return 413, {'error': 'segment count limit exceeded'}
            if stored_bytes - replaced_bytes + len(raw) > max_bytes:
                return 413, {'error': 'job byte limit exceeded'}
            # Marked before publishing: once the .ts lands, storage can
            # disagree with the record, and a crash before write_usage must
            # leave a trace. If the mark cannot be made the write is refused
            # rather than let through unaccounted.
            if not segment_store.mark_dirty(seg_dir_root, job):
                return 500, {'error': 'segment storage failure'}
            try:
                atomic_file.write_bytes_retrying(tmp, raw)
                atomic_file.replace_atomically(tmp, final)
            finally:
                try:
                    tmp.unlink()
                except FileNotFoundError:
                    # os.replace consumed it, which is the success path.
                    pass
            if marks is not None:
                marks.append(('write', time.perf_counter()))
            segment_store.write_usage(
                seg_dir_root, job,
                stored_count + (0 if replacing else 1),
                stored_bytes - replaced_bytes + len(raw), total)
            if marks is not None:
                marks.append(('record', time.perf_counter()))
                segment_store.log_timing(
                    log_safe(job), stored_count, marks)
        except OSError:
            return 500, {'error': 'segment storage failure'}
    print(f'[SEGMENT] {job}/{filename} ({len(raw)} bytes)', flush=True)
    return 200, {'ok': True}


def segment_status(seg_dir_root, params, sig):
    job = params.get('job', [''])[0]
    if not job or segment_store.unsafe_job_name(job):
        return 400, {'error': 'bad job'}
    # One guard for both joins: the directory and the record are separate and
    # either can leave the namespace.
    try:
        seg_dir = path_safety.under(seg_dir_root, job)
        record = segment_store.record_for_sig(seg_dir_root, job, sig)
    except ValueError:
        return 400, {'error': 'bad job'}
    if record is None:
        # Unknown job and wrong sig get the same answer: no existence oracle.
        return 403, {'error': 'bad sig'}
    try:
        done = sorted(int(f.stem) for f in seg_dir.iterdir()
                      if f.suffix == '.ts' and f.stem.isascii()
                      and f.stem.isdecimal()) if seg_dir.is_dir() else []
    except OSError:
        return 500, {'error': 'segment storage failure'}
    answer = {'done': done, 'count': len(done)}
    if 'total' in record:
        answer['total'] = record['total']
    return 200, answer


def lookup_job(seg_dir_root, token, params):
    # Unlike POST this never mints, so a typo cannot leave a permanent record.
    # It takes the bridge token, so an absent job is reported as absent; GET
    # /segment-status must conflate "no such job" with "wrong sig" to avoid
    # being an existence oracle.
    job = params.get('job', [''])[0]
    if not job or segment_store.unsafe_job_name(job):
        return 400, {'error': 'bad job'}
    with segment_store.seg_lock_for(job):
        try:
            record = segment_store.load_record(seg_dir_root, job)
        except ValueError:
            return 400, {'error': 'bad job'}
        except segment_store.SegmentRecordError:
            return 500, {'error': 'segment storage failure'}
        if record is None:
            return 404, {'error': 'no such job'}
        if record.get('token') != token:
            return 409, {'error': 'job owned by a different token'}
        sig = record.get('sig', '')
        if not isinstance(sig, str) or not sig or not sig.isascii():
            return 409, {'error': 'job record cannot resume'}
    return 200, {'ok': True, 'sig': sig}
