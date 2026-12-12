"""The workflows and published checks whose absence `ci_wait.py` refuses on."""

from datetime import datetime, timezone

DEFAULT_REPO = 'Nitjsefnie-Harness-Commons/daedalus'
REQUIRED_WORKFLOWS = frozenset({'tests'})
PUBLISHED_CHECKS = frozenset({'gate freshness'})
# `ci_wait` aliases this; `gh_client` spells its own and a control holds the
# two equal.
ACCEPTABLE = frozenset({'success', 'neutral', 'skipped'})
OLDEST = datetime.min.replace(tzinfo=timezone.utc)


def _workflow_of(run):
    return run.get('workflow_id') or run.get('path')


def _started_key(run):
    text = run.get('run_started_at') or run.get('created_at')
    stamp = OLDEST
    if text:
        try:
            stamp = datetime.fromisoformat(str(text).replace('Z', '+00:00'))
        except ValueError:
            stamp = OLDEST
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp, int(run.get('id') or 0)


def superseded(run, runs):
    # A run with neither id nor path (`gh_client` emits that when both are
    # null) has nothing to group on, and grouping it would let it clear
    # another run's conclusion.
    mine = _workflow_of(run)
    if not mine:
        return False
    started = _started_key(run)
    return any(_workflow_of(other) == mine and _started_key(other) > started
               for other in runs)


def judged(runs):
    # Newest run per workflow, as GitHub's required-check status reads it:
    # grouped by workflow id (path as fallback), never by run name.
    return [run for run in runs if not superseded(run, runs)]


def missing_required(runs, *, required=REQUIRED_WORKFLOWS):
    # Applies the filter itself, so a raw and a pre-filtered list give one
    # answer and a superseded run's name cannot satisfy the gate.
    return sorted(required - {run.get('name') for run in judged(runs)})


def red_published(checks, *, required=PUBLISHED_CHECKS):
    # A red check is a failure, not an absence, so this reads conclusions.
    # Only completed checks can be red: a running check of the same name
    # beside a red one must not hide it behind `waiting`.
    return [check for check in checks
            if check.get('name') in required
            and check.get('status') == 'completed'
            and check.get('conclusion') not in ACCEPTABLE]


def missing_published(checks, *, required=PUBLISHED_CHECKS):
    # Raw list, no filter: a publisher PATCHes the check run it POSTed
    # rather than adding a second one.
    return sorted(required - {check.get('name') for check in checks})


def is_default_repo(repo):
    # Compared on the resolved owner/name, case-insensitively; a query still
    # goes out as the caller spelled it.
    return repo.lower() == DEFAULT_REPO.lower()


def required_workflows(repo, named):
    # Here named gates only add to REQUIRED_WORKFLOWS, so the `tests`
    # protection is unreachable by argument; elsewhere they replace a guess.
    if not named:
        return REQUIRED_WORKFLOWS
    names = frozenset(name.strip() for name in named)
    if is_default_repo(repo):
        return REQUIRED_WORKFLOWS | names
    return names


def required_published(repo):
    # The name is one this repository's publisher chose: a fact here, a guess
    # elsewhere.
    return PUBLISHED_CHECKS if is_default_repo(repo) else frozenset()


def gate_note(repo, named):
    if named or is_default_repo(repo):
        return ''
    names = ', '.join(sorted(REQUIRED_WORKFLOWS))
    return (f'  only {names} is checked by default; --required NAME states '
            'the workflow that gates another repository')


# Nothing in this tree builds or raises it, and `ci_wait.py` never names it.
# A class of its own so an `is` test cannot read it as True, False or None.
class GateAbsent:

    def __init__(self, missing):
        self.missing = tuple(missing)

    def __repr__(self):
        return f'gate absent: {", ".join(self.missing)}'
