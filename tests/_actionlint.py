"""The verdict the `actionlint` job produces, reachable from a local suite (not
collected by pytest)."""
import os
import re
import shutil
import subprocess
from pathlib import Path

import _util
from _repo import ROOT
from _wfgraph import _tests_yml
from _yamlsteps import complete_job_mapping

# actionlint reports nothing without shellcheck on PATH (exit 0 over a real
# finding), so its presence is required and its absence is a skip.
# No shellcheck version is pinned here.
# The binary resolved on PATH and the job whose env carries the pin are two
# facts that share a name.
_ACTIONLINT = 'actionlint'
_ACTIONLINT_JOB = 'actionlint'
_SHELLCHECK = 'shellcheck'
_ACTIONLINT_TIMEOUT = 300

_BINARY_ABSENT = 'actionlint-absent'
_VERSION = 'actionlint-version'
_SHELLCHECK_ABSENT = 'shellcheck-absent'
_NO_WORKFLOWS = 'no-workflows'
_UNLAUNCHABLE = 'actionlint-unlaunchable'

# Appended to a real workflow; the finding differs per platform because Windows
# runs with the shellcheck integration off.
# POSIX: a shellcheck finding, SC2183.
_PLANTED_SHELLCHECK_JOB = """
  planted-lint-finding:
    runs-on: ubuntu-latest
    steps:
      - run: |
          printf "%s %s %s\\n" one two
"""

# Windows: an actionlint-native expression finding, reported with the
# integration off:
#   `property "nothing" is not defined in object type {} [expression]`
_PLANTED_EXPRESSION_JOB = """
  planted-lint-finding:
    runs-on: ubuntu-latest
    steps:
      - if: ${{ needs.nothing.outputs.x == 1 }}
        run: echo hello
"""


def host_tool_name(name):
    # `shutil.which` resolves a PATHEXT extension on Windows and only the bare
    # name elsewhere.
    return f'{name}.exe' if os.name == 'nt' else name


def planted_job():
    # Windows has the shellcheck integration off, so it plants an expression
    # finding; the test asserts the kind rather than skipping.
    return _PLANTED_EXPRESSION_JOB if os.name == 'nt' else \
        _PLANTED_SHELLCHECK_JOB


def planted_finding_marker():
    return ('property "nothing" is not defined in object type'
            if os.name == 'nt' else 'SC2183')


def _planted_finding():
    return ('claim.yml:58:9: shellcheck reported issue in this '
            'script: SC2183:warning:1:8: This format string has 3 '
            'variables, but is passed 2 arguments [shellcheck]')


def assert_planted_finding_matches_its_door():
    # Driven both ways: a test that builds only its own platform's pair cannot
    # notice the other drifting.
    seen = {}
    original = os.name
    try:
        for name in ('nt', 'posix'):
            os.name = name
            seen[name] = (planted_job(), planted_finding_marker())
    finally:
        os.name = original
    windows_job, windows_marker = seen['nt']
    assert 'needs.nothing' in windows_job, windows_job
    assert 'printf' not in windows_job, windows_job
    assert 'not defined in object type' in windows_marker, windows_marker
    posix_job, posix_marker = seen['posix']
    assert 'printf' in posix_job, posix_job
    assert 'needs.nothing' not in posix_job, posix_job
    assert posix_marker == 'SC2183', posix_marker


def _pinned_actionlint_version(job=None):
    # `job` lets a test pin another version; left out, the real workflow is
    # read.
    if job is None:
        job = complete_job_mapping(_tests_yml(), _ACTIONLINT_JOB) or {}
    env = job.get('env') or {}
    assert 'DAEDALUS_ACTIONLINT_VERSION' in env, env
    return env['DAEDALUS_ACTIONLINT_VERSION']


