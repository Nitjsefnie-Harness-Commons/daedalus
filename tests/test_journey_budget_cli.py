#!/usr/bin/env python3
"""Contracts for the journey budget's `probe`, `measure` and `check`."""
import contextlib
import io
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _journey_contract  # noqa: E402
from _journey_contract import (  # noqa: E402
    ROOT,
    journeys,
    measured_report,
    summaries,
    planting,
    recorded_document,
    summary_file,
)


def test_the_probe_prints_the_facts_it_measured(tmp):
    del tmp
    policy = _journey_contract.policy()
    found = _journey_contract.probe()
    spoken = io.StringIO()
    with planting(policy.journey_counters, facts=lambda: found):
        with contextlib.redirect_stdout(spoken):
            code = policy.main(['probe'])
    assert code == 0, spoken.getvalue()
    assert json.loads(spoken.getvalue()) == found, (
        'the probe printed something other than the facts it measured: '
        f'{spoken.getvalue()} against {found}')


def test_the_probe_diagnoses_a_runner_that_counted_nothing(tmp):
    # stderr is collapsed in a step, so the summary carries the diagnosis, and
    # only where no counter was selected.
    policy = _journey_contract.policy()
    found = _journey_contract.probe()
    # An explicit null: the renderer reads the field by name.
    blind = dict(found, selected=None)
    with summary_file(tmp, 'blind.md') as summary:
        with planting(policy.journey_counters, facts=lambda: blind):
            with contextlib.redirect_stdout(io.StringIO()):
                code = policy.main(['probe', '--summary'])
        assert code == 0, 'a probe that counted nothing is not a failure'
        said = summary.read_text(encoding='utf-8')
    assert 'Journey counter probe' in said, said
    assert 'What this runner actually allows' in said, said
    # Rows carry the fixture's own values, so the heading alone cannot pass.
    assert f"- perf on PATH: `{found['perf_path']}`" in said, said
    assert f"- valgrind --version: `{found['valgrind_version']}`" in said, said
    assert '- counter selected here: `None`' in said, (
        'the whole point of the block is that nothing was selectable, and '
        f'the summary does not say so: {said}')

    with summary_file(tmp, 'usable.md') as summary:
        with planting(policy.journey_counters, facts=lambda: found):
            with contextlib.redirect_stdout(io.StringIO()):
                assert policy.main(['probe', '--summary']) == 0
        assert not summary.exists(), (
            'the diagnosis of a runner that can count nothing was written '
            f'for one that selected {found["selected"]!r}')


def test_measure_writes_its_report_where_it_was_asked_to(tmp):
    policy = _journey_contract.policy()
    names = journeys().NAMES
    report = measured_report({name: 900 for name in names})
    calls = []

    def _measure(root, rounds):
        calls.append((Path(root), rounds))
        return report

    target = Path(tmp) / 'counts.json'
    spoken = io.StringIO()
    with planting(policy.journey_counters, measure=_measure):
        with contextlib.redirect_stdout(spoken):
            code = policy.main(['measure', '--out', str(target),
                                '--rounds', '2'])
    assert code == 0, spoken.getvalue()
    assert calls == [(ROOT, 2)], (
        'measure was pointed at another checkout, or at another number of '
        f'rounds, than the step configured: {calls}')
    written = target.read_text(encoding='utf-8')
    assert json.loads(written) == report, written
    assert json.loads(spoken.getvalue()) == report, spoken.getvalue()
    assert spoken.getvalue().strip() == written.strip(), (
        'the printed payload and the written file are two different '
        f'reports: {spoken.getvalue()} against {written}')


