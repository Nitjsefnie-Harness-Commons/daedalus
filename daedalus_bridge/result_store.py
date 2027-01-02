"""Atomic result slots and retained delivery-result files."""
import os, json, threading, time, uuid

from daedalus_bridge import atomic_file
from daedalus_bridge.delivery_stripes import stripe_index
from daedalus_bridge import path_safety
from daedalus_bridge.token_names import token_name


# Derived from the results root so a root and a delivery directory cannot name
# two trees.
DELIVERY_SUBDIR = 'deliveries'

# POST replacement and conditional GET consumption share this lock so a newer
# result cannot land between the consumer's generation check and unlink.
result_lock = threading.Lock()
DELIVERY_LOCK_STRIPES = 64
delivery_locks = tuple(
    threading.Lock() for _ in range(DELIVERY_LOCK_STRIPES))

# Same-stripe writes serialize, so a write waits out another target's write
# on its stripe. Discovering a shared stripe by that timing is accepted: the
# keyed mapping (`delivery_stripes`) leaves nothing to compute offline, and a
# per-target lock table would be unbounded over attacker-controlled names.


def delivery_root(res_dir):
    return res_dir / DELIVERY_SUBDIR


def delivery_stripe_key(target_dir):
    # Keyed on the directory's device and inode, not its name: `realpath` keeps
    # the caller's spelling, so `Foo` and `foo` on a case-insensitive parent
    # would take two locks and lose the serialization. None means no entry to
    # stripe on. A name-keyed stripe for a missing directory is one the writer
    # never takes (it creates the entry first), so a consume could destroy a
    # delivery a publish reported stored; the caller that gets None touches no
    # delivery files. An existing entry with no inode number is keyed on its
    # name: over-serialized, which a mutual-exclusion device may err toward.
    if not isinstance(target_dir, os.PathLike):
        # A bare name resolves against the working directory, taking a stripe
        # nobody named.
        raise TypeError('delivery stripe takes a directory, not a name')
    try:
        info = os.stat(target_dir)
    except OSError:
        return None
    if not info.st_ino:
        return os.fsencode(os.path.basename(os.fspath(target_dir)))
    return f'{info.st_dev}:{info.st_ino}'.encode()


def delivery_lock_for(target_dir):
    # Callers hold the resolved directory first; see `delivery_stripe_key` for
    # None.
    key = delivery_stripe_key(target_dir)
    if key is None:
        return None
    index = stripe_index(key, DELIVERY_LOCK_STRIPES)
    return delivery_locks[index]


