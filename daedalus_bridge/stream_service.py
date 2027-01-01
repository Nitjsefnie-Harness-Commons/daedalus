"""SSE stream lifecycle and command-consumption operations."""
import itertools
import json
import os
import threading
import time

from daedalus_bridge import command_queue
from daedalus_bridge import exec_timing
from daedalus_bridge import legacy_ids
from daedalus_bridge.log_safe import log_safe
from daedalus_bridge import path_safety
from daedalus_bridge import result_store


# {stream id: {'key', 'tab', 'killed', 'subscription', 'cursor'}}. Keyed by a
# per-connection id, not the replacement `key`, so a tabless stream (key None)
# stays visible to health. `killed` set means die.
_active_streams = {}
_stream_ids = itertools.count(1)
_stream_lock = threading.Lock()
_last_delivery_ts = 0.0

EXTENSION_TAB = 'extension'
# The extension's reconnect backoff tops out at 60 s.
RECONNECT_SECONDS = 60
_monotonic = time.monotonic
_started = _monotonic()
_last_browser = {}  # {token: when its last command stream ended}
# {token: [browser id, when its extension stream ended or None]}: a token
# serves one browser at a time, whose tab ids and registry it holds.
_owners = {}
_refused_browser = {}  # {token: when another browser was last refused}

# {(token, did): [frame, stale at, the `killed` event of its stream]}: a dead
# peer accepts a write, so a frame is kept until its result is stored.
_unanswered = {}
_UNANSWERED_LIMIT = 1000
_unanswered_lock = threading.Lock()

# Refused candidates are retained, so without this record the same object would
# log on every drain pass. Key: the candidate's logical name plus the refused
# object's incarnation (device, inode, change-time): the TTL sweep vacates
# names without an alias check, so a different object taking the name logs
# again, and an outside `utime`/`chmod` bumping the change time re-logs once (a
# duplicate log line only). Bounded like result_store's delivery record: past
# the bound the oldest entry is forgotten and logs again.
_refused_candidates = {}
_REFUSED_CANDIDATE_LIMIT = 4096
_refused_lock = threading.Lock()


def refusal_once(key, name, reason, secret=''):
    with _refused_lock:
        if key in _refused_candidates:
            return
        _refused_candidates[key] = None
        while len(_refused_candidates) > _REFUSED_CANDIDATE_LIMIT:
            del _refused_candidates[next(iter(_refused_candidates))]
    print(f'[STREAM] REFUSED '
          f'{path_safety.redacted(log_safe(name), secret)}: '
          f'{path_safety.redacted(log_safe(reason), secret)}', flush=True)


def _forget_vacated(name):
    # The occupant is gone; its record must not suppress a later object.
    with _refused_lock:
        for key in [k for k in _refused_candidates if k[0] == name]:
            del _refused_candidates[key]


command_queue.on_name_vacated(_forget_vacated)


def _admits(token, browser):
    # Call with _stream_lock held. An older extension has no id and gives way.
    owner, ended = _owners.get(token, ('', None))
    now = _monotonic()
    if owner in ('', browser) or (
            ended is not None and now - ended >= RECONNECT_SECONDS):
        return True
    _refused_browser[token] = now
    return False


def admits(token, browser):
    """False while another browser is connected or may still come back."""
    with _stream_lock:
        return _admits(token, browser)


def _take_over(token, browser):
    # Call with _stream_lock held. The last browser may have run its commands.
    if _owners.get(token, (browser,))[0] != browser:
        with _unanswered_lock:
            for key in [key for key in _unanswered if key[0] == token]:
                del _unanswered[key]
    _refused_browser.pop(token, None)
    _owners[token] = [browser, None]


def register(token, tab, browser=''):
    """An *addressed* stream is one connection on one `(token, tab)`: a
    reconnect with an equal key evicts its predecessor. A *subscription* (the
    dashboard, exact target name only) fans out and neither replaces nor is
    replaced; a tabless stream is never replaced. The kind is recorded so the
    dashboard drain can find a token's subscribers and cursors. The caller
    passes both returned values to `unregister`; None
    when another browser holds the token. """
    key = (token, tab) if tab else None
    subscription = tab == command_queue.DASHBOARD_TAB
    killed_event = threading.Event()
    with _stream_lock:
        if tab == EXTENSION_TAB:
            if not _admits(token, browser):
                return None
            _take_over(token, browser)
        # Any number of tabless connections may coexist.
        if key is not None and not subscription:
            for old_id, old in list(_active_streams.items()):
                if old['key'] == key:
                    old['killed'].set()
                    del _active_streams[old_id]
                    print(f'[STREAM] REPLACED tab={tab}', flush=True)
        stream_id = next(_stream_ids)
        _active_streams[stream_id] = {
            'key': key, 'token': token, 'tab': tab, 'killed': killed_event,
            'subscription': subscription, 'cursor': None}
    return stream_id, killed_event


