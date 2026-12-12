"""Segment job records and HLS segment usage accounting."""
import os, json, hmac, secrets, threading, time, unicodedata

from daedalus_bridge import atomic_file
from daedalus_bridge import delivery_stripes
from daedalus_bridge.env_config import debug_timing
from daedalus_bridge import path_safety


# Neither a root nor a limit: a module-level switch read once at import.
DEBUG_TIMING = debug_timing()


# Layout: segments/<job>/ holds the .ts files; segments/<job>.json records the
# owning token, the minted capability (sig) and the fixed quotas. The page
# JavaScript relay presents sig, not the bridge token, because the visited page
# can read anything that script carries.
#
# Locks are stripes of a fixed table, not entries keyed by job name: names are
# caller-chosen and unbounded. Jobs sharing a stripe wait on each other, as
# `result_store` accepts for delivery results; a keyed mapping leaves nothing
# to compute offline.
#
# The key must put every pair of names that could be ONE filesystem entry on
# one stripe, or they lose mutual exclusion. Both are folded before hashing:
# the record affix (`a`, `a.json`) and case plus normalisation (`Foo`/`foo`,
# composed/decomposed). The bookkeeping names a job spends are refused at mint
# (`reserved_bookkeeping_name`); nothing here touches a fifth kind of name.
# The one equivalence the fold misses is named in `_job_chain_root`.
SEGMENT_LOCK_STRIPES = 64
seg_locks = tuple(threading.Lock() for _ in range(SEGMENT_LOCK_STRIPES))

_RECORD_AFFIX = '.json'
_MARK_AFFIX = '.dirty'
_TEMP_AFFIX = '.tmp'

# The two names a job spends beside its record. Paths and the mint's refusal
# both derive from here, so a changed record affix moves them together.
_BOOKKEEPING_SUFFIXES = (f'{_RECORD_AFFIX}{_MARK_AFFIX}',
                         f'{_RECORD_AFFIX}{_TEMP_AFFIX}')


def unsafe_job_name(job):
    # Derived forms get the byte ceiling only: a dot-leading job's marker `..`
    # is a legal component.
    forms = (f'{job}{_RECORD_AFFIX}',
             *(f'.{job}{suffix}' for suffix in _BOOKKEEPING_SUFFIXES))
    return (path_safety.unsafe_component(job)
            or max(len(form.encode('utf-8')) for form in forms)
            > path_safety.MAX_COMPONENT_BYTES)


def record_temp_path(seg_dir_root, job):
    # The mint, `write_usage` and the mint's refusal all use this one name.
    return path_safety.under(
        seg_dir_root, f'.{job}{_RECORD_AFFIX}{_TEMP_AFFIX}')


def _folded(name):
    """The one fold shared by the lock key and the mint's refusal.

    A second normalisation would let the accepted `.a.json.DIRTY` through
    beside the refused `.a.json.dirty`: one directory on a case-insensitive
    filesystem, parked where `mark_dirty` must write, so every later write for
    the owner answers 500.
    """
    return unicodedata.normalize('NFKD', name).casefold()


def reserved_bookkeeping_name(job):
    """Whether `job` is `.{K}.json.dirty` or `.{K}.json.tmp` for some job K.

    A job K owns `K`, `K.json`, `.{K}.json.dirty` and `.{K}.json.tmp`.
    Minting one of the last two as a job parks a directory where K's owner
    must write a file, so every segment write for K answers 500.

    The test is the name's shape, not the disk: a disk lookup answers
    differently depending on which of the two jobs is minted first, and the
    shape needs no stat and cannot be raced.

    `.json.dirty` and `.json.tmp` have no K and stay mintable.
    """
    # Same folded name as the lock key. The length test on the folded form
    # keeps every case variant of `.json.dirty` mintable.
    folded = _folded(job)
    if not folded.startswith('.'):
        return False
    return any(folded.endswith(suffix) and len(folded) > len(suffix) + 1
               for suffix in _BOOKKEEPING_SUFFIXES)


