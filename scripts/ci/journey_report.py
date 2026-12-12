"""Every line of markdown the journey harness writes to a step summary."""
import os
import sys
from pathlib import Path

# This module's own path insert, so it resolves whichever sibling was imported
# first.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import journey_artifact  # noqa: E402  pylint: disable=wrong-import-position
import journey_counters  # noqa: E402  pylint: disable=wrong-import-position


# `journey_budget.py` binds the remedies back by name. The command is spelled
# out because they are read on stderr, where a `check` run without `--summary`
# has printed nothing else.
REBASELINE_COMMAND = (
    '`python3 scripts/ci/journey_budget.py rebaseline --measurements '
    '<counts.json>` writes the whole artefact from one measurement: the '
    'counts, their shas, the toolchain, the threads excluded and the '
    'signature table that classified them all from that same run, with the '
    'recorded tolerance left where you put it.')
OVER_REMEDY = (
    'A journey over its budget is a regression in what a user waits for: '
    'the recorded count is never raised by hand, and no entry is ever added '
    'by hand. Find what the journey now does that it did not, and make it '
    'not do it; if the journey genuinely costs more now, the measurement '
    'this run took is uploaded as the `journey-counts` artifact and '
    + REBASELINE_COMMAND + ' The commit it leaves is yours to review.')
SHAPE_REMEDY = (
    'Rounds of one measurement disagreed about what the journey looks like, '
    'so their counts are not comparable and none of them is a baseline. The '
    'rendering is in the journeys module; a field that legitimately varies '
    'between runs belongs in its exclusion list, and anything else is a '
    'shape change.')
UNMEASURED_REMEDY = (
    'The budget names a counter this runner produced no count in, so no '
    'journey was compared and a green here would be a run that measured '
    'nothing. Each unmeasured row carries the sentence the counter refused '
    'with, and that sentence is what says which step to look at. If it '
    'names `DAEDALUS_CALLGRIND_BOUNDARY`, the `Build the counted-boundary '
    'helper` step is the one that failed: a counted child refuses rather '
    'than record its own interpreter startup and the compile of its import '
    'closure, and it does so when that variable names no compiled helper. '
    'Otherwise the `Probe the counters` step says what this runner allows: '
    '`instructions:u` needs less kernel access than an unqualified event, '
    'and callgrind is the fallback when perf is refused.')
TOOLCHAIN_REMEDY = (
    'A recorded count is only comparable against a measurement taken on the '
    'toolchain it was recorded on. Re-baseline from a measured run: '
    + REBASELINE_COMMAND + ' It is a reviewed commit, and so is every '
    'other change to the artefact.')
SHA_REMEDY = (
    'A recorded count describes the journey that rendered when it was '
    'recorded, so a journey that renders differently cannot be compared '
    'against it. Re-baseline from a measured run: '
    + REBASELINE_COMMAND + ' It is a reviewed commit, and so is every '
    'other change to the artefact.')
SIGNATURES_REMEDY = (
    'The function names that put a thread in an excluded role are the table '
    'this run classified by, so a run whose signatures differ from the '
    'recorded ones is measuring a different quantity whatever it reads. '
    'Re-baseline from a measured run: '
    + REBASELINE_COMMAND + ' It is a reviewed commit, and so is every '
    'other change to the artefact.')
THREADS_REMEDY = (
    'A recorded count is only comparable against a measurement that '
    'excluded the same threads. Re-baseline from a measured run: '
    + REBASELINE_COMMAND + ' It is a reviewed commit, and so is every '
    'other change to the artefact.')
UNRESOLVED_REMEDY = (
    'A journey the run could not resolve is a journey the budget holds a '
    'count for and this run could not produce one, which is never a pass. '
    'The residual was negative: the journey\'s own work is smaller than the '
    'fixed background every child shares, so the two cannot be told apart '
    'in this measurement. If the journey is representatively sized and still '
    'inseparable, `python3 scripts/ci/journey_budget.py rebaseline '
    '--measurements <counts.json> --drop <journey>` records no count for it, '
    'and the decision is then visible in the artefact rather than in a red '
    'nobody can act from.')
