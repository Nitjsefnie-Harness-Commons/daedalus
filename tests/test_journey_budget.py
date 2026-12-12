#!/usr/bin/env python3
"""Contracts for the journey budget's recorded document and its schema."""
import io
import contextlib
import subprocess
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _journey_contract  # noqa: E402
from _journey_contract import (  # noqa: E402
    ARTIFACT,
    ROOT,
    _report_file,
    budget_document,
    journeys,
    line_endings,
    measured_report,
    IDENTITY,
    recorded_document,
    recorded_maps,
)


def test_the_committed_artefact_is_the_canonical_rendering(tmp):
    del tmp
    policy = _journey_contract.policy()
    document = policy.load(ARTIFACT)
    canonical = policy.render(document)
    committed = line_endings(ARTIFACT.read_bytes())
    assert canonical == committed, (
        'the committed artefact is not what render() writes for it, so the '
        'file is hand-edited or out of date')
    # Controls so the line-ending folding cannot make the comparison vacuous.
    assert line_endings(canonical.replace(b'\n', b'\r\n')) == canonical
    assert line_endings(committed.replace(b'"mcp-exec"', b'"mcp-exec "')) \
        != canonical


def test_the_artefact_names_exactly_the_journeys_that_exist(tmp):
    del tmp
    policy = _journey_contract.policy()
    document = policy.load(ARTIFACT)
    names = journeys().NAMES
    assert sorted(document['journeys']) == sorted(names), (
        'the budget and the journey set disagree: '
        f'{sorted(document["journeys"])} against {sorted(names)}')
    assert policy.stale(document, names) == []
    # Recorded whole or not at all: a journey with no count beside counted ones
    # is a false green, since the gate never compares it.
    missing = policy.unrecorded(document, names)
    if missing:
        assert len(missing) == len(names), (
            f'the budget is half recorded — {len(names) - len(missing)} of '
            f'{len(names)} journeys carry a count and these carry none, so '
            f'the gate never compares them: {missing}')
    else:
        unmeasured = [name for name in names
                      if not isinstance(document['journeys'][name], int)
                      or isinstance(document['journeys'][name], bool)
                      or document['journeys'][name] <= 0]
        assert not unmeasured, (
            f'a recorded count is not a positive integer: {unmeasured}')


def test_the_artefact_is_its_own_file_and_a_tracked_one(tmp):
    del tmp
    policy = _journey_contract.policy()
    assert policy.ARTIFACT == ARTIFACT, policy.ARTIFACT
    listed = subprocess.run(
        ['git', '-C', str(ROOT), 'ls-files', '--error-unmatch',
         '.github/journey-budget.json'],
        capture_output=True, text=True, check=False)
    assert listed.returncode == 0, (
        'the artefact is not tracked, so a deny-by-default ignore file is '
        f'holding it out: {listed.stderr.strip()}')
    shared = json.loads(
        (ROOT / '.github' / 'ci-thresholds.json').read_text(encoding='utf-8'))
    assert not [key for key in shared if 'journey' in key], (
        'a journey baseline reached the closed thresholds document, whose '
        'normalise() refuses any field it does not own')


def test_the_contributing_row_names_the_counter_the_artefact_records(tmp):
    # The documented window is callgrind's alone: perf counts the child from
    # `exec`, and a runner granting `CAP_PERFMON` would make `_selected` prefer
    # perf.
    del tmp
    policy = _journey_contract.policy()
    recorded = policy.load(ARTIFACT)['counter']
    row = next(line for line in
               (ROOT / 'CONTRIBUTING.md').read_text(
                   encoding='utf-8').splitlines()
               if line.startswith('| `tests` (`journey-budget` check)'))
    assert recorded in row, (
        f'the row documents the counted window without naming the counter '
        f'the artefact records ({recorded}): {row}')
    assert 'Under `valgrind-callgrind`' in row, (
        'the counted window is callgrind\'s alone, so the row has to say so '
        f'rather than state it unconditionally: {row}')
    assert 'different quantity' in row, (
        'a runner counting with perf measures the whole child from `exec`, '
        f'and the row has to say that is a different quantity: {row}')


