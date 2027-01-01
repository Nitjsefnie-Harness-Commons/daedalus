#!/usr/bin/env python3
"""Classify a CI run: documentation-only change or full change."""
import fnmatch
import json
import os
import subprocess

DOCUMENTATION_PATTERNS = ('**/*.md', 'LICENSE', '.gitignore')

# The verifier is listed because the actionlint job runs it.
WORKFLOW_PATTERNS = ('.github/workflows/**', '.github/dependabot.yml',
                     'scripts/ci/cache_action_releases.py')

# Every stable minor requires-python admits, oldest and newest included.
FULL_MATRIX = {
    'os': ['ubuntu-latest', 'windows-latest', 'macos-latest'],
    'python': ['3.14', '3.15'],
}

DOCUMENTATION_MATRIX = {'os': ['ubuntu-latest'], 'python': ['3.15']}

# Test file initials, each about half of Windows' time.
SERIAL_INITIALS = {'windows-latest': ('a-e', 'f-z')}

_HEX40 = frozenset('0123456789abcdef')

# The compare endpoint caps `files` at 300 entries; a truncated list can read
# as documentation-only.
COMPARE_FILES_CAP = 300

# The pulls files endpoint hard-caps the collection at 3000 files; a code file
# can sort beyond the cutoff unseen.
PULL_REQUEST_FILES_CAP = 3000


def matches(pattern, path):
    if pattern.startswith('**/'):
        # GitHub's `*` does not cross a `/`.
        return fnmatch.fnmatchcase(path.rsplit('/', 1)[-1], pattern[3:])
    if not any(char in pattern for char in '*?['):
        # Filter patterns are rooted: LICENSE never selects sub/LICENSE. `?`
        # and bracket classes are not implemented and fall through to the
        # refusal below.
        return pattern == path
    if (pattern.endswith('/**') and pattern[:-3]
            and not any(char in pattern[:-3] for char in '*?[]')):
        return path.startswith(pattern[:-2])
    raise ValueError(f'unsupported pattern shape: {pattern!r}')


def is_documentation(path):
    return any(matches(pattern, path) for pattern in DOCUMENTATION_PATTERNS)


def documentation_only(paths):
    return bool(paths) and all(is_documentation(path) for path in paths)


def is_workflow(path):
    return any(matches(pattern, path) for pattern in WORKFLOW_PATTERNS)


def workflows_changed(paths):
    return bool(paths) and any(is_workflow(path) for path in paths)


def _hex40(value):
    return (isinstance(value, str) and len(value) == 40
            and all(char in _HEX40 for char in value))


def _read(run, argv, cap=None):
    try:
        stdout = run(argv)
    except Exception:  # any read failure means over-run, never under-run
        return None
    paths = [line for line in stdout.splitlines() if line]
    if cap is not None and len(paths) >= cap:
        return None
    return paths or None


def changed_paths(event, run):
    repository = event.get('repository')
    if not repository:
        return None
    name = event.get('name')
    if name == 'pull_request':
        number = event.get('pull_request')
        if not (isinstance(number, str) and number.isascii()
                and number.isdigit()):
            return None
        return _read(run, [
            'gh', 'api', '--paginate', '-H', 'Cache-Control: no-cache',
            f'repos/{repository}/pulls/{number}/files', '--jq',
            '.[].filename'], cap=PULL_REQUEST_FILES_CAP)
    if name == 'push':
        before, sha = event.get('before'), event.get('sha')
        if not (_hex40(before) and _hex40(sha)) or before == '0' * 40:
            return None
        return _read(run, [
            'gh', 'api', '-H', 'Cache-Control: no-cache',
            f'repos/{repository}/compare/{before}...{sha}', '--jq',
            '.files[].filename'], cap=COMPARE_FILES_CAP)
    return None


def classify(event, run):
    paths = changed_paths(event, run)
    # Every fallback over-runs: an API failure that under-runs would merge
    # untested code, one that over-runs only wastes minutes.
    if paths is None:
        return (False, FULL_MATRIX, True,
                'could not read the changed paths; running the full matrix')
    workflows = workflows_changed(paths)
    if documentation_only(paths):
        return (True, DOCUMENTATION_MATRIX, workflows,
                f'documentation-only change: {len(paths)} paths')
    outside = sum(1 for path in paths if not is_documentation(path))
    return (False, FULL_MATRIX, workflows,
            f'{len(paths)} paths changed, {outside} outside documentation')


def event_from_environment(environ):
    return {
        'name': environ.get('GITHUB_EVENT_NAME', ''),
        'repository': environ.get('GITHUB_REPOSITORY'),
        'sha': environ.get('GITHUB_SHA'),
        'pull_request': (environ.get('DAEDALUS_PR_NUMBER')
                         or environ.get('PR_NUMBER')),
        'before': (environ.get('DAEDALUS_BEFORE_SHA')
                   or environ.get('BEFORE_SHA')),
    }


def serial_legs(matrix):
    return {'include': [
        {'os': system, 'python': python, 'initials': initials}
        for system in matrix['os'] for python in matrix['python']
        for initials in SERIAL_INITIALS.get(system, ('a-z',))]}


def write_outputs(path, documentation, matrix, workflows):
    if not path:
        return
    with open(path, 'a', encoding='utf-8') as handle:
        handle.write(f"docs_only={'true' if documentation else 'false'}\n")
        handle.write(f'matrix={json.dumps(matrix)}\n')
        handle.write(f'serial={json.dumps(serial_legs(matrix))}\n')
        handle.write(f"workflows={'true' if workflows else 'false'}\n")


def main(argv=None):
    event = event_from_environment(os.environ)

    def run(command):
        return subprocess.run(
            command, capture_output=True, text=True, check=True,
            timeout=60).stdout

    documentation, matrix, workflows, reason = classify(event, run)
    write_outputs(os.environ.get('GITHUB_OUTPUT'), documentation, matrix,
                  workflows)
    print(reason)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
