#!/usr/bin/env python3
"""Every job this guard identifies must be able to read the merge base."""
import ast
import fnmatch
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _repo import ROOT  # noqa: E402
from _suite_jobs import _pytest_finds_suites  # noqa: E402
from _wfgraph import _job_names, _tests_yml  # noqa: E402
from _yamlsteps import complete_job_mapping  # noqa: E402


# Derived, not listed: a hand list restates the fact, and a matrix leg added
# beside the jobs it replaces would leave both boundary controls unevaluated.
def _is_the_tests_directory(node):
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return _is_the_tests_directory(node.right)
    # A bare Name such as `old_tests` must not match.
    return (isinstance(node, ast.Constant) and node.value == 'tests')


def _is_a_runnable_suite_file(node):
    if not (isinstance(node, ast.Constant)
            and isinstance(node.value, str)):
        return False
    path = node.value.replace(chr(92) * 2, '/')
    return (path.startswith('tests/')
            and fnmatch.fnmatch(path, 'tests/test_*.py'))


# Five names a retired resolver-bypass guard enumerated, plus the two its
# corpus entry named as its bypass. Measured: `getoutput(["python3",
# "tests/test_x.py"])` is True, the string form `getoutput("python3
# tests/test_x.py")` is False because the path is inside the string.
_LAUNCHER_NAMES = frozenset({
    'run', 'Popen', 'call', 'check_call', 'check_output',
    'getoutput', 'getstatusoutput'})


def _is_a_launch_call(node):
    func = node.func
    if not isinstance(func, ast.Attribute):
        return False
    if func.attr not in _LAUNCHER_NAMES:
        return False
    return isinstance(func.value, ast.Name) and func.value.id in (
        'subprocess', 'sp')


def _launches_a_tests_file(source):
    # Not policed: anything reached through an import, any launcher outside
    # _LAUNCHER_NAMES, and any suite path not written as an argument.
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and _is_a_launch_call(node)):
            continue
        if not node.args:
            continue
        for inner in ast.walk(node.args[0]):
            if _is_a_runnable_suite_file(inner):
                return True
    return False


def _enumerates_the_tests_tree(source):
    # An AST, not a substring: a substring match takes a mention (a docstring)
    # for a call.
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ('glob', 'rglob')
                and _is_the_tests_directory(node.func.value)):
            return True
    return False


def _tracked_scripts(root):
    listed = subprocess.run(
        ['git', 'ls-files', 'scripts/ci/*.py'], cwd=root,
        capture_output=True, text=True, check=True,
        env=_util.child_coverage('scrub')).stdout.split()
    return {name: (root / name).read_text(encoding='utf-8')
            for name in listed}


def _suite_runners(scripts):
    return {name for name, source in scripts.items()
            if _enumerates_the_tests_tree(source)
            or _launches_a_tests_file(source)}


def _invoked_scripts(command, runners):
    return {name for name in runners if name in command}


# Its `run:` text is empty, so only its reference says it reaches the suites.
_SUITE_ACTION = 'Nitjsefnie-Actions/test-ratchet/run@'


def _jobs_running_suites(workflow, runners):
    found = {}
    for job in _job_names(workflow):
        steps = (complete_job_mapping(workflow, job) or {}).get('steps') or []
        for step in steps:
            if not step:
                continue
            run = str(step.get('run', ''))
            invoked = _invoked_scripts(run, runners) | (
                {'pytest'} if _pytest_finds_suites(run) else set())
            if str(step.get('uses', '')).startswith(_SUITE_ACTION):
                invoked.add('test-ratchet/run')
            if invoked:
                found.setdefault(job, set()).update(invoked)
    return found


def _checkout_widths(job):
    widths = []
    for step in (complete_job_mapping(_tests_yml(), job) or {}).get(
            'steps') or []:
        if not step or 'actions/checkout@' not in str(step.get('uses', '')):
            continue
        inputs = step.get('with') or {}
        widths.append(str(inputs.get('fetch-depth', '')) or None)
    return widths


