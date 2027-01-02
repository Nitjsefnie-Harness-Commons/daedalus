"""Shared lifecycle helpers for files waiting in the command queue."""
import contextlib
import json
import os
import stat
import threading
import time

from daedalus_bridge import atomic_file
from daedalus_bridge import exec_timing
from daedalus_bridge.log_safe import log_safe
from daedalus_bridge.queue_order import next_seq  # re-exported
from daedalus_bridge import path_safety
from daedalus_bridge.token_names import token_name


_lock = threading.Lock()
_claimed = set()
command_fs_lock = threading.Lock()
_cmd_events = {}  # {token: threading.Event}
_cmd_events_lock = threading.Lock()

DASHBOARD_TAB = 'dashboard'
# Keys a live copy may carry that its retry cannot.
_VOLATILE_KEYS = (
    ('_did', '_timing') if exec_timing.ENABLED else ('_did',))

# Set by the stream service (it owns the refusal registry) so the TTL sweep can
# retire a name whose occupant it unlinked.
_name_vacated = None


def command_target_names(token, tab=''):
    rest = f'_{tab}' if tab else ''
    queue_name = path_safety.derived_component(token_name(token) + rest)
    legacy_name = path_safety.derived_component(f'{token}{rest}.json')
    return queue_name, legacy_name


def claim(key):
    # Keys are logical target names: consumers using one spelling cannot both
    # claim. Aliasing is refused in the read, by the identity check in
    # `open_command_candidate`.
    if not isinstance(key, str) or not key:
        raise TypeError('claim key must be a non-empty string')
    with _lock:
        if key in _claimed:
            return False
        _claimed.add(key)
        return True


def release(key):
    with _lock:
        _claimed.discard(key)


@contextlib.contextmanager
def claimed(key):
    owner = claim(key)
    try:
        yield owner
    finally:
        if owner:
            release(key)


def _candidate_refusal(opened, named):
    if not stat.S_ISREG(opened.st_mode):
        return 'candidate is not a regular file'
    if opened.st_nlink != 1:
        return f'candidate carries {opened.st_nlink} names'
    if (named.st_dev, named.st_ino) != (opened.st_dev, opened.st_ino):
        return 'the name stopped naming the opened object'
    return None


def _identity(stat_result):
    # The inode alone does not identify an object: a filesystem may hand a
    # freed inode straight back to the next object at the name. The change time
    # is a best-effort second discriminator: a coarse clock gives two objects
    # in one tick one value, and an outside `utime`/`chmod` re-logs the same
    # object. The sweep's `on_name_vacated` retire decides what ctime cannot;
    # this serves when no retire runs.
    return (stat_result.st_dev, stat_result.st_ino, stat_result.st_ctime_ns)


def _name_identity(path):
    # A refusal that never opened a descriptor still needs an identity, so a
    # later object at the same name is not mistaken for this one. None only
    # when the name cannot be stat'd; two such objects then share the `(name,
    # None)` key and the second is suppressed -- a known residual gap.
    try:
        return _identity(os.lstat(path))
    except OSError:
        return None


