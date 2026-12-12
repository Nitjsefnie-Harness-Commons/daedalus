#!/usr/bin/env python3
"""Aliased command names deliver nothing, and a refusal logs once per
object."""
import contextlib
import io
import json
import os
import pathlib
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _bridge import (BRIDGE_ENV, TOK, frame_reader, prove_scan,  # noqa: E402
                     put_command, stream_response)
from _command_candidates import (  # noqa: E402
    _hard_link, _load_queue, _symlink, _write_command)
from _service_loader import _load_service  # noqa: E402


def _refusals(captured):
    return [line for line in captured.getvalue().splitlines()
            if '[STREAM] REFUSED' in line]


def _drain_refusals(service, qdir, frames):
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        service.drain_queue(
            qdir, None, None, command_ttl=100, frame_writer=frames.append)
    return _refusals(captured)


def test_queue_drain_leaves_a_hard_linked_pair_undelivered(tmp):
    service = _load_service('aliased_queue_drain_hard_link')
    qdir = Path(tmp) / 'commands' / 'tok'
    qdir.mkdir(parents=True)
    first = qdir / '0000000000001_000001.json'
    second = qdir / '0000000000002_000002.json'
    _write_command(first, 'aliased')
    _hard_link(first, second)
    frames = []

    delivered = service.drain_queue(
        qdir, None, None, command_ttl=100, frame_writer=frames.append)

    assert delivered == 0, delivered
    assert frames == [], frames
    assert first.exists() and second.exists(), 'a refusal unlinked a name'


def test_legacy_drain_leaves_a_hard_linked_pair_undelivered(tmp):
    service = _load_service('aliased_legacy_drain_hard_link')
    first = Path(tmp) / 'tok_dup.json'
    second = Path(tmp) / 'tok_other.json'
    _write_command(first, 'aliased')
    _hard_link(first, second)
    frames = []

    delivered = service.drain_legacy_file(
        first, 'dup', command_ttl=100, frame_writer=frames.append)

    assert delivered == 0, delivered
    assert frames == [], frames
    assert first.exists() and second.exists(), 'a refusal unlinked a name'


def test_legacy_drain_does_not_read_a_name_that_left_the_root(tmp):
    service = _load_service('aliased_legacy_drain_symlink')
    outside = Path(tmp) / 'outside.json'
    _write_command(outside, 'outside-payload')
    link = Path(tmp) / 'tok_dup.json'
    _symlink(link, outside)
    frames = []

    delivered = service.drain_legacy_file(
        link, 'dup', command_ttl=100, frame_writer=frames.append)

    assert delivered == 0, delivered
    assert frames == [], frames
    assert link.is_symlink(), 'a refusal unlinked the name'
    assert json.loads(outside.read_text(encoding='utf-8')) == {
        'id': 'outside-payload', 'code': '1'}


def test_poll_answers_empty_for_a_hard_linked_legacy_name(tmp):
    service = _load_service('aliased_poll_hard_link')
    first = Path(tmp) / 'tok.json'
    second = Path(tmp) / 'tok_second.json'
    _write_command(first, 'aliased')
    _hard_link(first, second)

    answer = service.poll_legacy(Path(tmp), 'tok')

    assert answer == (200, {}), answer
    assert first.exists() and second.exists(), 'a refusal unlinked a name'


def test_queue_drain_leaves_a_directory_entry_alone(tmp):
    service = _load_service('aliased_queue_drain_directory')
    qdir = Path(tmp) / 'commands' / 'tok'
    qdir.mkdir(parents=True)
    entry = qdir / '0000000000001_000001.json'
    entry.mkdir()
    frames = []

    delivered = service.drain_queue(
        qdir, None, None, command_ttl=100, frame_writer=frames.append)

    assert delivered == 0, delivered
    assert frames == [], frames
    assert entry.is_dir(), 'the drain removed a directory entry'