def atomic_result_write(path, data):
    tmp = path.parent / f'.result-{uuid.uuid4().hex}.tmp'
    try:
        atomic_file.write_bytes_retrying(tmp, data)
        atomic_file.replace_atomically(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            # Raising here would replace the error that explains the failure.
            pass
        raise


def result_key(token, tab=''):
    return token_name(token) + (f'_{tab}' if tab else '')


def slot_path(res_dir, token, tab=''):
    return path_safety.under(
        res_dir,
        path_safety.derived_component(f'{result_key(token, tab)}.json'),
        secret=token)


def delivery_result_paths(res_dir, token, tab, did):
    if (not isinstance(did, str) or not did
            or path_safety.unsafe_component(did)):
        raise ValueError('invalid delivery id')
    root = delivery_root(res_dir)
    key = path_safety.derived_component(result_key(token, tab))
    delivery_dir = path_safety.under(root, key, secret=token)
    # Refuse an alias: the resolved directory must be the entry this key names,
    # under the filesystem's own spelling, not a name standing in for another
    # entry.
    alias_attempts = []
    parent_matches = path_safety.same_path(
        delivery_dir.parent, root, alias_attempts)
    if (not parent_matches
            or not path_safety.same_entry(
                delivery_dir.parent, key, delivery_dir.name,
                deny_symlink=True)):
        path_safety.log_path_refusal(
            'alias', root, (key,), alias_attempts, secret=token)
        raise ValueError('delivery target is an alias')
    delivery_file = path_safety.under(
        delivery_dir, path_safety.derived_component(f'{did}.json'),
        secret=token)
    return delivery_dir, delivery_file


def _present(path):
    # Path.exists() re-raises a stat that failed for a reason other than
    # absence (permission error, stale network handle), which would leave the
    # caller with no response; "could not tell" reads as absent.
    try:
        return os.path.exists(path)
    except OSError:
        return False


def find_delivery_result(res_dir, token, tab, did):
    delivery_dir, delivery_file = delivery_result_paths(
        res_dir, token, tab, did)
    if tab or _present(delivery_file):
        return delivery_dir, delivery_file, tab
    root = delivery_root(res_dir)
    prefix = f'{token_name(token)}_'
    try:
        with os.scandir(root) as entries:
            names = sorted(
                entry.name for entry in entries
                if entry.name.startswith(prefix)
                and entry.is_dir(follow_symlinks=False))
    except OSError:
        names = []
    for name in names:
        try:
            candidate_dir = path_safety.under(
                root, path_safety.derived_component(name), secret=token)
            candidate_file = path_safety.under(
                candidate_dir, path_safety.derived_component(f'{did}.json'),
                secret=token)
        except ValueError:
            continue
        if _present(candidate_file):
            return candidate_dir, candidate_file, name[len(prefix):]
    return delivery_dir, delivery_file, ''


_delivery_order = {'stamp': 0}
_delivery_order_lock = threading.Lock()


def scan_delivery_results(delivery_dir):
    entries = []
    try:
        with os.scandir(delivery_dir) as directory:
            for entry in directory:
                if not entry.name.endswith('.json'):
                    continue
                try:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    stamp = entry.stat(follow_symlinks=False).st_mtime_ns
                except OSError:
                    continue
                entries.append((stamp, entry.name))
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError:
        return None
    return entries


def mark_delivery_result(path, entries):
    highest = (max((stamp for stamp, _name in entries), default=0)
               if entries is not None else 0)
    with _delivery_order_lock:
        stamp = max(time.time_ns(), _delivery_order['stamp'] + 1,
                    highest + 1)
        try:
            os.utime(path, ns=(stamp, stamp))
        except OSError:
            return None
        _delivery_order['stamp'] = stamp
    return stamp


def evict_delivery_results(delivery_dir, entries, max_results):
    if not max_results or len(entries) <= max_results:
        return
    ordered = sorted(entries, key=lambda item: item[0])
    boundary = ordered[-max_results][0]
    names = [name for stamp, name in entries if stamp < boundary]
    for name in names:
        try:
            (delivery_dir / name).unlink()
        except FileNotFoundError:
            # A consumer took it between the scan and here.
            pass


def read_result_file(path, consume, expected):
    if not path.exists():
        return {'pending': True}, ''
    data = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError('result slot is not a JSON object')
    generation = data.get('resultGeneration', '')
    if consume and expected and generation != expected:
        return {'consumed': False}, ''
    if consume:
        path.unlink()
        response = ({'consumed': True, 'resultGeneration': generation}
                    if expected else data)
        return response, data.get('deliveryId', '')
    return data, ''


def remove_matching_result_file(path, generation):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (FileNotFoundError, OSError, json.JSONDecodeError, ValueError):
        return
    if isinstance(data, dict) and data.get('resultGeneration') == generation:
        try:
            path.unlink()
        except OSError:
            # Best effort: the response is already determined by the consumed
            # copy, and FileNotFoundError is the ordinary case (another consume
            # or an eviction got there).
            pass


# Accepted delivery ids, newest last. background.js retries a result POST whose
# response it never saw with the same delivery id, and without this the retry
# would republish a finished result over a newer one. Bounded because the
# bridge runs for weeks; a forgotten id's retries are long over.
_accepted_deliveries = {}
_ACCEPTED_DELIVERY_LIMIT = 4096


def delivery_recorded(did):
    return did in _accepted_deliveries


def record_delivery(did):
    # Called only after both slots are written and under result_lock with the
    # membership test, so a failed write never counts as stored and racing
    # retries cannot both see it absent.
    _accepted_deliveries[did] = None
    while len(_accepted_deliveries) > _ACCEPTED_DELIVERY_LIMIT:
        del _accepted_deliveries[next(iter(_accepted_deliveries))]
