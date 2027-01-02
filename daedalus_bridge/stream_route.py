"""The command-delivery loop behind GET /stream."""
import pathlib
import time
import typing
from functools import partial

from daedalus_bridge import command_queue
from daedalus_bridge import dashboard_drain
from daedalus_bridge import path_safety
from daedalus_bridge import stream_service
from daedalus_bridge.token_names import token_name


# A module attribute so a control can step the clock.
_now = time.time

IDLE_TICK_SECONDS = 1.0


class StreamTargets(typing.NamedTuple):
    queue: pathlib.Path
    legacy: pathlib.Path
    broadcast_queue: pathlib.Path
    broadcast_legacy: pathlib.Path
    legacy_name: str


def resolve_targets(cmd_dir, token, tab):
    """Resolved once at admission, not per tick; None when a name is unsafe."""
    try:
        queue_name, legacy_name = command_queue.command_target_names(
            token, tab)
        broadcast_name, broadcast_legacy_name = (
            command_queue.command_target_names(token))
        return StreamTargets(
            queue=path_safety.under(
                cmd_dir, queue_name, secret=token),
            legacy=path_safety.under(
                cmd_dir, legacy_name, secret=token),
            broadcast_queue=path_safety.under(
                cmd_dir, broadcast_name, secret=token),
            broadcast_legacy=path_safety.under(
                cmd_dir, broadcast_legacy_name, secret=token),
            legacy_name=legacy_name)
    except ValueError:
        print('[STREAM] REJECTED unsafe derived target', flush=True)
        return None


def serve_stream(wfile, *, cmd_dir, token, tab, targets, killed_event,
                 command_ttl, keepalive, max_age, client_label):
    """The caller has written the headers and owns register and unregister."""
    label = tab or 'none'
    print(f'[STREAM] CONNECT token={token[:8]} tab={label} '
          f'from={client_label}', flush=True)
    if tab == stream_service.EXTENSION_TAB:
        writer = partial(stream_service.write_remembered, wfile, token,
                         killed_event, command_ttl)
    else:
        writer = partial(stream_service.write_frame, wfile)
    last_ka = _now()
    stream_start = _now()
    try:
        while True:
            if killed_event and killed_event.is_set():
                print(f'[STREAM] KILLED-BY-RECONNECT tab={label}', flush=True)
                break
            if _now() - stream_start > max_age:
                print(f'[STREAM] MAX-AGE tab={label}', flush=True)
                break
            # Clear before scanning: event.set is sticky, so a signal during or
            # after the scan is seen by the next wait.
            ev = command_queue.event(token)
            ev.clear()
            delivered = 0
            if tab == command_queue.DASHBOARD_TAB:
                delivered += dashboard_drain.drain_dashboard(
                    targets.queue, token, killed_event,
                    command_ttl=command_ttl, frame_writer=writer,
                    secret=token)
            elif tab == stream_service.EXTENSION_TAB:
                stream_service.resend_unanswered(wfile, token, killed_event)
                delivered += stream_service.drain_queue(
                    targets.queue, None, killed_event,
                    command_ttl=command_ttl, frame_writer=writer,
                    secret=token)
                delivered += stream_service.drain_legacy_file(
                    targets.legacy, None, command_ttl=command_ttl,
                    frame_writer=writer, secret=token)
                # Per-tab eval queues, tagged chromeTab so bg can route.
                prefix = f'{token_name(token)}_'
                for entry in sorted(cmd_dir.iterdir()):
                    if (not entry.is_dir()
                            or not entry.name.startswith(prefix)):
                        continue
                    sub = entry.name[len(prefix):]
                    # Skip the extension's and dashboard's own queues, under
                    # whatever spelling the filesystem gives them.
                    if any(
                            path_safety.same_entry(
                                cmd_dir, entry.name, f'{prefix}{reserved}')
                            for reserved in (
                                'extension', command_queue.DASHBOARD_TAB)):
                        continue
                    delivered += stream_service.drain_queue(
                        entry, sub, killed_event, command_ttl=command_ttl,
                        frame_writer=writer, secret=token)
                delivered += stream_service.drain_queue(
                    targets.broadcast_queue, None, killed_event,
                    command_ttl=command_ttl, frame_writer=writer,
                    secret=token)
                delivered += stream_service.drain_legacy_ext(
                    cmd_dir, token, killed_event, frame_writer=writer,
                    extension_legacy_name=targets.legacy_name,
                    command_ttl=command_ttl)
            else:  # rare: clients use tab=extension
                delivered += stream_service.drain_queue(
                    targets.queue, None, killed_event,
                    command_ttl=command_ttl, frame_writer=writer,
                    secret=token)
                if tab:
                    delivered += stream_service.drain_queue(
                        targets.broadcast_queue, None, killed_event,
                        command_ttl=command_ttl, frame_writer=writer,
                        secret=token)
                    delivered += stream_service.drain_legacy_file(
                        targets.legacy, None, command_ttl=command_ttl,
                        frame_writer=writer, secret=token)
            # Skipped for the dashboard so it does not steal commands.
            if tab != command_queue.DASHBOARD_TAB:
                delivered += stream_service.drain_legacy_file(
                    targets.broadcast_legacy, None, command_ttl=command_ttl,
                    frame_writer=writer, secret=token)

            now = _now()
            if now - last_ka >= keepalive:
                wfile.write(b': keepalive\n\n')
                wfile.flush()
                last_ka = now
            if not delivered:
                # Woken by enqueue; the tick keeps max-age, keepalive and kill
                # checks live while idle.
                ev.wait(timeout=IDLE_TICK_SECONDS)
    except (BrokenPipeError, ConnectionError, OSError) as e:
        print(f'[STREAM] DISCONNECT tab={label} err={type(e).__name__}',
              flush=True)