def test_queue_drain_keeps_an_entry_it_cannot_unlink(tmp):
    service = _load_service('aliased_queue_drain_unlink_failure')
    qdir = Path(tmp) / 'commands' / 'tok'
    qdir.mkdir(parents=True)
    entry = qdir / '0000000000001_000001.json'
    entry.write_text('["not a command"]', encoding='utf-8')
    real_unlink = pathlib.Path.unlink
    attempted = []

    def refusing_unlink(self, *args, **kwargs):
        if self.name == entry.name:
            attempted.append(self.name)
            raise PermissionError('the removal failed')
        return real_unlink(self, *args, **kwargs)

    def fail(frame):
        raise AssertionError(f'a non-object entry was delivered: {frame}')

    pathlib.Path.unlink = refusing_unlink
    try:
        delivered = service.drain_queue(
            qdir, None, None, command_ttl=100, frame_writer=fail)
    finally:
        pathlib.Path.unlink = real_unlink

    assert attempted == [entry.name], attempted
    assert delivered == 0, delivered
    assert entry.exists(), 'a failed removal must not lose the entry'


def test_poll_answers_the_command_when_the_file_will_not_unlink(tmp):
    service = _load_service('aliased_poll_unlink_failure')
    cq = service.command_queue
    _, legacy = cq.command_target_names('tok')
    path = Path(tmp) / legacy
    path.write_text('{"id": "kept", "code": "1"}', encoding='utf-8')
    real_unlink = pathlib.Path.unlink
    attempted = []

    def refusing_unlink(self, *args, **kwargs):
        if self.name == legacy:
            attempted.append(self.name)
            raise PermissionError('the removal failed')
        return real_unlink(self, *args, **kwargs)

    pathlib.Path.unlink = refusing_unlink
    try:
        answer = service.poll_legacy(Path(tmp), 'tok')
    finally:
        pathlib.Path.unlink = real_unlink

    assert attempted == [legacy], attempted
    assert answer == (200, {'id': 'kept', 'code': '1'}), answer
    assert path.exists(), 'a failed removal must not lose the command'


def test_poll_refuses_a_legacy_name_that_leaves_the_root(tmp):
    service = _load_service('aliased_poll_escape')
    answer = service.poll_legacy(Path(tmp), 'ba..d')
    assert answer == (400, {'error': 'invalid path component'}), answer

    outside = Path(tmp).parent / 'poll-escape-payload.json'
    _write_command(outside, 'outside-payload')
    link = Path(tmp) / 'tok.json'
    _symlink(link, outside)

    answer = service.poll_legacy(Path(tmp), 'tok')

    assert answer == (400, {'error': 'invalid path component'}), answer
    assert link.is_symlink(), 'the refused alias was unlinked'
    assert json.loads(outside.read_text(encoding='utf-8')) == {
        'id': 'outside-payload', 'code': '1'}


def test_a_retained_candidate_logs_its_refusal_once(tmp):
    service = _load_service('aliased_refusal_logged_once')
    qdir = Path(tmp) / 'commands' / 'tok'
    qdir.mkdir(parents=True)
    first = qdir / '0000000000001_000001.json'
    second = qdir / '0000000000002_000002.json'
    _write_command(first, 'aliased')
    _hard_link(first, second)
    frames = []
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        for _pass in range(2):
            service.drain_queue(
                qdir, None, None, command_ttl=100,
                frame_writer=frames.append)

    refusals = [line for line in captured.getvalue().splitlines()
                if '[STREAM] REFUSED' in line]
    assert frames == [], frames
    assert refusals, 'no refusal was logged at all'
    assert len(refusals) == 2, refusals


def test_a_retained_legacy_candidate_logs_its_refusal_once(tmp):
    service = _load_service('aliased_legacy_refusal_logged_once')
    first = Path(tmp) / 'tok_dup.json'
    second = Path(tmp) / 'tok_other.json'
    _write_command(first, 'aliased')
    _hard_link(first, second)
    frames = []
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        for _pass in range(2):
            service.drain_legacy_file(
                first, 'dup', command_ttl=100, frame_writer=frames.append)

    refusals = [line for line in captured.getvalue().splitlines()
                if '[STREAM] REFUSED' in line]
    assert frames == [], frames
    assert len(refusals) == 1, refusals


