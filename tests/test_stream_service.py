#!/usr/bin/env python3
"""Standalone state and lifecycle guarantees for the SSE stream service."""
import contextlib
import io
import os
import subprocess
import threading
import time

from pathlib import Path
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _case_fold  # noqa: E402
import _util  # noqa: E402
from _service_loader import _load_service  # noqa: E402


def _without_did(frames):
    # Comparing the whole remainder fails on a key added or misnamed beside
    # `_did`; the id itself is pinned in `test_stream_service_legacy_ids`.
    return [{k: v for k, v in frame.items() if k != '_did'}
            for frame in frames]


class _RecordingByteSink:
    def __init__(self, fail_at=None):
        self.data = b''
        self.flushes = 0
        self.fail_at = fail_at

    def write(self, data):
        if self.fail_at == 'write':
            raise BrokenPipeError('write failed')
        self.data += data

    def flush(self):
        self.flushes += 1
        if self.fail_at == 'flush':
            raise BrokenPipeError('flush failed')


def test_stream_service_imports_without_daedalus_configuration(_tmp):
    env = {key: value for key, value in os.environ.items()
           if not key.startswith('DAEDALUS_') and key != 'TOKEN'}
    loaded = subprocess.run(
        [sys.executable, '-c', 'import daedalus_bridge.stream_service'],
        cwd=str(_util.ROOT), env=env, stderr=subprocess.PIPE, text=True)
    assert loaded.returncode == 0, loaded.stderr


def test_write_frame_emits_exact_command_event_and_flushes_once(_tmp):
    service = _load_service('stream_service_frame_bytes')
    sink = _RecordingByteSink()

    service.write_frame(sink, {'id': 'frame-check'})

    assert sink.data == (
        b'event: command\n'
        b'data: {"id": "frame-check"}\n\n')
    assert sink.flushes == 1, sink.flushes


def test_write_frame_propagates_write_errors(_tmp):
    service = _load_service('stream_service_frame_write_error')
    for stage, flushes in (('write', 0), ('flush', 1)):
        sink = _RecordingByteSink(fail_at=stage)
        try:
            service.write_frame(sink, {'id': 'frame-check'})
        except BrokenPipeError as error:
            assert str(error) == f'{stage} failed', error
        else:
            raise AssertionError(f'{stage} error was swallowed')
        assert sink.flushes == flushes, (stage, sink.flushes)


def test_an_unanswered_frame_is_resent_to_the_next_stream_only(_tmp):
    service: Any = _load_service('stream_service_resend')
    now_ms = int(time.time() * 1000)
    first, second = threading.Event(), threading.Event()
    lost, answered, stale, own = (
        f'{now_ms}_1', f'{now_ms}_2', f'{now_ms - 91000}_3', 'legacy-1-2-0')
    for did in (lost, answered, stale, own, None, 7):
        service.write_remembered(
            _RecordingByteSink(), 'tok', first, 90, {'id': 'x', '_did': did})
    service.write_remembered(
        _RecordingByteSink(), 'other', first, 90, {'id': 'x', '_did': 'o'})
    service.result_store.record_delivery(answered)

    def resent(stream, sink=None):
        sink = sink or _RecordingByteSink()
        service.resend_unanswered(sink, 'tok', stream)
        return [did for did in (lost, answered, stale, own, 'o')
                if f'"_did": "{did}"'.encode() in sink.data]

    assert resent(first) == []
    try:
        resent(second, _RecordingByteSink(fail_at='write'))
    except BrokenPipeError:
        pass  # a failed resend stays due
    assert resent(second) == [lost, own]
    assert resent(second) == []

    service._UNANSWERED_LIMIT = 1
    service.write_remembered(
        _RecordingByteSink(), 'tok', first, 90, {'id': 'x', '_did': 'new'})
    assert [did for _, did in service._unanswered] == ['new']


def test_browser_state_follows_the_streams_that_take_commands(_tmp):
    service: Any = _load_service('stream_service_browser_state')
    service._started = 0  # whole seconds: host uptime rounds
    clock = [0]
    service._monotonic = lambda: clock[0]
    assert service.browser_state('tok') == 'reconnecting'  # just started
    clock[0] += 60
    service.register('tok', service.command_queue.DASHBOARD_TAB)
    service.register('other', 'extension')
    assert service.browser_state('tok') == 'absent'
    for tab in ('extension', ''):
        stream = service.register('tok', tab)
        assert service.browser_state('tok') == 'connected', tab
        service.unregister(*stream)
        assert service.browser_state('tok') == 'reconnecting', tab
        clock[0] += 60
        assert service.browser_state('tok') == 'absent', tab