def _pin():
    # A second reader, independent of `_yamlsteps`, so a pin written down
    # rather than read has to disagree with something.
    found = re.findall(r'^\s*DAEDALUS_ACTIONLINT_VERSION:\s*(.*?)\s*(?:#.*)?$',
                       _tests_yml(), re.MULTILINE)
    assert len(found) == 1, found
    return found[0].strip('\'"')


def _job_step(name):
    job = complete_job_mapping(_tests_yml(), _ACTIONLINT_JOB) or {}
    found = [step.get('run', '') for step in job.get('steps', [])
             if step.get('name') == name]
    assert len(found) == 1, found
    return found[0]


def _workflow_paths(root):
    directory = root / '.github' / 'workflows'
    return sorted({*directory.glob('*.yml'), *directory.glob('*.yaml')})


def _expanded_names(tmp):
    directory = Path(tmp) / 'tree' / '.github' / 'workflows'
    directory.mkdir(parents=True)
    for name in ('named.yml', 'named.yaml', 'named.txt'):
        (directory / name).write_text('', encoding='utf-8')
    return {path.name for path in _workflow_paths(directory.parents[1])}


def _planted_workflow_tree(tmp):
    root = Path(tmp) / 'tree'
    directory = root / '.github' / 'workflows'
    directory.mkdir(parents=True)
    tracked = ROOT / '.github' / 'workflows' / 'claim.yml'
    (directory / tracked.name).write_text(
        tracked.read_text(encoding='utf-8') + planted_job(), encoding='utf-8')
    return root


def _facts(overrides):
    # The installed version defaults to the pin, so no fixture hard-codes a
    # version.
    pinned = _pinned_actionlint_version()
    facts = {'binary': _ACTIONLINT, 'shellcheck': _SHELLCHECK,
             'installed': pinned, 'pinned': pinned, 'files': ['workflows'],
             'returncode': 0, 'output': '', 'unlaunchable': False}
    facts.update(overrides)
    return facts


def _installed_actionlint_version(binary):
    # None means it cannot start, which is not the absent binary: a broken
    # actionlint must not read as no actionlint.
    try:
        ran = subprocess.run([binary, '--version'], capture_output=True,
                             text=True, timeout=_ACTIONLINT_TIMEOUT)
    except OSError:
        return None
    return ran.stdout.split('\n', 1)[0].strip()


def shellcheck_integration_flag():
    # Windows re-derives a verdict the POSIX legs already produce and pays for
    # it: actionlint spawns one shellcheck per `run:` block, 78 here.
    # Measured on POSIX over the twelve workflow files: 449 ms integrated, 28
    # ms off, 75 ms with no shellcheck reachable.
    # actionlint's own flag disables it ("if empty, shellcheck integration will
    # be disabled"), rather than withholding the binary from PATH.
    # `os.name` is the predicate because `shutil.which` branches on it.
    return ['-shellcheck='] if os.name == 'nt' else []


def lint_scope():
    return ('actionlint structural checks, shellcheck integration DISABLED '
            'on this platform — every workflow file is linted with the '
            'integration on the POSIX legs'
            if os.name == 'nt' else
            'actionlint with the shellcheck integration, every run: block')


def shellcheck_integration_by_platform():
    # `os.name` is assigned, not mocked, because the predicate reads it;
    # restored in `finally` because it is process-wide.
    seen = {}
    original = os.name
    try:
        for name in ('nt', 'posix'):
            os.name = name
            seen[name] = (shellcheck_integration_flag(), lint_scope())
    finally:
        os.name = original
    return seen


def assert_integration_platform_scoped():
    for name, (flag, scope) in shellcheck_integration_by_platform().items():
        windows = name == 'nt'
        assert flag == (['-shellcheck='] if windows else []), f'{name}: {flag}'
        assert ('DISABLED' in scope) is windows, f'{name}: {scope}'


def assert_lint_covered(run):
    assert run['ran'] and run['files'], run
    assert run['scope'] == lint_scope(), run