def test_the_vacating_retire_lets_a_swept_name_log_again(tmp):
    # The constant `_identity` stands in for a filesystem reusing a freed
    # inode in one clock tick, so only the retire lets the second refusal log.
    service = _load_service('aliased_vacating_retire_pinned')
    queue = service.command_queue
    qdir = Path(tmp) / 'commands' / 'tok'
    qdir.mkdir(parents=True)
    victim = qdir / '0001_000001.json'
    twin = qdir / '0002_000002.json'
    _write_command(twin, 'aliased')
    _hard_link(twin, victim)

    real_identity = queue._identity
    queue._identity = lambda stat_result: (0, 0, 0)
    try:
        frames = []
        first = _drain_refusals(service, qdir, frames)
        assert any(victim.name in line for line in first), first

        aged = time.time() - 160
        os.utime(victim, (aged, aged))
        queue.collect_expired(Path(tmp) / 'commands', 90)
        assert not victim.exists(), 'the sweep did not vacate the name'
        qdir.mkdir(exist_ok=True)

        victim.mkdir()
        second = _drain_refusals(service, qdir, frames)
    finally:
        queue._identity = real_identity

    assert frames == [], frames
    assert any(victim.name in line for line in second), (
        f'a swept name did not log again once the retire ran: {second!r}')


def test_the_vacating_retire_does_not_fire_when_the_unlink_fails(tmp):
    # The sweep cannot unlink an aged directory, so the name stays occupied
    # and its record must survive; a retire firing would make it re-log.
    service = _load_service('aliased_vacating_retire_unlink_boundary')
    queue = service.command_queue
    qdir = Path(tmp) / 'commands' / 'tok'
    qdir.mkdir(parents=True)
    entry = qdir / '0001_000001.json'
    entry.mkdir()

    real_identity = queue._identity
    queue._identity = lambda stat_result: (0, 0, 0)
    try:
        frames = []
        first = _drain_refusals(service, qdir, frames)
        assert first, 'the directory entry logged no refusal'

        aged = time.time() - 160
        os.utime(entry, (aged, aged))
        queue.collect_expired(Path(tmp) / 'commands', 90)
        assert entry.is_dir(), 'the sweep removed the occupied name'

        second = _drain_refusals(service, qdir, frames)
    finally:
        queue._identity = real_identity

    assert frames == [], frames
    assert second == [], (
        f'a name the sweep did not free lost its record (the retire fired): '
        f'{second!r}')


def test_the_registry_evicts_its_oldest_entry_past_the_bound(tmp):
    service = _load_service('aliased_refusal_bound_eviction')
    qdir = Path(tmp) / 'commands' / 'tok'
    qdir.mkdir(parents=True)
    victims = [qdir / f'000{i}_00000{i}.json' for i in (1, 2, 3)]
    for i, victim in enumerate(victims, start=1):
        twin = Path(tmp) / f'twin{i}.json'
        _write_command(twin, f'aliased{i}')
        _hard_link(twin, victim)

    real_limit = service._REFUSED_CANDIDATE_LIMIT
    setattr(service, '_REFUSED_CANDIDATE_LIMIT', 2)
    try:
        frames = []
        first = _drain_refusals(service, qdir, frames)
        registry = dict(service._refused_candidates)
    finally:
        setattr(service, '_REFUSED_CANDIDATE_LIMIT', real_limit)

    assert frames == [], frames
    assert len(first) == 3, first
    assert len(registry) == 2, registry
    names = {key[0] for key in registry}
    assert f'queue:tok/{victims[0].name}' not in names, (
        f'the oldest entry was not evicted: {names}')
    assert f'queue:tok/{victims[2].name}' in names, (
        f'the newest entry was evicted: {names}')


def test_a_replaced_queue_symlink_refused_again_for_its_name(tmp):
    # On POSIX the O_NOFOLLOW open refuses the symlink, leaving no descriptor
    # to stat; elsewhere the identity check refuses it.
    service = _load_service('aliased_replaced_symlink_refusal')
    qdir = Path(tmp) / 'commands' / 'tok'
    qdir.mkdir(parents=True)
    entry = qdir / '0001_000001.json'
    target_a = Path(tmp) / 'a.json'
    target_b = Path(tmp) / 'b.json'
    _write_command(target_a, 'a')
    _write_command(target_b, 'b')
    _symlink(entry, target_a)

    frames = []
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        service.drain_queue(
            qdir, None, None, command_ttl=100, frame_writer=frames.append)
    first = _refusals(captured)
    assert first, 'the first symlinked name logged no refusal'

    # Stage first so the two inodes cannot coincide.
    staged = qdir / 'staged'
    _symlink(staged, target_b)
    entry.unlink()
    os.replace(staged, entry)

    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        service.drain_queue(
            qdir, None, None, command_ttl=100, frame_writer=frames.append)
    second = _refusals(captured)

    assert frames == [], frames
    assert second, 'a replaced symlink at the same name logged nothing'


