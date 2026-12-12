#!/usr/bin/env python3
"""The type checker's scope is the whole tree minus a stated exclusion list."""
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402

ROOT = _util.ROOT
CONFIG = ROOT / 'pyrightconfig.json'
CONFIG_TESTS = ROOT / 'pyrightconfig.tests.json'

GLOB_CHARACTERS = '*?['

EXCLUSIONS = {
    '**/__pycache__': 'compiled bytecode, not source',
    'tests': 'the suites are stdlib-only and drive deliberate bad shapes',
    '.venv': 'a local virtualenv is not repository source',
    'node_modules': 'installed JavaScript packages are not ours',
}


def _config():
    return json.loads(CONFIG.read_text(encoding='utf-8'))


def _tests_config():
    return json.loads(CONFIG_TESTS.read_text(encoding='utf-8'))


def _tracked_python():
    listed = subprocess.run(
        ['git', '-C', str(ROOT), 'ls-files', '-z', '*.py'],
        capture_output=True, check=True)
    paths = [path for path in listed.stdout.decode(
        'utf-8', 'surrogateescape').split('\0') if path]
    assert paths, 'Git returned no tracked Python files'
    return paths


def _under(path, entry):
    entry = entry.rstrip('/')
    if entry in ('.', ''):
        return True
    return path == entry or path.startswith(entry + '/')


def test_include_carries_no_glob(tmp):
    # A glob entry cannot be resolved by containment, and this suite does not
    # reimplement pyright's pattern matching, so it is refused.
    del tmp
    globbed = sorted(
        entry for entry in _config()['include']
        if any(char in entry for char in GLOB_CHARACTERS))
    assert not globbed, (
        f'pyrightconfig.json include carries glob entries {globbed}; '
        'name the directory whose contents are in scope instead, so a '
        'file cannot fall outside every pattern without a gate saying so')


def test_every_tracked_module_is_in_scope_or_excluded(tmp):
    del tmp
    config = _config()
    escaped = sorted(
        path for path in _tracked_python()
        if not any(_under(path, entry) for entry in config['include'])
        and not any(_under(path, entry) for entry in config['exclude'])
    )
    assert not escaped, (
        f'these tracked modules are neither in the type checker\'s scope '
        f'nor deliberately excluded from it: {escaped}')


def test_every_exclusion_is_one_this_suite_states_a_reason_for(tmp):
    del tmp
    excluded = sorted(_config()['exclude'])
    assert excluded == sorted(EXCLUSIONS), (
        f'pyrightconfig.json excludes {excluded}, while this suite states '
        f'a reason for {sorted(EXCLUSIONS)}; a directory leaves the type '
        'checker\'s scope by being named in both places')


def test_the_two_configs_agree_outside_their_deliberate_differences(tmp):
    del tmp
    main = _config()
    tests = _tests_config()
    deliberate = {'include', 'exclude', 'extraPaths'}
    # Sentinel rather than None, so a key missing from one config and null in
    # the other counts as a disagreement.
    absent = object()
    shared = (set(main) | set(tests)) - deliberate
    mismatched = sorted(key for key in shared
                        if main.get(key, absent) != tests.get(key, absent))
    assert not mismatched, (
        f'the two checker configs disagree on {mismatched}; every key '
        f'other than {sorted(deliberate)} must stay byte-identical, so the '
        'two scopes are one policy stated twice rather than two drifting '
        'ones')
