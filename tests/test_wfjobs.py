#!/usr/bin/env python3
"""The complete decode both workflow-structure gates are built on."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import yaml  # noqa: E402
from _wffixtures import _real, _refuses, _replaced  # noqa: E402
from _wfjobs import (  # noqa: E402
    jobs_mapping, run_path_candidates, unresolved_run_paths, workflow_files)
from _yamlscalar import YAMLReadError  # noqa: E402
from _yamlsteps import workflow_mapping  # noqa: E402


def _decodes_to(source):
    decoded = workflow_mapping(source)
    return decoded['jobs']


def test_a_field_after_an_indentless_sequence_survives(tmp):
    del tmp
    jobs = _decodes_to(
        'jobs: {probe: {runs-on: ubuntu-latest, timeout-minutes: 5,'
        ' steps: [{run: echo}]}}\n')
    assert jobs == {'probe': {
        'runs-on': 'ubuntu-latest', 'timeout-minutes': '5',
        'steps': [{'run': 'echo'}],
    }}

    jobs = _decodes_to('jobs: {probe: {matrix: [[1, 2], [3, 4]]}}\n')
    assert jobs == {'probe': {'matrix': [['1', '2'], ['3', '4']]}}

    jobs = _decodes_to(
        'jobs:\n'
        '  aggregate:\n'
        '    needs:\n'
        '    - suites\n'
        '    - wheel\n'
        '  suites:\n'
        '    runs-on: ubuntu-latest\n'
        '    timeout-minutes: 5\n'
        '  wheel:\n'
        '    runs-on: ubuntu-latest\n'
        '    timeout-minutes: 9\n')
    assert jobs['aggregate']['needs'] == ['suites', 'wheel']

    jobs = _decodes_to(
        'jobs:\n'
        '  probe:\n'
        '    steps:\n'
        '    - name: one\n'
        '      run: echo one\n'
        '    - name: two\n'
        '      run: echo two\n')
    assert jobs['probe']['steps'] == [
        {'name': 'one', 'run': 'echo one'},
        {'name': 'two', 'run': 'echo two'},
    ]

    jobs = _decodes_to(
        'jobs:\n'
        '  aggregate:\n'
        '    needs:\n'
        '    - probe\n'
        '    runs-on: ubuntu-latest\n'
        '    timeout-minutes: 5\n'
        '  probe:\n'
        '    runs-on: ubuntu-latest\n'
        '    timeout-minutes: 9\n')
    assert jobs['aggregate'] == {
        'needs': ['probe'],
        'runs-on': 'ubuntu-latest',
        'timeout-minutes': '5',
    }
    assert jobs['probe']['timeout-minutes'] == '9'


BOUNDED = (
    '    runs-on: ubuntu-latest\n'
    '    timeout-minutes: 5\n'
    '    steps:\n'
    '      - run: echo hi\n')


def _assert_jobs_equal(left, right, source):
    assert left == right, f'{left} != {right} for {source!r}'


def test_every_spelling_of_the_jobs_key_decodes_the_same(tmp):
    del tmp
    jobs = jobs_mapping(
        'jobs:\n'
        '  probe:\n'
        '    runs-on: ubuntu-latest\n'
        '    timeout-minutes: 5\n'
        'defaults:\n'
        '  run:\n'
        '    shell: bash\n')
    assert list(jobs) == ['probe']

    jobs = jobs_mapping(
        'jobs:\n'
        '    probe:\n'
        '        runs-on: ubuntu-latest\n'
        '        timeout-minutes: 5\n'
        '        steps:\n'
        '            - run: echo hi\n')
    assert jobs['probe']['timeout-minutes'] == '5'

    jobs = jobs_mapping(
        'jobs: {probe: {runs-on: ubuntu-latest, timeout-minutes: 5}}\n')
    assert jobs == {
        'probe': {'runs-on': 'ubuntu-latest', 'timeout-minutes': '5'}}

    jobs = jobs_mapping('jobs:\n  probe: # manual probe\n' + BOUNDED)
    assert jobs == {'probe': {
        'runs-on': 'ubuntu-latest', 'timeout-minutes': '5',
        'steps': [{'run': 'echo hi'}],
    }}

    jobs = jobs_mapping('jobs:\n  "probe":\n' + BOUNDED)
    assert jobs == {'probe': {
        'runs-on': 'ubuntu-latest', 'timeout-minutes': '5',
        'steps': [{'run': 'echo hi'}],
    }}

    body = '  probe:\n' + BOUNDED
    for head in ('jobs:\n', 'jobs :\n', '"jobs":\n', 'jobs:  # manual\n'):
        _assert_jobs_equal(jobs_mapping(head + body), {'probe': {
            'runs-on': 'ubuntu-latest', 'timeout-minutes': '5',
            'steps': [{'run': 'echo hi'}],
        }}, head + body)


def test_a_job_whose_value_is_a_sequence_is_refused(tmp):
    del tmp
    _assert_refusal(jobs_mapping, 'jobs:\n', 'jobs is not a mapping')
    _assert_refusal(jobs_mapping, 'jobs: {}\n', 'declares no job')

    _assert_refusal(jobs_mapping, 'jobs: probe\n', 'is not a mapping')

    _assert_refusal(
        jobs_mapping, '? jobs\n:\n  probe:\n    runs-on: x\n',
        'unsupported mapping field')

    _assert_refusal(
        jobs_mapping, 'jobs:\n  ? probe\n  : runs-on: x\n',
        'empty mapping key')

    _assert_refusal(
        jobs_mapping,
        'jobs:\n  probe:\n    runs-on: x\n  probe:\n    runs-on: y\n',
        'duplicate mapping key')

    _assert_refusal(jobs_mapping, 'jobs:\n  probe:\n    - run: echo\n',
                    'is not a mapping')
    _assert_refusal(jobs_mapping, 'jobs:\n  probe:\n  - run: echo\n',
                    'is not a mapping')


def _assert_refusal(reader, source, expected):
    try:
        reader(source)
    except YAMLReadError as error:
        assert expected in str(error), str(error)
        return
    raise AssertionError(f'{source!r} was accepted, expected {expected!r}')


SHIPPED_WITH_BARE_TRIGGERS = {
    'audit.yml', 'codeql.yml', 'release.yml', 'scorecard.yml', 'tests.yml',
    'version.yml'}


def _at(document, path):
    # `yaml.safe_load` spells the `on` key `True`.
    for step in path:
        if step == 'on' and 'on' not in document and True in document:
            step = True
        document = document[step]
    return document


def _none_paths(document, path=()):
    if isinstance(document, dict):
        items = document.items()
    elif isinstance(document, list):
        items = enumerate(document)
    else:
        return []
    found = []
    for key, value in items:
        here = path + ('on' if key is True else key,)
        if value is None:
            found.append(here)
        found.extend(_none_paths(value, here))
    return found


def _bare_trigger_sweep(paths):
    compared = 0
    files_with_none = set()
    for path in paths:
        source = path.read_text(encoding='utf-8')
        decoded = workflow_mapping(source)
        oracle = yaml.safe_load(source)
        for position in _none_paths(oracle):
            assert _at(decoded, position) is None, (path.name, position)
            assert position[0] == 'on' and len(position) == 2, (
                path.name, position)
            compared += 1
            files_with_none.add(path.name)
    return compared, files_with_none


def test_every_shipped_workflow_decodes_with_its_bare_triggers_as_none(tmp):
    del tmp
    paths = workflow_files()
    names = {path.name for path in paths}
    assert SHIPPED_WITH_BARE_TRIGGERS <= names, sorted(names)
    compared, files_with_none = _bare_trigger_sweep(paths)
    assert compared >= len(SHIPPED_WITH_BARE_TRIGGERS), compared
    assert files_with_none >= SHIPPED_WITH_BARE_TRIGGERS, files_with_none


def test_the_sweep_admits_any_bare_trigger_not_only_the_shipped_two(tmp):
    _real(tmp, _replaced('on:\n', 'on:\n  push:\n', 'claim.yml'), 'claim.yml')
    compared, files_with_none = _bare_trigger_sweep([Path(tmp) / 'claim.yml'])
    assert compared == 1, compared
    assert files_with_none == {'claim.yml'}, files_with_none


def test_the_sweep_refuses_a_bare_value_that_is_not_a_trigger(tmp):
    _real(tmp, _replaced('permissions:\n  contents: read\n', 'permissions:\n'))
    path = Path(tmp) / 'tests.yml'
    position = ('permissions',)
    message = _refuses(_bare_trigger_sweep, [path])
    assert str((path.name, position)) in message, (message, position)


def test_the_sweep_refuses_a_nested_bare_value_under_on(tmp):
    source = _real(tmp, _replaced(
        'on:\n  push:\n    tags: ["v*"]\n  workflow_dispatch:\n',
        'on:\n  pull_request:\n    branches:\n', 'release.yml'),
        'release.yml')
    path = Path(tmp) / 'release.yml'
    position = ('on', 'pull_request', 'branches')
    oracle = yaml.safe_load(source)
    assert _at(oracle, position) is None, (oracle, position)
    message = _refuses(_bare_trigger_sweep, [path])
    assert str((path.name, position)) in message, (message, position)


def test_the_sweep_refuses_a_nested_bare_value_outside_on_and_jobs(tmp):
    source = _real(tmp, _replaced(
        'permissions:\n  contents: read\n',
        'permissions:\n  contents:\n'))
    path = Path(tmp) / 'tests.yml'
    position = ('permissions', 'contents')
    oracle = yaml.safe_load(source)
    assert _at(oracle, position) is None, (oracle, position)
    message = _refuses(_bare_trigger_sweep, [path])
    assert str((path.name, position)) in message, (message, position)


RUN_PATH_SPELLINGS = (
    'python scripts/ci/install_lint_tools.py\n'
    'python scripts/ci/install_lint_tools.py\n'
    'python -m pytest daedalus_mcp/server.py --thresholds'
    ' ".github/ci-thresholds.json"\n'
    "run: 'scripts/ci/coverage_suites.py';\n"
    'python (scripts/ci/aggregate_gate.py),\n')
NOT_CANDIDATES = (
    ('$RUNNER_TEMP/probe', 'variable-led'),
    ('./actionlint', 'explicit relative'),
    ('../up/tool', 'parent relative'),
    ('dist/*.whl', 'glob'),
    ('/usr/bin/env', 'absolute'),
    ('FOO=x/y', 'assignment'),
    ('repos/$REPO/pulls', 'embedded variable'),
    ('https://example.com/a/b', 'scheme-led'),
    ('.github/workflows/', 'trailing slash'),
)
PLANTED_RUN_STEP = (
    'jobs:\n'
    '  suites:\n'
    '    steps:\n'
    '      - run: python scripts/ci/install_lint_tools.py\n'
    '      - run: python'
    ' scripts/ci/install_lint_tools_that_does_not_exist.py\n')


def test_a_run_naming_real_paths_yields_exactly_those_candidates(tmp):
    del tmp
    assert run_path_candidates(RUN_PATH_SPELLINGS) == [
        '.github/ci-thresholds.json', 'daedalus_mcp/server.py',
        'scripts/ci/aggregate_gate.py', 'scripts/ci/coverage_suites.py',
        'scripts/ci/install_lint_tools.py']


def test_each_out_of_grammar_spelling_yields_no_candidates(tmp):
    del tmp
    for spelling, label in NOT_CANDIDATES:
        found = run_path_candidates(spelling)
        assert found == [], (label, spelling, found)
    combined = ' '.join(spelling for spelling, _label in NOT_CANDIDATES)
    assert run_path_candidates(combined) == [], run_path_candidates(combined)


def test_the_planted_step_is_refused_and_the_verdict_flips_on_resolution(tmp):
    del tmp
    jobs = jobs_mapping(PLANTED_RUN_STEP)
    assert jobs is not None, PLANTED_RUN_STEP
    run_text = '\n'.join(step.get('run', '')
                         for step in jobs['suites']['steps'])
    tracked = {'scripts/ci/install_lint_tools.py'}
    assert unresolved_run_paths(run_text, tracked) == [
        'scripts/ci/install_lint_tools_that_does_not_exist.py']
    tracked |= {'scripts/ci/install_lint_tools_that_does_not_exist.py'}
    assert unresolved_run_paths(run_text, tracked) == []