def test_a_replaced_legacy_symlink_refused_again_for_its_name(tmp):
    service = _load_service('aliased_replaced_legacy_symlink')
    entry = Path(tmp) / 'tok_dup.json'
    target_a = Path(tmp) / 'a.json'
    target_b = Path(tmp) / 'b.json'
    _write_command(target_a, 'a')
    _write_command(target_b, 'b')
    _symlink(entry, target_a)

    frames = []
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        service.drain_legacy_file(
            entry, 'dup', command_ttl=100, frame_writer=frames.append)
    first = _refusals(captured)
    assert first, 'the first legacy symlink logged no refusal'

    staged = Path(tmp) / 'staged'
    _symlink(staged, target_b)
    entry.unlink()
    os.replace(staged, entry)

    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        service.drain_legacy_file(
            entry, 'dup', command_ttl=100, frame_writer=frames.append)
    second = _refusals(captured)

    assert frames == [], frames
    assert second, 'a replaced legacy symlink logged nothing'


def test_poll_refuses_again_a_replaced_candidate_under_its_name(tmp):
    service = _load_service('aliased_poll_replaced_candidate')
    cq = service.command_queue
    cmd_dir = Path(tmp)
    _, legacy = cq.command_target_names('tok')
    entry = cmd_dir / legacy
    twin = Path(tmp) / 'twin.json'
    _write_command(twin, 'aliased')
    _hard_link(twin, entry)

    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        answer = service.poll_legacy(cmd_dir, 'tok')
    first = _refusals(captured)
    assert answer == (200, {}), answer
    assert first, 'the first aliased poll logged no refusal'
    recorded = {key[0] for key in service._refused_candidates}
    assert recorded == {f'legacy:{legacy}'}, recorded

    # The twin keeps the original inode allocated, so the replacement cannot
    # reuse it.
    entry.unlink()
    entry.mkdir()

    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        answer = service.poll_legacy(cmd_dir, 'tok')
    second = _refusals(captured)

    assert answer == (200, {}), answer
    assert second, 'a replaced candidate at the same name logged nothing'


def test_sweep_leaves_an_aliased_legacy_pair_for_a_later_pass(tmp):
    queue = _load_queue('aliased_sweep_hard_link')
    cmd_dir = Path(tmp) / 'commands'
    cmd_dir.mkdir(parents=True)
    first = cmd_dir / 'tok_dup.json'
    second = cmd_dir / 'tok_other.json'
    _write_command(first, 'aliased')
    _hard_link(first, second)
    now = time.time()
    os.utime(first, (now - 91, now - 91))

    queue.collect_expired(cmd_dir, 90)

    assert first.exists() and second.exists(), 'the sweep unlinked an alias'


def test_a_hard_linked_legacy_pair_is_delivered_zero_times(tmp):
    served = []
    with _util.bridge(tmp, output=served,
                      env=BRIDGE_ENV) as (base, docroot):
        commands = Path(docroot) / 'commands'
        first = commands / f'{TOK}_dup.json'
        second = commands / f'{TOK}_other.json'
        _write_command(first, 'aliased')
        _hard_link(first, second)
        conn, response = stream_response(base, TOK, tab='extension')
        try:
            assert response.status == 200, response.status
            frame = frame_reader(response, served)
            prove_scan(base, frame, 'first', TOK)
            prove_scan(base, frame, 'second', TOK)
            assert first.exists() and second.exists(), (
                'an aliased legacy name was consumed')
            status, _ = put_command(
                base, {'token': TOK, 'id': 'after', 'code': '1'})
            assert status == 200, status
            after = frame('the first frame')
            assert after.get('id') == 'after', after
            assert first.exists() and second.exists(), (
                'an aliased legacy name was consumed')
        finally:
            response.close()
            conn.close()