def test_a_check_with_no_measurement_file_measures_here(tmp):
    # A missing `--measurements` file is an upload that never arrived: measure
    # here and write the report back to that path.
    policy = _journey_contract.policy()
    names = journeys().NAMES
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(recorded_document()))
    report = measured_report({name: 1000 for name in names})
    calls = []

    def _measure(root, rounds):
        calls.append((Path(root), rounds))
        return report

    spoken = io.StringIO()
    with planting(policy.journey_counters, measure=_measure):
        with contextlib.redirect_stdout(spoken):
            code = policy.main(['check', '--artifact', str(artifact),
                                '--rounds', '3'])
    assert code == 0, spoken.getvalue()
    assert calls == [(ROOT, 3)], calls
    said = spoken.getvalue()
    assert (f'{len(names)} journeys measured against perf-instructions; '
            'none over budget' in said), said

    absent = Path(tmp) / 'never-uploaded.json'
    with planting(policy.journey_counters, measure=_measure):
        with contextlib.redirect_stdout(io.StringIO()):
            code = policy.main(['check', '--artifact', str(artifact),
                                '--measurements', str(absent)])
    assert code == 0, 'a measurement taken here compares like one read'
    assert len(calls) == 2, calls
    written = json.loads(absent.read_text(encoding='utf-8'))
    assert written == report, (
        'the measurement this run took was not written where the next run '
        f'reads it: {written}')


def _refusal_sentence(refused):
    return (f'the {refused} journey measured [2000] instructions net '
            '[-9000] against a startup-only baseline of 7000 and a '
            'bridge-only baseline of 4000, so its own work is smaller '
            'than the fixed background it shares')


def _with_a_refused_residual(names, refused):
    report = measured_report({name: 1000 for name in names})
    entry = report['counters']['perf-instructions']
    entry['journeys'].pop(refused)
    entry['refused'] = {refused: _refusal_sentence(refused)}
    return report


def test_a_refused_residual_fails_the_check_when_a_count_is_recorded(tmp):
    # The refused journey has no measured count, so an over-budget-only check
    # would report a false green.
    policy = _journey_contract.policy()
    names = journeys().NAMES
    refused = names[0]
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(recorded_document()))
    counts = Path(tmp) / 'counts.json'
    counts.write_text(json.dumps(_with_a_refused_residual(names, refused)),
                      encoding='utf-8')
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(counts)])
    assert code == 1, (
        'a journey whose residual was refused passed the check against a '
        f'recorded count, having measured none: {out.getvalue()} '
        f'{err.getvalue()}')
    said = err.getvalue()
    assert refused in said, said
    assert '-9000' in said, (
        f'the refusal must carry the run\'s own numbers, which are what a '
        f'reader needs and what the pull-request body has to quote: {said}')
    assert 'unmeasured' not in said, (
        f'a refused residual reported as an unmeasured one, which reads as '
        f'the counter missing rather than the journey unresolvable: {said}')


def test_a_refused_residual_reports_unrecorded_when_no_count_is_held(tmp):
    # No recorded count to compare, but the run still names the journey.
    policy = _journey_contract.policy()
    names = journeys().NAMES
    refused = names[0]
    document = recorded_document()
    document['journeys'][refused] = None
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(document))
    counts = Path(tmp) / 'counts.json'
    counts.write_text(json.dumps(_with_a_refused_residual(names, refused)),
                      encoding='utf-8')
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(counts)])
    assert code == 0, (
        'a journey the budget does not hold failed a check it is not part '
        f'of: {out.getvalue()} {err.getvalue()}')
    assert f'unrecorded, reported and passing: {refused}' in out.getvalue(), (
        f'the journey did not go quietly: {out.getvalue()}')
    assert err.getvalue() == '', err.getvalue()


def test_a_refused_journey_reaches_the_summary_with_its_remedy(tmp):
    # stderr is collapsed, and this remedy is the only mention of `--drop`.
    policy = _journey_contract.policy()
    names = journeys().NAMES
    refused = names[0]
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(recorded_document()))
    counts = Path(tmp) / 'counts.json'
    counts.write_text(json.dumps(_with_a_refused_residual(names, refused)),
                      encoding='utf-8')
    with summary_file(tmp, 'refused.md') as summary:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = policy.main(['check', '--artifact', str(artifact),
                                '--measurements', str(counts), '--summary'])
        said = summary.read_text(encoding='utf-8')
    assert code == 1, out.getvalue()
    # No output prints the word "unresolved", so assert the row's own text.
    assert 'could not resolve it' in said, (
        'the refused journey is absent from the step summary, so the reader '
        f'never learns what kind of refusal it was: {said}')
    assert policy.UNRESOLVED_REMEDY in said, (
        'the summary names the refusal and no remedy for it: ' + said)
    assert '--drop' in said, (
        'the remedy for this refusal is the only place any reader learns the '
        f'command exists, and it is not in the summary: {said}')


