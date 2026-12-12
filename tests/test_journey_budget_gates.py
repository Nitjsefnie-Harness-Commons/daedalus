#!/usr/bin/env python3
"""Contracts for journey comparisons, refusals, reporting and CI setup."""
import io
import contextlib
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
import _journey_contract  # noqa: E402
from _wfgraph import _tests_yml  # noqa: E402
from _yamlsteps import complete_job_mapping  # noqa: E402
from _journey_contract import (  # noqa: E402
    ARTIFACT,
    IDENTITY,
    PER_RUN,
    ROOT,
    _report_file,
    budget_document,
    fixture_shas,
    journeys,
    measured_report,
    measurements_file,
    recorded_document,
    recorded_maps,
    summary_file,
)


# A fixed recorded toolchain, so tests never depend on the runner's own.
RECORDED = {'python': '3.15.1 (main, Oct 21 2026, 14:53:25) [GCC 13.3.0]',
            'valgrind_version': 'valgrind-3.22.0',
            'runner_image': 'ubuntu24 20261023.334.3'}


def test_a_toolchain_change_is_not_a_regression_and_says_the_words(tmp):
    policy = _journey_contract.policy()
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(recorded_document()))
    measurements = measurements_file(
        Path(tmp) / 'counts.json', None,
        toolchain=dict(RECORDED, valgrind_version='valgrind-3.25.0'))
    # stdout, not stderr: a report is not a refusal.
    spoken = io.StringIO()
    with contextlib.redirect_stdout(spoken):
        code = policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(measurements)])
    assert code == 0, spoken.getvalue()
    said = spoken.getvalue()
    assert 'toolchain changed, re-baseline' in said, said
    assert 'no count was compared' in said, said
    assert (RECORDED['valgrind_version'] in said
            and 'valgrind-3.25.0' in said), said
    # The table shows each journey's recorded and measured numbers, uncompared.
    report_module = _util.load(ROOT / 'scripts' / 'ci' / 'journey_report.py',
                               'journey_report_contract')
    summary = report_module.toolchain_lines(
        policy.load(artifact), json.loads(measurements.read_text()),
        {'valgrind_version': (RECORDED['valgrind_version'],
         'valgrind-3.25.0')}, policy.TOOLCHAIN_REMEDY)
    joined = '\n'.join(summary)
    assert '**toolchain changed, re-baseline.**' in joined, joined
    assert 'No count was compared.' in joined, joined
    assert 'What would have been compared:' in joined, joined
    assert policy.TOOLCHAIN_REMEDY in joined, joined


def test_an_identical_toolchain_still_refuses_a_count_over_budget(tmp):
    policy = _journey_contract.policy()
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(recorded_document()))
    measurements = measurements_file(Path(tmp) / 'counts.json', None)
    spoken = io.StringIO()
    with contextlib.redirect_stderr(spoken):
        code = policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(measurements)])
    assert code == 1, 'a count over budget passed on a matching toolchain'
    assert policy.OVER_REMEDY in spoken.getvalue(), spoken.getvalue()
    assert policy.toolchain_diff(RECORDED, RECORDED) == {}


def test_a_gate_nothing_was_recorded_for_says_so_in_the_summary(tmp):
    # stderr is collapsed, so the summary must name the unrecorded gate.
    policy = _journey_contract.policy()
    document = recorded_document()
    document.pop('toolchain')
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(document))
    measurements = Path(tmp) / 'counts.json'
    measurements.write_text(json.dumps(measured_report(
        {name: 1000 for name in journeys().NAMES})), encoding='utf-8')
    with summary_file(tmp) as summary:
        with contextlib.redirect_stderr(io.StringIO()):
            code = policy.main(['check', '--artifact', str(artifact),
                                '--measurements', str(measurements),
                                '--summary'])
        said = summary.read_text(encoding='utf-8')
    assert code == 1, 'a gate nothing was recorded for is not a pass'
    assert 'the journey budget records no toolchain yet.' in said, said
    assert 'No count was compared.' in said, said
    assert policy.TOOLCHAIN_REMEDY in said, said
    # Shows the run had counts and declined to compare them.
    assert 'What would have been compared:' in said, said
    assert journeys().NAMES[0] in said, said


