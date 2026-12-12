#!/usr/bin/env python3
"""Every counted thread's own total, kept beside the count it was summed
into."""
import os
import sys
from pathlib import Path

# Instrumentation only: rows are assembled in the parent after valgrind has
# exited, and the report's count is the same whether or not the flag is set.
# Only the exact string `'1'` enables it, as `env_config.debug_timing` does, so
# `0` turns it off. Rows carry no `cmd` (a whole command line per thread); the
# role is what a reader compares. Rows are the same threads and exclusion list
# the count summed, but a journey whose count was refused still keeps its rows,
# so the two lists need not agree. The classifier is imported by name so a run
# from any directory resolves it.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import journey_threads  # noqa: E402  pylint: disable=wrong-import-position


def enabled():
    return os.environ.get('DAEDALUS_JOURNEY_THREAD_ROWS') == '1'


def kept_rows(measurement, journey):
    # A classifier refusal returns None, not the threads it could name: a
    # partial list would present part of a journey as the whole.
    roles, failure = journey_threads.classify(measurement['rows'])
    if failure is not None:
        return None, failure
    excluded = set(journey_threads.excluded_for(journey))
    kept = []
    for row in measurement['rows']:
        role = roles[(row['pid'], row['thread'])]
        if role in excluded:
            continue
        kept.append({'pid': row['pid'], 'thread': row['thread'],
                     'role': role, 'ir': row['ir']})
    # Sorted so two artefacts a reader diffs line up thread for thread.
    kept.sort(key=lambda row: (row['pid'], row['thread']))
    return kept, None


def journey_rows(journey, baseline, rounds):
    # The whole entry goes when any of it is unreadable: a `rounds` list
    # shorter than the run invites comparing the wrong two samples.
    base, failure = kept_rows(baseline, journey)
    if failure is not None:
        return None, failure
    sampled = []
    for measurement in rounds:
        rows, failure = kept_rows(measurement, journey)
        if failure is not None:
            return None, failure
        sampled.append(rows)
    return {'baseline': base, 'rounds': sampled}, None


def for_counter(bridge, samples):
    # None where the flag is off or the counter returns a number, not a profile
    # (`syscalls` and `perf-instructions` count the tree whole). Read off the
    # measurement's shape, not a counter-name list that goes stale. An
    # unreadable journey is left out; the count carries the refusal.
    if not enabled() or not isinstance(bridge, dict):
        return None
    entries = {}
    for journey, rounds in samples.items():
        entry, failure = journey_rows(journey, bridge, rounds)
        if failure is None:
            entries[journey] = entry
    return entries or None