def test_the_artefact_records_the_threads_each_journey_excludes(tmp):
    # Every wrong shape is refused rather than coerced.
    del tmp
    policy = _journey_contract.policy()
    document = budget_document()
    good = {'command-round-trip': ['front-end-import', 'uvicorn-serve'],
            'dashboard-fanout': ['front-end-import', 'uvicorn-serve'],
            'mcp-exec': ['front-end-import']}
    document['excluded_threads'] = good
    assert policy._validated(document) is document
    for bad in ([], 'front-end-import', {'mcp-exec': []},
                {'mcp-exec': ['no-such-thread']},
                {'mcp-exec': ['front-end-import', 'front-end-import']},
                {'no-such-journey': ['front-end-import']}):
        document = budget_document()
        document['excluded_threads'] = bad
        try:
            policy._validated(document)
        except ValueError:
            continue
        raise AssertionError(f'the schema accepted excluded_threads {bad!r}')


def test_a_count_measured_over_different_threads_is_not_compared(tmp):
    # Counts that differ only in the dropped threads are different quantities.
    del tmp
    policy = _journey_contract.policy()
    applied = {'command-round-trip': ['front-end-import', 'uvicorn-serve'],
               'dashboard-fanout': ['front-end-import', 'uvicorn-serve'],
               'mcp-exec': ['front-end-import']}
    assert policy.exclusion_diff(applied, applied) == {}
    assert policy.exclusion_diff(applied, None) != {}
    # Order is not meaning: the same roles in another order are the same gate.
    reversed_roles = {name: list(reversed(roles))
                      for name, roles in applied.items()}
    assert policy.exclusion_diff(applied, reversed_roles) == {}
    moved = dict(applied, **{'mcp-exec': ['front-end-import',
                                          'uvicorn-serve']})
    differs = policy.exclusion_diff(applied, moved)
    assert set(differs) == {'mcp-exec'}, differs
    assert differs['mcp-exec'][0] == ['front-end-import']


def test_the_artefact_schema_is_closed(tmp):
    del tmp
    policy = _journey_contract.policy()
    # 'wall-clock' is not defended and 'syscalls' is measured but never gated.
    for over in ({'unknown': 1}, {'counter': 'wall-clock'},
                 {'counter': 'syscalls'},
                 {'tolerance_pct': -1}, {'journeys': []},
                 {'schema_version': 2},
                 {'journeys': {'command-round-trip': -5}},
                 {'journeys': {'command-round-trip': 'many'}}):
        document = budget_document()
        document.update(over)
        try:
            policy._validated(document)
        except ValueError:
            continue
        raise AssertionError(f'the schema accepted {sorted(over)}')


def test_the_artefact_carries_the_toolchain_a_count_depends_on(tmp):
    del tmp
    policy = _journey_contract.policy()
    document = policy.load(ARTIFACT)
    recorded = document['toolchain']
    assert sorted(recorded) == sorted(policy.journey_counters
                                      .TOOLCHAIN_FIELDS), recorded
    present = {field: seen for field, seen in recorded.items() if seen}
    if present:
        # A null field beside recorded ones would read as a match.
        assert sorted(present) == sorted(recorded), (
            'the identity is half recorded, and a null field beside recorded '
            'ones reads as a match on every value: '
            f'{sorted(set(recorded) - set(present))}')
        for field, seen in sorted(present.items()):
            assert isinstance(seen, str) and seen.strip(), (
                f'the recorded {field} is not a non-empty string, so a '
                f'toolchain that moved on it would read as a match: {seen!r}')
    for over in ({'toolchain': []}, {'toolchain': {'cpython': '3.13'}},
                 {'toolchain': {'python': 31315}},
                 {'toolchain': {'python': '', 'valgrind_version': 'v',
                                'runner_image': 'i'}}):
        bad = budget_document()
        bad.update(over)
        try:
            policy._validated(bad)
        except ValueError:
            continue
        raise AssertionError(f'the schema accepted {over}')


