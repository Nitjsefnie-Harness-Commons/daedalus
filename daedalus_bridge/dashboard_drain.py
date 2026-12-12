"""Non-destructive fan-out drain behind the dashboard event stream."""
import json
import os
import time

from daedalus_bridge import command_queue
from daedalus_bridge.log_safe import log_safe
from daedalus_bridge import path_safety
from daedalus_bridge import stream_service


def _unlink(path):
    try:
        path.unlink()
    except OSError:
        pass  # the peer or the sweep took it


def drain_dashboard(qdir, token, killed_event, *, command_ttl,
                    frame_writer, secret=''):
    """Fan one dashboard stream out to this connection.

    Every window on a token gets every event, so unlike `drain_queue` an
    entry is unlinked only once every live subscription's cursor is at or
    past it (cursor and registry queries live in `stream_service`), or the
    TTL takes it. Returns the number of events handed to `frame_writer`.

    The drain delivers a prefix and never advances its cursor past an entry
    it did not consume. The first unresolved entry (claim held, refused or
    unparseable) stops the scan: passing it would strand it below the
    cursor, where the join unlinks it -- a lost event, a refused object
    removed outside the registry's retire path, or an unparseable file
    dropped before its TTL.

    The stall is bounded by the head's shape. A contended claim clears when
    the holder releases it. An unparseable head clears by the drain's own
    age check within the command TTL. A refused head (e.g. a symlink) is
    never opened, so only `command_queue.remove_expired`, run by `gc_loop`,
    can vacate it: the command TTL plus up to one sweep interval, about
    120 s at the 90 s / 30 s defaults.
    """
    if not qdir.is_dir():
        return 0
    try:
        queued_files = sorted(qdir.iterdir())
    except OSError:
        return 0
    # None means the connection is not a live dashboard subscription.
    start = stream_service.subscription_cursor(killed_event)
    if start is None:
        return 0
    count = 0
    for path in queued_files:
        if killed_event and killed_event.is_set():
            break
        name = path.name
        if name.startswith('.') or not name.endswith('.json'):
            continue  # skip .tmp in-flight writes
        if name <= start:
            # Consumed on an earlier pass: reconsider removal, never redeliver.
            if stream_service.every_subscription_past(token, name):
                _unlink(path)
            continue
        key = command_queue.queue_key(qdir.name, name)
        with command_queue.claimed(key) as owned:
            if not owned:
                # Held by another consumer: not ours to skip, and advancing
                # past it would strand and then unlink it.
                break
            opened, reason, ident = command_queue.open_command_candidate(path)
            if opened is None:
                if reason is None:
                    continue  # absent: the name named nothing, resolved
                stream_service.refusal_once(
                    (key, ident),
                    f'q={qdir.name}/{name}', reason, secret=secret)
                # Refused: an undeliverable object is there. Leave it in
                # place (never unlinked) and stop before stranding it.
                break
            # Decide with the descriptor open; unlink only once it closes.
            with opened:
                age = time.time() - os.fstat(opened.fileno()).st_mtime
                expired = age > command_ttl
                data = None
                if not expired:
                    try:
                        parsed = json.loads(opened.read().decode('utf-8'))
                    except (OSError, json.JSONDecodeError, RecursionError,
                            ValueError):
                        # Unparseable: a non-atomic writer may still hold it.
                        # Leave it in place (the age check clears it) and
                        # stop before stranding it below the cursor.
                        break
                    if isinstance(parsed, dict):
                        data = parsed
            if data is not None:
                frame_writer(data)  # BEFORE any removal
                stream_service.record_delivery()
                count += 1
                print(
                    f'[STREAM] DELIVERED '
                    f'q={path_safety.redacted(log_safe(qdir.name), secret)} '
                    f'id={log_safe(data.get("id", ""))} '
                    f'did={log_safe(data.get("_did", ""))}', flush=True)
            stream_service.advance_subscription(killed_event, name)
            # An expired entry leaves now; a real event waits until every
            # live peer has reached it.
            if (data is None
                    or stream_service.every_subscription_past(token, name)):
                _unlink(path)
                if expired:
                    print(
                        f'[STREAM] TTL-DROP '
                        f'{path_safety.redacted(log_safe(qdir.name), secret)}'
                        f'/{log_safe(name)}', flush=True)
    return count
