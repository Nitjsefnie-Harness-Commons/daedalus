"""Write the journey budget from the measurements given, whole."""
import json
import sys
from pathlib import Path

# A relative import would only work for `python3 -m scripts.ci.journey_budget`.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import journey_artifact  # noqa: E402  pylint: disable=wrong-import-position
import journey_counters  # noqa: E402  pylint: disable=wrong-import-position
import journey_recording  # noqa: E402  pylint: disable=wrong-import-position
import journey_threads  # noqa: E402  pylint: disable=wrong-import-position


def document_from(reports, recorded, restore=(), drop=(), draws=()):
    # Counts, shas, toolchain and excluded threads come only from `reports`:
    # a check compares all of them or none, so a mix with the replaced
    # document would never match and every later run would refuse it. The
    # tolerance is the one field that stays (a person set it); a journey's own
    # tolerance stays too, narrowed to the journeys carried. A `--draws` pool
    # re-binds a journey it names to the span of its own draws.
    #
    # A journey recorded at `null` that this measurement separates is a change
    # of fact: restoring it needs `--restore`, or it would stay `unrecorded`
    # and passing forever. A name not held at `null` is refused, since an
    # ignored flag and a misspelled one look identical.
    reports = list(reports)
    counter = journey_recording.agreed_counter(reports)
    counts = [journey_counters.counts_of(report, counter)
              for report in reports]
    names = journey_counters.journey_names()
    journeys = {}
    for name in names:
        measured = [seen.get(name) for seen in counts]
        if any(value is None for value in measured):
            # A journey `--drop` names is exempt: a run that cannot separate it
            # has no count, which is what it is dropped for.
            if name not in set(drop):
                raise ValueError(
                    f'the measurement carries no count for {name}, so there '
                    'is nothing to record and a budget without it compares '
                    'nothing')
            journeys[name] = None
            continue
        journeys[name] = journey_recording.recorded_median(measured)
    # Less what `--drop` names: otherwise the refusal below would name a
    # residual of `None` and offer a `--restore` that cannot succeed.
    held = _dropped(recorded, names)
    _restored([name for name in held if name not in set(drop)],
              held, restore, reports, counter)
    _dropped_now(drop, reports, counter)
    shas = {name: journey_recording.agreed_sha(reports, name)
            for name in names}
    toolchain = journey_recording.agreed_toolchain(reports)
    if not journey_artifact.recorded_toolchain({'toolchain': toolchain}):
        raise ValueError(
            'the measurement carries no toolchain identity, and a recorded '
            'count without one compares against nothing')
    exclusions = journey_recording.agreed_exclusions(reports)
    unaccounted = [name for name in names if not exclusions.get(name)]
    if unaccounted:
        raise ValueError(
            'the measurement says which threads it excluded for every '
            f'journey but these: {unaccounted}')
    measured = {'schema_version': journey_artifact.SCHEMA_VERSION,
                'counter': counter,
                'tolerance_pct': recorded.get('tolerance_pct'),
                'tolerances': journey_recording.carried_tolerances(
                    recorded,
                    {name for name, count in journeys.items()
                     if count is not None},
                    draws=draws, counter=counter,
                    toolchain=toolchain, exclusions=exclusions),
                'toolchain': toolchain,
                'excluded_threads': exclusions,
                # `None` rather than absent: a document omitting a schema
                # field is refused, and a null band table drops the field from
                # the rendered document on the next re-baseline.
                'thread_bands': None,
                'thread_signatures': journey_threads.signatures_for(
                    toolchain.get('python')),
                'shas': shas, 'journeys': journeys}
    # pylint: disable-next=protected-access
    return journey_artifact._validated(
        {field: measured[field] for field in journey_artifact.FIELDS})


def _restored(dropped, held, restore, reports, counter):
    # `held` is every journey the artefact records at `null`; `dropped` is
    # those the caller is not already dropping. Each one here is separable and
    # needs a decision. Nothing is written: the counts loop already assigned
    # every name. The residual is named as the evidence the null no longer
    # holds.
    _named_journeys(restore, '--restore')
    _restorable(restore, held)
    for name in dropped:
        if name in set(restore):
            continue
        row = _separating_row(reports, counter, name)
        raise ValueError(
            f'the budget holds no count for {name} and this measurement '
            f'separates it by {row.get("median")} instructions (spread '
            f'{row.get("spread")}), so the recorded null is a decision the '
            f'measurement no longer supports: pass --restore {name} to '
            'record it again')


