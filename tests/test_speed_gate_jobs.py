#!/usr/bin/env python3
"""A pin: no tests.yml job does nothing but wait."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _wfgraph import _job_names, _tests_yml  # noqa: E402
from _yamlsteps import complete_job_mapping  # noqa: E402

# Linear: (\d+[smhd]?)+ backtracks catastrophically on a failing match.
_DURATION = r'\d+(?:[smhd]\d*)*'

_WAIT = (re.compile(rf'sleep(?: {_DURATION})+'),
         re.compile(rf'Start-Sleep -(?:S|Seconds)(?: {_DURATION})+'),
         re.compile(r'wait'),
         re.compile(rf'timeout {_DURATION} sleep {_DURATION}'))

# A second command is work, not a preamble.
_OPTION_LINE = re.compile(r'set (?:-\w+ )*-\w+(?: \S+)?')


def _wait_only(script):
    for raw in script.splitlines():
        # bash starts a comment only at a word-initial '#'.
        line = re.sub(r'(^|\s)#.*$', '', raw).strip()
        if not line or _OPTION_LINE.fullmatch(line):
            continue
        if not any(each.fullmatch(line) for each in _WAIT):
            return False
    return True


def wait_only_jobs(workflow):
    waiters = []
    for job in _job_names(workflow):
        runs = [step['run'] for step in
                complete_job_mapping(workflow, job).get('steps') or []
                if 'run' in step]
        assert all(isinstance(script, str) for script in runs), (
            f'job {job!r} has a run step carrying no script')
        if runs and all(_wait_only(script) for script in runs):
            waiters.append(job)
    return waiters


_SYNTHETIC = """\
jobs:
  compile:
    steps:
      - uses: actions/checkout@v4
  stall:
    steps:
      - run: |
          set -euo pipefail

          # wait for the service
          sleep 300
  mixed:
    steps:
      - run: echo doing-real-work
      - run: sleep 300
"""

_WAIT_SCRIPTS = (
    'sleep 300',
    'sleep 300s',
    'sleep 2m30s',
    'sleep 5m 30s',
    'Start-Sleep -S 60s',
    'Start-Sleep -Seconds 90',
    'wait',
    'timeout 300 sleep 60',
)

_DROPPED_LINES = (
    '',
    '# just a note',
    'set -e',
    'set -ux',
    'set -euo pipefail',
    'set -o pipefail',
    'set -e -u -o pipefail',
    'sleep 300 # wait for the service',
    'sleep 300  # wait for the service',
    'sleep 300   ',
    'set -euo pipefail # strict',
)

_WORK_SCRIPTS = (
    'set -e; sleep 300',
    'set -euo pipefail && sleep 300',
    'echo doing-real-work',
    'sleep',
    'timeout 5 sleep $(touch marker)',
    'timeout 5m 30s sleep 300',
    'sleep 300#touch marker',
    'sleep ' + '0' * 28 + '!',
)


def test_a_run_step_carrying_no_script_is_refused_not_classified(tmp):
    del tmp
    source = 'jobs:\n  hollow:\n    steps:\n      - run:\n'
    try:
        wait_only_jobs(source)
    except AssertionError as error:
        assert 'hollow' in str(error) and 'run' in str(error), str(error)
        return
    raise AssertionError('a run step with no script was classified')


def test_the_pin_refuses_a_synthetic_waiting_job_end_to_end(tmp):
    # `mixed` (work plus wait) pins the universal quantifier: never classified.
    del tmp
    assert wait_only_jobs(_SYNTHETIC) == ['stall'], wait_only_jobs(_SYNTHETIC)
    clean = wait_only_jobs(_tests_yml())
    assert clean == [], clean


def test_wait_scripts_are_recognized(tmp):
    del tmp
    for script in _WAIT_SCRIPTS:
        assert _wait_only(script), script


def test_dropped_lines_are_skipped(tmp):
    del tmp
    for script in _DROPPED_LINES:
        assert _wait_only(script), repr(script)


def test_work_scripts_are_refused(tmp):
    del tmp
    for script in _WORK_SCRIPTS:
        assert not _wait_only(script), script