def test_a_token_serves_one_browser_at_a_time(_tmp):
    service: Any = _load_service('stream_service_one_browser')
    clock = [0]
    service._monotonic = lambda: clock[0]
    service.register('tok', 'extension')  # an extension without an id
    first = service.register('tok', 'extension', 'a')
    assert service.browser_state('tok') == 'connected'
    service.write_remembered(
        _RecordingByteSink(), 'tok', first[1], 90, {'id': 'x', '_did': 'd'})
    for other in ('b', ''):
        assert service.register('tok', 'extension', other) is None, other
        assert not first[1].is_set(), other
    assert service.browser_state('tok') == 'contested'
    clock[0] += 60
    assert service.browser_state('tok') == 'connected'

    again = service.register('tok', 'extension', 'a')
    assert first[1].is_set()
    service.unregister(*again)
    clock[0] += 59
    assert (service.admits('tok', 'a'), service.admits('tok', 'b')) == (
        True, False)
    clock[0] += 1
    _stream, killed = service.register('tok', 'extension', 'b')
    assert service.browser_state('tok') == 'connected'
    sink = _RecordingByteSink()
    service.resend_unanswered(sink, 'tok', killed)
    assert sink.data == b'', 'a command of one browser reached the other'


def test_queue_drain_honors_explicit_ttl_and_frame_writer(tmp):
    service = _load_service('stream_service_queue_drain')
    qdir = Path(tmp) / 'commands' / 'tok'
    qdir.mkdir(parents=True)
    fresh = qdir / '0000000000001_000001.json'
    expired = qdir / '0000000000002_000002.json'
    fresh.write_text('{"id":"fresh"}', encoding='utf-8')
    expired.write_text('{"id":"expired"}', encoding='utf-8')
    now = time.time()
    os.utime(fresh, (now - 50, now - 50))
    os.utime(expired, (now - 150, now - 150))
    frames = []

    delivered = service.drain_queue(
        qdir, None, None, command_ttl=100, frame_writer=frames.append)

    assert delivered == 1, delivered
    assert frames == [{'id': 'fresh'}], frames
    assert not fresh.exists(), fresh
    assert not expired.exists(), expired

    first = qdir / '0000000000001_000001.json'
    second = qdir / '0000000000002_000002.json'
    first.write_text('{"id":"first"}', encoding='utf-8')
    second.write_text('{"id":"second"}', encoding='utf-8')
    killed = threading.Event()
    frames = []

    def capture(frame):
        frames.append(frame)
        killed.set()

    delivered = service.drain_queue(
        qdir, None, killed, command_ttl=100, frame_writer=capture)

    assert delivered == 1, delivered
    assert frames == [{'id': 'first'}], frames
    assert not first.exists(), first
    assert second.exists(), second


def test_queue_drain_leaves_hidden_and_non_json_entries_alone(tmp):
    service = _load_service('stream_service_queue_names')
    qdir = Path(tmp) / 'commands' / 'tok'
    qdir.mkdir(parents=True)
    hidden = qdir / '.in-flight.json'
    ready = qdir / '0000000000001_000001.json'
    non_json = qdir / '0000000000002_000002.tmp'
    hidden.write_text('{"id":"hidden"}', encoding='utf-8')
    ready.write_text('{"id":"ready"}', encoding='utf-8')
    non_json.write_text('{"id":"temporary"}', encoding='utf-8')
    frames = []

    delivered = service.drain_queue(
        qdir, None, None, command_ttl=100, frame_writer=frames.append)

    assert delivered == 1, delivered
    assert frames == [{'id': 'ready'}], frames
    assert hidden.exists(), hidden
    assert not ready.exists(), ready
    assert non_json.exists(), non_json