REMEDY_FOR = {'over': OVER_REMEDY, 'unmeasured': UNMEASURED_REMEDY,
              'unresolved': UNRESOLVED_REMEDY}


def probe_lines(found):
    # Booleans are lowercased to match the JSON, not Python's spelling.
    stat = found.get('perf_stat')
    lines = ['### Journey counter probe', '',
             'What this runner actually allows, measured rather than assumed.',
             '',
             f"- python: `{found['python'].splitlines()[0]}`",
             f"- perf_event_paranoid: `{found['perf_event_paranoid']}`",
             f"- perf on PATH: `{found['perf_path']}`"]
    if stat is None:
        lines.append('- `perf stat -e instructions:u -- true`: not run, perf '
                     'is not on PATH')
    else:
        lines.append(f"- `perf stat -e {stat['event']} -- true`: returncode "
                     f"`{stat['returncode']}`, counts: "
                     f"`{str(stat['counts']).lower()}`")
        if stat['stderr']:
            lines += ['', '```', stat['stderr'], '```']
    lines += [f"- valgrind on PATH: `{found['valgrind_path']}`",
              f"- valgrind --version: `{found['valgrind_version']}`",
              f"- strace on PATH: `{found['strace_path']}`",
              f"- counter selected here: `{found['selected']}`", '']
    return lines


def _reason(why):
    # Escapes a cell so it stays one cell of one table. Used for a counter's
    # reason, the journey name, and the toolchain table's cells: the recorded
    # count is bounded by `journey_artifact`, but names and measured-side
    # values are not. `journey_counters` records stderr verbatim, so a newline
    # and a pipe arrive on the failure path this exists to explain.
    # A reason is a sentence or a `{returncode, stderr}` dict; never `str()`
    # it.
    # Backslashes are doubled before pipes are escaped: a renderer consumes
    # `\|` into `|`, so escaping the pipe alone beside a backslash the tool
    # wrote would show something other than what it printed. The doubled run is
    # of even length, so every pipe ends up behind an odd one.
    # `tests/test_journey_report.py` pins four sample rows; the order of the
    # two replaces is claimed, not checked against any renderer.
    if not why:
        return ''
    if isinstance(why, str):
        text = why
    else:
        text = (f'returncode {why.get("returncode")}: '
                f'{why.get("stderr") or ""}')
    return ' '.join(text.split()).replace('\\', '\\\\').replace('|', r'\|')


def verdict_lines(document, counts, found, why=None):
    # The same table on a pass and a fail: a reader judging a red or trusting a
    # green needs the recorded and measured numbers on one line. `why` is the
    # counter's refusal, which says which step to look at; it is carried into
    # the verdict cell of the row it explains.
    over = found['over']
    unmeasured = found['unmeasured']
    unresolved = found.get('unresolved') or {}
    reason = _reason(why)
    lines = ['### Journey budget', '',
             '| journey | count | budget | delta | verdict |',
             '|---|---|---|---|---|']
    for name in sorted(document['journeys']):
        # `journey_artifact` bounds the recorded count, never the name.
        shown = _reason(name)
        # `None` is a journey named but with no count yet; `_validated`
        # admits it and `violations()` and `tightened()` skip it.
        limit = journey_artifact.budget_of(document, name)
        budget = f'{limit:.0f}' if limit is not None else '—'
        measured = counts.get(name)
        if limit is None:
            verdict = 'not recorded yet'
            measured = None
        elif name in unresolved:
            verdict = 'this run could not resolve it'
            # `journey_gates` fills this with the run's refusal, which says
            # which step to look at.
            refused = _reason(unresolved[name])
            if refused:
                verdict = f'{verdict}: {refused}'
            measured = None
        elif name in unmeasured:
            verdict = f'no count for `{unmeasured[name]}`'
            if reason:
                verdict = f'{verdict}: {reason}'
            measured = None
        elif name in over:
            verdict = 'OVER BUDGET'
        else:
            verdict = 'within budget'
        if measured is None:
            lines.append(f'| {shown} | not measured | {budget} | — | '
                         f'{verdict} |')
            continue
        delta = measured - limit
        sign = '+' if delta > 0 else ''
        lines.append(f'| {shown} | {measured} | {budget} | {sign}{delta:.0f} '
                     f'| {verdict} |')
    return lines