def _job_chain_root(job):
    """The name whose chain of `<job>.json` descendants `job` belongs to.

    The namespace is flat: job `a`'s record `a.json` is the directory of job
    `a.json`, so every chain member takes one stripe. Case and normalisation
    are folded before the strip because a case-insensitive or normalising
    filesystem makes `Foo`/`foo` one entry (`os.path.normcase` cannot see
    that) and `Foo.JSON` meets `foo.json`.

    The final `_folded` pass is redundant (0 non-fixpoints over all 1,114,112
    code points against four affix templates;
    `test_the_chain_root_is_a_fixpoint` pins why) and kept because folding
    more is the safe direction: a spurious shared stripe costs a wait, a
    missed one loses mutual exclusion.

    Not covered: NTFS short-name (8.3) aliases. A job named `Abcdef~1` and the
    job whose long name generates that alias are one directory under two keys;
    crafting that takes an authenticated caller.
    """
    root = _folded(job)
    while root.endswith(_RECORD_AFFIX):
        root = root[:-len(_RECORD_AFFIX)]
    return _folded(root)


def seg_lock_for(job):
    """Return the lock that serializes one segment job's storage.

    The only function that turns a job name into a lock: every caller must
    pass the job name it was given, unchanged, or the sites stop agreeing.
    `admit_segment` and `store_segment` take the lock from the admission,
    which carries it. Callers take this one lock and nothing else, so there
    is no acquisition order.

    The mapping is per-process (`delivery_stripes` seeds it from a secret at
    import), so exclusion holds only within one bridge. `server.py`'s
    `data_root_lock` refuses a second bridge over one data root; this module
    relies on that and does not enforce it.
    """
    index = delivery_stripes.stripe_index(
        _job_chain_root(job).encode('utf-8', 'surrogatepass'),
        SEGMENT_LOCK_STRIPES)
    return seg_locks[index]


def record_path(seg_dir_root, job):
    """Raises ValueError like `under`; routes have already answered for a bad
    job name, so a containment failure joins that answer, not a storage error.
    """
    return path_safety.under(seg_dir_root, f'{job}{_RECORD_AFFIX}')


class SegmentRecordError(Exception):
    """A job record exists but could not be read as one."""


def load_record(seg_dir_root, job):
    """Return `job`'s JSON object, or None when there is no record at all.

    An unreadable record raises instead: the mint reads None as "no such job
    yet" and would write a fresh owner and capability over it, destroying the
    resume identity.
    """
    path = record_path(seg_dir_root, job)
    if not path.is_file():
        # Includes the dotted-name collision where this record path is another
        # job's directory, which the mint answers as an unavailable name.
        # Asked of the path, not by exception type: reading a directory raises
        # IsADirectoryError on Linux and PermissionError on Windows.
        return None
    try:
        raw = path.read_text(encoding='utf-8')
    except FileNotFoundError:
        return None
    except OSError as why:
        raise SegmentRecordError('record unreadable') from why
    try:
        record = json.loads(raw)
    except (json.JSONDecodeError, ValueError, RecursionError) as why:
        raise SegmentRecordError('record is not JSON') from why
    if not isinstance(record, dict):
        raise SegmentRecordError('record is not an object')
    return record


def record_for_sig(seg_dir_root, job, sig):
    try:
        record = load_record(seg_dir_root, job)
    except SegmentRecordError:
        # Fail closed; this path never writes, so the corrupt record survives
        # for the mint to answer for.
        return None
    expected = record.get('sig', '') if record else ''
    # compare_digest raises TypeError on non-ASCII str and sig arrives as a
    # query string, so both sides are gated first.
    if not isinstance(expected, str) or not expected or not expected.isascii():
        return None
    if not sig or not sig.isascii():
        return None
    return record if hmac.compare_digest(expected, sig) else None


def sig_ok(seg_dir_root, job, sig):
    return record_for_sig(seg_dir_root, job, sig) is not None


def quota(record):
    max_index = record.get('max_segment_index')
    max_count = record.get('max_segment_count')
    max_bytes = record.get('max_bytes')
    if (not isinstance(max_index, int) or isinstance(max_index, bool)
            or max_index < 0):
        return None
    if (not isinstance(max_count, int) or isinstance(max_count, bool)
            or max_count < 0):
        return None
    if (not isinstance(max_bytes, int) or isinstance(max_bytes, bool)
            or max_bytes < 0):
        return None
    return max_index, max_count, max_bytes


def usage(record):
    """None means "not recorded yet": a job minted before totals were kept,
    which one recount converts. Never zero, which an empty job also records.
    """
    count = record.get('stored_count')
    stored = record.get('stored_bytes')
    # Checked one at a time: a loop hides the narrowing from a type checker.
    if not isinstance(count, int) or isinstance(count, bool) or count < 0:
        return None
    if not isinstance(stored, int) or isinstance(stored, bool) or stored < 0:
        return None
    return count, stored