def assert_pin_read_from_the_job():
    job = {'env': {'DAEDALUS_ACTIONLINT_VERSION': '9.9.9'}}
    assert _pinned_actionlint_version(job) == '9.9.9'
    assert _pinned_actionlint_version() == _pin()


def assert_other_version_is_refused():
    reason = _lint_skips({'installed': '1.6.0'})
    assert 'actionlint-version' in reason and '1.6.0' in reason, reason


def assert_empty_workflow_set_is_refused():
    assert 'no-workflows' in _lint_refuses({'files': []})


def assert_expansion_covers_both_extensions(tmp):
    assert _expanded_names(tmp) == {'named.yml', 'named.yaml'}


def assert_lint_step_covers_both_extensions():
    # Read from the step: a workflow in GitHub's other extension would start
    # the job and be silently skipped.
    _, marker, after = _tests_yml().partition('- name: actionlint\n')
    assert marker, 'the actionlint step is not named the way this reads it'
    step, _, _ = after.partition('- name: zizmor')
    for pattern in ('.github/workflows/*.yml', '.github/workflows/*.yaml'):
        assert pattern in step, (pattern, step)
    # An unmatched extension must not reach actionlint as a literal pattern,
    # and an empty directory must not read as a clean lint.
    assert 'nullglob' in step, step
    assert 'exit 1' in step, step


def _run_actionlint(binary, shellcheck, files):
    # No arguments is not a run (actionlint lints its working directory), nor
    # is a run without shellcheck.
    # `binary` is resolved here so a bare name is refused rather than raising
    # FileNotFoundError, which a runner counts as a failure.
    resolved = shutil.which(binary) if binary else None
    if not resolved or not shellcheck or not files:
        return None
    try:
        ran = subprocess.run([resolved, *shellcheck_integration_flag(),
                              *(str(path) for path in files)],
                             capture_output=True, text=True,
                             timeout=_ACTIONLINT_TIMEOUT)
    except OSError:
        return None
    return ran.returncode, ran.stdout + ran.stderr


def _resolved(name, marker):
    found = shutil.which(name)
    if not found:
        _util.skip(f'{marker}: {name} is not installed, and the run-guard is '
                   'proven against the binary it resolves, not a name')
    return found


def _unlaunchable_binary(tmp):
    # `shutil.which` accepts a file whose interpreter is missing, and exec then
    # raises the FileNotFoundError the CI legs raised.
    directory = Path(tmp) / 'unlaunchable'
    directory.mkdir()
    bogus = directory / host_tool_name(_ACTIONLINT)
    bogus.write_text('#!/nonexistent/interpreter\n', encoding='utf-8')
    bogus.chmod(0o755)
    found = shutil.which(_ACTIONLINT, path=str(directory))
    assert found, 'the fixture did not resolve, so it proves nothing'
    return found


def _assert_caller_refuses_unlaunchable(binary):
    # A skip would be wrong: skips are for an absent tool, so this fails on a
    # skip as on a clean verdict.
    try:
        _lint_workflows(ROOT, actionlint=binary)
    except _util.Skipped as skip:
        raise AssertionError(
            'the production caller skipped a present, unlaunchable binary: '
            f'{skip}') from None
    except AssertionError as error:
        assert _UNLAUNCHABLE in str(error), error
        return
    raise AssertionError('the production caller reported a clean lint from a '
                         'binary that cannot start')


def _assert_unlaunchable_binary_is_a_refusal(tmp):
    # Both the guard and `_lint_workflows`, which would raise at a launch site
    # the guard does not cover.
    found = _unlaunchable_binary(tmp)
    assert _run_actionlint(found, _SHELLCHECK, [found]) is None
    _assert_caller_refuses_unlaunchable(found)


def _assert_run_guard_both_ways():
    # The present half proves the guard refuses on a shellcheck absence and not
    # every run.
    binary = _resolved(_ACTIONLINT, _BINARY_ABSENT)
    shellcheck = _resolved(_SHELLCHECK, _SHELLCHECK_ABSENT)
    files = _workflow_paths(ROOT)
    assert _run_actionlint(binary, None, files) is None
    assert _run_actionlint(binary, shellcheck, files)