def unregister(stream_id, killed_event):
    with _stream_lock:
        entry = _active_streams.get(stream_id)
        if entry is not None and entry['killed'] is killed_event:
            del _active_streams[stream_id]
            if not entry['subscription']:
                _last_browser[entry['token']] = _monotonic()
            if entry['tab'] == EXTENSION_TAB:
                _owners[entry['token']][1] = _monotonic()


def browser_state(token):
    """`connected` while a stream that takes the token's commands is open, or
    `contested` when another browser was refused meanwhile; `reconnecting`
    while one may still come back, else `absent`."""
    with _stream_lock:
        if any(entry['token'] == token and not entry['subscription']
               for entry in _active_streams.values()):
            refused = _refused_browser.get(token)
            return ('contested' if refused is not None
                    and _monotonic() - refused < RECONNECT_SECONDS
                    else 'connected')
        ended = _last_browser.get(token, _started)
    return ('reconnecting' if _monotonic() - ended < RECONNECT_SECONDS
            else 'absent')


def snapshot():
    with _stream_lock:
        # Connections, not distinct names: two dashboard windows on one token
        # share a tab name and are two live workers.
        return (
            len(_active_streams),
            sorted({entry['tab'] for entry in _active_streams.values()}),
        )


def record_delivery():
    global _last_delivery_ts
    _last_delivery_ts = time.time()


def last_delivery_at():
    return _last_delivery_ts or None


def write_frame(stream, data):
    """Write errors propagate so the caller can tear down the stream."""
    stream.write(f'event: command\ndata: {json.dumps(data)}\n\n'.encode())
    stream.flush()


def _forget_answered(now):
    for key, (_, stale_at, _) in list(_unanswered.items()):
        if now > stale_at or result_store.delivery_recorded(key[1]):
            del _unanswered[key]


def write_remembered(stream, token, killed_event, command_ttl, data):
    """`write_frame`, keeping the frame for `resend_unanswered`."""
    write_frame(stream, data)
    did = data.get('_did')
    if not isinstance(did, str) or not did:
        return
    now = time.time()
    try:  # a queued command's id opens with the millisecond it was sent
        sent = min(now, int(did.split('_')[0]) / 1000)
    except (ValueError, OverflowError):
        sent = now
    with _unanswered_lock:
        _forget_answered(now)
        _unanswered[token, did] = [data, sent + command_ttl, killed_event]
        while len(_unanswered) > _UNANSWERED_LIMIT:
            del _unanswered[next(iter(_unanswered))]


def resend_unanswered(stream, token, killed_event):
    """Write again what another stream of the token was given and no result
    answers; the extension skips a `_did` it has already run."""
    with _unanswered_lock:
        _forget_answered(time.time())
        lost = [kept for (owner, _), kept in _unanswered.items()
                if owner == token and kept[2] is not killed_event]
    for kept in lost:
        exec_timing.stamp(kept[0], 'srv_write_us')
        write_frame(stream, kept[0])
        kept[2] = killed_event
        print(f'[STREAM] RESENT id={log_safe(kept[0].get("id", ""))} '
              f'did={log_safe(kept[0]["_did"])}', flush=True)


