#!/usr/bin/env python3
"""Ratchet the work seven real user journeys cost, in an instruction count.

The mutable policy state is `.github/journey-budget.json`: which counter the
budget is denominated in, how far over it a journey may run, and one
recorded count per journey. It is its own file rather than a member of
`.github/ci-thresholds.json` because that document has a closed schema, and
a new baseline family belongs to a shared owner this file does not edit.
Nothing here raises a recorded number and nothing adds an entry:
`--tighten` only follows a journey down, and only drops one the journey set
no longer has. A run that found a journey over budget tightens nothing at
all, and so does a run where no count was compared at all — a recorded gate
that moved, most often the runner image the toolchain records. Neither is a
regression, so neither is a red: the one thing CI can do to the file is make
it smaller, and a run that made nothing smaller says so rather than failing.

A MEASUREMENT OF FEWER THAN TWO ROUNDS RECORDS NOTHING, and the refusal is
`check`'s: the `Follow the journeys that got cheaper` step runs
`check --tighten` on every push to `main`, and a draw it cannot confirm ends
there. That is why the automatic tighten never fires on `main` — CI measures
with `DAEDALUS_JOURNEY_ROUNDS: "1"`, so a recorded count is
lowered by `rebaseline --measurements <counts>` or not at all. `rebaseline` is
the manual path and consults no round count of its own: a person runs it
deliberately, it overwrites the whole document from their own measurement, and
they judge their own rounds. A green run with no commit is then this, or a
recorded gate that moved — and the step summary says which.

  python3 scripts/ci/journey_budget.py probe
  python3 scripts/ci/journey_budget.py measure --rounds 1 --out counts.json
  python3 scripts/ci/journey_budget.py check --measurements counts.json
  python3 scripts/ci/journey_budget.py check --measurements c.json --tighten
  python3 scripts/ci/journey_budget.py rebaseline --measurements counts.json

A COUNT IS NOT COMPARABLE UNLESS THE JOURNEY STILL IS THE SAME JOURNEY, so
every journey renders what it observed and the harness records the sha256 of
that rendering. Rounds of one measurement must agree on it, and a
disagreement is a refusal naming both shas rather than a re-baseline: the
counts of a journey whose shape moved do not describe the recorded journey.

NOR IS IT COMPARABLE ACROSS A TOOLCHAIN. A deterministic counter is
deterministic only for a fixed binary, and the interpreter's patch build,
libc and valgrind all move without a change to this repository. So
`toolchain` records the identity of everything a count depends on and no
code change controls, and a check on a different toolchain reports that
fact and compares nothing rather than calling it a regression.

A re-baseline RAISES a recorded count, so it stays a reviewed commit and
nothing here writes the artefact on a check. `rebaseline` is the one
command that does, over measurement files a person runs deliberately: it
carries the whole document from the runs it is given, so what lands is the
runs' own numbers rather than a transcription of a table.
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

# Imported by name so a run from the root, from anywhere, or as
# `python3 -m scripts.ci.journey_budget` all work; a relative import
# serves only the last.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import journey_artifact  # noqa: E402  pylint: disable=wrong-import-position
import journey_counters  # noqa: E402  pylint: disable=wrong-import-position
import journey_gates  # noqa: E402  pylint: disable=wrong-import-position
import journey_rebaseline  # noqa: E402  pylint: disable=wrong-import-position
import journey_report  # noqa: E402  pylint: disable=wrong-import-position

ROOT = Path(__file__).resolve().parents[2]
ARTIFACT = ROOT / '.github' / 'journey-budget.json'
JOURNEYS = journey_counters.JOURNEYS
ROUNDS_DEFAULT = journey_counters.ROUNDS_DEFAULT
# `counter` may only name a candidate the counters module gates on; a merely
# reported counter (the syscall secondary signal) is refused by name.
COUNTERS = journey_artifact.COUNTERS

# Two is the smallest number whose disagreement a run can see. In CI run
# 37127310661 rounds one and two of one journey agreed to 27,121
# instructions and round three came in at 51,478,842 against 99,551,275,
# on unchanged code.
ROUNDS_TO_RECORD = 2

# Bound by name because the suites read the document through this module;
# the shape itself lives in `journey_artifact`, off this file's ceiling.
load = journey_artifact.load
render = journey_artifact.render
budget_of = journey_artifact.budget_of
budget_for = journey_artifact.budget_for
tolerance_of = journey_artifact.tolerance_of
exclusion_diff = journey_artifact.exclusion_diff
map_diff = journey_artifact.map_diff
sha_diff = journey_artifact.sha_diff
# pylint: disable-next=protected-access
_validated = journey_artifact._validated  # noqa: SLF001

# Bound here because the suites read a gate's remedy through this module.
# `SIGNATURES_REMEDY` is deliberately absent: its gate prints it from
# `journey_gates`, and nothing else reads it.
OVER_REMEDY = journey_report.OVER_REMEDY
SHAPE_REMEDY = journey_report.SHAPE_REMEDY
UNMEASURED_REMEDY = journey_report.UNMEASURED_REMEDY
UNRESOLVED_REMEDY = journey_report.UNRESOLVED_REMEDY
TOOLCHAIN_REMEDY = journey_report.TOOLCHAIN_REMEDY
SHA_REMEDY = journey_report.SHA_REMEDY
THREADS_REMEDY = journey_report.THREADS_REMEDY
REMEDY_FOR = journey_report.REMEDY_FOR

# What decides lives in `journey_gates`, bound here because the suites read
# the policy through this module.
toolchain_diff = journey_gates.toolchain_diff
unrecorded = journey_gates.unrecorded
stale = journey_gates.stale
refused_of = journey_gates.refused_of
unavailable_reason = journey_gates.unavailable_reason
violations = journey_gates.violations
tightened = journey_gates.tightened
_recorded_gates = journey_gates._recorded_gates  # noqa: SLF001
_recorded_outcome = journey_gates._recorded_outcome  # noqa: SLF001
_report_state = journey_gates._report_state  # noqa: SLF001


def journey_names():
    return journey_counters.journey_names()


def _parser():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)

    # `--root` is per subcommand: a top-level option is only readable before
    # the subcommand name, and a step writing `measure --root .` would fail.
    probe = sub.add_parser(
        'probe', help='report what this runner actually counts')
    probe.add_argument('--summary', action='store_true',
                       help='also write the report to the step summary')

    count = sub.add_parser('measure', help='measure every journey')
    count.add_argument('--root', type=Path, default=ROOT,
                       help='the checkout to measure')
    count.add_argument('--rounds', type=int, default=ROUNDS_DEFAULT)
    count.add_argument('--out', type=Path,
                       help='write the measurements JSON here')

    check = sub.add_parser(
        'check', help='compare against the recorded counts')
    check.add_argument('--root', type=Path, default=ROOT,
                       help='the checkout to measure')
    check.add_argument('--measurements', type=Path,
                       help='a measure --out file; measured here without one')
    check.add_argument('--rounds', type=int, default=ROUNDS_DEFAULT)
    check.add_argument('--tighten', action='store_true',
                       help='follow journeys down instead of reporting')
    check.add_argument('--artifact', type=Path, default=ARTIFACT)
    check.add_argument('--summary', action='store_true')

    rebase = sub.add_parser(
        'rebaseline',
        help='write the artefact from the measurements it is given')
    rebase.add_argument('--measurements', type=Path, required=True,
                        action='append',
                        help='a measure --out file; repeatable, and the '
                             'recorded count is the median across the files')
    rebase.add_argument('--draws', type=Path, action='append', default=[],
                        metavar='FILE',
                        help='a measure --out file whose per-round counts '
                             're-derive the recorded tolerance; repeatable')
    rebase.add_argument('--artifact', type=Path, default=ARTIFACT)
    # Per-journey: restoring a dropped count is a decision about that journey.
    rebase.add_argument('--restore', action='append', default=[],
                        metavar='JOURNEY',
                        help='record a count for a journey the budget holds '
                             'none for; repeatable')
    rebase.add_argument('--drop', action='append', default=[],
                        metavar='JOURNEY',
                        help='write no count for a journey this run cannot '
                             'separate; repeatable')
    return parser


def _measurements(args):
    if args.measurements and Path(args.measurements).is_file():
        with open(args.measurements, encoding='utf-8') as handle:
            return json.load(handle)
    report = journey_counters.measure(args.root, args.rounds)
    if args.measurements:
        Path(args.measurements).write_text(
            json.dumps(report, indent=2, sort_keys=True), encoding='utf-8')
    return report


def main(argv=None):
    args = _parser().parse_args(argv)
    try:
        if args.command == 'probe':
            found = journey_counters.facts()
            print(json.dumps(found, indent=2, sort_keys=True))
            # Written only for a runner that can count nothing.
            if args.summary and found.get('selected') is None:
                journey_counters.write_summary(
                    journey_report.probe_lines(found))
            return 0

        if args.command == 'measure':
            report = journey_counters.measure(args.root, args.rounds)
            payload = json.dumps(report, indent=2, sort_keys=True)
            print(payload)
            if args.out:
                Path(args.out).write_text(payload, encoding='utf-8')
            return 0

        if args.command == 'rebaseline':
            return journey_rebaseline.run(
                args.measurements, args.artifact, remedy=SHAPE_REMEDY,
                restore=args.restore, drop=args.drop, draws=args.draws)

        document = load(args.artifact)
        names = journey_names()
        counter = document.get('counter')
        report = _measurements(args)

        # Reported before any recorded map is compared: there is nothing to
        # compare.
        if report.get('shape_failure'):
            print(f'shape: {report["shape_failure"]}', file=sys.stderr)
            print(SHAPE_REMEDY, file=sys.stderr)
            return 1

        for gate in _recorded_gates(report):
            # Never-recorded first: a diff against nothing would read as a
            # change.
            recorded = gate['recorded'](document)
            if recorded is None:
                return _recorded_outcome(args, document, report, {}, gate)
            differs = gate['differs'](recorded, gate['measured'](report))
            if differs:
                return _recorded_outcome(args, document, report, differs,
                                         gate)

        counts = (journey_counters.counts_of(report, counter)
                  if counter else {})
        found = violations(counts, document, names,
                           journey_gates.refused_of(report, counter))

        if args.tighten:
            # A count from a journey that no longer renders the same is a
            # different journey, not a cheaper one.
            _report_state(document, names, counter, report)
            # A budget the next check cannot accept is not one to write and
            # report success on.
            if found['over']:
                print('a journey is over its budget, so nothing is tightened: '
                      'lowering the journeys that fell would land a smaller '
                      'budget with the rise still in the tree and nothing '
                      'recording it', file=sys.stderr)
                print(OVER_REMEDY, file=sys.stderr)
                return 1
            # A refused journey and an uncounted one have different remedies,
            # so
            # each keeps its own sentence. `unresolved` holds the run's own
            # sentence per journey, so its values are printed, not its keys.
            for kind, because, remedy, named in (
                    ('unresolved',
                     'the run could not resolve', UNRESOLVED_REMEDY,
                     dict.values),
                    ('unmeasured',
                     f'the run counted no journey under '
                     f'{counter or "no counter"} for', UNMEASURED_REMEDY,
                     dict.keys)):
                if not found.get(kind):
                    continue
                refused = ', '.join(sorted(named(found[kind])))
                print(f'{because} {refused}, so nothing is tightened: '
                      'lowering the journeys it did measure would land a '
                      'budget the next check refuses over the ones it could '
                      'not', file=sys.stderr)
                print(remedy, file=sys.stderr)
                return 1
            # Last, so a run that met a rise and took one draw is reported for
            # the rise. Exits 0 because nothing was written: no diff to commit.
            rounds = report.get('rounds')
            if not isinstance(rounds, int) or rounds < ROUNDS_TO_RECORD:
                print('this run measured '
                      f'{journey_report.rounds_reading(rounds)}, and one '
                      f'draw is not a record: nothing was tightened')
                journey_counters.write_summary(
                    journey_report.too_few_rounds_lines(rounds))
                return 0
            recorded = document['journeys']
            updated = tightened(counts, document, names)
            if updated is None:
                print('no journey measured a drop wider than its own '
                      'tolerance')
                return 0
            # Counted before the rebind: afterwards `document['journeys']` is
            # `updated` and the comparison would always find nothing lowered.
            dropped = sum(1 for name, value in updated.items()
                          if recorded.get(name) is not None
                          and value < recorded[name])
            document['journeys'] = updated
            Path(args.artifact).write_bytes(render(document))
            print('tightened the journey budget')
            journey_counters.write_summary([
                f'This run tightened the journey budget on {dropped} '
                f'{"journey" if dropped == 1 else "journeys"}; nothing here '
                'raised a recorded count.'])
            return 0

        _report_state(document, names, counter, report)
        if args.summary:
            journey_counters.write_summary(journey_report.verdict_lines(
                document, counts, found,
                unavailable_reason(report, counter)))
        if not any(found.values()):
            print(f'{len(names)} journeys measured against '
                  f'{counter or "no counter"}; none over budget')
            return 0
        if args.summary:
            # stderr is collapsed by default; the summary is where a reader can
            # act. The order is that of `found`, which the log prints in.
            for kind, detail in found.items():
                if not detail:
                    continue
                if kind == 'over':
                    journey_counters.write_summary(
                        journey_report.rebaseline_lines())
                elif kind in REMEDY_FOR:
                    journey_counters.write_summary([REMEDY_FOR[kind]])
        for kind, detail in found.items():
            if detail:
                print(f'{kind}: {detail}', file=sys.stderr)
                print(REMEDY_FOR[kind], file=sys.stderr)
        return 1
    except (OSError, ValueError, json.JSONDecodeError,
            subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