def _assert_actionlint_clean(facts):
    # Takes facts rather than running, so every arm is reachable without either
    # binary.
    binary, shellcheck, installed = (
        facts['binary'], facts['shellcheck'], facts['installed'])
    pinned, files = facts['pinned'], facts['files']
    returncode, output = facts['returncode'], facts['output']
    unlaunchable = facts['unlaunchable']
    if not binary:
        _util.skip(
            f'{_BINARY_ABSENT}: actionlint is not installed; the actionlint '
            f'job pins {pinned} and a lint this machine cannot run is not a '
            'pass')
    # Ahead of the version arm: a binary that cannot start reports no version
    # and would read as a skip claiming it is absent.
    assert not unlaunchable, (
        f'{_UNLAUNCHABLE}: {binary} is on PATH and cannot be started, so no '
        'lint ran and none is reported')
    assert files, (
        f'{_NO_WORKFLOWS}: no workflow files matched under .github/workflows; '
        'refusing to report a clean lint over an empty set')
    if installed != pinned:
        _util.skip(
            f'{_VERSION}: actionlint {installed} is installed and the '
            f'actionlint job pins {pinned}; another binary is another '
            "signal, not this job's verdict")
    if not shellcheck:
        _util.skip(
            f'{_SHELLCHECK_ABSENT}: shellcheck is not installed, and '
            'actionlint reports nothing without it — every run: block goes '
            'unchecked while its exit code stays 0')
    assert returncode == 0, f'actionlint exited {returncode}:\n{output}'


def _lint_skips(overrides):
    try:
        _assert_actionlint_clean(_facts(overrides))
    except _util.Skipped as error:
        return str(error)
    raise AssertionError(f'the run {overrides} reported a verdict')


def _lint_refuses(overrides):
    try:
        _assert_actionlint_clean(_facts(overrides))
    except AssertionError as error:
        return str(error)
    raise AssertionError(f'the run {overrides} reported clean')


def _lint_workflows(root, actionlint=None):
    # `actionlint` lets a test pass a binary that resolves but cannot start,
    # which `shutil.which` cannot tell from a working one.
    pinned = _pinned_actionlint_version()
    binary = (shutil.which(_ACTIONLINT) if actionlint is None else actionlint)
    shellcheck = shutil.which(_SHELLCHECK)
    files = _workflow_paths(root)
    outcome = _run_actionlint(binary, shellcheck, files)
    installed = _installed_actionlint_version(binary) if binary else None
    scope = lint_scope()
    _assert_actionlint_clean({
        'binary': binary, 'shellcheck': shellcheck,
        'installed': installed,
        'unlaunchable': bool(binary) and installed is None,
        'pinned': pinned, 'files': files,
        'returncode': outcome[0] if outcome else None,
        'output': outcome[1] if outcome else ''})
    return {'scope': scope, 'ran': outcome is not None,
            'files': [str(path) for path in files]}


def assert_the_cache_release_step_is_shaped_as_declared():
    # Decoded scalars, not substrings, so a dropped env or narrowed condition
    # cannot hide behind a lookalike.
    steps = (complete_job_mapping(_tests_yml(), _ACTIONLINT_JOB)
             or {})['steps']
    matches = [
        (index, step) for index, step in enumerate(steps)
        if step.get('name')
        == 'Verify the actions/cache release annotations upstream']
    assert len(matches) == 1, matches
    index, step = matches[0]
    assert step.get('run') == 'python3 scripts/ci/cache_action_releases.py', (
        step)
    assert step.get('if') == '${{ !cancelled() }}', step
    assert step.get('env') == {'GH_TOKEN': '${{ github.token }}'}, step
    zizmor = [i for i, s in enumerate(steps) if s.get('name') == 'zizmor']
    assert zizmor and index > zizmor[0], (index, zizmor)
