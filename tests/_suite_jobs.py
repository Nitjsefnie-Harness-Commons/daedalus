"""Which workflow jobs reach the test suites, read off what the jobs run."""
import ast
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _wfgraph import _job_names  # noqa: E402
from _yamlsteps import complete_job_mapping  # noqa: E402

# Not a predicate over the sanctioned runners' basenames: a third runner, a
# `.yaml` workflow, a `uses:` step or a shell loop over `tests/*.py` would
# slip past it. `_suite_step` reads a step's resolved inputs and follows the
# tracked file it runs. Two limits are bounds on the walk: a step that merely
# NAMES a runner (a `--help` probe) counts as reaching the tree, and a step
# running a file the walk cannot read (a shell wrapper) reaches nothing, which
# `_unclassifiable_steps` surfaces instead of fixing.
ROOT = _util.ROOT
WORKFLOW_DIR = ROOT / '.github' / 'workflows'
# A job whose suites it FINDS: a suite added tomorrow walks through it, so
# it has to install what the suites skip on.
RUNNER = 'runner'
# A job whose suites it NAMES: a new suite cannot reach it, so the only
# obligation is keeping the list.
NAMES = 'names'
# `tests/` covers a path and a glob; the trailing alternative covers the bare
# directory at the end of a command (`unittest discover -s tests`). A bare
# `tests` mid-sentence is not a path, so it must reach end of line or a quote.
SUITE_TREE = re.compile(r"""(?<![\w/.-])tests(?:/|[\s'")\\]*(?:#.*)?$)""")
PYTEST = re.compile(r'(?:py\.test|pytest(?:-3)?)(?![\w.=-])([^;&|)\n]*)')
# The whole universe of extensions this walk resolves: a step naming a file
# with another extension is silent downstream, not refused. The shells are on
# it because the `suites` matrix runs `windows-latest` beside two POSIX
# runners.
_PATH_EXTENSIONS = ('py', 'sh', 'bash', 'mk', 'ps1', 'bat', 'cmd',
                    'json', 'yml', 'yaml', 'toml', 'ini', 'cfg')
SCRIPT_PATH = re.compile(
    rf'(?<![\w./$-])[\w./-]+\.(?:{"|".join(_PATH_EXTENSIONS)})')
BUILD_FILES = ('Makefile', 'makefile', 'tox.ini', 'justfile', 'Justfile')
_DISCOVERS = ('glob', 'rglob', 'iterdir', 'walk', 'listdir')
_LAUNCHES = ('run', 'Popen', 'check_call', 'check_output', 'call', 'system',
             'run_path', 'run_module', 'open', 'main', 'load', 'execute')
_RUNNER_CACHE = {}


def _job_steps(workflow, job):
    mapping = complete_job_mapping(workflow, job)
    assert mapping is not None, f'the workflow has no {job} job'
    return mapping.get('steps') or []


def _ordered_job_runs(workflow, job):
    return [step.get('run', '') for step in _job_steps(workflow, job)]


def _step_inputs(step):
    # `uses:` and `with:` count too: a composite action or a path passed in
    # `with:` reaches the suites without `run:` saying so.
    parts = [str(step.get(key) or '') for key in ('run', 'uses', 'with')]
    return '\n'.join(parts)


def _names_suite_tree(text):
    return any(SUITE_TREE.search(line) for line in text.splitlines())


def _pytest_finds_suites(text):
    # pytest discovers the tree itself (`testpaths` with no path), so a launch
    # lists its suites only when every word after it is a `tests/...py` path;
    # any other word, an option included, reads as collecting.
    for match in PYTEST.finditer(text.replace('\\\n', ' ')):
        words = match.group(1).split()
        if not words or not all(re.fullmatch(r'tests/[\w/.-]+\.py', word)
                                for word in words):
            return True
    return False


def _tracked(token):
    # Leading components are dropped because a job may check its tree out
    # under a prefix that exists only on the runner; the first tracked file
    # wins, so `tests/test_x.py` never resolves to a top-level `test_x.py`.
    parts = [part for part in token.lstrip('./').split('/') if part]
    while parts:
        candidate = ROOT.joinpath(*parts)
        if candidate.is_file():
            return candidate
        parts = parts[1:]
    return None


def _named_files(text):
    found = set()
    for token in SCRIPT_PATH.findall(text):
        path = _tracked(token)
        if path is not None:
            found.add(path)
    for name in BUILD_FILES:
        if re.search(rf'(?<![\w./-]){re.escape(name)}(?![\w.-])', text):
            found.add(ROOT / name)
    return found


