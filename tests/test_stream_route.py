#!/usr/bin/env python3
"""Delivery-loop guarantees for the GET /stream route module."""
import json
import threading

from pathlib import Path
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _case_fold  # noqa: E402
import _util  # noqa: E402

NAME = _util.token_name('tok')


def _load_route(name) -> Any:
    return _util.load(
        _util.ROOT / 'daedalus_bridge' / 'stream_route.py', name=name)


# `on_first_frame` runs inside the first command write, which is how a
# single-threaded control publishes work mid-scan.
class _FrameSink:

    def __init__(self, fail_at=None, log=None, on_first_frame=None):
        self.fail_at = fail_at
        self.log = log
        self.on_first_frame = on_first_frame
        self.chunks = []
        self.frames = []
        self.keepalives = 0
        self._ended = False
        self._cond = threading.Condition()

    def write(self, data):
        if self.fail_at == 'write':
            raise BrokenPipeError('write failed')
        text = data.decode('utf-8')
        with self._cond:
            self.chunks.append(data)
            if text.startswith('event: command\n'):
                self.frames.append(text.split('\ndata: ', 1)[1].strip())
                self._record('frame')
                first = len(self.frames) == 1
            elif text == ': keepalive\n\n':
                self.keepalives += 1
                self._record('keepalive')
                first = False
            else:
                first = False
            self._cond.notify_all()
        if first and self.on_first_frame is not None:
            self.on_first_frame()

    def _record(self, entry):
        if self.log is not None:
            self.log.append(entry)

    def flush(self):
        if self.fail_at == 'flush':
            raise BrokenPipeError('flush failed')

    def mark_ended(self):
        with self._cond:
            self._ended = True
            self._cond.notify_all()

    def await_frames(self, count):
        # Unbounded on purpose: a loop that neither delivers nor ends is a hung
        # job, not a failure that depends on machine speed.
        with self._cond:
            while len(self.frames) < count and not self._ended:
                self._cond.wait()

    def ids(self):
        return [json.loads(frame).get('id') for frame in self.frames]

    def tags(self):
        return [json.loads(frame).get('chromeTab') for frame in self.frames]


def _one_tick(route, sink, tmp, token, tab, *, keepalive=15, clock=None):
    # The clock seam ends the loop on the second iteration, so a missing frame
    # is an assertion, not an endless wait. Registration mirrors `server.py`:
    # the dashboard drain keeps its cursor in the registry entry.
    steps = iter(clock if clock is not None else (0.0, 0.0, 0.0, 0.0))
    route._now = lambda: next(steps, 5000.0)
    route.stream_service._unanswered.clear()  # another test's
    targets = route.resolve_targets(tmp, token, tab)
    assert targets is not None, 'the fixture targets were refused'
    stream_id, killed = route.stream_service.register(token, tab)
    try:
        route.serve_stream(
            sink, cmd_dir=tmp, token=token, tab=tab, targets=targets,
            killed_event=killed, command_ttl=90, keepalive=keepalive,
            max_age=3600, client_label='test')
    finally:
        route.stream_service.unregister(stream_id, killed)


def test_resolve_targets_refuses_an_unsafe_derived_name(tmp):
    route = _load_route('stream_route_unsafe_target')

    for token, tab in (('tok', '..evil'), ('x' * 36, 't' * 203)):
        assert route.resolve_targets(Path(tmp), token, tab) is None


def test_resolve_targets_names_the_four_paths_under_cmd_dir(tmp):
    route = _load_route('stream_route_target_paths')
    root = Path(tmp)

    targets = route.resolve_targets(root, 'tok', 'chrome1')

    # `path_safety.under` resolves what it returns, and a symlinked temp root
    # (macOS `/var/folders`) spells the directory differently unresolved.
    assert targets.queue == (root / f'{NAME}_chrome1').resolve(), targets.queue
    assert targets.legacy == (root / 'tok_chrome1.json').resolve(), (
        targets.legacy)
    assert targets.broadcast_queue == (root / NAME).resolve(), (
        targets.broadcast_queue)
    assert targets.broadcast_legacy == (root / 'tok.json').resolve(), (
        targets.broadcast_legacy)
    assert targets.legacy_name == 'tok_chrome1.json', targets.legacy_name


