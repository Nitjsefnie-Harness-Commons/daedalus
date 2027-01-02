#!/usr/bin/env python3
"""`next_seq` names are ordered by publish, not by the wall clock."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _command_candidates import _load_queue  # noqa: E402
from _service_loader import _load_service  # noqa: E402


TOKEN = 'tok'
NAME = _util.token_name(TOKEN)
TAB = 'tab'


class _Clock:
    def __init__(self, value):
        self.value = value

    def time(self):
        return self.value


def _on(clock, module):
    # setattr because pyright refuses a direct attribute assignment on a
    # ModuleType.
    saved = module.time
    setattr(module, 'time', clock)
    return saved


def _qdir_name(module):
    return module.command_target_names(TOKEN, TAB)[0]


def _fresh_queue(name):
    # The seed is one-shot and process-global inside `queue_order`, so each
    # test loads its own copy; `enqueue` resolves `next_seq` at call time, and
    # the mint's clock lives in `queue_order`.
    order = _util.load(
        _util.ROOT / 'daedalus_bridge' / 'queue_order.py',
        name=f'{name}_order')
    queue = _load_queue(name)
    setattr(queue, 'next_seq', order.next_seq)
    return queue, order


def _write_entry(qdir, stem, **fields):
    document = {'kind': 'event', '_did': stem}
    document.update(fields)
    path = Path(qdir) / f'{stem}.json'
    path.write_text(json.dumps(document), encoding='utf-8')
    return path


def _drain_order(qdir, name):
    service = _load_service(name)
    frames = []
    service.drain_queue(Path(qdir), None, None, command_ttl=90,
                        frame_writer=frames.append)
    return [frame.get('id') for frame in frames]


def test_a_backwards_clock_step_keeps_per_target_fifo(tmp):
    cq, order = _fresh_queue('ordering_backwards_step')
    cmd_dir = Path(tmp) / 'commands'
    clock = _Clock(5.0)
    saved = _on(clock, order)
    try:
        first, _ = cq.enqueue(cmd_dir, TOKEN, TAB, {'id': 'first'},
                              command_ttl=90)
        clock.value = 4.0  # the wall clock steps backwards
        second, _ = cq.enqueue(cmd_dir, TOKEN, TAB, {'id': 'second'},
                               command_ttl=90)
    finally:
        setattr(cq, 'time', saved)
    assert first < second, (first, second)
    qdir = cmd_dir / _qdir_name(cq)
    assert _drain_order(qdir, 'ordering_backwards_step_drain') == [
        'first', 'second']


def test_a_fresh_process_over_survivors_keeps_fifo(tmp):
    # Entries from a previous process survive and the clock is stepped back.
    cmd_dir = Path(tmp) / 'commands'
    qdir = cmd_dir / f'{NAME}_{TAB}'
    qdir.mkdir(parents=True)
    survivors = ['0000000005000_00000000000000000007',
                 '0000000006000_00000000000000000009']
    for index, stem in enumerate(survivors):
        _write_entry(qdir, stem, id=f'old{index}')

    cq, order = _fresh_queue('ordering_restart')
    clock = _Clock(4.0)  # stepped back below both survivors
    saved = _on(clock, order)
    try:
        minted, _ = cq.enqueue(cmd_dir, TOKEN, TAB, {'id': 'new'},
                               command_ttl=90)
    finally:
        setattr(cq, 'time', saved)
    for stem in survivors:
        assert minted > stem, (minted, stem)
    assert _drain_order(qdir, 'ordering_restart_drain') == [
        'old0', 'old1', 'new']


def test_the_seed_ignores_unparseable_neighbours(tmp):
    cmd_dir = Path(tmp) / 'commands'
    qdir = cmd_dir / f'{NAME}_{TAB}'
    qdir.mkdir(parents=True)
    survivor = '0000000006000_00000000000000000009'
    _write_entry(qdir, survivor, id='old')
    # Foreign neighbours: a legacy drop name, a non-stem name, an older
    # six-digit bridge's file, a 13-character non-numeric millisecond field
    # (the isdigit guard), and a file at the commands root (the is_dir filter).
    (qdir / f'{TOKEN}_{TAB}.json').write_text('{}', encoding='utf-8')
    (qdir / 'not-a-stem.json').write_text('{}', encoding='utf-8')
    (qdir / '0000000007000_000001.json').write_text('{}', encoding='utf-8')
    (qdir / 'aaaaaaaaaaaaa_000001.json').write_text('{}', encoding='utf-8')
    (cmd_dir / f'{TOKEN}.json').write_text('{}', encoding='utf-8')

    cq, order = _fresh_queue('ordering_unparseable')
    clock = _Clock(4.0)
    saved = _on(clock, order)
    try:
        minted, _ = cq.enqueue(cmd_dir, TOKEN, TAB, {'id': 'new'},
                               command_ttl=90)
    finally:
        setattr(cq, 'time', saved)
    assert minted > survivor, (minted, survivor)
    assert (qdir / 'not-a-stem.json').exists()
    assert (qdir / '0000000007000_000001.json').exists()


def test_a_narrow_counter_survivor_raises_the_mark(tmp):
    # At an equal millisecond a zero-padded 20-digit counter sorts below any
    # 6-digit counter with a nonzero leading digit, so the seed must raise the
    # millisecond mark itself.
    cmd_dir = Path(tmp) / 'commands'
    qdir = cmd_dir / f'{NAME}_{TAB}'
    qdir.mkdir(parents=True)
    survivor = '1757389120000_000042'  # released-bridge stem: 6-digit counter
    _write_entry(qdir, survivor, id='old')

    cq, order = _fresh_queue('ordering_narrow_survivor')
    clock = _Clock(1_757_389_119.999)  # one second behind the survivor
    saved = _on(clock, order)
    try:
        minted, _ = cq.enqueue(cmd_dir, TOKEN, TAB, {'id': 'new'},
                               command_ttl=90)
    finally:
        setattr(cq, 'time', saved)
    # The exact survivor_ms + 1 is checked because `minted > survivor` alone
    # would pass on the real clock (2026 is above the 2025 survivor) with the
    # seed bypassed.
    assert int(minted.split('_', 1)[0]) == 1_757_389_120_001, (
        'the mark did not land on survivor_ms + 1; the seed was bypassed or '
        'the narrow field was ignored', minted)
    assert minted > survivor, (minted, survivor)


def test_a_survivor_at_the_millisecond_ceiling_does_not_overflow_the_field(
        tmp):
    # `{ms:013d}` is a minimum width: an unclamped 9999999999999 + 1 prints as
    # 14 digits and sorts below every 13-digit entry.
    cmd_dir = Path(tmp) / 'commands'
    qdir = cmd_dir / f'{NAME}_{TAB}'
    qdir.mkdir(parents=True)
    survivor = '9999999999999_00000000000000000001'  # largest 13-digit ms
    _write_entry(qdir, survivor, id='old')

    cq, order = _fresh_queue('ordering_ms_ceiling')
    clock = _Clock(1.0)  # far below the survivor
    saved = _on(clock, order)
    try:
        minted, _ = cq.enqueue(cmd_dir, TOKEN, TAB, {'id': 'new'},
                               command_ttl=90)
    finally:
        setattr(cq, 'time', saved)
    assert len(minted.split('_', 1)[0]) == 13, (
        'the mark overflowed the 13-digit field', minted)
    assert minted > survivor, (
        'a mint at the millisecond ceiling sorted below its survivor',
        minted, survivor)


def test_the_seed_is_taken_once_not_per_mint(tmp):
    cq, order = _fresh_queue('ordering_one_shot')
    cmd_dir = Path(tmp) / 'commands'
    clock = _Clock(5.0)
    saved = _on(clock, order)
    try:
        cq.enqueue(cmd_dir, TOKEN, TAB, {'id': 'a'}, command_ttl=90)
        qdir = cmd_dir / _qdir_name(cq)
        planted = '0000000005000_00000000000000099999'
        _write_entry(qdir, planted, id='planted')
        second, _ = cq.enqueue(cmd_dir, TOKEN, TAB, {'id': 'b'},
                               command_ttl=90)
    finally:
        setattr(cq, 'time', saved)
    assert int(second.split('_', 1)[1]) < 99999, (
        'the second mint rescanned the commands root', second)