def test_a_gate_that_moved_says_so_in_the_summary_of_a_plain_check(tmp):
    # Exit 0, so the summary is the whole account; a plain check is not a
    # tighten and must not say it tightened nothing.
    policy = _journey_contract.policy()
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(recorded_document()))
    before = artifact.read_bytes()
    measurements = Path(tmp) / 'counts.json'
    measurements.write_text(json.dumps(measured_report(
        {name: 1000 for name in journeys().NAMES},
        toolchain=dict(IDENTITY, valgrind_version='valgrind-3.25.0'))),
        encoding='utf-8')
    with summary_file(tmp) as summary:
        with contextlib.redirect_stdout(io.StringIO()):
            code = policy.main(['check', '--artifact', str(artifact),
                                '--measurements', str(measurements),
                                '--summary'])
        said = summary.read_text(encoding='utf-8')
    assert code == 0, 'a recorded gate that moved is not a regression'
    assert artifact.read_bytes() == before, (
        'a run that compared no count wrote the artefact anyway')
    assert '**toolchain changed, re-baseline.**' in said, said
    assert 'No count was compared.' in said, said
    # Plain cells, not code spans: a renderer does not consume the doubled
    # backslash of the pipe escape inside a code span.
    assert (f'| valgrind_version | {RECORDED["valgrind_version"]} | '
            f'valgrind-3.25.0 |' in said), (
        'the summary must carry BOTH values of the field that moved, or a '
        f'reader is told to re-baseline without being told what moved: {said}')
    assert policy.TOOLCHAIN_REMEDY in said, said
    assert 'nothing was tightened' not in said, (
        f'a check that was not a tighten reported one: {said}')


def test_tightening_never_raises_and_never_adds_a_journey(tmp):
    del tmp
    policy = _journey_contract.policy()
    names = journeys().NAMES
    document = budget_document()
    assert policy.tightened(
        {name: 1000 for name in names}, document, names) is None
    assert policy.tightened(
        {name: 1001 for name in names}, document, names) is None
    assert policy.tightened(
        dict({name: 1000 for name in names}, invented=10),
        document, names) is None


def test_tightening_drops_a_journey_the_set_no_longer_has(tmp):
    del tmp
    policy = _journey_contract.policy()
    names = journeys().NAMES
    document = budget_document()
    document['journeys']['a-journey-nobody-runs'] = 5000
    assert policy.tightened(
        {name: 1000 for name in names}, document, names) == {
            name: 1000 for name in names}


def test_a_tighten_writes_nothing_for_a_journey_it_measured_nothing(tmp):
    # Counts come from the tree's own recorded map, so growing the journey set
    # cannot stale this test.
    policy = _journey_contract.policy()
    names = journeys().NAMES
    artifact = Path(tmp) / 'journey-budget.json'
    recorded = recorded_document(journeys=policy.load(ARTIFACT)['journeys'])
    unmeasured, measured = names[0], names[1:]
    kept = recorded['journeys'][unmeasured]
    # A quarter off: a tighten follows only a drop past the fixture's ten
    # percent.
    followed = {name: recorded['journeys'][name] * 3 // 4 for name in measured}
    assert kept not in followed.values(), (
        f'the count {unmeasured} keeps is one a measured journey is followed '
        'down to, so "left alone" and "followed down" are the same value and '
        'this control cannot tell them apart')
    artifact.write_bytes(policy.render(recorded))
    measurements = Path(tmp) / 'counts.json'
    measurements.write_text(json.dumps(measured_report(followed)),
                            encoding='utf-8')
    # Driven through `tightened` directly: the command refuses this
    # measurement before reaching it.
    assert policy.tightened(followed, recorded, names) == dict(
        followed, **{unmeasured: kept}), (
        f'{unmeasured} was measured by nothing and must keep the count it '
        f'was recorded with while every journey beside it was followed '
        f'down: {policy.tightened(followed, recorded, names)}')
    spoken, refused = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(spoken), \
            contextlib.redirect_stderr(refused):
        code = policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(measurements),
                            '--tighten'])
    assert code != 0, (
        'the tighten followed the measured journeys down beside one it could '
        f'not measure, and reported success: {spoken.getvalue()}')
    assert 'tightened the journey budget' not in spoken.getvalue(), (
        spoken.getvalue())
    assert json.loads(artifact.read_text(
        encoding='utf-8'))['journeys'] == recorded['journeys'], (
        'a refused tighten wrote the artefact anyway')


