#!/usr/bin/env python3
"""Every runner job declares a timeout (GitHub defaults to 360 min)."""
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _repo import ROOT  # noqa: E402
from _wffixtures import _probe_workflow  # noqa: E402
from _wfjobs import bound_source, load, workflow_files  # noqa: E402
from _yamlscalar import YAMLReadError  # noqa: E402

_REAL = ROOT / '.github' / 'workflows' / 'tests.yml'
_DIGITS = r'[0-9](?:_?[0-9])*'
_NUMBER = re.compile(
    rf'\+?(?:{_DIGITS}(?:\.(?:{_DIGITS})?)?|\.{_DIGITS})'
    rf'(?:[eE][+-]?{_DIGITS})?\Z')


def test_every_real_runner_job_declares_a_timeout(tmp):
    del tmp
    violations = _timeout_violations()
    assert not violations, '\n'.join(violations)


def test_the_real_workflows_classify_every_job(tmp):
    del tmp
    for path in workflow_files():
        jobs = load(path).jobs
        assert jobs, path
        assert all(isinstance(job, dict) for job in jobs.values()), path


def test_the_gate_refuses_a_directory_with_no_workflow_files(tmp):
    empty = Path(tmp) / 'workflows'
    empty.mkdir()
    try:
        _timeout_violations(empty)
    except YAMLReadError as error:
        assert 'no workflow files' in str(error), str(error)
        return
    raise AssertionError('a directory with no workflow files was accepted')


def test_a_planted_unbounded_job_is_named_in_the_real_workflow(tmp):
    violations = _timeout_violations(_planted(tmp))
    assert len(violations) == 1, violations
    assert 'aggregate' in violations[0], violations
    assert 'tests.yml:' in violations[0], violations
    # Only that the real job declares a bound matters, not its value.
    assert load(_REAL).jobs['aggregate']['timeout-minutes']


def test_a_planted_unbounded_job_in_a_second_extension_is_named(tmp):
    root = _planted(tmp)
    (root / 'probe.yaml').write_text(
        'jobs:\n'
        '  probe:\n'
        '    runs-on: ubuntu-latest\n'
        '    steps:\n'
        '      - run: echo probe\n', encoding='utf-8')
    named = [line for line in _timeout_violations(root)
             if 'probe.yaml' in line]
    assert len(named) == 1, named
    assert 'job \'probe\'' in named[0], named


BOUNDED_JOB = (
    '  probe:\n'
    '    runs-on: ubuntu-latest\n'
    '    timeout-minutes: 5\n'
    '    steps:\n'
    '      - run: echo hi\n')


def test_each_unbounded_shape_is_named(tmp):
    cases = {
        'no-bound': 'jobs:\n'
                    '  probe:\n'
                    '    runs-on: ubuntu-latest\n'
                    '    steps:\n'
                    '      - run: echo probe\n',
        'quoted-id-unbounded': 'jobs:\n'
                               '  "probe":\n'
                               '    runs-on: ubuntu-latest\n',
        'comment-header-unbounded': 'jobs:\n'
                                    '  probe: # comment\n'
                                    '    runs-on: ubuntu-latest\n',
        'anchor-and-alias': 'jobs:\n'
                            '  probe: &probe\n'
                            '    runs-on: ubuntu-latest\n'
                            '  clone: *probe\n',
        'four-space-unbounded': 'jobs:\n'
                                '    probe:\n'
                                '        runs-on: ubuntu-latest\n',
        'flow-mapping-unbounded': 'jobs: {probe: {runs-on: ubuntu-latest}}\n',
        'step-level-only': 'jobs:\n'
                           '  probe:\n'
                           '    runs-on: ubuntu-latest\n'
                           '    steps:\n'
                           '      - run: echo probe\n'
                           '        timeout-minutes: 5\n',
        'expression-value': 'jobs:\n'
                            '  probe:\n'
                            '    runs-on: ubuntu-latest\n'
                            '    timeout-minutes: ${{ matrix.timeout }}\n',
        'indentless-needs-unbounded': 'jobs:\n'
                                      '  probe:\n'
                                      '    needs:\n'
                                      '    - other\n'
                                      '    runs-on: ubuntu-latest\n'
                                      '  other:\n'
                                      '    runs-on: ubuntu-latest\n'
                                      '    timeout-minutes: 5\n',
        'zero-value': 'jobs:\n'
                      '  probe:\n'
                      '    runs-on: ubuntu-latest\n'
                      '    timeout-minutes: 0\n',
        'negative-value': 'jobs:\n'
                          '  probe:\n'
                          '    runs-on: ubuntu-latest\n'
                          '    timeout-minutes: -5\n',
    }
    for name, source in sorted(cases.items()):
        violations = _timeout_violations(_probe_workflow(tmp, name, source))
        assert len(violations) == 1, f'{name}: {violations}'
        assert 'probe' in violations[0], f'{name}: {violations}'


