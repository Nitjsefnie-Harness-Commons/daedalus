"""Every gate a recorded count has to pass, and the state a run reports."""
import sys
from pathlib import Path

# A relative import would only work for `python3 -m scripts.ci.journey_budget`.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import journey_artifact  # noqa: E402  pylint: disable=wrong-import-position
import journey_counters  # noqa: E402  pylint: disable=wrong-import-position
import journey_report  # noqa: E402  pylint: disable=wrong-import-position
import journey_threads  # noqa: E402  pylint: disable=wrong-import-position

# `journey_budget.py` binds these back by name, so a suite that reached one
# through the policy module still finds it.
budget_of = journey_artifact.budget_of
budget_for = journey_artifact.budget_for
sha_diff = journey_artifact.sha_diff
map_diff = journey_artifact.map_diff
exclusion_diff = journey_artifact.exclusion_diff

OVER_REMEDY = journey_report.OVER_REMEDY
UNMEASURED_REMEDY = journey_report.UNMEASURED_REMEDY
TOOLCHAIN_REMEDY = journey_report.TOOLCHAIN_REMEDY
SHA_REMEDY = journey_report.SHA_REMEDY
SIGNATURES_REMEDY = journey_report.SIGNATURES_REMEDY
THREADS_REMEDY = journey_report.THREADS_REMEDY
REMEDY_FOR = journey_report.REMEDY_FOR


def toolchain_diff(recorded, measured):
    # A field one side did not record differs too: `null` against a real value
    # is a toolchain never measured here.
    recorded = recorded or {}
    measured = measured or {}
    return {field: (recorded.get(field), measured.get(field))
            for field in journey_counters.TOOLCHAIN_FIELDS
            if recorded.get(field) != measured.get(field)}


def unrecorded(document, names):
    return sorted(name for name in names
                  if document['journeys'].get(name) is None)


def stale(document, names):
    return sorted(name for name in document['journeys'] if name not in names)


def refused_of(report, counter):
    # A refusal (own work smaller than the shared background) differs from a
    # journey the counter never counted.
    entry = ((report or {}).get('counters') or {}).get(counter) or {}
    return dict(entry.get('refused') or {})


def unavailable_reason(report, counter):
    # The counter's own sentence, which a verdict table must carry: a reader
    # deciding whether a green measured anything reads it.
    entry = ((report or {}).get('counters') or {}).get(counter) or {}
    return entry.get('why')


def violations(counts, document, names, refused=()):
    # A journey the artefact does not record is skipped: `unrecorded` reports
    # it and the check passes. `unmeasured` is the false green the design
    # exists against: a runner that cannot produce the budget's counter would
    # otherwise report every journey within budget. Shape disagreement between
    # rounds is refused earlier, by the `sha_diff` gate.
    over = {}
    unmeasured = {}
    unresolved = {}
    refusals = refused or {}
    for name in names:
        limit = budget_of(document, name)
        if limit is None:
            continue
        measured = counts.get(name)
        if measured is None:
            # A refused journey has a budgeted count it cannot compute, so it
            # is never a pass; it is reported under the run's own sentence.
            if name in refusals:
                unresolved[name] = refusals[name]
            else:
                unmeasured[name] = document['counter']
            continue
        if measured > limit:
            over[name] = (measured, limit)
    return {'over': over, 'unmeasured': unmeasured,
            'unresolved': unresolved}


def tightened(counts, document, names):
    # Lowers only, and only by a drop wider than the journey's own tolerance:
    # a drop inside the band is run-to-run spread, and recording it would leave
    # the next unchanged run over the tightened budget. A journey whose name is
    # gone is dropped. The caller refuses a measurement with a rise, but the
    # property is kept here for a second caller without that guard.
    updated = dict(document['journeys'])
    for name, recorded in document['journeys'].items():
        if name not in names:
            del updated[name]
            continue
        measured = counts.get(name)
        if measured is None or recorded is None:
            continue
        if measured < recorded and budget_for(
                document, name, measured) < recorded:
            updated[name] = measured
    return updated if updated != document['journeys'] else None