def test_a_tighten_that_lowered_nothing_says_so_and_writes_nothing(tmp):
    # CI commits whatever a tighten wrote, so a no-op must say so and write
    # nothing.
    policy = _journey_contract.policy()
    names = journeys().NAMES
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(recorded_document()))
    before = artifact.read_bytes()
    measurements = Path(tmp) / 'counts.json'
    measurements.write_text(json.dumps(
        measured_report({name: 1000 for name in names})), encoding='utf-8')
    spoken = io.StringIO()
    with contextlib.redirect_stdout(spoken):
        code = policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(measurements),
                            '--tighten'])
    assert code == 0, spoken.getvalue()
    said = spoken.getvalue()
    assert 'no journey measured a drop wider than its own tolerance' in said, (
        said)
    assert 'tightened the journey budget' not in said, (
        f'a run that lowered nothing reported a tightening: {said}')
    assert artifact.read_bytes() == before, (
        'a tighten that lowered nothing still rewrote the artefact')


def test_a_count_over_budget_is_a_violation_carrying_its_remedy(tmp):
    del tmp
    policy = _journey_contract.policy()
    names = journeys().NAMES
    document = budget_document()
    for baseline, counts, kind, expected, remedy, phrase in (
            (1000, {names[0]: 1200}, 'over', {names[0]: (1200, 1100.0)},
             policy.OVER_REMEDY, 'never raised by hand'),
            (1, {name: None for name in names}, 'unmeasured',
             {name: 'perf-instructions' for name in names},
             policy.UNMEASURED_REMEDY, 'measured nothing')):
        clean = {name: baseline for name in names}
        assert not any(policy.violations(clean, document, names).values())
        found = policy.violations(dict(clean, **counts), document, names)
        assert sorted(found) == ['over', 'unmeasured', 'unresolved']
        assert found[kind] == expected, found[kind]
        if kind == 'unmeasured':
            assert not found['over'], found['over']
        assert policy.REMEDY_FOR[kind] == remedy
        assert phrase in policy.REMEDY_FOR[kind]


def test_an_unrecorded_journey_is_reported_and_never_a_violation(tmp):
    del tmp
    policy = _journey_contract.policy()
    names = journeys().NAMES
    document = budget_document(journeys={
        names[0]: 1000, names[1]: None, names[2]: None})
    measured = {names[0]: 1000, names[1]: 10 ** 9, names[2]: 10 ** 9}
    found = policy.violations(measured, document, names)
    assert not found['over'], found
    assert not found['unmeasured'], found
    assert policy.unrecorded(document, names) == sorted(names[1:])


def test_rounds_that_disagree_are_a_refusal_naming_both(tmp):
    # `main` cannot reach this through `violations`: the sha gate refuses
    # first.
    policy = _journey_contract.policy()
    names = journeys().NAMES
    first, second = 'a' * 64, 'b' * 64
    agreed = {name: [first] for name in names}
    differs = {name: [first] for name in names}
    differs[names[0]] = [first, second]
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(recorded_document()))
    spoken = io.StringIO()
    with contextlib.redirect_stdout(spoken):
        code = policy.main([
            'check', '--artifact', str(artifact),
            '--measurements', str(_report_file(
                tmp, {}, dict(recorded_maps(), shas=differs)))])
    assert code == 0, spoken.getvalue()
    said = spoken.getvalue()
    assert f'  {names[0]}: recorded' in said, said
    assert first in said and second in said, said
    # Both sides are round-lists; the recorded artefact's single string
    # compares the same way.
    found_diff = policy.sha_diff(agreed, differs)
    assert list(found_diff) == [names[0]], found_diff
    assert found_diff[names[0]] == ([first], [first, second]), found_diff
    assert policy.sha_diff({name: first for name in names}, differs) == {
        names[0]: (first, [first, second])}


def test_the_check_command_refuses_with_the_remedy_it_promises(tmp):
    policy = _journey_contract.policy()
    names = journeys().NAMES
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(recorded_document()))
    measurements = Path(tmp) / 'counts.json'
    measurements.write_text(json.dumps({
        'rounds': 1, 'python': sys.version, **recorded_maps(),
        'counters': {'perf-instructions': {
            'available': True, 'startup_only': 0,
            'journeys': {names[0]: {'min': 5000, 'max': 5000,
                                    'median': 5000, 'spread': 0,
                                    'raw': 5000}}}}}),
        encoding='utf-8')
    spoken = io.StringIO()
    with contextlib.redirect_stderr(spoken):
        code = policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(measurements)])
    assert code == 1
    said = spoken.getvalue()
    assert 'over:' in said, said
    assert policy.REMEDY_FOR['over'] in said, (
        'the refusal printed a remedy the REMEDY_FOR table does not carry, '
        f'so a reader is told something the table does not promise: {said}')