def open_command_candidate(path):
    """Open a command file through a descriptor checked against its name.

    Returns ``(stream, None, ident)``, or ``(None, reason, ident)`` when it
    must not be delivered; ``reason`` None means the name named nothing
    (absence, not refusal). ``ident`` is ``(device, inode, change-time)``, so a
    caller recording one refusal per object can tell it from a later one at the
    same name; None only when neither descriptor nor name can be stat'd. A
    symlink is refused by ``O_NOFOLLOW`` where offered (a broken one included)
    and elsewhere by the identity check; a platform without ``O_NOFOLLOW``
    reports a broken link as absence.

    No exception escapes, and a refused file is never removed here. Read with
    the descriptor open, then act with it closed: Windows cannot unlink an open
    file. A parse failure must leave the name in place. """
    # O_NONBLOCK keeps a FIFO named like a command file from hanging the drain
    # on an open with no writer; absent on Windows.
    flags = (os.O_RDONLY | getattr(os, 'O_BINARY', 0)
             | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    try:
        fd = os.open(path, flags)
    except FileNotFoundError:
        return None, None, None
    except OSError as error:
        # No descriptor, so the name's own lstat carries the identity.
        return None, f'cannot open: {log_safe(error)}', _name_identity(path)
    try:
        opened = os.fstat(fd)
        named = os.lstat(path)
    except OSError as error:
        os.close(fd)
        return None, f'cannot check: {log_safe(error)}', _name_identity(path)
    reason = _candidate_refusal(opened, named)
    if reason is not None:
        os.close(fd)
        return None, reason, _identity(opened)
    try:
        return os.fdopen(fd, 'rb'), None, _identity(opened)
    except OSError as error:
        # io.open closes a descriptor it could not wrap.
        return None, f'cannot read: {log_safe(error)}', _identity(opened)


def queue_key(dir_name, name):
    return f'queue:{dir_name}/{name}'


def legacy_key(name):
    return f'legacy:{name}'


def on_name_vacated(callback):
    """Register `callback(key)`, called when the TTL sweep vacates a name.

    The sweep is the one moment that knows a name is free, and a replacement
    object can be indistinguishable from the recorded one (see `_identity`), so
    the registry retires the name here rather than guess. The callback runs
    INSIDE the sweep holding the non-reentrant `command_fs_lock`: it must not
    re-enter that lock and must not raise. """
    global _name_vacated
    _name_vacated = callback


def remove_expired(path, now, ttl, legacy=False):
    if not path.name.endswith(('.json', '.tmp')):
        return
    try:
        if now - path.lstat().st_mtime <= ttl:
            return
        if legacy:
            if (path.name.startswith('.')
                    or not path.name.endswith(('.json', '.json.tmp'))):
                return
            # A refused legacy candidate is retained: unlinking it would take
            # the name from a consumer about to refuse it for the same reason.
            opened, _, _ = open_command_candidate(path)
            if opened is None:
                return
            # A parse failure means a writer may still hold the file mid-write;
            # anything that parses completely is expired like any other aged
            # artifact.
            with opened:
                json.loads(opened.read().decode('utf-8'))
        path.unlink()
        if _name_vacated is not None:
            # The callback runs under command_fs_lock: a raising one must not
            # kill the sweep.
            key = (legacy_key(path.name) if legacy
                   else queue_key(path.parent.name, path.name))
            try:
                _name_vacated(key)
            except Exception:  # pylint: disable=broad-except
                pass
    except (OSError, json.JSONDecodeError, RecursionError, ValueError):
        # Reconsidered on the next pass.
        pass


def _publish(qdir, stem, document):
    # UTF-8 is fixed rather than left to the locale: a code-page file is
    # undecodable on Windows and would stay queued until the TTL sweep. The
    # drain skips dot-prefixed names, so the final name only appears complete.
    # Held under `command_fs_lock`, as is the `next_seq` mint, so a stem cannot
    # be handed out between the temp and the rename that publishes it.
    tmp, destination = qdir / f'.{stem}.tmp', qdir / f'{stem}.json'
    try:
        atomic_file.write_text_retrying(
            tmp, json.dumps(document, ensure_ascii=False), encoding='utf-8')
        atomic_file.replace_atomically(str(tmp), str(destination))
    except (OSError, UnicodeEncodeError):
        # Roll back as result_store's atomic write does, so the zero-byte temp
        # does not sit in the queue until the TTL sweep; this covers the encode
        # failure write_text raises after creating it.
        try:
            tmp.unlink()
        except OSError:
            # Best effort: the publish failure re-raised below is the error the
            # caller needs, and the TTL sweep collects a leftover temp.
            pass
        raise


# Dashboard events: commands/{token}_dashboard/<ms>_<counter>.json. A
# directory, not one file, because concurrent writes to one file truncate each
# other.
def notify_dashboard(cmd_dir, token, payload):
    if path_safety.bad_token(token):
        return
    try:
        queue_name, _ = command_target_names(token, DASHBOARD_TAB)
        dash_dir = path_safety.under(cmd_dir, queue_name, secret=token)
    except ValueError:
        return
    try:
        with command_fs_lock:
            dash_dir.mkdir(parents=True, exist_ok=True)
            # The fan-out drain's cursor orders events by name, so stems must
            # be publish-ordered: both callers take `next_seq` under the lock
            # the publish is taken under.
            event_id = next_seq(cmd_dir)
            # id and kind go AFTER the payload: the client dedups on id, so a
            # publisher must not forge one or the kind.
            _publish(dash_dir, event_id,
                     {**payload, 'id': event_id, 'kind': 'event'})
        event(token).set()
    except Exception as e:
        # By-design residual of the stream connect line: CodeQL alert 124 is a
        # false positive, dismissed on the Security tab; this prefix prints,
        # not the credential.
        print(f'[DASH-NOTIFY-FAIL] '
              f'{path_safety.redacted(log_safe(e), token)}', flush=True)


# PUT /command enqueues into commands/{token}_{tab}/<seq>.json (per-tab) or
# commands/{token}/<seq>.json (broadcast), FIFO. A directory so back-to-back
# commands to one target queue instead of overwriting. Legacy single-file drops
# (commands/{token}[_{tab}].json) are still delivered for the documented
# raw-write escape hatch.


def event(token):
    with _cmd_events_lock:
        ev = _cmd_events.get(token)
        if ev is None:
            ev = threading.Event()
            _cmd_events[token] = ev
        return ev


def _live_duplicate(qdir, cmd, command_ttl):
    # Live means a complete, non-hidden `.json` entry young enough to be
    # delivered (`remove_expired`'s boundary), read through the drain's own
    # descriptor check; a refused or unreadable entry matches nothing.
    now = time.time()
    try:
        entries = sorted(qdir.iterdir())
    except OSError:
        return None
    for path in entries:
        name = path.name
        if name.startswith('.') or not name.endswith('.json'):
            continue  # skip .tmp in-flight writes
        opened, _, _ = open_command_candidate(path)
        if opened is None:
            continue
        with opened:
            if now - os.fstat(opened.fileno()).st_mtime > command_ttl:
                continue
            try:
                parsed = json.loads(opened.read().decode('utf-8'))
            except (OSError, json.JSONDecodeError, RecursionError,
                    ValueError):
                continue
        if isinstance(parsed, dict) and {
                k: v for k, v in parsed.items()
                if k not in _VOLATILE_KEYS} == cmd:
            return name[:-len('.json')], parsed
    return None


def enqueue(cmd_dir, token, tab, cmd, *, command_ttl):
    """Append a command to the target's directory queue.

    Returns ``(delivery_id, duplicate)``. While an identical copy of `cmd` is
    still queued, a retry admits nothing and returns the live delivery's id: a
    caller whose wait timed out cannot retract what it queued, so its retry
    must wait on the first execution. `tab` is checked here, the single place
    it becomes a directory name. """
    if tab and path_safety.unsafe_component(tab):
        raise ValueError(f'unsafe tab component: {tab!r}')
    queue_name, _ = command_target_names(token, tab)
    qdir = path_safety.under(cmd_dir, queue_name, secret=token)
    exec_timing.drop_client_timing(cmd)
    with command_fs_lock:
        qdir.mkdir(parents=True, exist_ok=True)
        live = _live_duplicate(qdir, cmd, command_ttl)
        if live is not None:
            (seq, document), duplicate = live, True
            if exec_timing.ENABLED and '_timing' in document:
                cmd['_timing'] = document['_timing']
        else:
            exec_timing.begin(cmd)
            seq = next_seq(cmd_dir)
            _publish(qdir, seq, {**cmd, '_did': seq})
            duplicate = False
    event(token).set()
    return seq, duplicate


def collect_expired(cmd_dir, ttl):
    now = time.time()
    with command_fs_lock:
        try:
            entries = list(cmd_dir.iterdir())
        except OSError:
            return
        for entry in entries:
            if entry.is_symlink():
                continue
            if not entry.is_dir():
                remove_expired(entry, now, ttl, legacy=True)
                continue
            try:
                children = list(entry.iterdir())
            except OSError:
                continue
            for child in children:
                remove_expired(child, now, ttl)
            try:
                entry.rmdir()
            except OSError:
                # Not empty, or a producer wrote in between.
                pass


def gc_loop(cmd_dir, ttl):
    interval = max(0.05, min(30.0, ttl))
    while True:
        time.sleep(interval)
        collect_expired(cmd_dir, ttl)
