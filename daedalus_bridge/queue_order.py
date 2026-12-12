"""Mints queue-entry stems `<ms:013d>_<counter:020d>`; callers hold
`command_queue.command_fs_lock`."""
import itertools
import os
import time


# A released bridge wrote 6-digit counters; the seed reads both widths.
_COUNTER_WIDTH = 20

# A 14-digit mark would sort below every 13-digit entry; the epoch stays 13
# digits until
# year 2286, so the width must not be narrowed.
_MAX_MS = 10**13 - 1

# `_ms_mark` is the highest millisecond seen; `_seq_counter` is rebased above
# the highest same-width counter.
_ms_mark = 0
_seq_counter = itertools.count(1)
_seeded = False


def _parse_stem(name):
    # Returns (millisecond, counter, width), or None for a legacy drop, temp or
    # non-numeric name.
    if name.startswith('.') or not name.endswith('.json'):
        return None
    millisecond, separator, counter = name[:-len('.json')].partition('_')
    if separator != '_' or len(millisecond) != 13 or not counter:
        return None
    if not (millisecond.isascii() and millisecond.isdigit()
            and counter.isascii() and counter.isdigit()):
        return None
    return int(millisecond), int(counter), len(counter)


def _seed_from_disk(cmd_dir):
    # One-shot, before the first mint, because a restart resets in-process
    # state. The mark
    # lands one above every parseable survivor's millisecond, so a fresh entry
    # wins on
    # millisecond alone: at an equal millisecond a 20-digit zero-padded counter
    # sorts below
    # a narrower one with a nonzero leading digit. The counter is rebased only
    # from
    # same-width entries.
    global _ms_mark, _seq_counter, _seeded
    highest_millisecond = 0
    highest_counter = 0
    try:
        queues = [entry for entry in os.scandir(cmd_dir) if entry.is_dir()]
    except OSError:
        queues = []
    for queue in queues:
        try:
            children = [entry for entry in os.scandir(queue.path)
                        if entry.is_file()]
        except OSError:
            continue
        for child in children:
            parsed = _parse_stem(child.name)
            if parsed is not None:
                millisecond, counter, width = parsed
                highest_millisecond = max(highest_millisecond, millisecond)
                if width == _COUNTER_WIDTH:
                    highest_counter = max(highest_counter, counter)
    _ms_mark = min(highest_millisecond + 1, _MAX_MS)
    _seq_counter = itertools.count(highest_counter + 1)
    _seeded = True


def next_seq(cmd_dir):
    # Each mint takes max(now, _ms_mark), so a backwards clock step never mints
    # below a
    # stem already issued or surviving. The seed honours every survivor width,
    # not only the
    # current one, which is why it lands above their milliseconds instead of
    # rebasing the
    # counter alone. A survivor at exactly _MAX_MS can only be matched, then
    # only the counter
    # orders same-width entries; the counter orders correctly below 10**20,
    # which
    # itertools.count does not cap.
    global _ms_mark
    if not _seeded:
        _seed_from_disk(cmd_dir)
    _ms_mark = max(_ms_mark, int(time.time() * 1000))
    return f'{_ms_mark:013d}_{next(_seq_counter):020d}'