def test_legacy_extension_drain_uses_explicit_command_directory(tmp):
    service = _load_service('stream_service_legacy_extension_drain')
    command_dir = Path(tmp) / 'commands'
    command_dir.mkdir()
    legacy = command_dir / 'tok_42.json'
    legacy.write_text('{"id":"legacy"}', encoding='utf-8')
    frames = []

    delivered = service.drain_legacy_ext(
        command_dir, 'tok', None,
        extension_legacy_name='tok_extension.json',
        command_ttl=100, frame_writer=frames.append)

    assert delivered == 1, delivered
    assert _without_did(frames) == [{'id': 'legacy', 'chromeTab': '42'}], (
        _without_did(frames))
    assert not legacy.exists(), legacy

    _case_fold.require_case_sensitive(
        Path(tmp), 'the extension\'s own legacy file is a tab\'s here',
        'test_case_fold_parent.test_the_extensions_own_legacy_file_the_parent_'
        'folds')
    command_dir = Path(tmp) / 'folded'
    command_dir.mkdir()
    tab = command_dir / 'tok_42.json'
    extension = command_dir / 'tok_Extension.json'
    tab.write_text('{"id":"tab"}', encoding='utf-8')
    extension.write_text('{"id":"extension"}', encoding='utf-8')
    frames = []

    delivered = service.drain_legacy_ext(
        command_dir, 'tok', None,
        extension_legacy_name='tok_extension.json',
        command_ttl=100, frame_writer=frames.append)

    assert delivered == 2, delivered
    assert _without_did(frames) == [
        {'id': 'tab', 'chromeTab': '42'},
        {'id': 'extension', 'chromeTab': 'Extension'}], _without_did(frames)

    _case_fold.require_case_sensitive(
        Path(tmp), 'a symlinked Extension legacy file is a tab\'s file here',
        'test_case_fold_parent.test_a_folded_symlinked_legacy_file_is_still_'
        'reserved')
    command_dir = Path(tmp) / 'symlinked'
    command_dir.mkdir()
    _symlinked_legacy_file(command_dir)
    frames = []

    delivered = service.drain_legacy_ext(
        command_dir, 'tok', None,
        extension_legacy_name='tok_extension.json',
        command_ttl=100, frame_writer=frames.append)

    assert delivered == 1, delivered
    assert _without_did(frames) == [{'id': 'tab', 'chromeTab': '42'}], (
        _without_did(frames))


def test_legacy_extension_name_must_be_keyword_only(tmp):
    service = _load_service('stream_service_legacy_extension_keyword')
    command_dir = Path(tmp) / 'commands'
    command_dir.mkdir()
    frames = []

    try:
        service.drain_legacy_ext(
            command_dir, 'tok', 'tok_extension.json', None,
            command_ttl=100, frame_writer=frames.append)
    except TypeError as error:
        assert 'positional' in str(error), error
    else:
        raise AssertionError('extension legacy name accepted positionally')


def test_legacy_extension_drain_stops_after_stream_is_killed(tmp):
    service = _load_service('stream_service_legacy_extension_killed')
    command_dir = Path(tmp) / 'commands'
    command_dir.mkdir()
    first = command_dir / 'tok_41.json'
    second = command_dir / 'tok_42.json'
    first.write_text('{"id":"first"}', encoding='utf-8')
    second.write_text('{"id":"second"}', encoding='utf-8')
    killed = threading.Event()
    frames = []

    def capture(frame):
        frames.append(frame)
        killed.set()

    delivered = service.drain_legacy_ext(
        command_dir, 'tok', killed,
        extension_legacy_name='tok_extension.json',
        command_ttl=100, frame_writer=capture)

    assert delivered == 1, delivered
    assert _without_did(frames) == [{'id': 'first', 'chromeTab': '41'}], (
        _without_did(frames))
    assert not first.exists(), first
    assert second.exists(), second


def test_legacy_extension_drain_skips_reserved_names(tmp):
    service = _load_service('stream_service_legacy_reserved_skip')
    command_dir = Path(tmp) / 'commands'
    command_dir.mkdir()
    tab = command_dir / 'tok_42.json'
    tab.write_text('{"id":"tab"}', encoding='utf-8')
    reserved = []
    for name in ('dashboard', 'extension'):
        entry = command_dir / f'tok_{name}.json'
        entry.write_text('{"id":"' + name + '"}', encoding='utf-8')
        reserved.append(entry)
    frames = []

    delivered = service.drain_legacy_ext(
        command_dir, 'tok', None,
        extension_legacy_name=reserved[1].name,
        command_ttl=100, frame_writer=frames.append)

    assert delivered == 1, delivered
    assert _without_did(frames) == [{'id': 'tab', 'chromeTab': '42'}], (
        _without_did(frames))
    assert not tab.exists(), tab
    assert all(entry.exists() for entry in reserved), reserved


def test_inherited_legacy_non_object_is_intentionally_retained(tmp):
    service = _load_service('stream_service_legacy_non_object')
    legacy = Path(tmp) / 'tok_42.json'
    legacy.write_text('["not a command"]', encoding='utf-8')
    frames = []

    delivered = service.drain_legacy_file(
        legacy, '42', command_ttl=100, frame_writer=frames.append)

    assert delivered == 0, delivered
    assert frames == [], frames
    assert legacy.exists(), legacy


