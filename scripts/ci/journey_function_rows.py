#!/usr/bin/env python3
"""Which function inside a thread paid the cost a kept count recorded."""
import os
import re
import sys
from pathlib import Path

# Instrumentation only: rows are assembled in the parent after valgrind has
# exited, and the report's count is the same whether or not the flag is set.
# Only the exact string `'1'` enables it, as `journey_thread_rows.enabled`
# does, so `0` turns it off.
# A row is `pid`, `thread`, `cmd`, `functions` (`{fn, ir}` self totals, sorted
# descending, ties by name, capped at BREAKDOWN_CAP). The cap is a breakdown
# cap, not a partition: a row says nothing about the functions it left out.
# The sibling is imported by name so a run from any directory resolves it.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import journey_thread_rows  # noqa: E402  pylint: disable=wrong-import-position
import journey_threads  # noqa: E402  pylint: disable=wrong-import-position

# Real profiles write the target signed or `*`, with the format's
# trailing space; the cost line after a `calls=` prices the call itself.
CALLS = re.compile(r'^calls=\d+(?:[ \t]+[*+\-\d]+)*[ \t]*$')
# Positions are absolute, relative or `*`; the last integer is the
# instruction count.
COST = re.compile(r'^[*+\-\d]+(?:[ \t]+[*+\-\d]+)*$')
# A bare `fn=(id)` / `cfn=(id)` re-selects the function the id was declared
# for.
DECLARATION = re.compile(r'^(fn|cfn)=\((\d+)\)(?:[ \t]+(\S.*?))?[ \t]*$')

BREAKDOWN_CAP = 64


def enabled():
    return os.environ.get('DAEDALUS_JOURNEY_FUNCTION_ROWS') == '1'


def retaining():
    # `measure()` retains a round's files only when some row set will read
    # them.
    return enabled() or journey_thread_rows.enabled()


def _self_totals(text):
    # Attributes cost lines as callgrind does: only `fn=` moves the function a
    # cost line bills to, and `cfn=` moves no self context. The one cost line
    # after `calls=` is the call arc (the callee's inclusive cost), billed to
    # no self total; the lines after it are the caller's own, with no new
    # `fn=`. A `cfn=`-only name is entered at 0 so the row shows it declared
    # itself and paid nothing. An id never declared cannot be attributed, so
    # None is returned and `read` omits the file rather than bill a neighbour.
    # The self totals sum to the file's `totals:` line, and to `summary:`
    # wherever callgrind writes the two equal; arcs are excluded from both.
    totals = {}
    ids = {}
    current = None
    call_site = False
    for line in text.splitlines():
        declared = DECLARATION.match(line)
        if declared:
            kind, id_text, name = declared.groups()
            number = int(id_text)
            call_site = False
            if name is None:
                name = ids.get(number)
                if name is None:
                    return None
            else:
                ids[number] = name
            totals.setdefault(name, 0)
            if kind == 'fn':
                current = name
        elif CALLS.match(line):
            call_site = True
        elif COST.match(line):
            if call_site:
                call_site = False
            elif current is not None:
                fields = line.split()
                if fields[-1].isdigit():
                    totals[current] += int(fields[-1])
    return totals


def read(directory, prefix):
    # Acceptance is the count reader's: a file `journey_threads.read` refuses
    # or skips yields no row and no new failure, since the refusal belongs to
    # the count reader.
    directory = Path(directory)
    rows = []
    for path in sorted(directory.glob(prefix + '.*')):
        text = path.read_text(encoding='utf-8', errors='replace')
        found = journey_threads.SUMMARY.search(text)
        if not found:
            continue
        thread = journey_threads.THREAD.search(text)
        pid = journey_threads.PID.search(text)
        cmd = journey_threads.CMD.search(text)
        if thread is None or pid is None or cmd is None:
            continue
        functions = _self_totals(text)
        if functions is None:
            continue
        ordered = sorted(functions.items(),
                         key=lambda item: (-item[1], item[0]))
        rows.append({'pid': int(pid.group(1)),
                     'thread': int(thread.group(1)),
                     'cmd': cmd.group(1).strip(),
                     'functions': [{'fn': name, 'ir': ir}
                                   for name, ir in ordered[:BREAKDOWN_CAP]]})
    return rows


def for_counter(bridge, samples):
    # None where the flag is off, the counter returns a number rather than a
    # profile, or nothing could be read. The gate reads the measurement's kind,
    # not a counter-name list that goes stale. It also keeps another counter's
    # stale files in the shared workdir off a whole-tree counter's entry.
    if not enabled() or not isinstance(bridge, dict) or not samples:
        return None
    entries = {}
    for journey, rounds in samples.items():
        rows = [fn_rows for _measured, fn_rows in rounds]
        if not any(rows):
            continue
        entries[journey] = {'rounds': rows}
    return entries or None


def wire(entry, bridge, samples):
    # Each round is retained as a (measurement, function rows) pair; each key
    # lands only when its own rows exist.
    threads = {name: [measured for measured, _fn in rounds]
               for name, rounds in (samples or {}).items()}
    per_thread = journey_thread_rows.for_counter(bridge, threads)
    if per_thread:
        entry['thread_rows'] = per_thread
    per_function = for_counter(bridge, samples)
    if per_function:
        entry['function_rows'] = per_function