def _runs_suites(path):
    # Both facts are required: a type checker enumerates `tests/` without
    # running anything, and a script runs processes without looking at the
    # tree. The conjunction is a property of the module, not its name.
    if path in _RUNNER_CACHE:
        return _RUNNER_CACHE[path]
    enumerates = launches = False
    try:
        tree = ast.parse(path.read_text(encoding='utf-8'))
    except (OSError, SyntaxError, ValueError):
        _RUNNER_CACHE[path] = False
        return False
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _called_name(node)
        if name in _LAUNCHES:
            launches = True
        elif name in _DISCOVERS and _mentions_suite_tree(node):
            enumerates = True
    _RUNNER_CACHE[path] = enumerates and launches
    return _RUNNER_CACHE[path]


def _called_name(node):
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return node.func.id if isinstance(node.func, ast.Name) else ''


def _mentions_suite_tree(node):
    # The receiver counts too: in `(ROOT / 'tests').glob('test_*.py')` the
    # arguments alone never mention `tests`.
    for part in ast.walk(node):
        if (isinstance(part, ast.Constant) and isinstance(part.value, str)
                and SUITE_TREE.search(part.value)):
            return True
    return False


def _suite_step(workflow, job):
    """`(index, mechanism)` for the first step reaching the suites, or None.

    The index matters: a `setup-node` after `python -m pytest` declares
    nothing, so every ordering question asks here rather than re-walking the
    steps. Blind to reach decided outside the repository (a remote `uses:`
    composite action, a container image's entry point).
    """
    for index, step in enumerate(_job_steps(workflow, job)):
        inputs = _step_inputs(step)
        if _pytest_finds_suites(inputs):
            return index, RUNNER
        if _names_suite_tree(inputs):
            return index, NAMES
        if any(_runs_suites(path) for path in _named_files(inputs)):
            return index, RUNNER
    return None


def _action_name(step):
    # The ref is dropped so a pin bump does not touch a second control;
    # `''` for a step that runs a command.
    uses = str(step.get('uses') or '').strip()
    return uses.split('@', 1)[0] if uses else ''


def _declarations_before(workflow, job, index):
    # The step's `if:` (or '') rides along: a step guarded by
    # `if: matrix.python == '3.99'` names an action that runs on no cell.
    return [(_action_name(step), str(step.get('if') or ''))
            for step in _job_steps(workflow, job)[:index]
            if _action_name(step)]


def _actions_before(workflow, job, index):
    steps = _declarations_before(workflow, job, index)
    return {name for name, condition in steps if not condition}


def _readable(path):
    # Python only: `_runs_suites` is `ast.parse`, so a `.sh` wrapper reads as
    # "not a runner" and a job can reach the suites through it unnoticed.
    if path.suffix != '.py':
        return False
    try:
        ast.parse(path.read_text(encoding='utf-8'))
    except (OSError, SyntaxError, ValueError):
        return False
    return True


# Files an interpreter RUNS: a step naming one may reach the suites, which
# this walk cannot tell; a step naming a manifest is inert.
_SCRIPT_SHAPES = ('.sh', '.bash', '.mk', '.ps1', '.bat', '.cmd')
# The rest of `_PATH_EXTENSIONS`; a control holds the two sets and `.py` to
# partitioning it.
_INERT_SHAPES = ('.json', '.yml', '.yaml', '.toml', '.ini', '.cfg')


def _executable_shape(path):
    return path.suffix in _SCRIPT_SHAPES or path.name in BUILD_FILES


def _unclassifiable_steps():
    """`(source, job, step, path)` for each step naming an unreadable file.

    Right for a data file, silent for a shell wrapper that runs suites; the
    set is returned whole so a control can hold the difference.
    """
    found = []
    for source in sorted(WORKFLOW_DIR.glob('*.yml')) + sorted(
            WORKFLOW_DIR.glob('*.yaml')):
        workflow = source.read_text(encoding='utf-8')
        for job in _job_names(workflow):
            for index, step in enumerate(_job_steps(workflow, job)):
                for path in sorted(_named_files(_step_inputs(step))):
                    if not _readable(path):
                        found.append((source.name, job, index, path))
    return found


def _runner_doors():
    # The `runner` half of `_door_jobs`, derived once for both control files.
    return [door for door in _door_jobs() if door[3] == RUNNER]


def _door_jobs():
    sources = sorted(WORKFLOW_DIR.glob('*.yml')) + sorted(
        WORKFLOW_DIR.glob('*.yaml'))
    found = []
    for source in sources:
        workflow = source.read_text(encoding='utf-8')
        for job in _job_names(workflow):
            reach = _suite_step(workflow, job)
            if reach is not None:
                runs = _ordered_job_runs(workflow, job)
                found.append((source.name, job, runs, reach[1]))
    return found