def test_expired_legacy_file_is_dropped_without_delivery(tmp):
    service = _load_service('stream_service_legacy_expired')
    legacy = Path(tmp) / 'tok_42.json'
    legacy.write_text('{"id":"expired"}', encoding='utf-8')
    expired_at = time.time() - 150
    os.utime(legacy, (expired_at, expired_at))
    frames = []

    delivered = service.drain_legacy_file(
        legacy, '42', command_ttl=100, frame_writer=frames.append)

    assert delivered == 0, delivered
    assert frames == [], frames
    assert not legacy.exists(), legacy


def test_register_returns_handles_that_unregister_the_stream(_tmp):
    service = _load_service('stream_service_register')

    stream_id, killed = service.register('tok', 'tab')

    assert isinstance(killed, threading.Event), killed
    assert not killed.is_set()
    assert service.snapshot() == (1, ['tab'])

    service.unregister(stream_id, killed)

    assert service.snapshot() == (0, [])


def test_register_replaces_equal_but_distinct_domain_inputs(_tmp):
    service = _load_service('stream_service_replace')
    first_inputs = tuple(['tok', 'tab'])
    second_inputs = tuple(['tok', 'tab'])
    assert first_inputs == second_inputs
    assert first_inputs is not second_inputs
    first_id, first_killed = service.register(*first_inputs)

    second_id, second_killed = service.register(*second_inputs)

    live, _tabs = service.snapshot()
    assert first_id != second_id
    assert first_killed.is_set()
    assert not second_killed.is_set()
    assert live == 1, live


def test_streams_for_two_tabs_of_one_token_coexist(_tmp):
    service = _load_service('stream_service_domain_inputs')

    _first_id, first_killed = service.register('tok', 'first')
    _second_id, second_killed = service.register('tok', 'second')

    assert not first_killed.is_set()
    assert not second_killed.is_set()
    assert service.snapshot() == (2, ['first', 'second'])

    service = _load_service('stream_service_tabless')
    _first_id, first_killed = service.register('tok', '')

    _second_id, second_killed = service.register('tok', '')

    live, _tabs = service.snapshot()
    assert not first_killed.is_set()
    assert not second_killed.is_set()
    assert live == 2, live


def test_unregister_with_stale_kill_event_keeps_replacement(_tmp):
    service = _load_service('stream_service_stale_unregister')
    _first_id, first_killed = service.register('tok', 'tab')
    second_id, second_killed = service.register('tok', 'tab')

    service.unregister(second_id, first_killed)

    live, tabs = service.snapshot()
    assert not second_killed.is_set()
    assert (live, tabs) == (1, ['tab']), (live, tabs)


def test_snapshot_reports_live_count_and_tab_names_including_empty(_tmp):
    service = _load_service('stream_service_snapshot')
    service.register('tok-a', 'shared')
    service.register('tok-b', 'shared')
    service.register('tok-c', '')

    assert service.snapshot() == (3, ['', 'shared'])


def test_delivery_clock_records_each_delivery(_tmp):
    service = _load_service('stream_service_delivery_clock')

    class Clock:
        def __init__(self):
            self.calls = 0
            self.values = iter((123.456, 789.012))

        def time(self):
            self.calls += 1
            return next(self.values)

    clock = Clock()
    service.time = clock
    assert service.last_delivery_at() is None

    service.record_delivery()
    assert service.last_delivery_at() == 123.456

    service.record_delivery()
    assert service.last_delivery_at() == 789.012
    assert clock.calls == 2


def test_poll_declines_while_the_drain_holds_the_legacy_claim(tmp):
    svc = _load_service('stream_service_poll_claim')
    cq = svc.command_queue
    _, legacy = cq.command_target_names('tok')
    path = Path(tmp) / legacy
    path.write_text('{"id": "poll-overlap", "code": "1"}', encoding='utf-8')
    assert cq.claim(svc.legacy_claim_key(legacy))

    try:
        assert svc.poll_legacy(Path(tmp), 'tok') == (200, {})
        assert path.exists(), path
    finally:
        cq.release(svc.legacy_claim_key(legacy))


def test_the_drain_declines_while_poll_holds_the_legacy_claim(tmp):
    svc = _load_service('stream_service_drain_claim')
    cq = svc.command_queue
    _, legacy = cq.command_target_names('tok')
    path = Path(tmp) / legacy
    path.write_text('{"id": "drain-overlap"}', encoding='utf-8')
    frames = []
    assert cq.claim(svc.legacy_claim_key(legacy))

    try:
        delivered = svc.drain_legacy_file(
            path, None, command_ttl=100, frame_writer=frames.append)
    finally:
        cq.release(svc.legacy_claim_key(legacy))

    assert delivered == 0, delivered
    assert frames == [], frames
    assert path.exists(), path