def test_the_summary_remedies_come_in_the_report_s_order(tmp):
    # The summary follows `found`'s order, which the log shares. Order is only
    # observable when a run refuses on every kind at once.
    policy = _journey_contract.policy()
    names = journeys().NAMES
    for every_kind in (True, False):
        document = recorded_document(tolerance_pct=0.5 if every_kind else 10)
        artifact = Path(tmp) / 'journey-budget.json'
        artifact.write_bytes(policy.render(document))
        counts = Path(tmp) / 'counts.json'
        counts_by_name = {name: 5000 if every_kind else 1000 for name in names}
        if not every_kind:
            counts_by_name[names[0]] = 1200
            counts_by_name[names[1]] = 800
        report = measured_report(counts_by_name)
        entry = report['counters']['perf-instructions']
        if every_kind:
            unresolved, unmeasured = names[0], names[1]
            entry['journeys'].pop(unresolved)
            entry['journeys'].pop(unmeasured)
            entry['refused'] = {
                unresolved: 'its own work is smaller than the background '
                'it shares'}
        else:
            entry['journeys'].pop(names[2])
        counts.write_text(json.dumps(report), encoding='utf-8')
        label = 'every-kind.md' if every_kind else 'mixed.md'
        with summary_file(tmp, label) as summary:
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(err):
                code = policy.main(['check', '--artifact', str(artifact),
                                    '--measurements', str(counts),
                                    '--summary'])
        said = summary.read_text(encoding='utf-8')
        assert code == 1, out.getvalue()
        assert policy.UNMEASURED_REMEDY in said, said
        assert 'journey_budget.py rebaseline' in said, said
        if not every_kind:
            continue
        reported = [
            line.split(':', 1)[0] for line in err.getvalue().split('\n')
            if line.startswith(('over:', 'unmeasured:', 'unresolved:'))]
        assert reported == ['over', 'unmeasured', 'unresolved'], reported
        # The two remedies are different strings, so the order check can tell
        # them apart.
        assert policy.UNMEASURED_REMEDY in said, said
        assert policy.UNRESOLVED_REMEDY in said, said
        over = summaries().rebaseline_lines()[0]
        assert over in said, (over, said)
        places = [said.index(over),
                  said.index(policy.UNMEASURED_REMEDY),
                  said.index(policy.UNRESOLVED_REMEDY)]
        assert places == sorted(places), (places, said)


def test_the_counter_s_own_refusal_reaches_the_step_summary(tmp):
    # Drives the whole command: only `check` passes the reason to
    # `verdict_lines`.
    policy = _journey_contract.policy()
    names = journeys().NAMES
    document = recorded_document()
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(document))
    refusal = ('DAEDALUS_CALLGRIND_BOUNDARY names no compiled boundary '
               'helper, so a counted child would keep its interpreter '
               'startup and the compile of its import closure in the '
               'recorded count')
    report = measured_report({})
    report['counters']['perf-instructions'] = {
        'available': False, 'why': refusal}
    counts = Path(tmp) / 'counts.json'
    counts.write_text(json.dumps(report), encoding='utf-8')
    with summary_file(tmp, 'unmeasured.md') as summary:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = policy.main(['check', '--artifact', str(artifact),
                                '--measurements', str(counts), '--summary'])
    said = summary.read_text(encoding='utf-8')
    assert code == 1, out.getvalue()
    assert sorted([*names, 'journey']) == sorted(  # every journey unmeasured
        line.split('|')[1].strip() for line in said.split('\n')
        if line.startswith('|') and not line.startswith('|---')), said
    assert refusal in said, (
        'the counter refused and named why, and the summary a reader meets '
        f'says only which counter produced no count: {said}')
    assert 'Build the counted-boundary helper' in said, (
        'the remedy must send the reader to the step that failed, not the '
        f'probe step that succeeded: {said}')