def recount(seg_dir):
    """Expensive; only for converting a job whose record predates the totals
    and for the sweep of temps a crash left behind, never per segment.

    Returns None when the directory cannot be enumerated, so each caller
    answers in its own terms.
    """
    count = 0
    stored = 0
    try:
        entries = list(seg_dir.iterdir())
    except FileNotFoundError:
        return 0, 0
    except OSError:
        # A dotted job name can make this directory another job's record
        # file; the caller's existing refusal answers it.
        return None
    for path in entries:
        if path.name.startswith('.') and path.name.endswith('.ts.tmp'):
            try:
                path.unlink()
            except OSError:
                # Invisible to the .ts accounting, not worth failing a write.
                pass
            continue
        if path.suffix != '.ts':
            continue
        try:
            stat = os.stat(path)
        except OSError:
            continue
        if not stat.st_mode & 0o170000 == 0o100000:
            continue
        count += 1
        stored += stat.st_size
    return count, stored


def new_record(token, quotas, stored_count=0, stored_bytes=0):
    # `quotas` is positional so this module need not import the route module
    # that names its fields.
    max_index, max_count, max_bytes = quotas
    return {
        'token': token,
        'sig': secrets.token_urlsafe(32),
        'max_segment_index': max_index,
        'max_segment_count': max_count,
        'max_bytes': max_bytes,
        'stored_count': stored_count,
        'stored_bytes': stored_bytes,
    }


def _dirty_path(seg_dir_root, job):
    return record_path(seg_dir_root, job).with_name(
        f'.{job}{_RECORD_AFFIX}{_MARK_AFFIX}')


def needs_recount(seg_dir_root, job):
    """The mark goes down before the write it guards, so it survives a failed
    write or a crash, both of which leave the old totals; `write_usage` clears
    it once the replace has landed.
    """
    return _dirty_path(seg_dir_root, job).exists()


def mark_dirty(seg_dir_root, job):
    """Returns whether the marker landed. A caller about to make stored bytes
    disagree with the record must know first: proceeding after a swallowed
    failure leaves neither a marker nor a correct record if the write fails.
    """
    try:
        atomic_file.write_text_retrying(_dirty_path(seg_dir_root, job), '')
    except OSError:
        return False
    return True


def write_usage(seg_dir_root, job, count, stored):
    """Read-modify-write under the caller's lock. An unreadable record is left
    alone: only the mint may answer for corruption, and overwriting would
    destroy the owner and capability a resume depends on.

    Callers call `mark_dirty` themselves before the segment publish or recount
    that makes this update necessary; this only clears the mark, once the
    record write has landed.
    """
    try:
        record = load_record(seg_dir_root, job)
    except SegmentRecordError:
        return
    if record is None:
        return
    path = record_path(seg_dir_root, job)
    dirty = _dirty_path(seg_dir_root, job)
    record['stored_count'] = count
    record['stored_bytes'] = stored
    tmp = record_temp_path(seg_dir_root, job)
    try:
        atomic_file.write_text_retrying(tmp, json.dumps(record))
        atomic_file.replace_atomically(tmp, path)
    except OSError:
        # The record keeps its previous totals; the caller's mark keeps the
        # next read from trusting them.
        try:
            tmp.unlink()
        except OSError:
            pass  # the next write of this record reuses the same temp name
        return
    try:
        dirty.unlink()
    except OSError:
        pass  # a stale mark just costs one extra recount, never a missed one


def log_timing(job, stored, marks):
    # The measured total prints beside the sum of the parts: a gap is an
    # unmeasured phase.
    if not DEBUG_TIMING:
        return
    # Each mark is named for the phase that ENDS at it.
    parts = [(name, (ts - marks[i][1]) * 1000)
             for i, (name, ts) in enumerate(marks[1:])]
    total_ms = (marks[-1][1] - marks[0][1]) * 1000
    print(f'[SEGMENT-TIMING] {job} stored={stored} '
          + ' '.join(f'{name}={ms:.2f}' for name, ms in parts)
          + f' parts={sum(ms for _n, ms in parts):.2f} total={total_ms:.2f}',
          flush=True)


def timing_marks():
    return [('enter', time.perf_counter())] if DEBUG_TIMING else None