CRASHING_UNDERSCORES = ('1_', '1__0', '1e_', '1e1_', '1_e3', '.5_', '5._',
                        '1_000_', '1e_3', '1_.5', '5_')


def test_an_underscore_spelling_float_rejects_is_refused(tmp):
    # The pinned actionlint refuses every spelling here.
    for value in CRASHING_UNDERSCORES:
        source = 'jobs:\n' + BOUNDED_JOB.replace(
            'timeout-minutes: 5', f'timeout-minutes: {value}')
        violations = _timeout_violations(
            _probe_workflow(tmp, f'u-{value}', source))
        assert len(violations) == 1, f'{value}: {violations}'
        assert value in violations[0], f'{value}: {violations}'


def test_an_overflowing_exponent_is_refused(tmp):
    source = 'jobs:\n' + BOUNDED_JOB.replace(
        'timeout-minutes: 5', 'timeout-minutes: 1e400')
    violations = _timeout_violations(_probe_workflow(tmp, 'overflow', source))
    assert len(violations) == 1, violations
    assert '1e400' in violations[0], violations


def test_a_quoted_bound_is_refused(tmp):
    for value in ('"5"', "'5'"):
        source = 'jobs:\n' + BOUNDED_JOB.replace(
            'timeout-minutes: 5', f'timeout-minutes: {value}')
        violations = _timeout_violations(
            _probe_workflow(
                tmp, f'quoted-{value.strip(chr(39) + chr(34))}', source))
        assert len(violations) == 1, f'{value}: {violations}'
        assert 'quoted' in violations[0], f'{value}: {violations}'


def test_a_local_caller_is_checked_through_its_target(tmp):
    root = _planted(tmp)
    (root / 'caller.yml').write_text(
        'jobs:\n'
        '  call:\n'
        '    uses: ./.github/workflows/tests.yml\n', encoding='utf-8')
    violations = _timeout_violations(root)
    named = [line for line in violations if 'aggregate' in line]
    assert len(named) == 1, violations
    assert 'tests.yml:' in named[0], named


def test_a_quoted_local_caller_target_is_not_read_as_external(tmp):
    root = _planted(tmp)
    (root / 'caller.yml').write_text(
        'jobs:\n'
        '  call:\n'
        '    uses: "./.github/workflows/tests.yml"\n', encoding='utf-8')
    violations = _timeout_violations(root)
    assert not [line for line in violations if 'caller.yml' in line], (
        violations)
    assert not any('cannot be verified' in line for line in violations), (
        violations)


def test_a_defective_caller_still_hands_its_target_to_the_gate(tmp):
    # The target's name is not discovered, so only the through-caller walk
    # reaches it.
    root = _planted(tmp)
    (root / 'caller.yml').write_text(
        'jobs:\n'
        '  call:\n'
        '    uses: ./.github/workflows/target.txt\n'
        '    timeout-minutes: 5\n', encoding='utf-8')
    (root / 'target.txt').write_text(
        'jobs:\n'
        '  inner:\n'
        '    runs-on: ubuntu-latest\n', encoding='utf-8')
    violations = _timeout_violations(root)
    assert any('caller.yml' in line for line in violations), violations
    named = [line for line in violations if 'target.txt' in line]
    assert len(named) == 1, violations
    assert "'inner'" in named[0], named