def test_a_drop_inside_the_tolerance_is_not_recorded(tmp):
    # A drop is recorded only when wider than the tolerance band, else the next
    # unchanged run would measure over the lowered count.
    policy = _journey_contract.policy()
    names = journeys().NAMES
    wide, exact = names[0], names[1]
    # One journey on its own tolerance, its neighbour on the default.
    document = recorded_document(tolerance_pct=0.5, tolerances={wide: 2.0})
    assert policy.tolerance_of(document, wide) == 2.0, document
    assert policy.tolerance_of(document, exact) == 0.5, document
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(document))
    before = artifact.read_bytes()

    # A tenth of the default band, inside every journey's own.
    noise = {name: document['journeys'][name] * 999 // 1000 for name in names}
    assert policy.tightened(noise, document, names) is None, (
        'a drop inside the tolerance was recorded, so the next unchanged '
        'run is measured against a count this one measured below: '
        f'{policy.tightened(noise, document, names)}')
    measurements = Path(tmp) / 'counts.json'
    measurements.write_text(json.dumps(measured_report(noise)),
                            encoding='utf-8')
    spoken = io.StringIO()
    with contextlib.redirect_stdout(spoken):
        code = policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(measurements), '--tighten'])
    assert code == 0, spoken.getvalue()
    assert artifact.read_bytes() == before, (
        'a run that recorded nothing still rewrote the artefact')

    # A drop past the band is a real saving and is recorded, for that journey
    # only.
    halved = dict(noise, **{wide: document['journeys'][wide] // 2})
    artifact.write_bytes(before)
    measurements.write_text(json.dumps(measured_report(halved)),
                            encoding='utf-8')
    with contextlib.redirect_stdout(spoken):
        code = policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(measurements), '--tighten'])
    assert code == 0, spoken.getvalue()
    written = json.loads(artifact.read_text(encoding='utf-8'))['journeys']
    assert written == dict(document['journeys'], **{wide: halved[wide]}), (
        'a drop past the tolerance was refused, or a journey inside it was '
        'recorded anyway, so the budget moved without a saving')


def test_a_tighten_writes_no_budget_the_next_check_would_refuse(tmp):
    # `check --tighten` must not write a budget the next `check` refuses.
    policy = _journey_contract.policy()
    names = journeys().NAMES
    refused = names[0]
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(recorded_document()))
    before = artifact.read_bytes()
    counts = Path(tmp) / 'counts.json'
    # A journey that measured cheaper, so without the refusal the write is
    # real.
    report = _with_a_refused_residual(names, refused)
    report['counters']['perf-instructions']['journeys'][names[1]] = {
        'min': 10, 'max': 10, 'median': 10, 'spread': 0, 'raw': 10}
    counts.write_text(json.dumps(report), encoding='utf-8')
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(counts), '--tighten'])
    assert code != 0, (
        'a tighten wrote a budget the next check refuses, and reported '
        f'success: {out.getvalue()}')
    assert artifact.read_bytes() == before, (
        'a refused tighten wrote the artefact anyway')
    said = err.getvalue()
    assert refused in said, (
        f'the refusal does not name the journey it is about: {said}')
    # The sentence, not just the name: `violations` maps journey to the run's
    # own words, and joining its keys would drop the reason.
    assert _refusal_sentence(refused) in said, (
        "the refusal reached stderr without the run's own sentence, which is "
        f'what says the journey could not be resolved and why: {said}')
    assert 'nothing is tightened' in said or 'tightened nothing' in said, said

    # The check on that artefact still refuses.
    with contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(io.StringIO()):
        assert policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(counts)]) == 1, (
            'the artefact the tighten refused is one the check accepts')


