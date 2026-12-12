#!/usr/bin/env python3
"""The delivery id a delivered legacy command file carries."""
import contextlib
import os
import pathlib
import sys

from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from _service_loader import _load_service  # noqa: E402


@contextlib.contextmanager
def _refusing_unlink(name):
    # A held-open file refuses removal on Windows; nothing on POSIX does, so
    # the refusal is injected.
    real_unlink = pathlib.Path.unlink
    attempted = []

    def refusing(self, *args, **kwargs):
        if self.name == name:
            attempted.append(self.name)
            raise PermissionError('the removal failed')
        return real_unlink(self, *args, **kwargs)

    pathlib.Path.unlink = refusing
    try:
        yield attempted
    finally:
        pathlib.Path.unlink = real_unlink


# A failed removal is swallowed and the next scan redelivers (at-least-once).
# A queued command carries the queue's `_did`; a legacy file carries none, so
# the id is derived from the object the drain read.
def test_a_legacy_command_the_drain_cannot_remove_redelivers_one_id(tmp):
    # The generation stands still: it advances when the object at the name
    # changes or the drain vacates it, and a failed removal does neither.
    service = _load_service('stream_service_legacy_redelivery_id')
    legacy = Path(tmp) / 'tok_42.json'
    legacy.write_text('{"id":"held-open","code":"1"}', encoding='utf-8')
    frames = []

    with _refusing_unlink(legacy.name) as attempted:
        first = service.drain_legacy_file(
            legacy, '42', command_ttl=100, frame_writer=frames.append)
        second = service.drain_legacy_file(
            legacy, '42', command_ttl=100, frame_writer=frames.append)

    assert (first, second) == (1, 1), (first, second)
    assert attempted == [legacy.name, legacy.name], attempted
    assert legacy.exists(), 'a refused removal lost the command'
    dids = [frame.get('_did') for frame in frames]
    # The drain takes its identity from a descriptor, and a path lookup does
    # not report the same one on every interpreter (Windows 3.12 differs), so
    # the shape is checked on its own: a dropped component changes the arity.
    parts = dids[0].split('-')
    assert parts[0] == 'legacy' and len(parts) == 4, dids
    assert all(part.isdigit() for part in parts[1:]), dids
    assert parts[3] == '0', dids
    # The values come from a descriptor, as the drain reads them.
    handle = os.open(legacy, os.O_RDONLY)
    try:
        by_descriptor = os.fstat(handle)
    finally:
        os.close(handle)
    assert parts[1:3] == [
        str(by_descriptor.st_dev), str(by_descriptor.st_ino)], dids
    # The consumer posts the `_did` back as a delivery id, which the bridge
    # refuses for a component it will not accept as a file name.
    assert not service.path_safety.unsafe_component(dids[0]), dids
    assert len(set(dids)) == 1, dids


def test_a_failed_removal_holds_the_generation_a_name_reached(tmp):
    # At the first generation "held" and "reset" look the same, so the name
    # has already changed hands once here. Its first generation is the value a
    # consumer most likely still holds.
    service = _load_service('stream_service_legacy_generation_held')
    legacy = Path(tmp) / 'tok.json'
    legacy.write_text('{"id":"first","code":"1"}', encoding='utf-8')
    first = []
    assert service.drain_legacy_file(
        legacy, None, command_ttl=100, frame_writer=first.append) == 1

    legacy.write_text('{"id":"second","code":"1"}', encoding='utf-8')
    frames = []
    with _refusing_unlink(legacy.name):
        assert service.drain_legacy_file(
            legacy, None, command_ttl=100,
            frame_writer=frames.append) == 1
        assert service.drain_legacy_file(
            legacy, None, command_ttl=100,
            frame_writer=frames.append) == 1

    dids = [frame.get('_did') for frame in frames]
    # One object, one id, and not the one this name started from.
    assert len(set(dids)) == 1, dids
    held = dids[0].rsplit('-', 1)[1]
    started = first[0].get('_did').rsplit('-', 1)[1]
    assert held != started, (held, started)


def test_a_publisher_replacing_an_unremovable_file_gets_another_id(tmp):
    # The generation does not advance, so the inode alone tells the commands
    # apart: a file still at the name holds its inode, so a replacement cannot
    # land on it.
    service = _load_service('stream_service_legacy_replaced')
    legacy = Path(tmp) / 'tok.json'
    in_progress = Path(tmp) / '.tok.json.tmp'
    legacy.write_text('{"id":"first","code":"1"}', encoding='utf-8')
    frames = []

    with _refusing_unlink(legacy.name):
        assert service.drain_legacy_file(
            legacy, None, command_ttl=100,
            frame_writer=frames.append) == 1
        in_progress.write_text(
            '{"id":"second","code":"1"}', encoding='utf-8')
        os.replace(in_progress, legacy)
        assert service.drain_legacy_file(
            legacy, None, command_ttl=100,
            frame_writer=frames.append) == 1

    assert [frame.get('id') for frame in frames] == ['first', 'second'], frames
    dids = [frame.get('_did') for frame in frames]
    assert all(isinstance(did, str) and did for did in dids), frames
    assert len(set(dids)) == 2, dids