def drain_queue(qdir, chrome_tab, killed_event, *, command_ttl,
                frame_writer, secret=''):
    """Deliver ready commands in FIFO order; returns how many were handed to
    `frame_writer`.

    TTL-expired and non-object entries are removed; unreadable or invalid-JSON
    entries stay, since a non-atomic publisher may still be writing them.
    Candidates are read through a descriptor checked against the name they were
    found under, so an aliased entry is never delivered. The write precedes
    unlink, so a failed write leaves the command queued and propagates.
    `secret` names the queue directory and is cut to 8 characters in printed
    lines. """
    if not qdir.is_dir():
        return 0
    count = 0
    try:
        queued_files = sorted(qdir.iterdir())
    except OSError:
        return 0
    for path in queued_files:
        if killed_event and killed_event.is_set():
            break
        name = path.name
        if name.startswith('.') or not name.endswith('.json'):
            continue  # skip .tmp in-flight writes
        # Keyed on the entry's name as found, not on a caller's resolved path.
        key = command_queue.queue_key(qdir.name, name)
        with command_queue.claimed(key) as owned:
            if not owned:
                continue  # another consumer covering this queue has it
            opened, reason, ident = command_queue.open_command_candidate(path)
            if opened is None:
                if reason is not None:
                    refusal_once(
                        (key, ident),
                        f'q={qdir.name}/{name}', reason, secret=secret)
                continue  # absent, or refused: never delivered or unlinked
            # Decide with the descriptor open; unlink only once it closes.
            with opened:
                age = time.time() - os.fstat(opened.fileno()).st_mtime
                expired = age > command_ttl
                deliverable, data = False, {}
                if not expired:
                    try:
                        parsed = json.loads(opened.read().decode('utf-8'))
                    except (OSError, json.JSONDecodeError, RecursionError,
                            ValueError):
                        # An older non-atomic writer may still hold it;
                        # leave it in place, the TTL sweep bounds retries.
                        continue
                    # Readable JSON that is not a command object is dropped
                    # with the expired entries, once the descriptor is closed.
                    if isinstance(parsed, dict):
                        deliverable, data = True, parsed
            if not deliverable:
                try:
                    path.unlink()
                except OSError:
                    pass  # expired either way, or the sweep takes it
                if expired:
                    print(
                        f'[STREAM] TTL-DROP '
                        f'{path_safety.redacted(log_safe(qdir.name), secret)}'
                        f'/{log_safe(name)}', flush=True)
                continue
            if chrome_tab is not None:
                data['chromeTab'] = chrome_tab
            exec_timing.stamp(data, 'srv_write_us')
            frame_writer(data)  # BEFORE unlink
            # A file that will not unlink is redelivered next tick and
            # deduplicated by its `_did`.
            try:
                path.unlink()
            except OSError:
                pass
            record_delivery()
            count += 1
            print(
                f'[STREAM] DELIVERED '
                f'q={path_safety.redacted(log_safe(qdir.name), secret)} '
                f'id={log_safe(data.get("id", ""))} '
                f'did={log_safe(data.get("_did", ""))}', flush=True)
    return count


def subscription_cursor(killed_event):
    """None when the connection is not a live dashboard subscription.

    The cursor is the name of the last entry consumed; the first call seeds it
    to the empty string, before every event name, so a window opening now
    receives the events already queued. It lives in the registry entry because
    the unlink decision must see every live subscriber's position. """
    with _stream_lock:
        for entry in _active_streams.values():
            if entry['killed'] is killed_event:
                if entry['cursor'] is None:
                    entry['cursor'] = ''
                return entry['cursor']
    return None


def advance_subscription(killed_event, name):
    with _stream_lock:
        for entry in _active_streams.values():
            if entry['killed'] is killed_event:
                entry['cursor'] = name
                return


def every_subscription_past(token, name):
    """True once every live dashboard subscription holds a cursor >= name.

    Lexicographic comparison orders these names because `notify_dashboard`
    publishes under the `<ms:013d>_<counter:020d>` stem that
    `command_queue.next_seq` returns, which is publish-ordered: the counter is
    monotonic, and the millisecond prefix is clamped above every parseable
    survivor on disk, so a backwards clock step never puts a later event below
    an earlier one, even across a restart. A stem not so ordered would sort
    below a window's cursor and be dropped as already consumed. A subscription
    registered but not yet drained has no cursor and blocks (conservative); the
    TTL sweep backstops one that never drains. """
    with _stream_lock:
        for entry in _active_streams.values():
            if not entry['subscription'] or entry['key'][0] != token:
                continue
            cursor = entry['cursor']
            if cursor is None or cursor < name:
                return False
    return True


def legacy_claim_key(name):
    """Also the key a refused legacy file is recorded and retired under."""
    return command_queue.legacy_key(name)