def test_poll_consumes_an_object_and_answers_it(tmp):
    svc = _load_service('stream_service_poll_consume')
    cq = svc.command_queue
    _, legacy = cq.command_target_names('tok')
    path = Path(tmp) / legacy
    path.write_text('{"id": "poll-1", "code": "1"}', encoding='utf-8')

    answer = svc.poll_legacy(Path(tmp), 'tok')

    assert answer == (200, {'id': 'poll-1', 'code': '1'}), answer
    assert not path.exists(), path


def test_poll_answers_empty_for_a_missing_or_malformed_file(tmp):
    svc = _load_service('stream_service_poll_empty')
    cq = svc.command_queue
    _, legacy = cq.command_target_names('tok')
    path = Path(tmp) / legacy

    assert svc.poll_legacy(Path(tmp), 'tok') == (200, {})

    path.write_text('{"id": "half', encoding='utf-8')

    assert svc.poll_legacy(Path(tmp), 'tok') == (200, {})
    assert path.exists(), path


def _redacted_line(action, answer):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        got = action()
    assert got == answer, got
    line = output.getvalue()
    assert 'tok-verify' not in line, line
    return line


# Queue and legacy names open with the token, and `secret=` is passed per call
# site, so every line a drain prints has its own row below.
def test_no_drained_line_carries_the_full_token(tmp):
    service = _load_service('stream_service_deliver_redact')
    stale = time.time() - 150
    for tab, body, delivered, said in (
            ('tab1', '{"id":"fresh"}', 1, 'DELIVERED q=tok-veri…_tab1 '),
            ('tab2', '{"id":"expired"}', 0, 'TTL-DROP tok-veri…_tab2/'),
            ('tab3', None, 0, 'REFUSED q=tok-veri…_tab3/')):
        qdir = Path(tmp) / 'commands' / f'tok-verify_{tab}'
        entry = qdir / '0000000000001_000001.json'
        if body is None:
            entry.mkdir(parents=True)
        else:
            qdir.mkdir(parents=True)
            entry.write_text(body, encoding='utf-8')
        if tab == 'tab2':
            os.utime(entry, (stale, stale))
        line = _redacted_line(lambda qdir=qdir: service.drain_queue(
            qdir, None, None, command_ttl=100,
            frame_writer=lambda frame: None, secret='tok-verify'), delivered)
        assert f'[STREAM] {said}' in line, line

    legacy = Path(tmp) / 'tok-verify_tab4.json'
    legacy.write_text('{"id":"legacy"}', encoding='utf-8')
    line = _redacted_line(lambda: service.drain_legacy_file(
        legacy, 'tab4', command_ttl=100,
        frame_writer=lambda frame: None, secret='tok-verify'), 1)
    assert '[STREAM] DELIVERED legacy=tok-veri…' in line, line


def test_no_refused_legacy_line_carries_the_full_token(tmp):
    _case_fold.require_second_name(
        Path(tmp), 'a refusal redacts the name of the legacy file',
        os.link, 'give one file a second name (a hard link)')
    service = _load_service('stream_service_refused_redact')
    polled, drained = (
        Path(tmp) / f'tok-verify{tab}.json' for tab in ('', '_tab6'))
    for entry in (polled, drained):
        twin = entry.with_suffix('.twin')
        twin.write_text('{}', encoding='utf-8')
        os.link(twin, entry)  # a hard link carries two names: refused
    for action, answer in (
            (lambda: service.poll_legacy(Path(tmp), 'tok-verify'), (200, {})),
            (lambda: service.drain_legacy_file(
                drained, 'tab6', command_ttl=100,
                frame_writer=lambda frame: None, secret='tok-verify'), 0)):
        line = _redacted_line(action, answer)
        assert '[STREAM] REFUSED legacy=tok-veri…' in line, line


def _symlinked_legacy_file(command_dir):
    # On a case-insensitive parent `tok_extension.json` resolves to this entry
    # and `samefile` agrees; on a case-sensitive one it is a tab's file.
    real = command_dir / 'tok_42.json'
    real.write_text('{"id":"tab"}', encoding='utf-8')
    alias = command_dir / 'tok_Extension.json'
    try:
        alias.symlink_to(real)
    except (OSError, NotImplementedError) as why:
        _util.skip(f'this filesystem will not hold a symlink: {why}')
    return real, alias
