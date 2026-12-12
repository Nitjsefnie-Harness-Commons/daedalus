"""Runs the extension-boundary scenarios in the fake browser from
_boundary_env, each checked against its declared plan."""
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _boundary_env import (  # noqa: E402
    ENVIRONMENT, RESULT, SCENARIO_PLANS, run_node_program)
from _noderun import ChildDeadlineExceeded  # noqa: E402
from _repo import EXTENSION_ROOT, ROOT  # noqa: E402
from _boundary_scenarios import SCENARIOS  # noqa: E402
from _hotfix_quota_scenario import HOTFIX_SCENARIOS  # noqa: E402
from _stream_fake import assert_gate_clean  # noqa: E402

HARNESS = ENVIRONMENT + SCENARIOS + HOTFIX_SCENARIOS


def _run(scenario, background_path=None, payload=None):
    node = shutil.which('node')
    assert node, 'node is required to execute the extension boundary'
    if background_path is None:
        background_path = EXTENSION_ROOT / 'background.js'
    result = run_node_program(
        node, HARNESS, [str(background_path), scenario], cwd=ROOT,
        payload=payload)
    assert result.returncode == 0, (
        result.returncode, result.stdout, result.stderr)
    outcome = json.loads(result.stdout)
    # The real harness emits {result, gate}; the argv and temp-file controls
    # substitute a stub that emits something else.
    # `result` is read by index because `.get` would type it Optional and break
    # every scenario that subscripts it.
    if isinstance(outcome, dict) and 'gate' in outcome:
        _assert_scenario_gate(scenario, outcome['gate'])
        return outcome['result']
    return outcome


def _assert_plan_clean(planned: dict, gate: dict) -> None:
    assert_gate_clean(
        contract_faults=gate.get('contractFaults', []),
        records=gate.get('records', []), refused=gate.get('refused', []),
        bad_origins=gate.get('badOrigins', []),
        stream_answered=gate.get('streamAnswered', []),
        planned=list(planned['planned']),
        planned_stream=list(planned['planned_stream']))


def _assert_scenario_gate(scenario, gate: dict) -> None:
    _assert_plan_clean(SCENARIO_PLANS[scenario], gate)


def run_extension_result_boundary(scenario):
    return _run(scenario)


def run_extension_hotfix_quota(plan):
    node = shutil.which('node')
    assert node, 'node is required to execute the extension hotfix path'
    # One dispatched command and one posted result per step; the gate gets the
    # same list.
    declared = dict(SCENARIO_PLANS['hotfix-quota'])
    declared['planned'] = (list(declared['planned'])
                           + [RESULT] * len(plan['steps']))
    program = HARNESS + '\nplan = ' + json.dumps(declared) + ';\n'
    try:
        result = run_node_program(
            node, program,
            [str(EXTENSION_ROOT / 'background.js'), 'hotfix-quota'],
            cwd=ROOT, payload=json.dumps(plan))
    except ChildDeadlineExceeded as failure:
        # A promise that never resolves drains node's event loop, so the child
        # exits with empty stdout (asserted below).
        # A worker stuck in a loop never exits; the launcher's detector killed
        # it, and without this branch the launcher's ceiling would end the
        # whole suite tree without naming the worker.
        raise AssertionError(
            'the hotfix-quota scenario never finished: the worker stopped '
            'answering a command it had been given') from failure
    assert result.returncode == 0, (
        result.returncode, result.stdout, result.stderr)
    assert result.stdout.strip(), (
        'the hotfix-quota scenario produced no answer: the worker stopped '
        f'answering (rc={result.returncode}, '
        f'stderr={result.stderr[:400]!r})')
    outcome = json.loads(result.stdout)
    _assert_plan_clean(declared, outcome['gate'])
    return outcome['result']


def run_extension_capability_routes(routes, background_path=None):
    return _run('capability-routes', background_path=background_path,
                payload=json.dumps(routes))


def run_extension_command_result(command):
    return _run('unknown-command', payload=json.dumps(command))


def observe_extension_worker_paths():
    # A Node vm trace, not a security boundary: host functions expose
    # host-realm intrinsics, so a hostile worker can forge the array. It
    # catches honest split drift only.
    return tuple(Path(item) for item in _run('worker-sources'))
