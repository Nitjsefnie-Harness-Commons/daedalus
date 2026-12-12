#!/usr/bin/env python3
"""What a journey run says: the prose of every verdict and remedy."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _journey_contract  # noqa: E402
from _yamlsteps import complete_job_mapping  # noqa: E402
from _journey_contract import (  # noqa: E402
    IDENTITY,
    ROOT,
    budget_document,
    counter_facts,
    journeys,
    measurements_file,
    probe,
)


def test_every_summary_block_renders_and_names_its_remedy(tmp):
    summaries = _journey_contract.summaries()
    gate = _journey_contract.policy()
    document = budget_document(toolchain=dict(IDENTITY))
    measurement = json.loads(measurements_file(
        Path(tmp) / 'counts.json', document).read_text('utf-8'))
    for lines in (summaries.probe_lines(probe()),
                  summaries.verdict_lines(
                      document, {'command-round-trip': 4000,
                                 'dashboard-fanout': 4000,
                                 'mcp-exec': 4000},
                      {'over': {'mcp-exec': (12000, 1100.0)},
                       'unmeasured': {}}),
                  summaries.verdict_lines(
                      document, {'mcp-exec': 4000},
                      {'over': {},
                       'unmeasured': {'mcp-exec': 'perf-instructions'}}),
                  summaries.rebaseline_lines(12345),
                  summaries.toolchain_lines(document, measurement, {},
                                            gate.TOOLCHAIN_REMEDY),
                  summaries.toolchain_lines(document, measurement,
                                            {'python': ('a', 'b')},
                                            gate.TOOLCHAIN_REMEDY),
                  summaries.toolchain_lines(document, measurement, {},
                                            gate.THREADS_REMEDY,
                                            subject='excluded threads'),
                  summaries.too_few_rounds_lines(1)):
        assert lines, 'a block that renders to nothing is a block nobody reads'
        assert any(line.strip() for line in lines)
    # A threads change must not read as a toolchain change, or the reader is
    # sent to the wrong remedy.
    moved = summaries.toolchain_lines(
        document, measurement, {'mcp-exec': (['front-end-import'], [])},
        gate.THREADS_REMEDY, subject='excluded threads')
    assert 'excluded threads changed, re-baseline' in moved[2], moved[2]
    assert 'toolchain' not in moved[2], moved[2]


def test_the_probe_row_says_whether_perf_ran_and_why_it_did_not(tmp):
    del tmp
    # `perf_stat` is absent when perf is not on PATH and carries stderr when
    # perf ran and refused to count. Without perf there is no fenced block;
    # with it the block carries the refusal, since perf's returncode is not
    # evidence.
    summaries = _journey_contract.summaries()
    absent = summaries.probe_lines(dict(probe(), perf_stat=None))
    joined = '\n'.join(absent)
    assert ('- `perf stat -e instructions:u -- true`: not run, perf is not on '
            'PATH') in joined, joined
    assert '```' not in joined, (
        'a runner with no perf at all fenced a block for it, so the summary '
        f'carries an output nothing produced: {joined}')
    refused = summaries.probe_lines(counter_facts())
    said = '\n'.join(refused)
    assert 'returncode `0`' in said, said
    assert '\n```\nnot permitted\n```' in said, (
        "perf's own stderr is what says it was refused, and the summary "
        f'drops it: {said}')
    assert '```\nnot permitted' not in '\n'.join(absent), absent


def test_the_verdict_table_pins_every_row_it_renders(tmp):
    del tmp
    # A row reading "within budget" over a count above its budget is a
    # contradiction nothing else in the tree notices: the log and the
    # artifact are both right.
    summaries = _journey_contract.summaries()
    names = journeys().NAMES
    # Recorded at 1000 with a 10% tolerance, so every budget is 1100.
    document = budget_document()
    counts = {names[0]: 1200, names[1]: 900}
    found = {'over': {names[0]: (1200, 1100.0)},
             'unmeasured': {names[2]: 'perf-instructions'}}
    rows = {line.split('|')[1].strip(): line
            for line in summaries.verdict_lines(document, counts, found)
            if line.startswith('|') and not line.startswith('|---')}
    assert sorted(rows) == sorted([*names, 'journey']), sorted(rows)
    assert rows[names[0]] == (
        f'| {names[0]} | 1200 | 1100 | +100 | OVER BUDGET |'), rows[names[0]]
    assert rows[names[1]] == (
        f'| {names[1]} | 900 | 1100 | -200 | within budget |'), rows[names[1]]
    assert rows[names[2]] == (
        f'| {names[2]} | not measured | 1100 | — | no count for '
        '`perf-instructions` |'), rows[names[2]]
    # With the counter's own reason threaded in.
    rows = {line.split('|')[1].strip(): line
            for line in summaries.verdict_lines(
                document, counts, found, 'the probe did not find it usable')
            if line.startswith('|') and not line.startswith('|---')}
    assert rows[names[2]] == (
        f'| {names[2]} | not measured | 1100 | — | no count for '
        '`perf-instructions`: the probe did not find it usable |'), (
            rows[names[2]])


def test_the_table_and_the_gate_are_held_to_the_same_number(tmp):
    del tmp
    # A second copy of the budget arithmetic in `journey_report.py` is a drift
    # nothing else sees, so the cell is compared with the gate's number, the
    # gate is driven to both sides of it, and the module is read for a
    # tolerance of its own.
    summaries = _journey_contract.summaries()
    policy = _journey_contract.policy()
    names = journeys().NAMES
    own, defaulted = names[0], names[1]
    document = budget_document(tolerance_pct=10, tolerances={own: 40})
    counts = {name: 0 for name in names}
    counts[own] = 1400
    counts[defaulted] = 1100
    found = policy.violations(counts, document, names)
    assert not any(found.values()), found
    rows = {line.split('|')[1].strip(): line
            for line in summaries.verdict_lines(document, counts, found)
            if line.startswith('|') and not line.startswith('|---')}
    assert rows[own] == f'| {own} | 1400 | 1400 | 0 | within budget |', (
        rows[own])
    assert rows[defaulted] == (
        f'| {defaulted} | 1100 | 1100 | 0 | within budget |'), (
            rows[defaulted])
    for name in (own, defaulted):
        limit = policy.budget_of(document, name)
        assert f'| {limit:.0f} |' in rows[name], (name, limit, rows[name])
        # One instruction either side of the printed limit: the gate must
        # agree with the table at both ends.
        for measured, expected in ((limit, False), (limit + 1, True)):
            over = policy.violations(dict(counts, **{name: measured}),
                                     document, names)['over']
            assert (name in over) is expected, (name, measured, over)

    source = (Path(_journey_contract.ROOT) / 'scripts' / 'ci'
              / 'journey_report.py').read_text(encoding='utf-8')
    # Field names, not the word: remedy prose mentions the tolerance without
    # reading it.
    named = [line for line in source.splitlines()
             if 'tolerance_pct' in line or 'tolerances' in line]
    assert not named, (
        'journey_report.py reads a tolerance of its own rather than the one '
        f'the gate compares against: {named}')


def test_the_table_never_reads_a_refused_journey_as_within_budget(tmp):
    del tmp
    # A refused journey is in neither `budget_of`'s answer nor `unmeasured`,
    # so it once fell through to "within budget": the false green the check
    # refuses, arriving through the report layer.
    summaries = _journey_contract.summaries()
    names = journeys().NAMES
    refused = names[0]
    document = budget_document()
    counts = {name: 1000 for name in names}
    del counts[refused]
    refusal = 'the journey measured [2000] net [-9000]'
    found = {'over': {}, 'unmeasured': {},
             'unresolved': {refused: refusal}}
    lines = summaries.verdict_lines(document, counts, found)
    row = next(line for line in lines
               if line.startswith(f'| {refused} '))
    assert 'within budget' not in row, (
        f'the table calls a journey within budget that this run refused to '
        f'measure: {row}')
    assert 'OVER BUDGET' not in row, row
    assert 'no count for' not in row, row
    assert 'could not resolve' in row, row
    # A journey recorded at null must not read as within budget either.
    dropped = budget_document()
    dropped['journeys'] = dict(document['journeys'], **{refused: None})
    row = next(line for line in summaries.verdict_lines(
        dropped, counts,
        {'over': {}, 'unmeasured': {}, 'unresolved': {}})
        if line.startswith(f'| {refused} '))
    assert 'within budget' not in row, row


def test_the_unmeasured_row_carries_the_reason_the_counter_gave(tmp):
    del tmp
    # The counter's reason must reach the row, since nobody reads the uploaded
    # `journey-counts.json`. The remedy's step name is cross-checked against
    # the job so a rename in one place is red.
    summaries = _journey_contract.summaries()
    gate = _journey_contract.policy()
    names = journeys().NAMES
    document = budget_document()
    counts = {name: 1000 for name in names}
    unmeasured = names[0]
    del counts[unmeasured]
    refusal = ('DAEDALUS_CALLGRIND_BOUNDARY names no compiled boundary '
               'helper, so a counted child would keep its interpreter '
               'startup in the recorded count')
    row = next(line for line in summaries.verdict_lines(
        document, counts,
        {'over': {}, 'unmeasured': {unmeasured: 'valgrind-callgrind'}},
        refusal)
        if line.startswith(f'| {unmeasured} '))
    assert 'valgrind-callgrind' in row, row
    assert refusal in row, (
        f'the counter named no reason on the row a reader meets: {row}')
    # A tool that would not run carries a returncode and stderr.
    tool = {'returncode': 255, 'stderr': 'perf: no permission'}
    row = next(line for line in summaries.verdict_lines(
        document, counts,
        {'over': {}, 'unmeasured': {unmeasured: 'perf-instructions'}}, tool)
        if line.startswith(f'| {unmeasured} '))
    assert 'returncode 255' in row and 'perf: no permission' in row, row
    # The tool's stderr verbatim, as `journey_counters` records it. The
    # wording is invented; the shape is a newline, a bare pipe, a backslash
    # abutting one pipe and two backslashes abutting another. A renderer
    # consumes the escape, so an unescaped pipe spends the cell and a
    # backslash the tool wrote is not carried back.
    noisy = {'returncode': 1, 'stderr': 'warn \\| and \\\\| too | here\nend'}
    row = next(line for line in summaries.verdict_lines(
        document, counts,
        {'over': {}, 'unmeasured': {unmeasured: 'perf-instructions'}}, noisy)
        if line.startswith(f'| {unmeasured} '))
    # The whole row as a literal: counting pipes cannot tell the corrupt
    # rendering from the right one except where the reason carries a
    # backslash. A table that grows a column means restating it.
    assert row == (
        r'| command-round-trip | not measured | 1100 | — | no count for '
        r'`perf-instructions`: returncode 1: warn \\\| and '
        r'\\\\\| too \| here end |'), row

    # `journey_artifact` bounds a journey's count but not its name, so a name
    # with a pipe reaches the table; as the first cell, an unescaped pipe
    # moves the count, delta and verdict out of their columns.
    piped = 'dashboard | fanout'
    piped_document = budget_document()
    piped_document['journeys'] = {piped: 1000}
    lines = summaries.verdict_lines(
        piped_document, {piped: 900}, {'over': {}, 'unmeasured': {}})
    # Anchored on the separator so the selection survives a new column.
    separator = next(line for line in lines if line.startswith('|---'))
    rows = lines[lines.index(separator) + 1:]
    assert rows == [
        r'| dashboard \| fanout | 900 | 1100 | -200 | within budget |'], rows

    # All three cells are supplied by the measurement and unvalidated (field
    # names come from `sha_diff`), so one whole-row literal covers each escape.
    moved = summaries.toolchain_lines(
        budget_document(counter=None), {},
        {'journey | shas': ('\\old', ['new | pipe'])},
        gate.TOOLCHAIN_REMEDY, subject='journey shas')
    separator = next(line for line in moved if line.startswith('|---'))
    row = moved[moved.index(separator) + 1]
    assert row == (
        r'| journey \| shas | \\old | '
        r"['new \| pipe'] |"), row

    remedy = gate.UNMEASURED_REMEDY
    assert 'DAEDALUS_CALLGRIND_BOUNDARY' in remedy, remedy
    step = 'Build the counted-boundary helper'
    assert step in remedy, remedy
    job = complete_job_mapping(
        (ROOT / '.github' / 'workflows' / 'tests.yml').read_text(
            encoding='utf-8'), 'journey-budget')
    assert job is not None, 'the journey-budget job is not in tests.yml'
    declared = {one.get('name') for one in job['steps'] if one.get('name')}
    assert step in declared, (
        'the remedy sends the reader to a step the job does not declare: '
        f'{sorted(declared)}')


def test_an_unresolved_row_carries_the_refusal_the_gate_gave(tmp):
    del tmp
    # A reason with a newline and a pipe but no backslash (the sibling
    # control's shape), so this call site's sanitiser cannot be dropped with
    # the suite green.
    summaries = _journey_contract.summaries()
    names = journeys().NAMES
    unresolved = names[0]
    document = budget_document()
    counts = {name: 1000 for name in names}
    del counts[unresolved]
    refusal = 'the journey measured [2000] net [-9000]\nand it said | perf'
    row = next(line for line in summaries.verdict_lines(
        document, counts,
        {'over': {}, 'unmeasured': {}, 'unresolved': {unresolved: refusal}})
        if line.startswith(f'| {unresolved} '))
    assert row == (
        r'| command-round-trip | not measured | 1100 | — | this run could '
        r'not resolve it: the journey measured [2000] net [-9000] and it '
        r'said \| perf |'), row