def test_a_rise_outranks_the_single_round_guard_under_tighten(tmp):
    policy = _journey_contract.policy()
    counts = {name: 500 for name in journeys().NAMES}
    counts[journeys().NAMES[0]] = 2000
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(recorded_document()))
    measurements = Path(tmp) / 'counts.json'
    measurements.write_text(json.dumps(measured_report(counts, rounds=1)))
    spoken = io.StringIO()
    with contextlib.redirect_stderr(spoken):
        code = policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(measurements), '--tighten'])
    assert code != 0 and policy.REMEDY_FOR['over'] in spoken.getvalue(), code


def test_a_shape_failure_refuses_a_tighten_as_firmly_as_a_check(tmp):
    policy = _journey_contract.policy()
    names = journeys().NAMES
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(recorded_document()))
    measurements = Path(tmp) / 'counts.json'
    measurements.write_text(json.dumps({
        'rounds': 1, 'python': sys.version, 'shas': {},
        'shape_failure': 'the mcp-exec journey printed no record',
        'counters': {}}), encoding='utf-8')
    for extra in ([], ['--tighten']):
        spoken = io.StringIO()
        with contextlib.redirect_stderr(spoken):
            code = policy.main(['check', '--artifact', str(artifact),
                                '--measurements', str(measurements)] + extra)
        assert code == 1, extra
        assert policy.SHAPE_REMEDY in spoken.getvalue(), spoken.getvalue()
    # A failed measurement must not be tightened from.
    assert json.loads(artifact.read_text(encoding='utf-8'))['journeys'] == {
        name: 1000 for name in names}


def _decoder_says(source):
    try:
        json.loads(source.read_bytes().decode('utf-8'))
    except (json.JSONDecodeError, UnicodeDecodeError) as error:
        return str(error)
    raise AssertionError(f'{source.name} is readable after all')


def test_an_input_the_run_cannot_read_is_refused_in_its_own_words(tmp):
    policy = _journey_contract.policy()
    absent = Path(tmp) / 'no-such-budget.json'
    spoken = io.StringIO()
    with contextlib.redirect_stderr(spoken):
        code = policy.main(['check', '--artifact', str(absent)])
    assert code == 1, 'a budget that is not there is not a pass'
    said = spoken.getvalue()
    assert 'cannot read the journey budget' in said, said
    # Name, not path: absolute paths use a runner-specific separator.
    assert absent.name in said, said
    assert 'Traceback' not in said, said

    broken = Path(tmp) / 'broken-counts.json'
    broken.write_text('{not json', encoding='utf-8')
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(recorded_document()))
    before = artifact.read_bytes()
    spoken = io.StringIO()
    with contextlib.redirect_stderr(spoken):
        code = policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(broken), '--tighten'])
    assert code == 1, 'a measurement file the decoder rejects is not a pass'
    assert spoken.getvalue().strip() == _decoder_says(broken), (
        "the refusal must be the decoder's own sentence about that file, "
        f'not a generic one: {spoken.getvalue()}')
    assert artifact.read_bytes() == before, (
        'a run that could not read its measurement wrote the artefact anyway')


def test_a_rendered_journey_carries_no_per_run_field(tmp):
    journeys = _journey_contract.journeys()
    rendering = journeys.rendering_of('command-round-trip')
    keys = set(rendering) | set(rendering['frame']) | set(rendering['result'])
    leaked = sorted(keys & set(PER_RUN))
    assert not leaked, (
        f'the rendering carries {leaked}, which is minted per run or per '
        'store, so its sha is not stable across rounds')
    assert rendering['frame']['id'] == journeys.COMMAND_ID, rendering
    assert rendering['result']['result'] == journeys.COMMAND_RESULT, (
        rendering)


def test_a_recorded_exclusion_survives_a_render_and_reload(tmp):
    policy = _journey_contract.policy()
    document = budget_document()
    document['excluded_threads'] = {
        'command-round-trip': ['front-end-import', 'uvicorn-serve'],
        'dashboard-fanout': ['front-end-import', 'uvicorn-serve'],
        'mcp-exec': ['front-end-import']}
    rendered = policy.render(document)
    target = Path(tmp) / 'journey-budget.json'
    target.write_bytes(rendered)
    assert policy.render(policy.load(target)) == rendered
    assert b'"excluded_threads"' in rendered
    # Absent stays absent, so an older artefact is still canonical.
    assert b'"excluded_threads"' not in policy.render(budget_document())


