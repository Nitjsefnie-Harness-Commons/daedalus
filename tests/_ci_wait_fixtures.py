"""Run builder, frozen clock and verdict the ci_wait suites drive; not a
suite."""
# The `ci_wait` prefix avoids names suites already declare differently: `_run`
# (tests/_boundary.py's is a node-scenario runner's) and `_Clock` (one records
# attempts and may refuse, one is a settable wall clock). The verdict loader is
# not named `_ci_wait` because four modules declare that name at module scope
# and none can import this one.
import contextlib

import _util
from _repo import ROOT


def _ci_wait_run(rid, conclusion, started, workflow: int | None = 11,
                 path=None, **fields):
    # `path` replaces workflow_id; `workflow=None` leaves a run naming no
    # workflow.
    run = {
        'id': rid,
        'name': f'run {rid}',
        'status': 'completed',
        'conclusion': conclusion,
        'run_started_at': started,
        'workflow_id': workflow,
        'html_url': f'https://github.com/o/r/actions/runs/{rid}',
    }
    if path is not None:
        del run['workflow_id']
        run['path'] = path
    run.update(fields)
    return run


class _ci_wait_clock:
    """Moved only by the sleeps themselves."""

    def __init__(self, now=1000.0):
        self.now = now

    def monotonic(self):
        return self.now

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@contextlib.contextmanager
def _frozen_ci_wait_clock(mod, clock):
    # The bound is read from the client's own `time`, so faking ci_wait's clock
    # alone would compare a real clock against the fake deadline and expire at
    # once.
    real = (mod.time, mod.gh_client.time)
    mod.time = clock
    mod.gh_client.time = clock
    try:
        yield clock
    finally:
        mod.time, mod.gh_client.time = real


def _ci_wait_contract():
    # `_util.load` executes the file per call, so each verdict reads its own
    # copy of the module.
    return _util.load(
        ROOT / '.claude' / 'skills' / 'changing-daedalus' / 'ci_wait.py',
        'ci_wait_verdict_contract')


def _ci_wait_verdict(runs, checks=(), required_checks=None):
    # None means the tool's default; a suite wanting the check off passes
    # `frozenset()`.
    mod = _ci_wait_contract()
    if required_checks is None:
        required_checks = mod.PUBLISHED_CHECKS
    return mod.verdict(runs, checks, required_checks=required_checks)


def _ci_wait_state(runs, checks=()):
    # `ci_state` answers both questions in one read, so a stubbed poll must say
    # what each carried: a run list alone is a head whose publisher wrote
    # nothing.
    return (list(runs), list(checks))