def test_a_stream_admitted_before_the_name_reads_nothing_outside(tmp):
    served = []
    with _util.bridge(tmp, output=served,
                      env=BRIDGE_ENV) as (base, docroot):
        outside = Path(docroot).parent / 'outside-payload.json'
        _write_command(outside, 'outside-payload')
        conn, response = stream_response(base, TOK, tab='dup')
        try:
            assert response.status == 200, response.status
            link = Path(docroot) / 'commands' / f'{TOK}_dup.json'
            _symlink(link, outside)
            frame = frame_reader(response, served)
            prove_scan(base, frame, 'first', TOK, tab='dup')
            prove_scan(base, frame, 'second', TOK, tab='dup')
            assert link.is_symlink(), 'the refused alias was unlinked'
            assert json.loads(outside.read_text(encoding='utf-8')) == {
                'id': 'outside-payload', 'code': '1'}
            status, _ = put_command(
                base, {'token': TOK, 'tab': 'dup', 'id': 'after', 'code': '1'})
            assert status == 200, status
            after = frame('the first frame')
            assert after.get('id') == 'after', after
            assert link.is_symlink(), 'the refused alias was unlinked'
        finally:
            response.close()
            conn.close()


def test_a_swept_legacy_name_refused_again_for_a_different_object(tmp):
    # A refused legacy object is retained by the sweep, but a parseable one
    # at the same name is unlinked, freeing the name.
    service = _load_service('aliased_legacy_retire_pinned')
    queue = service.command_queue
    entry = Path(tmp) / 'tok_dup.json'
    real_identity = queue._identity
    queue._identity = lambda stat_result: (0, 0, 0)
    try:
        frames = []

        def drain():
            captured = io.StringIO()
            with contextlib.redirect_stdout(captured):
                service.drain_legacy_file(
                    entry, 'dup', command_ttl=100,
                    frame_writer=frames.append)
            return _refusals(captured)

        _write_command(entry, 'aliased')
        _hard_link(entry, Path(tmp) / 'twin.json')
        assert drain(), 'the aliased legacy file logged no refusal'

        entry.unlink()
        _write_command(entry, 'later')
        os.utime(entry, (0, 0))
        queue.collect_expired(Path(tmp), 90)
        assert not entry.exists(), 'the sweep did not free the name'

        _write_command(entry, 'aliased')
        _hard_link(entry, Path(tmp) / 'twin2.json')
        second = drain()
    finally:
        queue._identity = real_identity

    assert frames == [], frames
    assert second, f'a swept legacy name did not log again: {second!r}'


def test_a_raising_retire_callback_does_not_kill_the_sweeper(tmp):
    # RuntimeError sits outside the sweep's own narrow `except` tuple, so a
    # guard narrowed to one class would let it kill the daemon.
    service = _load_service('aliased_retire_raising')
    queue = service.command_queue
    cmd_dir = Path(tmp) / 'commands'
    qdir = cmd_dir / 'tok'
    entries = [qdir / f'000{i}_00000{i}.json' for i in (1, 2)]
    real = queue._name_vacated
    for exc in (TypeError, RuntimeError):
        qdir.mkdir(parents=True, exist_ok=True)  # a sweep may rmdir the dir
        for entry in entries:
            _write_command(entry, entry.name)
            os.utime(entry, (0, 0))

        def boom(name, exc=exc):
            raise exc('the retire callback must not raise')
        queue._name_vacated = boom
        try:
            queue.collect_expired(cmd_dir, 90)  # must not propagate
        finally:
            queue._name_vacated = real
    assert all(not entry.exists() for entry in entries)


def test_the_refusal_key_separates_a_changed_change_time(tmp):
    service = _load_service('aliased_ctime_component')
    qdir = Path(tmp) / 'commands' / 'tok'
    qdir.mkdir(parents=True)
    victim = qdir / '0001_000001.json'
    _write_command(victim, 'x')
    base = service.command_queue._identity(os.lstat(victim))
    assert len(base) == 3, f'identity must carry st_ctime_ns: {base!r}'
    assert base[2] == os.lstat(victim).st_ctime_ns, f'ctime: {base!r}'
    captured = io.StringIO()
    with contextlib.redirect_stdout(captured):
        for bumped in (base, base[:2] + (base[2] + 1,)):
            service.refusal_once((f'queue:tok/{victim.name}', bumped),
                                 'q=x', 'synthetic')
    assert len(_refusals(captured)) == 2, _refusals(captured)