# The wake controls use `command_queue._cmd_events` by its private name on
# purpose: a rename must fail here, not leave the loop waiting on an event
# nothing sets.
def test_the_loop_waits_on_the_registry_event_publication_sets(tmp):
    route = _load_route('stream_route_wake')
    cq = route.command_queue
    root = Path(tmp)
    waited = threading.Event()

    class Recording(threading.Event):
        def __init__(self):
            super().__init__()
            self.waits = 0

        def wait(self, timeout=None):
            self.waits += 1
            waited.set()
            return super().wait(timeout)

    ev = Recording()
    with cq._cmd_events_lock:
        cq._cmd_events['waketok'] = ev
    # The clock freezes once the loop waits on the registry event; a loop that
    # never does ages out and fails the assertion below instead of hanging.
    steps = iter((0.0,) * 6)
    route._now = lambda: 0.0 if ev.waits else next(steps, 5000.0)
    sink = _FrameSink()
    killed = threading.Event()
    targets = route.resolve_targets(root, 'waketok', 'extension')

    def serve():
        try:
            route.serve_stream(
                sink, cmd_dir=root, token='waketok', tab='extension',
                targets=targets, killed_event=killed, command_ttl=90,
                keepalive=15, max_age=3600, client_label='test')
        finally:
            # Release both waiters so a loop that never waited fails, not
            # hangs.
            waited.set()
            sink.mark_ended()

    worker = threading.Thread(target=serve)
    worker.start()
    try:
        # Publishing only after the loop waits makes the recorded wait a fact,
        # not a race with the first scan.
        waited.wait()
        cq.enqueue(root, 'waketok', 'extension', {'id': 'x', 'code': '1'},
                   command_ttl=90)
        sink.await_frames(1)
    finally:
        killed.set()
        ev.set()
        worker.join()
        with cq._cmd_events_lock:
            cq._cmd_events.pop('waketok', None)

    assert ev.waits >= 1, 'the loop never waited on the registry event'
    assert sink.ids() == ['x'], sink.frames


def test_each_scan_is_preceded_by_its_own_clear_and_idle_waits(tmp):
    # The sink publishes the next command inside the first frame write, so the
    # run covers two delivering iterations and one idle one.
    route = _load_route('stream_route_second_tick')
    cq = route.command_queue
    root = Path(tmp)
    log = []

    class Recording(threading.Event):
        def clear(self):
            log.append('clear')
            super().clear()

        def wait(self, timeout=None):
            log.append('wait')
            # Delegating would block the idle tick out in full.
            return False

    ev = Recording()
    with cq._cmd_events_lock:
        cq._cmd_events['seqtok'] = ev
    cq.enqueue(root, 'seqtok', 'extension', {'id': 'first'},
               command_ttl=90)
    sink = _FrameSink(
        log=log,
        on_first_frame=lambda: cq.enqueue(
            root, 'seqtok', 'extension', {'id': 'second'},
            command_ttl=90))
    steps = iter((0.0,) * 7)
    route._now = lambda: next(steps, 5000.0)
    targets = route.resolve_targets(root, 'seqtok', 'extension')

    try:
        route.serve_stream(
            sink, cmd_dir=root, token='seqtok', tab='extension',
            targets=targets, killed_event=threading.Event(), command_ttl=90,
            keepalive=100000, max_age=3600, client_label='test')
    finally:
        with cq._cmd_events_lock:
            cq._cmd_events.pop('seqtok', None)

    assert sink.ids() == ['first', 'second'], sink.ids()
    assert log == ['clear', 'frame', 'clear', 'frame', 'clear', 'wait'], log


def test_the_extension_stream_delivers_every_queue_it_owns(tmp):
    # That name is exact on every host; a reserved set that lost it would
    # hand the extension every dashboard event, tagged for a tab that does not
    # exist.
    route = _load_route('stream_route_extension_queues')
    cq = route.command_queue
    root = Path(tmp)
    cq.enqueue(root, 'tok', 'extension', {'id': 'ext-queue'},
               command_ttl=90)
    cq.enqueue(root, 'tok', 'dashboard', {'id': 'dash-queue'},
               command_ttl=90)
    cq.enqueue(root, 'tok', 'other', {'id': 'per-tab'}, command_ttl=90)
    cq.enqueue(root, 'tok', '', {'id': 'broadcast-queue'}, command_ttl=90)
    (root / 'tok_extension.json').write_text(
        '{"id": "ext-legacy"}', encoding='utf-8')
    (root / 'tok_other.json').write_text(
        '{"id": "tab-legacy"}', encoding='utf-8')
    (root / 'tok.json').write_text(
        '{"id": "broadcast-legacy"}', encoding='utf-8')
    sink = _FrameSink()

    _one_tick(route, sink, root, 'tok', 'extension')

    assert sink.ids() == [
        'ext-queue', 'ext-legacy', 'per-tab', 'broadcast-queue',
        'tab-legacy', 'broadcast-legacy'], sink.ids()
    assert sink.tags() == [
        None, None, 'other', None, 'other', None], sink.tags()
    assert 'dash-queue' not in sink.ids(), sink.ids()
    assert [p.name for p in (root / f'{NAME}_dashboard').iterdir()], (
        "the dashboard's own queue was drained as a tab's")


def test_a_named_tab_stream_reads_its_own_and_the_broadcast_targets(tmp):
    route = _load_route('stream_route_named_tab')
    cq = route.command_queue
    root = Path(tmp)
    cq.enqueue(root, 'tok', 'chrome1', {'id': 'tab-queue'},
               command_ttl=90)
    cq.enqueue(root, 'tok', '', {'id': 'broadcast-queue'}, command_ttl=90)
    (root / 'tok_chrome1.json').write_text(
        '{"id": "tab-legacy"}', encoding='utf-8')
    (root / 'tok.json').write_text(
        '{"id": "broadcast-legacy"}', encoding='utf-8')
    sink = _FrameSink()

    _one_tick(route, sink, root, 'tok', 'chrome1')

    assert sink.ids() == [
        'tab-queue', 'broadcast-queue', 'tab-legacy',
        'broadcast-legacy'], sink.ids()