def test_a_journey_that_renders_differently_is_not_compared(tmp):
    policy = _journey_contract.policy()
    names = journeys().NAMES
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(recorded_document()))
    changed = dict(fixture_shas(), **{names[0]: ['f' * 64]})
    missing = {name: seen for name, seen in fixture_shas().items()
               if name != names[0]}
    for report_maps, named in ((changed, names[0]), (missing, names[0])):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = policy.main([
                'check', '--artifact', str(artifact),
                '--measurements', str(_report_file(
                    tmp, {}, dict(recorded_maps(), shas=report_maps)))])
        # A changed value is a report on stdout with exit 0, not a refusal.
        assert code == 0, (report_maps, out.getvalue(), err.getvalue())
        said = out.getvalue()
        assert 'journey shas changed' in said, said
        assert f'  {named}: recorded' in said, said
        assert 'no count was compared' in said, said


def test_nothing_recorded_is_a_refusal_rather_than_a_pass(tmp):
    policy = _journey_contract.policy()
    names = journeys().NAMES
    for field, subject in _journey_contract.never_recorded_gates():
        artifact = Path(tmp) / f'{field}.json'
        document = recorded_document()
        document.pop(field, None)
        artifact.write_bytes(policy.render(document))
        spoken = io.StringIO()
        with contextlib.redirect_stderr(spoken):
            code = policy.main([
                'check', '--artifact', str(artifact),
                '--measurements', str(_report_file(
                    tmp, {}, recorded_maps()))])
        assert code == 1, (field, spoken.getvalue())
        said = spoken.getvalue()
        assert subject in said, (field, said)
        assert f'{subject} not recorded' in said, (field, said)
    del names


def test_valgrind_install_restores_and_replenishes_debs_and_refuses_missing(
        tmp):
    if sys.platform == 'win32':
        _util.skip('the journey-budget install step uses POSIX-only paths '
                   'and sudo; this control is exercised on Linux and macOS')
    job = complete_job_mapping(_tests_yml(), 'journey-budget')
    assert job is not None, 'the journey-budget job is not in tests.yml'
    name = 'Install valgrind, which supplies the instruction counter'
    script = next(step['run'] for step in job['steps']
                  if step.get('name') == name)
    stub = ('sudo() { "$@"; }\n'
            'apt-get() { printf "%s\\n" "$@" >> "$APT_LOG";\n'
            '  if [[ -f "$RUNNER_TEMP/vg-debs/cached.deb" '
            '&& ! -f "$ARCHIVES/cached.deb" ]]; then\n'
            '    echo "archive not seeded at apt install" >&2; return 1;\n'
            '  fi; }\n')
    for state in ('warm', 'cold', 'missing'):
        root = Path(tmp) / state
        cache, archives = root / 'vg-debs', root / 'archives'
        archives.mkdir(parents=True)
        if state != 'cold':
            cache.mkdir()
            (cache / 'cached.deb').write_bytes(b'cached')
        (archives / 'candidate.deb').write_bytes(b'candidate')
        manifest = 'candidate.deb\n'
        if state == 'missing':
            manifest += 'absent.deb\n'
        (root / 'vg-manifest.txt').write_text(manifest, encoding='utf-8')
        log = root / 'apt.log'
        done = subprocess.run(
            [_util.workflow_bash(), '-e', '-c', stub + script.replace(
                '/var/cache/apt/archives/', f'{archives.as_posix()}/')],
            cwd=root, capture_output=True, text=True, timeout=10,
            env=_util.child_coverage('scrub', dict(
                os.environ, RUNNER_TEMP=str(root), APT_LOG=str(log),
                ARCHIVES=str(archives))))
        if state == 'missing':
            assert done.returncode != 0 and 'absent.deb' in done.stderr, done
        else:
            assert done.returncode == 0, done.stderr
        assert log.read_text(encoding='utf-8').splitlines() == [
            '-o', 'Acquire::http::Timeout=30', '-o', 'Acquire::Retries=5',
            'install', '-y', '--no-install-recommends', 'valgrind']
        assert (cache / 'candidate.deb').read_bytes() == b'candidate'
        if state != 'cold':
            assert (archives / 'cached.deb').read_bytes() == b'cached'