def test_a_caller_cannot_carry_its_own_bound(tmp):
    # A bound on a caller makes the workflow invalid.
    root = _planted(tmp)
    (root / 'caller.yml').write_text(
        'jobs:\n'
        '  call:\n'
        '    uses: ./.github/workflows/tests.yml\n'
        '    timeout-minutes: 5\n', encoding='utf-8')
    violations = _timeout_violations(root)
    named = [line for line in violations if 'caller.yml' in line]
    assert len(named) == 1, violations
    assert 'timeout-minutes' in named[0], named


def test_an_external_caller_target_is_refused(tmp):
    root = _planted(tmp)
    (root / 'caller.yml').write_text(
        'jobs:\n'
        '  call:\n'
        '    uses: owner/repo/.github/workflows/x.yml@main\n',
        encoding='utf-8')
    violations = _timeout_violations(root)
    assert any('owner/repo' in line for line in violations), violations


def test_a_caller_naming_no_target_is_refused_not_passed(tmp):
    # A bare `uses:` decodes like an absent one; the key marks a caller.
    root = _probe_workflow(tmp, 'null-caller', 'jobs:\n  call:\n    uses:\n')
    violations = _timeout_violations(root)
    assert len(violations) == 1, violations
    assert 'probe.yml:' in violations[0], violations
    assert 'uses' in violations[0] and 'no target' in violations[0], (
        violations)


def test_an_external_caller_in_an_inline_job_is_refused(tmp):
    root = _planted(tmp)
    (root / 'flow.yml').write_text(
        'jobs: {call: {uses:'
        ' owner/repo/.github/workflows/x.yml@main}}\n', encoding='utf-8')
    violations = _timeout_violations(root)
    named = [line for line in violations if 'flow.yml' in line]
    assert len(named) == 1, violations
    assert 'owner/repo' in named[0], named


def test_a_non_utf8_workflow_is_refused_not_raised(tmp):
    root = _planted(tmp)
    (root / 'binary.yml').write_bytes(
        b'jobs:\n  probe:\n    runs-on: ubuntu\xff-latest\n')
    violations = _timeout_violations(root)
    named = [line for line in violations if 'binary.yml' in line]
    assert len(named) == 1, violations
    assert 'UTF-8' in named[0], named


def test_a_local_target_the_repository_does_not_ship_is_refused(tmp):
    root = _planted(tmp)
    (root / 'caller.yml').write_text(
        'jobs:\n'
        '  call:\n'
        '    uses: ./.github/workflows/absent.yml\n', encoding='utf-8')
    violations = _timeout_violations(root)
    assert any('absent.yml' in line for line in violations), violations


def test_a_cyclic_pair_of_local_callers_is_checked_once(tmp):
    root = _planted(tmp)
    (root / 'caller.yml').write_text(
        'jobs:\n'
        '  call:\n'
        '    uses: ./.github/workflows/other.yml\n', encoding='utf-8')
    (root / 'other.yml').write_text(
        'jobs:\n'
        '  back:\n'
        '    uses: ./.github/workflows/caller.yml\n', encoding='utf-8')
    violations = _timeout_violations(root)
    assert not [line for line in violations if '.yml' in line
                and 'tests.yml' not in line], violations


def test_an_unclassifiable_workflow_is_refused_not_passed(tmp):
    root = _planted(tmp)
    (root / 'refusal.yml').write_text(
        'jobs:\n'
        '  probe: &probe\n'
        '    runs-on: ubuntu-latest\n'
        '    timeout-minutes: 5\n', encoding='utf-8')
    violations = _timeout_violations(root)
    named = [line for line in violations if 'refusal.yml' in line]
    assert len(named) == 1, violations
    assert 'unsupported plain scalar' in named[0], named


def test_the_numeric_bound_spellings_are_acceptances(tmp):
    del tmp
    for spelling in ('5.0', '5e2', '+5', '5_000'):
        assert _positive_literal(spelling, 'probe.yml') is None, spelling