def test_each_job_this_guard_identifies_can_read_the_merge_base(tmp):
    # A suite reading the merge base's declarations in a checkout that resolves
    # neither `origin/main` nor a local `main` takes its refusal arm quietly.
    # Routes not followed, each needing the workflow edited:
    #   (a) a job naming suite paths directly (`SUITE_DOORS` in
    #       tests/test_ci_lint_tools.py declares such doors, and is empty);
    #   (b) a `tests/` listing filtered at run time (`git ls-files --
    #       tests/`), which needs this reader widened too.
    del tmp
    runners = _suite_runners(_tracked_scripts(ROOT))
    jobs = _jobs_running_suites(_tests_yml(), runners)
    assert jobs, (
        'no job in the workflow invokes a suite runner, so the suite set '
        'this guard reads is empty')
    unreadable = {
        job: _checkout_widths(job) for job in jobs
        # `not widths` matters: with no checkout step any() is False and the
        # job would pass.
        if not _checkout_widths(job) or any(
            width != '0' for width in _checkout_widths(job))}
    assert not unreadable, (
        'these jobs run a suite and must fetch the merge base; give '
        'every checkout step in them fetch-depth: 0 '
        f'(found {unreadable})')


def test_the_glob_receiver_is_read_as_a_node_not_as_source_text(tmp):
    del tmp
    for source, expected in (
            ('out = (ROOT / "tests").glob("test_*.py")', True),
            ("out = (tree / 'tests').glob('test_*.py')", True),
            ('out = (ROOT / "old_tests").glob("test_*.py")', False),
            ('out = (ROOT / "dashboard").glob("test_*.py")', False)):
        assert _enumerates_the_tests_tree(source) is expected, source
    # A source-text callee test would count a callee that only contains a
    # launch word.
    assert not _launches_a_tests_file(
        'import subprocess\nsubprocess.runner(["python3", "docs/x.py"])\n')
    # The two names beyond the shadowed guard's five; the list form is the only
    # one that carries a suite path as an argument.
    assert _launches_a_tests_file(
        'import subprocess\n'
        'subprocess.getoutput(["python3", "tests/test_x.py"])\n')
    assert _launches_a_tests_file(
        'import subprocess\n'
        'subprocess.getstatusoutput(["python3", "tests/test_x.py"])\n')
    # A `tests/` listing filtered at run time reaches no predicate here.
    assert not _launches_a_tests_file(
        "import subprocess\n"
        "subprocess.run(['git', 'ls-files', '--', 'tests/'])\n")
    # The walk descends into the argument expression.
    assert _launches_a_tests_file(
        'import glob, subprocess, sys\n'
        'subprocess.run([sys.executable,'
        ' glob.glob("tests/test_x.py")[0]])\n')


def test_the_runnerhood_rule_finds_every_runner_in_the_set(tmp):
    del tmp
    assert not _launches_a_tests_file(
        "import subprocess\n"
        "subprocess.run(['git', '-C', str(t), 'ls-files', '-z', '--',"
        " 'tests/'])\n")
    assert _launches_a_tests_file(
        'import subprocess, sys\n'
        'subprocess.run([sys.executable, "tests/test_x.py"])\n')


def test_a_job_running_pytest_over_the_tree_is_in_the_policed_set(tmp):
    # pytest finds every suite, and so does test-ratchet's run step; over named
    # files it is route (a), not policed here.
    del tmp
    runners = _suite_runners(_tracked_scripts(ROOT))
    for step, policed in (('run: python -m pytest -n auto tests/', True),
                          ('run: pytest -n auto', True),
                          ('run: pytest --ignore tests/test_b.py', True),
                          ('run: pytest tests/test_a.py -x tests/', True),
                          ('run: python -m pytest tests/test_a.py', False),
                          ('uses: Nitjsefnie-Actions/test-ratchet/run@v2',
                           True),
                          ('uses: Nitjsefnie-Actions/test-ratchet/plan@v2',
                           False)):
        workflow = ('jobs:\n  suites:\n    runs-on: ubuntu-latest\n'
                    f'    steps:\n      - {step}\n')
        jobs = _jobs_running_suites(workflow, runners)
        assert ('suites' in jobs) is policed, (step, jobs)