def tighten_skipped_lines(subject):
    # A green journey-budget with no commit is this case; without it a reader
    # infers it from the absence of a diff.
    return [f'**The {subject} moved, so no count was compared and nothing '
            f'was tightened.**', '',
            'The recorded baseline was measured against something this run '
            'was not, so no journey was compared and no commit was made. '
            'The `rebaseline` command above re-records the budget from a '
            'measured run; until one is run, every run reports this and '
            'the budget stays as it is.', '']


def rounds_reading(rounds):
    # Absent is not zero rounds, and a float is not a whole number of rounds.
    if rounds is None:
        return 'no round count'
    if isinstance(rounds, int):
        return f'{rounds} round' + ('s' if rounds != 1 else '')
    return repr(rounds)


def too_few_rounds_lines(rounds):
    # Separate from `tighten_skipped_lines`, which says a recorded gate moved;
    # this is about draw count, and the guard also catches an absent, zero or
    # non-integral round count, hence `rounds_reading`.
    return [f'**This run measured {rounds_reading(rounds)}, and one draw is '
            'not a record: nothing was tightened.**', '',
            'A recorded count is a baseline, and one draw of every journey is '
            'an observation: on unchanged code a single draw has been '
            'measured 48% below the median of three draws of the same '
            'journey. Nothing was compared into the budget and no commit was '
            'made. Re-recording is `journey_budget.py rebaseline '
            '--measurements <file>`, over a multi-round measurement somebody '
            'ran.', '']


def rebaseline_lines(run_id=None):
    # The run id is the workflow's own substitution, so the printed command
    # runs as copied.
    run = run_id or os.environ.get('GITHUB_RUN_ID') or '<run-id>'
    return ['A journey is over its budget, so raising the recorded counts is '
            'a decision this repository does not make for you. This run\'s '
            'own measurement is uploaded as `journey-counts`; run this in a '
            'checkout and review the diff it leaves.', '',
            '```bash',
            f'gh run download {run} -n journey-counts -D journey-rebaseline '
            '&& python3 scripts/ci/journey_budget.py rebaseline '
            '--measurements journey-rebaseline/journey-counts.json',
            '```', '']


def toolchain_lines(document, report, changed, remedy,
                    subject='toolchain'):
    counter = document.get('counter')
    counts = (journey_counters.counts_of(report, counter) if counter else {})
    if changed:
        # One block serves every `subject`: the table reads the same.
        lines = ['### Journey budget', '',
                 f'**{subject} changed, re-baseline.**', '',
                 'No count was compared. The recorded counts were taken on '
                 'a different '
                 f'{subject}, so comparing them against this run\'s numbers '
                 f'would measure the {subject} rather than the code. The '
                 'step succeeds because the tree did not regress, not '
                 'because anything was within budget.', '',
                 '| field | recorded | measured |', '|---|---|---|']
        # `now` is read by `journey_budget.py` with `json.load` and no
        # validation, and `field` is a journey name unless the subject is the
        # toolchain, so every cell is escaped. Plain cells, not code spans: a
        # renderer consumes `\|` outside a span but not inside, so a value
        # shown
        # verbatim would read doubled between backticks.
        for field, (was, now) in sorted(changed.items()):
            lines.append(f'| {_reason(field)} | {_reason(str(was))} | '
                         f'{_reason(str(now))} |')
    else:
        lines = ['### Journey budget', '',
                 f'**the journey budget records no {subject} yet.**', '',
                 f'No count was compared. There is no recorded {subject} to '
                 'say this run still matches, so the measurement is '
                 'reported and nothing is compared until a re-baseline '
                 'records one.']
    lines += ['', 'What would have been compared:', '',
              '| journey | recorded | measured |', '|---|---|---|']
    for name in journey_counters.journey_names():
        lines.append(f"| {name} | {document['journeys'].get(name)} | "
                     f"{counts.get(name)} |")
    lines += ['', remedy, '']
    return lines