def _planted(tmp):
    # The bound is read from the real workflow, not copied here, so changing
    # it does not fail a dozen tests; the reader supplies the spelling too.
    root = Path(tmp) / '.github' / 'workflows'
    root.mkdir(parents=True, exist_ok=True)
    source = _REAL.read_text(encoding='utf-8')
    head, section = source.split('  aggregate:\n', 1)
    value = bound_source(load(_REAL), 'aggregate')
    bound = f'\n    timeout-minutes: {value}\n'
    assert section.count(bound) == 1, 'the planted target moved'
    (root / 'tests.yml').write_text(
        head + '  aggregate:\n' + section.replace(bound, '\n', 1),
        encoding='utf-8')
    called = _REAL.with_name('size-baseline.yml')
    (root / called.name).write_bytes(called.read_bytes())
    return root


def _timeout_violations(directory=None):
    violations = []
    checked = set()
    for path in workflow_files(directory):
        _scan(path, violations, checked)
    return violations


def _scan(path, violations, checked):
    if path in checked:
        return
    checked.add(path)
    try:
        workflow = load(path)
    except YAMLReadError as error:
        violations.append(str(error))
        return
    for name, job in workflow.jobs.items():
        target = _local_target(workflow, name, job, violations)
        problem = _unbounded(workflow, name, job)
        if problem is not None:
            violations.append(problem)
        if target is not None:
            _scan(target, violations, checked)


def _unbounded(workflow, name, job):
    where = _where(workflow, name)
    runs_on = 'runs-on' in job
    uses = job.get('uses')
    bound = job.get('timeout-minutes')
    if 'uses' in job and uses is None:
        return f'{where}: job {name!r} declares uses with no target'
    if uses is not None:
        if runs_on:
            return f'{where}: a job cannot be a caller and a runner'
        if bound is not None:
            return f'{where}: a caller cannot carry timeout-minutes'
        return None
    if not runs_on:
        # Not a runner job; the pinned actionlint refuses it.
        return None
    if bound is None:
        return f'{where}: job {name!r} declares no timeout-minutes'
    source = bound_source(workflow, name) or ''
    if isinstance(bound, str) and source[:1] in ('"', "'"):
        return (f'{where}: timeout-minutes {source!r} is quoted in the '
                f'source, and the pinned actionlint refuses that shape')
    return _positive_literal(bound, where)


def _local_target(workflow, name, job, violations):
    uses = job.get('uses')
    if uses is None:
        return None
    where = _where(workflow, name)
    if not isinstance(uses, str) or not uses.startswith('./'):
        violations.append(
            f'{where}: caller target {uses!r} cannot be verified from '
            f'this repository')
        return None
    resolved = workflow.path.parent / Path(uses).name
    if not resolved.is_file():
        violations.append(
            f'{where}: local target {uses!r} is not a workflow this '
            f'repository ships')
        return None
    return resolved


def _positive_literal(bound, where):
    # Accepted spellings are those the pinned actionlint accepts for
    # `timeout-minutes`, measured against it; a divergence resolves toward
    # refusal. Residual divergence: a block scalar's field line carries only
    # the `>` or `|` indicator (strip forms yield a bare number the gate
    # accepts, clip forms are refused only by their trailing newline), and a
    # job inside a flow collection's continuation has no field line. There
    # the decoded value decides, and actionlint refuses the workflow.
    if not isinstance(bound, str) or not _NUMBER.fullmatch(bound):
        return f'{where}: timeout-minutes {bound!r} does not bound the job'
    digits = re.sub(r'(?<=[0-9])_(?=[0-9])', '', bound.lstrip('+'))
    try:
        value = float(digits)
    except ValueError:
        return f'{where}: timeout-minutes {bound!r} does not bound the job'
    if not math.isfinite(value):
        return (f'{where}: timeout-minutes {bound!r} is not a finite '
                f'number')
    if value <= 0:
        return f'{where}: timeout-minutes {digits} is not greater than zero'
    return None


def _where(workflow, name):
    line, text = workflow.starts[name]
    return f'{workflow.path.name}:{line}: {text!r}'