def _named_journeys(named, flag):
    names = journey_counters.journey_names()
    for name in sorted(set(named)):
        if name not in names:
            raise ValueError(
                f'{flag} names {name}, which no journey is called, so there '
                'is nothing there to act on: a journey set is '
                f'{sorted(names)}')


def _restorable(named, held):
    # `held` must be the artefact's own set, not a subset with names already
    # subtracted. `--drop` has no counterpart: any journey can be dropped.
    unknown = sorted(set(named) - set(held))
    if unknown:
        raise ValueError(
            f'--restore names {unknown[0]}, which the budget already holds a '
            'count for, so there is nothing there to restore')


def _measured_row(report, counter, name):
    entry = (report.get('counters') or {}).get(counter) or {}
    return (entry.get('journeys') or {}).get(name) or {}


def _separating_row(reports, counter, name):
    # Any file's row witnesses the residual equally; the first is used.
    for report in reports:
        row = _measured_row(report, counter, name)
        if row:
            return row
    return {}


def _dropped_now(drop, reports, counter):
    # A `null` is written only when a person names the journey, never as a
    # side effect of re-recording the rest. Refuses a journey any file can
    # separate: a positive residual is the opposite of what a drop is for.
    _named_journeys(drop, '--drop')
    for name in sorted(set(drop)):
        row = _separating_row(reports, counter, name)
        if row:
            raise ValueError(
                f'--drop names {name} and this measurement separates it by '
                f'{row.get("median")} instructions (spread '
                f'{row.get("spread")}), so a journey the run CAN resolve '
                'cannot be dropped: the flag is for one whose own work is '
                'smaller than the background it shares, and this one is not '
                'it')
    # The null is already written by the counts loop, which leaves a dropped
    # journey at `None`; this only decides whether to object.


def _dropped(recorded, names):
    # A recorded null is carried forward, not filled from a number the person
    # who wrote it declined.
    journeys = recorded.get('journeys') or {}
    return [name for name in names
            if name in journeys and journeys[name] is None]


def _paths(value):
    if isinstance(value, (str, Path)):
        return [value]
    return list(value)


def _read_report(source, remedy):
    source = Path(source)
    if not source.is_file():
        print(f'no measurements file to read at {source}', file=sys.stderr)
        return None
    try:
        report = json.loads(source.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        print(str(error), file=sys.stderr)
        return None
    if report.get('shape_failure'):
        print(f'shape: {report["shape_failure"]}', file=sys.stderr)
        if remedy:
            print(remedy, file=sys.stderr)
        return None
    return report


def run(measurements, artifact, remedy=None, restore=(), drop=(), draws=()):
    # Every refusal writes nothing, so a failed re-baseline leaves the budget
    # as it was.
    sources = _paths(measurements)
    pools = _paths(draws)
    reports = []
    for source in sources:
        report = _read_report(source, remedy)
        if report is None:
            return 1
        reports.append(report)
    pool_reports = []
    for source in pools:
        report = _read_report(source, remedy)
        if report is None:
            return 1
        pool_reports.append(report)
    try:
        recorded = journey_artifact.load(artifact)
        document = document_from(reports, recorded,
                                 restore=restore, drop=drop,
                                 draws=pool_reports)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 1
    Path(artifact).write_bytes(journey_artifact.render(document))
    print(f'wrote {len(document["journeys"])} journeys to {artifact} from '
          f'{", ".join(str(path) for path in sources)}, denominated in '
          f'{document["counter"]}')
    # Classified by value, not membership: the mainline re-baseline runs over
    # an artefact already carrying every bound, so a moved value is a
    # derivation. A pool that derives nothing must be visible.
    own = recorded.get('tolerances') or {}
    written = document.get('tolerances') or {}
    derived = {name: value for name, value in written.items()
               if value != own.get(name)}
    carried = sorted(set(written) - set(derived))
    for name, value in sorted(derived.items()):
        print(f'derived the tolerance for {name}: {value}')
    if carried:
        print(f'carried the tolerance for {", ".join(carried)}')
    if pools and not derived:
        print('the pool derived no bound; every tolerance carried')
    # The pull-request body has to carry these for a dropped journey.
    for name, row in sorted(_refused_rows(reports).items()):
        print(f'dropped {name}: {row or "this run could not separate it"}')
    return 0


def _refused_rows(reports):
    # The selected counter is the one the artefact is denominated in; several
    # files are one recording, so the union is what the run refused.
    refused = {}
    for report in reports:
        entry = (report.get('counters') or {}).get(
            report.get('selected_counter'))
        for name, row in ((entry or {}).get('refused') or {}).items():
            refused.setdefault(name, row)
    return refused