def _recorded_gates(report):
    # A count against a different toolchain, excluded threads, signature table
    # or journey rendering says nothing about the code; a never-recorded value
    # is the same refusal.
    def _recorded(field):
        # Present and empty is the never-recorded state: `{}` and `null` say
        # the same, so neither may read as a changed value.
        def read(document):
            value = document.get(field)
            if isinstance(value, dict) and not any(value.values()):
                return None
            return value
        return read

    return (
        {'subject': 'toolchain', 'remedy': TOOLCHAIN_REMEDY,
         'recorded': _recorded('toolchain'),
         'measured': lambda measured: measured.get('toolchain'),
         'differs': toolchain_diff},
        {'subject': 'excluded threads', 'remedy': THREADS_REMEDY,
         'recorded': _recorded('excluded_threads'),
         'measured': lambda measured: measured.get('excluded_threads'),
         'differs': exclusion_diff},
        {'subject': 'thread signatures', 'remedy': SIGNATURES_REMEDY,
         'recorded': _recorded('thread_signatures'),
         'measured': lambda measured: journey_threads.signatures_for(
             (measured.get('toolchain') or {}).get('python')),
         'differs': map_diff},
        {'subject': 'journey shas', 'remedy': SHA_REMEDY,
         'recorded': _recorded('shas'),
         'measured': lambda measured: measured.get('shas') or {},
         'differs': sha_diff},
    )


def _recorded_outcome(args, document, report, changed, gate):
    # Not a regression and not a pass: success, but both outputs say no count
    # was compared. A tighten gets the same answer and writes nothing, exiting
    # 0
    # so a push to main where nothing regressed does not red a required
    # context. The log names the cause as the summary does, since a green that
    # compared nothing is debugged from the log.
    subject, remedy = gate['subject'], gate['remedy']
    if not changed:
        # A refusal exits 1, so all of it goes to stderr, cause beside remedy.
        print(f'{subject} not recorded, so no count is compared against a '
              'recorded one', file=sys.stderr)
        print(remedy, file=sys.stderr)
        if args.summary:
            journey_counters.write_summary(journey_report.toolchain_lines(
                document, report, {}, remedy, subject=subject))
        return 1
    if args.tighten:
        print(f'{subject} changed, re-baseline: no count was compared and '
              f'nothing was tightened, because a count measured against a '
              f'different {subject} is not a cheaper journey', file=sys.stderr)
        print(remedy, file=sys.stderr)
        if args.summary:
            journey_counters.write_summary(journey_report.toolchain_lines(
                document, report, changed, remedy, subject=subject))
            journey_counters.write_summary(
                journey_report.tighten_skipped_lines(subject))
        return 0
    if args.summary:
        journey_counters.write_summary(journey_report.toolchain_lines(
            document, report, changed, remedy, subject=subject))
    print(f'{subject} changed, re-baseline')
    for field, (was, now) in sorted(changed.items()):
        print(f'  {field}: recorded {was!r}, measured {now!r}')
    print('no count was compared, and this step succeeds because the tree '
          'did not regress rather than because anything was within budget')
    return 0


def _report_state(document, names, counter, report):
    # The run's exit comes from the counts, not from here: a null counter
    # leaves nothing measured, and a null tolerance leaves a budget equal to
    # the recorded count.
    if counter is None:
        print('the journey budget names no counter yet, so no count is '
              'compared')
    elif document.get('tolerance_pct') is None:
        print(f'the journey budget names {counter} but no tolerance yet, so '
              'counts are compared against the recorded count itself, with '
              'zero headroom')
    missing = unrecorded(document, names)
    if missing:
        print(f'unrecorded, reported and passing: {", ".join(missing)}')
    gone = stale(document, names)
    if gone:
        print('recorded but the journey set no longer has them: '
              f'{", ".join(gone)}')
