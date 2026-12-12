"""Which mechanism answers a tool a suite under `tests/` skips on."""
import email.message
import re
import sys
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _lint_tool_roles import (  # noqa: E402
    _derive_tool_roles, _tool_roles)
from _suite_jobs import (  # noqa: E402
    WORKFLOW_DIR, _action_name, _job_names, _job_steps)

ROOT = _util.ROOT
# The path, not the command: a job that checks its trees out under `head/`
# runs `head/scripts/ci/install_lint_tools.py`, which ends with the
# root-relative path, so a substring match covers both spellings.
#
# What this cannot see:
# - A step that RUNS the installer versus a comment quoting the path in a
#   `run:` block; that errs toward a red control, a cheap edit.
# - A step that runs the installer versus one that NAMES a path that does not
#   resolve from the job's directory layout. That errs toward a green control
#   over a broken job, and nothing in the tree catches it: it would need a
#   control resolving each `run:` path against a checkout layout.
INSTALLER_PATH = 'scripts/ci/install_lint_tools.py'
INSTALLER_SOURCE = ROOT / INSTALLER_PATH
# Tools the suites skip on that no job installs. Not derived: `present` is an
# assertion the tree may never reach (an assert behind a stub-environment
# condition false on every ordinary run), so a suite skipping on a binary
# nothing installs would read green. Each entry is a claim about the runner
# image.
#
# `actions/checkout` is a client of git, not a declaration of it.
#
# An entry's reason is documentation. It is legal because no action in any
# workflow names the tool, which the exempt-tool control derives from the
# workflows.
SHIPPED_BY_THE_IMAGE = {}
# Tool to the setup action a job must carry to DECLARE it: a runtime-
# distributed tool is provisioned by a step, not the installer's list.
# The action NAME, never the pinned commit, which dependabot bumps.
DECLARED_BY = {
    'node': 'actions/setup-node',
}


def _runs_installer(run):
    return INSTALLER_PATH in run


def _declared_tools():
    return frozenset(_util.load(INSTALLER_SOURCE, 'lint_installer').TOOLS)


def _declared_tool_actions():
    # `tool -> {(action, workflow)}`. A setup action names what it sets up in
    # its last segment (`actions/setup-node` declares `node`). Every action
    # in every workflow counts, not only suite-running jobs: a tool is exempt
    # only when the repository has no way to declare it anywhere.
    declared = {}
    for source in sorted(WORKFLOW_DIR.glob('*.yml')) + sorted(
            WORKFLOW_DIR.glob('*.yaml')):
        workflow = source.read_text(encoding='utf-8')
        for job in _job_names(workflow):
            for step in _job_steps(workflow, job):
                action = _action_name(step)
                if not action:
                    continue
                for word in re.findall(r'[a-z0-9]+',
                                       action.rsplit('/', 1)[-1]):
                    declared.setdefault(word, set()).add((action, source.name))
    return declared


def _mechanisms():
    return (_declared_tools() | set(SHIPPED_BY_THE_IMAGE) | set(DECLARED_BY))


def _mechanism_shares():
    return (('scripts/ci/install_lint_tools.py',
             frozenset(_declared_tools())),
            ('SHIPPED_BY_THE_IMAGE', frozenset(SHIPPED_BY_THE_IMAGE)),
            ('DECLARED_BY', frozenset(DECLARED_BY)))


def _mechanism_share(mechanism, sources=None):
    # Never a tool outside the mechanism: a caller indexing it with the
    # result would crash on one it does not carry.
    skipped, _present = (_tool_roles() if sources is None
                         else _derive_tool_roles(sources))
    return skipped & set(mechanism)


def _unjournalled(sources=None):
    # The RESIDUE: what no mechanism answers, kept apart from a mechanism's
    # share (`_mechanism_share`), where it would raise `KeyError`.
    # Tools the tree treats as present are not subtracted: the derivation
    # cannot tell an assert the tree always reaches from one it never does
    # (a `jq` assert behind an off stub environment would hide an uninstalled
    # `jq`).
    # `REQUIRES` is not read: its only value is the prose `'Chromium and
    # Node'`, which no job can satisfy.
    skipped, _present = (_tool_roles() if sources is None
                         else _derive_tool_roles(sources))
    return skipped - _mechanisms()


def _mechanism_residue(sources=None):
    # `sources` lets a test pass a synthetic suite without planting a file in
    # `tests/`; over one, only the residue arm means anything, because every
    # other mechanism's entry looks stale.
    skipped, _present = (_tool_roles() if sources is None
                         else _derive_tool_roles(sources))
    shares = _mechanism_shares()
    answered = {tool for _name, tools in shares for tool in tools}
    residue = sorted(skipped - answered)
    overlap = sorted(tool for tool in skipped
                     if sum(tool in tools for _name, tools in shares) > 1)
    stale = sorted((name, sorted(tools - skipped))
                   for name, tools in shares if tools - skipped)
    return residue, overlap, stale


class _Fetched:
    """A context manager over one payload, allowing one bounded read."""

    def __init__(self, payload):
        self.payload = payload
        self.reads = 0

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size):
        self.reads += 1
        assert self.reads == 1, (
            f'the installer read the response {self.reads} times; this '
            'models one bounded read and refuses to answer a second')
        return self.payload[:size]


class _Transfer:
    """A recording stand-in for `fetch`'s network call that asserts on any
    unmodelled call shape."""

    def __init__(self, installer, name, outcomes):
        self.expected = (f'{installer.RELEASE}/v'
                         f'{installer.ACTIONLINT_VERSION}/{name}')
        self.timeout = installer.actionlint_asset.DOWNLOAD_TIMEOUT
        self.outcomes = list(outcomes)
        self.calls = []

    def __call__(self, url, timeout=None, **rest):
        assert not rest, (
            f'the installer passed {sorted(rest)} to the fetch, which this '
            'stand-in does not model')
        assert timeout == self.timeout, (
            f'the installer passed timeout={timeout!r} where '
            f'DOWNLOAD_TIMEOUT is {self.timeout}')
        assert url == self.expected, (
            f'the installer asked for {url!r} where the asset it was given '
            f'names {self.expected!r}')
        self.calls.append(url)
        assert self.outcomes, (
            f'the installer asked for the asset {len(self.calls)} times and '
            f'this stand-in was given {len(self.calls) - 1} outcomes, so the '
            'last ask is one it cannot answer')
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return _Fetched(outcome)


def _installer_and_transfer(outcomes):
    # The asset module is returned because the network call, the pause and
    # the attempt count are its, not the installer's. `outcomes` may be a
    # callable handed the installer, to size a payload from a runtime constant.
    installer = _util.load(INSTALLER_SOURCE, 'lint_installer_retry')
    name = installer._asset_name()[0]
    if callable(outcomes):
        outcomes = outcomes(installer)
    return (installer, _Transfer(installer, name, outcomes), name,
            installer.actionlint_asset)


def _http_error(installer, code, phrase, retry_after=None):
    # The host comes from `RELEASE`: a second copy would be a deployment
    # string the release scanner reads. Headers are an
    # `email.message.Message`, as `HTTPError` declares, not a dict.
    headers = email.message.Message()
    if retry_after is not None:
        headers['Retry-After'] = str(retry_after)
    return urllib.error.HTTPError(
        f'{installer.RELEASE}/v{installer.ACTIONLINT_VERSION}/not-the-asset',
        code, phrase, headers, None)