def test_a_dashboard_stream_leaves_the_broadcast_legacy_file_alone(tmp):
    route = _load_route('stream_route_dashboard')
    cq = route.command_queue
    root = Path(tmp)
    cq.enqueue(root, 'tok', 'dashboard', {'id': 'dash-event'},
               command_ttl=90)
    broadcast = root / 'tok.json'
    broadcast.write_text('{"id": "broadcast-legacy"}', encoding='utf-8')
    sink = _FrameSink()

    _one_tick(route, sink, root, 'tok', 'dashboard')

    assert sink.ids() == ['dash-event'], sink.ids()
    assert broadcast.exists(), 'the dashboard stole the broadcast command'


def test_a_killed_stream_leaves_the_loop_without_a_frame(tmp):
    for cause in ('killed', 'aged'):
        route = _load_route('stream_route_killed')
        cq = route.command_queue
        root = Path(tmp) / cause
        root.mkdir()
        cq.enqueue(root, 'tok', 'extension', {'id': 'never'}, command_ttl=90)
        clock = iter((0.0, 0.0))
        if cause == 'aged':
            route._now = lambda clock=clock: next(clock, 5000.0)
        else:
            def killed_now(clock=clock):
                value = next(clock, None)
                assert value is not None, 'killed stream reached the age check'
                return value
            route._now = killed_now
        sink = _FrameSink()
        killed = threading.Event()
        if cause == 'killed':
            killed.set()
        targets = route.resolve_targets(root, 'tok', 'extension')

        route.serve_stream(
            sink, cmd_dir=root, token='tok', tab='extension', targets=targets,
            killed_event=killed, command_ttl=90, keepalive=15, max_age=3600,
            client_label='test')

        assert sink.frames == [], sink.frames


def test_a_write_error_ends_the_loop_and_is_not_raised(tmp):
    route = _load_route('stream_route_write_error')
    cq = route.command_queue
    root = Path(tmp)
    cq.enqueue(root, 'tok', 'extension', {'id': 'doomed'}, command_ttl=90)
    sink = _FrameSink(fail_at='write')
    targets = route.resolve_targets(root, 'tok', 'extension')

    route.serve_stream(
        sink, cmd_dir=root, token='tok', tab='extension', targets=targets,
        killed_event=threading.Event(), command_ttl=90, keepalive=15,
        max_age=3600, client_label='test')

    assert sink.frames == [], sink.frames


def test_keepalive_is_written_when_the_clock_passes_the_interval(tmp):
    for tick, expected in ((20.0, 1), (14.0, 0)):
        route = _load_route('stream_route_keepalive')
        root = Path(tmp) / str(tick)
        root.mkdir()
        route.command_queue.enqueue(
            root, 'tok', 'extension', {'id': 'only'}, command_ttl=90)
        sink = _FrameSink()

        _one_tick(route, sink, root, 'tok', 'extension',
                  keepalive=15, clock=(0.0, 0.0, 0.0, tick))

        if expected:
            assert sink.keepalives == 1, sink.chunks
            assert sink.chunks[-1] == b': keepalive\n\n', sink.chunks
        else:
            assert sink.keepalives == 0, sink.chunks


def _symlinked_extension_queue(root, name):
    # On a case-insensitive parent `tok_extension` resolves to this entry and
    # `samefile` follows the link; on a case-sensitive one it is a tab.
    real = root / f'{name}_behind_the_link'
    real.mkdir(parents=True)
    (real / '1700000000000_000001.json').write_text(
        '{"id":"behind-the-link"}', encoding='utf-8')
    alias = root / f'{NAME}_Extension'
    try:
        alias.symlink_to(real, target_is_directory=True)
    except (OSError, NotImplementedError) as why:
        _util.skip(f'this filesystem will not hold a symlink: {why}')
    return real, alias


def test_a_symlinked_tab_named_like_the_extension_is_drained(tmp):
    # The check asks the parent rather than folding the name itself; the
    # case-folding half is in `test_case_fold_parent`.
    _case_fold.require_case_sensitive(
        Path(tmp), 'a symlinked Extension queue is a tab\'s queue here',
        'test_case_fold_parent.test_a_folded_symlinked_reserved_queue_is_'
        'still_reserved')
    route = _load_route('stream_route_symlink_tab_control')
    root = Path(tmp)
    _real, _alias = _symlinked_extension_queue(root, 'tok')
    sink = _FrameSink()

    _one_tick(route, sink, root, 'tok', 'extension')

    assert sink.ids() == ['behind-the-link'], sink.ids()
    assert sink.tags() == ['Extension'], sink.tags()