def poll_legacy(cmd_dir, token):
    """Takes the claim `drain_legacy_file` takes, so a poll during an SSE drain
    of the same file is answered empty, not a second consumer of one command.
    """
    try:
        _, legacy_name = command_queue.command_target_names(token)
        cmd_file = path_safety.under(cmd_dir, legacy_name, secret=token)
    except ValueError:
        return 400, {'error': 'invalid path component'}
    # Both consumers of one file must land on one key.
    with command_queue.claimed(legacy_claim_key(cmd_file.name)) as owned:
        if not owned:
            return 200, {}
        data = {}
        with command_queue.command_fs_lock:
            opened, reason, ident = command_queue.open_command_candidate(
                cmd_file)
            if opened is None:
                if reason is not None:
                    refusal_once(
                        (legacy_claim_key(cmd_file.name), ident),
                        f'legacy={cmd_file.name}', reason, secret=token)
                return 200, data
            try:
                with opened:
                    candidate = json.loads(
                        opened.read().decode('utf-8'))
            except (OSError, json.JSONDecodeError,
                    RecursionError, ValueError):
                # Answered like an absent file; the TTL sweep takes it.
                return 200, data
            if isinstance(candidate, dict):
                data = candidate
                exec_timing.drop_client_timing(data)
                try:
                    cmd_file.unlink()
                except OSError:
                    # At-least-once: the file stays and a later poll may answer
                    # it again.
                    pass
        return 200, data


def drain_legacy_file(path, chrome_tab, *, command_ttl, frame_writer,
                      secret=''):
    """A malformed visible file may have an open writer from an older
    non-atomic publisher: it stays for the next scan, since deleting it would
    discard the writer's eventual command. The candidate is read through a
    descriptor checked against the name it was found under, so an aliased name
    is never delivered. `secret` names the file and is cut to 8 characters in
    printed lines. """
    # Keyed on the filename as found, as in `drain_queue`.
    with command_queue.claimed(legacy_claim_key(path.name)) as owned:
        if not owned:
            return 0
        opened, reason, ident = command_queue.open_command_candidate(path)
        if opened is None:
            if reason is not None:
                refusal_once((legacy_claim_key(path.name), ident),
                             f'legacy={path.name}', reason, secret=secret)
            return 0  # absent, or refused: left in place
        with opened:
            try:
                age = time.time() - os.fstat(opened.fileno()).st_mtime
                data = json.loads(opened.read().decode('utf-8'))
            except (OSError, json.JSONDecodeError, RecursionError, ValueError):
                return 0
            if not isinstance(data, dict):
                return 0
            expired = age > command_ttl
        if expired:
            # Removal waits until the descriptor above is closed.
            try:
                path.unlink()
            except OSError:
                pass  # expired either way
            return 0
        if chrome_tab is not None:
            data['chromeTab'] = chrome_tab
        legacy_ids.stamp(data, path.name, ident)
        exec_timing.drop_client_timing(data)
        frame_writer(data)  # BEFORE unlink
        # A redelivery is deduplicated by the `_did` stamped above.
        try:
            path.unlink()
        except OSError:
            pass
        else:
            legacy_ids.vacated(path.name)
        record_delivery()
        print(
            f'[STREAM] DELIVERED '
            f'legacy={path_safety.redacted(log_safe(path.name), secret)} '
            f'id={log_safe(data.get("id", ""))}', flush=True)
        return 1


def drain_legacy_ext(cmd_dir, token, killed_event, *,
                     extension_legacy_name, command_ttl, frame_writer):
    """Each command carries its tab in `chromeTab`. The dashboard file and
    `extension_legacy_name` are skipped; the latter is delivered separately,
    untagged. """
    prefix = f'{token}_'
    count = 0
    for path in sorted(cmd_dir.iterdir()):
        if killed_event and killed_event.is_set():
            break
        name = path.name
        if (not path.is_file() or not name.startswith(prefix)
                or not name.endswith('.json')):
            continue
        if path_safety.same_entry(
                path.parent, name, extension_legacy_name):
            continue  # handled separately (no chromeTab tag)
        sub = name[len(prefix):-5]
        if path_safety.same_entry(
                path.parent, name,
                f'{prefix}{command_queue.DASHBOARD_TAB}.json'):
            continue
        count += drain_legacy_file(
            path, sub, command_ttl=command_ttl,
            frame_writer=frame_writer, secret=token)
    return count