def test_a_tighten_writes_nothing_the_check_refuses_over_a_missing_journey(
        tmp):
    # As above for a journey with no count; the two remedies must stay
    # distinct.
    policy = _journey_contract.policy()
    names = journeys().NAMES
    missing = names[0]
    artifact = Path(tmp) / 'journey-budget.json'
    artifact.write_bytes(policy.render(recorded_document()))
    before = artifact.read_bytes()
    # No `refused` entry: the counter produced no count for this journey.
    counts = {name: 1000 for name in names if name != missing}
    counts[names[1]] = 10
    report = measured_report(counts)
    measurements = Path(tmp) / 'counts.json'
    measurements.write_text(json.dumps(report), encoding='utf-8')

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(measurements), '--tighten'])
    assert code != 0, (
        'a tighten wrote a budget the next check refuses because of an '
        f'unmeasured journey, and reported success: {out.getvalue()}')
    assert artifact.read_bytes() == before, (
        'a refused tighten wrote the artefact anyway')
    said = err.getvalue()
    assert missing in said, said
    assert policy.UNMEASURED_REMEDY in said, (
        'the refusal for an unmeasured journey must name the remedy for an '
        f'unmeasured journey, not the one for a refused residual: {said}')
    assert policy.UNRESOLVED_REMEDY not in said, (
        'the two remedies are distinct findings and must not be collapsed '
        f'into one sentence: {said}')
    # This arm's own clause, which the assertions above do not reach.
    assert (f'the run counted no journey under perf-instructions for '
            f'{missing}' in said), (
        'the unmeasured refusal must say what the run did instead of '
        f'counting this journey, under the counter it used: {said}')
    # The check on that artefact still refuses.
    with contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(io.StringIO()):
        assert policy.main(['check', '--artifact', str(artifact),
                            '--measurements', str(measurements)]) == 1, (
            'the artefact the tighten refused is one the check accepts')


def _shipped_budget(tmp):
    budget = Path(tmp) / 'journey-budget.json'
    budget.write_bytes(
        (ROOT / '.github' / 'journey-budget.json').read_bytes())
    return budget


def _shipped_measurement(document, rounds):
    report = measured_report(
        {name: seen // 2 for name, seen in document['journeys'].items()},
        rounds=rounds, toolchain=document['toolchain'],
        excluded_threads=document['excluded_threads'],
        shas=document['shas'])
    report['counters'] = {document['counter']:
                          report['counters']['perf-instructions']}
    return report


def _tighten(budget, report, tmp):
    counts = Path(tmp) / 'counts.json'
    counts.write_text(json.dumps(report), encoding='utf-8')
    return subprocess.run(
        [sys.executable, str(ROOT / 'scripts/ci/journey_budget.py'),
         'check', '--artifact', str(budget), '--measurements', str(counts),
         '--tighten'], capture_output=True, text=True, timeout=120)


def test_the_recording_boundary_is_pinned_in_both_directions(tmp):
    budget = _shipped_budget(tmp)
    before = budget.read_bytes()
    document = json.loads(before)
    halved = {name: seen // 2 for name, seen in document['journeys'].items()}

    recorded = _tighten(budget, _shipped_measurement(document, 2), tmp)
    assert recorded.returncode == 0, recorded.stderr
    assert budget.read_bytes() != before, (
        'two rounds is the fewest a comparison may be taken from, and this '
        f'run recorded nothing: {recorded.stdout}')
    assert json.loads(budget.read_bytes())['journeys'] == halved, (
        'the recorded counts are not the ones this run measured: '
        f'{json.loads(budget.read_bytes())["journeys"]}')

    shapes = {'single': 1, 'null': None, 'string': '2',
              'float': 2.5, 'bool': True}
    for label in ('absent', *shapes):
        budget.write_bytes(before)
        report = _shipped_measurement(document, 2)
        if label == 'absent':
            report.pop('rounds')
        else:
            report['rounds'] = shapes[label]
        done = _tighten(budget, report, tmp)
        assert done.returncode == 0, (label, done.stderr)
        assert budget.read_bytes() == before, (
            f'a report whose round count was {label} rewrote the artefact '
            f'anyway: {done.stdout}')