def test_sequential_drops_at_one_name_carry_distinct_ids(tmp):
    # Published as `AGENTS.md` documents (sibling `.tmp`, then `os.replace`).
    # A new file can get the vacated inode and its change time moves only with
    # the clock, so consecutive drops can look alike; an id the consumer's
    # ledger already holds is a command that never runs.
    service = _load_service('stream_service_legacy_sequential')
    name = Path(tmp) / 'tok.json'
    in_progress = Path(tmp) / '.tok.json.tmp'
    frames = []

    for index in range(8):
        in_progress.write_text(
            '{"id":"drop-%d","code":"1"}' % index, encoding='utf-8')
        os.replace(in_progress, name)
        assert service.drain_legacy_file(
            name, None, command_ttl=100, frame_writer=frames.append) == 1

    dids = [frame.get('_did') for frame in frames]
    assert [frame.get('id') for frame in frames] == [
        f'drop-{index}' for index in range(8)], frames
    assert len(set(dids)) == 8, dids


def test_the_untagged_legacy_frame_carries_a_delivery_id(tmp):
    # `serve_stream`'s broadcast call sites pass no tab, so a stamp under
    # `if chrome_tab is not None` would leave those frames with no id.
    service = _load_service('stream_service_legacy_untagged')
    legacy = Path(tmp) / 'tok.json'
    legacy.write_text('{"id":"broadcast","code":"1"}', encoding='utf-8')
    frames = []

    assert service.drain_legacy_file(
        legacy, None, command_ttl=100, frame_writer=frames.append) == 1

    assert '_did' in frames[0], frames
    assert frames[0]['_did'].startswith('legacy-'), frames


def test_two_identical_legacy_drops_carry_two_delivery_ids(tmp):
    # An id taken from the payload would collapse two drops of one command,
    # and the second would never be delivered.
    service = _load_service('stream_service_legacy_distinct_ids')
    first = Path(tmp) / 'tok_42.json'
    second = Path(tmp) / 'tok_43.json'
    body = '{"id":"same","code":"1"}'
    first.write_text(body, encoding='utf-8')
    second.write_text(body, encoding='utf-8')
    frames = []

    assert service.drain_legacy_file(
        first, '42', command_ttl=100, frame_writer=frames.append) == 1
    assert service.drain_legacy_file(
        second, '43', command_ttl=100, frame_writer=frames.append) == 1

    assert [frame.get('id') for frame in frames] == ['same', 'same'], frames
    dids = [frame.get('_did') for frame in frames]
    assert len(set(dids)) == 2, dids


def test_an_id_the_drain_did_not_mint_is_kept_only_when_it_is_one(tmp):
    # The consumer's dedup ledger is a set of strings and the result route
    # drops other types; the extension's frame handler tests `_did` for truth,
    # so an empty one deduplicates nothing and is never posted back.
    service = _load_service('stream_service_legacy_own_id')
    kept = Path(tmp) / 'tok_42.json'
    kept.write_text('{"id":"mine","_did":"publisher-1"}', encoding='utf-8')
    replaced = Path(tmp) / 'tok_43.json'
    replaced.write_text('{"id":"mine","_did":7}', encoding='utf-8')
    blank = Path(tmp) / 'tok_44.json'
    blank.write_text('{"id":"mine","_did":""}', encoding='utf-8')
    frames = []

    assert service.drain_legacy_file(
        kept, '42', command_ttl=100, frame_writer=frames.append) == 1
    assert service.drain_legacy_file(
        replaced, '43', command_ttl=100, frame_writer=frames.append) == 1
    assert service.drain_legacy_file(
        blank, '44', command_ttl=100, frame_writer=frames.append) == 1

    assert frames[0].get('_did') == 'publisher-1', frames
    assert frames[1].get('_did', '').startswith('legacy-'), frames
    assert frames[2].get('_did', '').startswith('legacy-'), frames


def test_the_generation_table_drops_its_oldest_names_past_the_bound(_tmp):
    # An evicted name's generation may still be in a consumer's ledger, a
    # residual disclosed in the module's docstring. Eviction takes the FIRST
    # names recorded, enough to get back to the bound.
    ids = _load_service('stream_service_legacy_trim').legacy_ids
    bound = ids._GENERATION_LIMIT
    saved = dict(ids._generations)
    try:
        ids._generations.clear()
        for index in range(bound + 3):
            ids._generations[f'tok_{index:05d}.json'] = 1
        newest = f'tok_{bound + 2:05d}.json'
        ids.vacated(newest)
        survivors = list(ids._generations)
        oldest = [f'tok_{index:05d}.json' for index in range(3)]
        assert len(survivors) == bound, len(survivors)
        kept = [name for name in oldest if name in survivors]
        assert not kept, (kept, survivors[:3])
        assert survivors[0] == 'tok_00003.json', survivors[0]
        assert survivors[-1] == newest and ids._generation(newest) == 2
    finally:
        ids._generations.clear()
        ids._generations.update(saved)