def test_the_signatures_a_count_was_classified_under_are_recorded(tmp):
    # Pinned to the derivation for the recorded toolchain's python: a leg whose
    # interpreter spells the other prefix takes the toolchain-moved path.
    policy = _journey_contract.policy()
    threads = _journey_contract.threads()
    document = recorded_document()
    assert document['thread_signatures'] == threads.signatures_for(
        document['toolchain']['python']), document['thread_signatures']
    # Only the artefact can differ from the module's own table, so a stale
    # symbol there is what a table change looks like to the gate.
    document['thread_signatures'] = {
        threads.IMPORT: ['some_other_symbol']}
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(document))
    spoken = io.StringIO()
    with contextlib.redirect_stdout(spoken):
        code = policy.main([
            'check', '--artifact', str(artifact),
            '--measurements', str(_report_file(tmp, {}, recorded_maps()))])
    assert code == 0, spoken.getvalue()
    said = spoken.getvalue()
    assert 'thread signatures changed' in said, said
    assert (f"{threads.IMPORT}: recorded ['some_other_symbol'], measured "
            f"{threads.signatures_for(IDENTITY['python'])[threads.IMPORT]}"
            in said), said


def test_every_shape_the_schema_refuses_is_still_refused(tmp):
    # Each row names the exact refusal, so a loosened validator fails here.
    policy = _journey_contract.policy()
    for document, fragment in _journey_contract.artifact_shapes():
        try:
            policy._validated(document)
        except ValueError as error:
            assert fragment in str(error), (fragment, error)
            continue
        raise AssertionError(f'the schema accepted {document!r}')
    for path, fragment in _journey_contract.unreadable_artifacts(tmp):
        try:
            policy.load(path)
        except ValueError as error:
            assert fragment in str(error), (path, error)
            continue
        raise AssertionError(f'load accepted {path.name}')


def test_a_budget_that_names_no_counter_says_no_count_was_compared(tmp):
    # Every journey is unmeasured, which refuses; only the missing-counter line
    # prints, never the missing-tolerance one.
    policy = _journey_contract.policy()
    names = journeys().NAMES
    document = recorded_document()
    document['counter'] = None
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(document))
    assert policy.load(artifact)['counter'] is None, (
        'the rendering did not carry a null counter, so this control would '
        'be measuring a document the artefact cannot hold')
    measurements = Path(tmp) / 'counts.json'
    measurements.write_text(json.dumps(measured_report(
        {name: 1000 for name in names})), encoding='utf-8')
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(measurements)])
    assert code == 1, 'a budget naming no counter measured nothing'
    said = out.getvalue()
    assert 'the journey budget names no counter yet, so no count is ' \
           'compared' in said, said
    assert 'no tolerance yet' not in said, (
        f'a missing counter was reported as a missing tolerance too: {said}')
    refused = err.getvalue()
    assert 'unmeasured:' in refused, refused
    assert policy.UNMEASURED_REMEDY in refused, (
        'the refusal for a budget that measured nothing named no remedy: '
        f'{refused}')


def test_a_budget_with_no_tolerance_compares_against_the_recorded_count(tmp):
    # With no tolerance the budget is the recorded count itself.
    policy = _journey_contract.policy()
    names = journeys().NAMES
    document = recorded_document()
    document['tolerance_pct'] = None
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(document))
    assert policy.load(artifact)['tolerance_pct'] is None, (
        'the rendering did not carry a null tolerance, so this control '
        'would be measuring a document the artefact cannot hold')
    for measured, expected in (
            ({name: 1000 for name in names}, 0),
            (dict({name: 1000 for name in names}, **{names[0]: 1001}), 1)):
        measurements = Path(tmp) / f'at-{measured[names[0]]}.json'
        measurements.write_text(json.dumps(measured_report(measured)),
                                encoding='utf-8')
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = policy.main(['check', '--artifact', str(artifact),
                                '--measurements', str(measurements)])
        assert code == expected, (measured[names[0]], out.getvalue())
        said = out.getvalue()
        assert ('the journey budget names perf-instructions but no tolerance '
                'yet' in said), said
        assert 'zero headroom' in said, said
        assert 'names no counter yet' not in said, (
            f'a missing tolerance was reported as a missing counter too: '
            f'{said}')
        if not expected:
            continue
        refused = err.getvalue()
        assert 'over:' in refused, refused
        assert '1001' in refused and '1000.0' in refused, (
            'the refusal must name the measured count and the zero-headroom '
            f'budget it was measured against: {refused}')


def test_a_journey_may_be_held_to_a_tolerance_of_its_own(tmp):
    # Driven through the command, not `budget_of`: a field the gate never reads
    # would pass a `budget_of` check.
    policy = _journey_contract.policy()
    names = journeys().NAMES
    own, defaulted = names[0], names[1]
    # Eighths, so the boundary `1000 * (1 + pct/100)` is exact in a float.
    for tolerance, bound in ((25.0, 1250), (0, 1000)):
        document = recorded_document(
            tolerance_pct=12.5, tolerances={own: tolerance})
        artifact = Path(tmp) / 'journey-budget.json'
        artifact.write_bytes(policy.render(document))
        carried = policy.load(artifact)
        assert carried['tolerances'] == {own: tolerance}, (
            'the rendering did not carry the per-journey tolerance, so this '
            f'control would be measuring a document the artefact cannot '
            f'hold: '
            f'{carried.get("tolerances")}')
        assert policy.tolerance_of(carried, own) == tolerance, carried
        assert policy.tolerance_of(carried, defaulted) == 12.5, carried
        assert policy.budget_of(carried, own) == bound, carried
        assert policy.budget_of(carried, defaulted) == 1125.0, carried
        for name, inside, outside in ((own, bound, bound + 1),
                                      (defaulted, 1125, 1126)):
            for measured, expected in ((inside, 0), (outside, 1)):
                counts = {journey: 1 for journey in names}
                counts[name] = measured
                report = Path(tmp) / f'{name}-{measured}.json'
                report.write_text(json.dumps(measured_report(counts)),
                                  encoding='utf-8')
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), \
                        contextlib.redirect_stderr(err):
                    code = policy.main(['check', '--artifact', str(artifact),
                                        '--measurements', str(report)])
                assert code == expected, (
                    f'{name} at {measured} against a tolerance of '
                    f'{policy.tolerance_of(carried, name)}%: {out.getvalue()} '
                    f'{err.getvalue()}')


def test_a_journey_the_budget_does_not_hold_is_compared_against_nothing(tmp):
    # A null count is reported as unrecorded and never compared, even against a
    # measured count far above the default tolerance.
    policy = _journey_contract.policy()
    names = journeys().NAMES
    dropped = names[0]
    document = recorded_document()
    document['journeys'][dropped] = None
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(document))
    assert policy.unrecorded(policy.load(artifact), names) == [dropped], (
        'the rendering did not carry the null count, so this control would '
        'be measuring a document the artefact cannot hold')
    # Far over any tolerance, so a compared null would fail unmistakably.
    counts = {name: 1000 for name in names if name != dropped}
    counts[dropped] = 10 ** 9
    report = Path(tmp) / 'counts.json'
    report.write_text(json.dumps(measured_report(counts)), encoding='utf-8')
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(report)])
    assert code == 0, (
        f'a journey the budget does not hold was compared anyway: '
        f'{out.getvalue()} {err.getvalue()}')
    said = out.getvalue()
    assert f'unrecorded, reported and passing: {dropped}' in said, said
    refused = err.getvalue()
    assert 'over:' not in refused and 'unmeasured:' not in refused, (
        f'a journey recorded at null was compared against something: '
        f'{refused}')


def test_a_recorded_journey_the_set_no_longer_has_is_reported(tmp):
    # The next tighten drops the stale count; until then the report names it.
    policy = _journey_contract.policy()
    names = journeys().NAMES
    gone = 'a-journey-nobody-runs'
    document = recorded_document()
    document['journeys'][gone] = 5000
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(document))
    assert policy.stale(policy.load(artifact), names) == [gone], (
        'the rendering did not carry the stale journey, so this control '
        'would be measuring a document the artefact cannot hold')
    measurements = Path(tmp) / 'counts.json'
    measurements.write_text(json.dumps(measured_report(
        {name: 1000 for name in names})), encoding='utf-8')
    spoken = io.StringIO()
    with contextlib.redirect_stdout(spoken):
        code = policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(measurements)])
    assert code == 0, spoken.getvalue()
    said = spoken.getvalue()
    assert (f'recorded but the journey set no longer has them: {gone}'
            in said), said
    # A journey that is recorded and measured must not print under either
    # state.
    assert 'unrecorded, reported and passing' not in said, said
