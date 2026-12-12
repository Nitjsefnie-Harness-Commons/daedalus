#!/usr/bin/env python3
"""The binaries a suite skips on must be installed in every job that runs
it."""
import hashlib
import os
import re
import shutil
import sys
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _actionlint import _job_step as _actionlint_job_step  # noqa: E402
from _lint_tool_mechanisms import (  # noqa: E402
    INSTALLER_PATH, INSTALLER_SOURCE, _Transfer, _declared_tools,
    _http_error, _installer_and_transfer, _runs_installer, _unjournalled)
from _lint_tool_roles import (  # noqa: E402
    BOTH_ON, GUARDED_ON, REQUIRED_ON, _PREAMBLE, _derive_tool_roles,
    _tool_roles)
from _suite_jobs import NAMES, _door_jobs, _runner_doors  # noqa: E402
from _wfgraph import _tests_yml  # noqa: E402

ROOT = _util.ROOT
LINT_TOOLS_ENV = 'DAEDALUS_LINT_TOOLS'
# Doors that name a fixed list of suites rather than finding them: a new suite
# cannot enter
# through one, so each entry owes only that its list stays true.
SUITE_DOORS: dict[tuple[str, str], str] = {
    ('size-baseline.yml', 'size-baseline'):
        'runs no suite: its only tests/ references are size-ratchet '
        "inputs, the ceiling override 'tests/: 700' and the tree budget "
        "'tests/', so the fixed list it names is empty",
    ('tests.yml', 'plan'):
        'runs no suite: test-ratchet plan only splits the files its tests '
        'glob matches into shards, and the test job runs them',
}


def test_every_spelling_of_an_absence_guard_is_read_as_one_operation(tmp):
    # Driven through the derivation, not planted in `tests/`, where every shape
    # would be a
    # tracked change. `GUARDED_ON` is a list of witnesses, not a completeness
    # claim: a shape
    # nobody thought of fails nothing.
    del tmp
    for label, body in GUARDED_ON.items():
        skipped, present = _derive_tool_roles([_PREAMBLE + body + '\n'])
        assert 'gojq' in skipped, (
            f'the {label} spelling puts no tool in the skip set, so a suite '
            'written that way is invisible to this control and its binary '
            f'needs no install: skipped={sorted(skipped)}, '
            f'present={sorted(present)}')


def test_an_asserted_tool_is_a_requirement_and_not_a_skip(tmp):
    # Reading any mention of the name as a skip would file `assert found,
    # '...'` as a tolerated absence.
    del tmp
    for label, body in REQUIRED_ON.items():
        skipped, present = _derive_tool_roles([_PREAMBLE + body + '\n'])
        assert 'gojq' in present, (
            f'the {label} shape puts no tool in the present set: '
            f'skipped={sorted(skipped)}, present={sorted(present)}')


def test_a_tool_the_tree_also_asserts_is_still_required(tmp):
    # The required set is not `skipped - present`: the derivation cannot tell
    # an assert the
    # tree always reaches from one behind a condition false on every ordinary
    # run, so under
    # that subtraction jq (asserted behind `needs_jq_stub`) would stay green
    # with no job
    # installing it. A FileNotFoundError skip would be read as a decided-absent
    # tool.
    del tmp
    for label, body in BOTH_ON.items():
        source = [_PREAMBLE + body + '\n']
        skipped, present = _derive_tool_roles(source)
        assert 'gojq' in _unjournalled(source), (
            f'the {label} shape leaves gojq out of the required set: '
            f'skipped={sorted(skipped)}, present={sorted(present)}')


def _require_resolvable(tools):
    # A skip would read as a pass, hiding a broken install.
    missing = [tool for tool in tools if shutil.which(tool) is None]
    assert not missing, (
        f'the installer recorded {", ".join(missing)} in ${LINT_TOOLS_ENV}, '
        f'and {", ".join(missing)} does not resolve on PATH. A suite that '
        'skips on one of them skips silently here, so this is a failure and '
        'not a skip: fix the install step, not this control')


def test_every_suite_running_job_installs_the_tools_its_suites_may_skip_on(
        tmp):
    # `needs:` shares no environment between jobs, so an installer step in one
    # job leaves the
    # others skipping silently. The job set is derived, not the two runner
    # basenames.
    del tmp
    found = _runner_doors()
    # Guards against a vacuous enumeration.
    assert len(found) >= 2, (
        f'only {len(found)} job(s) find their suites, so this control is '
        'reading a set too small to be the whole set of them: '
        f'{[(source, job) for source, job, _, _ in found]}')
    declared = ', '.join(sorted(_declared_tools()))
    unjournalled = sorted(_unjournalled())
    assert not unjournalled, (
        f'the suites under tests/ skip on {", ".join(unjournalled)}, and '
        'no job installs them, so a suite-running job on a runner without '
        'them skips in silence on every leg; '
        f'scripts/ci/install_lint_tools.py declares {declared}, and the '
        'next binary a suite skips on has to be added there, or declared '
        'in DECLARED_BY with the setup action a job must carry, or listed '
        'in SHIPPED_BY_THE_IMAGE with the reason no job has to install it')
    for source, job, runs, _mechanism in found:
        assert any(_runs_installer(run) for run in runs), (
            f'the {job} job in {source} finds its suites by discovery, so a '
            'suite added tomorrow reaches it whatever it is called; the '
            f'suites it finds skip on {_unjournalled_sentence()}, and the '
            f'job never runs {INSTALLER_PATH!r}, so on a runner without '
            'them those suites skip instead of running and the job reports '
            'green')


def _unjournalled_sentence():
    # The derived set, not the installer's declaration, which may list a tool
    # no suite skips on.
    unjournalled = sorted(_unjournalled())
    return (', '.join(unjournalled) if unjournalled
            else 'no tool this control can currently derive')


def test_the_installer_declares_a_tool_and_the_suites_state_one(tmp):
    del tmp
    skipped, present = _tool_roles()
    assert skipped, (
        'no suite skips on a missing tool, so the tool set this control '
        'derives from tests/ is empty and the control is satisfied by a set '
        'with nothing in it; has the skip idiom moved?')
    assert _declared_tools(), (
        f'{INSTALLER_PATH!r} declares no tools, so it installs nothing and '
        'every job that runs it gains a step and no tool')
    assert present, (
        'no suite treats a tool as unconditionally required either, so the '
        'second half of the derivation is reading an empty set: the two '
        'channels together are what tells a binary a job must install from '
        'one the suite fails loudly without, and one of them going empty '
        'means the recogniser that fills it has stopped recognising')


def test_no_job_reaches_the_suites_by_a_door_this_control_does_not_name(tmp):
    # `_door_jobs` cannot see a route whose reach lives outside this repository
    # (a composite
    # action, a container entry point). A `runner` door finds its suites and is
    # held to the
    # installer step by the control above; a `names` door runs a fixed list and
    # owes only that
    # the list stays true.
    del tmp
    named_doors = {(source, job) for source, job, _runs, mechanism
                   in _door_jobs() if mechanism == NAMES}
    residue = named_doors - set(SUITE_DOORS)
    stale = set(SUITE_DOORS) - named_doors
    assert not residue and not stale, (
        'doors into the suite tree that reach the suites by naming them and '
        f'SUITE_DOORS does not account for: {sorted(residue)}; entries in '
        f'SUITE_DOORS that are no longer such a door: {sorted(stale)}. A '
        'door that FINDS its suites needs no entry — the control above '
        'holds it to the installer step. A door that NAMES them carries a '
        'fixed list, so name it here with that fact, and say what the list '
        'is, because nothing new can reach a job that does not glob.')


def test_every_tool_the_installer_recorded_resolves_on_path(tmp):
    # Gated on the variable the installer writes, so it reaches only the `test`
    # and `publish`
    # jobs in `tests.yml` and `release.yml`. Off such a leg it is a skip with a
    # reason, so a
    # log tells "ran" from "did not run".
    del tmp
    recorded = os.environ.get(LINT_TOOLS_ENV)
    if recorded is None:
        _util.skip(
            f'${LINT_TOOLS_ENV} is unset, so the installer has not run on '
            'this leg and there is nothing recorded to resolve; the static '
            'halves of this file still gate')
    _require_resolvable(tuple(tool for tool in recorded.split(',') if tool))


def test_a_recorded_tool_path_cannot_find_is_reported_as_a_failure(tmp):
    # The gate above runs only where the installer ran, so its failure branch
    # is driven here.
    del tmp
    absent = 'daedalus-no-such-tool'
    try:
        _require_resolvable((absent,))
    except AssertionError as error:
        assert absent in str(error), error
    else:
        raise AssertionError(
            f'{absent!r} does not resolve on PATH and the check passed it; '
            'the check is the last thing standing between a broken install '
            'and a green suite job')


def test_the_installed_build_is_the_one_the_actionlint_job_pins(tmp):
    # The workflow-lint suites compare the job's pin against the installed
    # binary and skip on
    # a mismatch, and a skip counts as a pass, so a pin drift is silent
    # anywhere but here.
    del tmp
    installer = _util.load(INSTALLER_SOURCE, 'lint_installer_pins')
    job = _tests_yml()
    pinned = re.findall(
        r'^\s*DAEDALUS_ACTIONLINT_VERSION:\s*(.*?)\s*(?:#.*)?$',
        job, re.MULTILINE)
    assert len(pinned) == 1, pinned
    assert pinned[0].strip('\'"') == installer.ACTIONLINT_VERSION, (
        'the actionlint job pins '
        f'{pinned[0].strip(chr(39) + chr(34))} and the installer installs '
        f'{installer.ACTIONLINT_VERSION}; the workflow-lint suites SKIP when '
        'the two disagree, so a divergence here is a green run that linted '
        'nothing')
    # Compare the base on a non-comment line, exactly one: the run block is a
    # `>-` scalar that
    # keeps its `#` lines, so a comment quoting the old URL would satisfy a
    # substring check.
    # Reads lines, not shell: a base assembled from parts or split across a
    # continuation is
    # refused (over-refusal is the safe direction), and a step that fetches
    # elsewhere through
    # another variable is unseen, though the pinned sha256 still fails on
    # foreign bytes.
    downloaded = [line.strip() for line
                  in _actionlint_job_step('Install actionlint').splitlines()
                  if not line.lstrip().startswith('#')]
    bases = {line for line in downloaded if 'releases/download' in line}
    assert len(bases) == 1, (
        f'the install step names {len(bases)} release bases, and this '
        f'control reads one line rather than a shell: {sorted(bases)}')
    assert installer.RELEASE in bases.pop(), (
        f'the install step names a release base that is not '
        f'{installer.RELEASE!r}, so the checksum table the installer '
        'verifies belongs to a different release than the job downloads: a '
        'match on the version alone would install one build and lint with '
        'another')


def test_a_transient_transfer_failure_is_retried_and_the_next_attempt_serves(
        tmp):
    # The payload is the second attempt's, so a loop that kept the first
    # failure fails on value as well as count.
    del tmp
    for failures in (
            [urllib.error.URLError(TimeoutError('timed out')),
             b'the asset bytes'],
            lambda i: [_http_error(i, 500, 'Internal Server Error'),
                       b'the asset bytes']):
        _, transfer, name, asset = _installer_and_transfer(failures)
        with (mock.patch.object(asset.urllib.request, 'urlopen', transfer),
              mock.patch.object(asset.time, 'sleep', lambda seconds: None)):
            payload = asset.fetch(name)
        assert payload == b'the asset bytes', (
            f'fetch returned {payload!r} where the second attempt served '
            "b'the asset bytes'")
        assert len(transfer.calls) == 2, (
            f'the transfer failed transiently and was asked '
            f'{len(transfer.calls)} time(s); one ask fails the install step, '
            'which is the defect this retry is for')


def test_the_attempt_count_is_the_bound_and_the_last_failure_is_what_raises(
        tmp):
    # The pause is recorded, not stubbed: this is the one row that reaches the
    # attempt with no retry left.
    del tmp
    installer = _util.load(INSTALLER_SOURCE, 'lint_installer_retry')
    asset = installer.actionlint_asset
    name = installer._asset_name()[0]
    failures = [urllib.error.URLError(TimeoutError(f'attempt {n}'))
                for n in range(1, asset.DOWNLOAD_ATTEMPTS + 1)]
    transfer = _Transfer(installer, name, failures)
    waits = []
    with (mock.patch.object(asset.urllib.request, 'urlopen', transfer),
          mock.patch.object(asset.time, 'sleep', waits.append)):
        raised = None
        try:
            asset.fetch(name)
        except BaseException as why:  # noqa: BLE001 - the exit is the subject
            raised = why
    assert isinstance(raised, urllib.error.URLError), (
        f'every attempt failed and what came out was '
        f'{type(raised).__name__}: {raised}')
    assert raised is failures[-1], (
        f'what came out was {raised!r} rather than the last failure '
        f'{failures[-1]!r}; the loop must propagate the object the final '
        'attempt threw, because the traceback naming fetch and urlopen is '
        'what makes a dead install step diagnosable')
    assert len(transfer.calls) == asset.DOWNLOAD_ATTEMPTS, (
        f'the transfer was asked {len(transfer.calls)} times and failed '
        f'every time, against DOWNLOAD_ATTEMPTS='
        f'{asset.DOWNLOAD_ATTEMPTS}')
    assert waits == [2, 4], (
        f'the recorded pauses were {waits} on a transfer that then failed '
        'for good; the attempt that raises is not followed by another, and '
        'waiting after it would put the longest pause on the path that has '
        'already given up')


def test_a_digest_mismatch_is_refused_on_the_transfer_it_fetched(tmp):
    # One call: a digest mismatch is not a transient failure, and asking again
    # gets the same bytes.
    del tmp
    payload = b'bytes that are not the pinned release asset'
    installer, transfer, _, asset = _installer_and_transfer([payload])
    with mock.patch.object(asset.urllib.request, 'urlopen', transfer):
        raised = None
        try:
            installer.install_actionlint()
        except SystemExit as why:
            raised = why
    assert raised is not None, (
        'installing an asset whose digest is not the pinned one installed it; '
        'the refusal is a SystemExit, which is what keeps it out of the '
        'retried set')
    assert len(transfer.calls) == 1, (
        f'a refused digest was asked for {len(transfer.calls)} times; it is '
        'a verdict on the bytes served, and asking again serves the same ones')
    digest = hashlib.sha256(payload).hexdigest()
    assert digest in str(raised.code), (
        f'the refusal names {raised.code!r} and not the digest of the payload '
        f'the transfer served ({digest}), so _verify did not run on those '
        'bytes')


def test_an_oversize_payload_is_refused_after_one_call(tmp):
    # The call count is asserted too: a loop that caught its own size refusal
    # would ask again.
    del tmp
    installer, transfer, _, asset = _installer_and_transfer(
        lambda i: [b'x' * (i.MAX_TRANSFER + 1)])
    with mock.patch.object(asset.urllib.request, 'urlopen', transfer):
        raised = None
        try:
            asset.fetch(installer._asset_name()[0])
        except SystemExit as why:
            raised = why
    assert raised is not None, (
        'a payload one byte over MAX_TRANSFER installed without a refusal')
    assert len(transfer.calls) == 1, (
        f'the oversize payload was asked for {len(transfer.calls)} times; a '
        'verdict on the bytes served is not a transfer worth asking again')
    assert str(installer.MAX_TRANSFER) in str(raised.code), (
        f'the refusal {raised.code!r} does not name the ceiling it enforced '
        f'({installer.MAX_TRANSFER})')


def test_a_4xx_is_asked_once_and_propagates(tmp):
    del tmp
    _, transfer, name, asset = _installer_and_transfer(
        lambda i: [_http_error(i, 404, 'Not Found')])
    waits = []
    with (mock.patch.object(asset.urllib.request, 'urlopen', transfer),
          mock.patch.object(asset.time, 'sleep', waits.append)):
        raised = None
        try:
            asset.fetch(name)
        except urllib.error.HTTPError as why:
            raised = why
    assert raised is not None, (
        'a 404 was not raised as an HTTPError, so the status answer is not '
        'what came out of the transfer')
    assert raised.code == 404, raised.code
    assert len(transfer.calls) == 1, (
        f'a 404 was asked for {len(transfer.calls)} times; the asset is not '
        'there, and the second ask gets the same answer')
    assert waits == [], (
        f'the installer paused {waits} on a status it never retried; a '
        'verdict about the asset is not a failure worth waiting out, so the '
        'retry window belongs to the failing half of the boundary')


def test_a_retry_waits_the_window_the_status_asked_for(tmp):
    # `time.sleep` is recorded, so the value passed is asserted, not elapsed
    # time. The transfers
    # cover a Retry-After under the growth, between growth and ceiling, over
    # the ceiling, and unparseable.
    del tmp
    installer, transfer, name, asset = _installer_and_transfer(
        lambda i: [
            _http_error(i, 503, 'Service Unavailable', retry_after=1),
            _http_error(i, 503, 'Service Unavailable',
                        retry_after=900),
            b'the asset bytes'])
    waits = []
    with (mock.patch.object(asset.urllib.request, 'urlopen', transfer),
          mock.patch.object(asset.time, 'sleep', waits.append)):
        payload = asset.fetch(name)
    assert payload == b'the asset bytes', payload
    assert waits == [2, 10], (
        f'the recorded pauses were {waits}, where the two failing statuses '
        'carried Retry-After 1 and 900 against growths of 2 and 4. The '
        'wait is the longer of growth and header, so 1 loses to 2 and 900 '
        'wins the ceiling at 10; nothing is recorded after the attempt that '
        'served.')
    mid = _Transfer(installer, name, [
        _http_error(installer, 503, 'Service Unavailable', retry_after=7),
        _http_error(installer, 503, 'Service Unavailable', retry_after=7),
        b'the asset bytes'])
    honoured = []
    with (mock.patch.object(asset.urllib.request, 'urlopen', mid),
          mock.patch.object(asset.time, 'sleep', honoured.append)):
        asset.fetch(name)
    assert honoured == [7, 7], (
        f'the pauses were {honoured} where both statuses carried '
        'Retry-After 7, a window over the growth and under the ceiling. '
        'That is a server saying how long to wait, and it is the whole '
        'defect this change is for: waiting less asks again too soon')
    dated = _Transfer(installer, name, [
        _http_error(installer, 503, 'Service Unavailable',
                    retry_after='Wed, 21 Oct 2015 07:28:00 GMT'),
        b'the asset bytes'])
    fell_back = []
    with (mock.patch.object(asset.urllib.request, 'urlopen', dated),
          mock.patch.object(asset.time, 'sleep', fell_back.append)):
        asset.fetch(name)
    assert fell_back == [2], (
        f'the pause was {fell_back} where the status carried an HTTP-date '
        'rather than delay-seconds; there is no clock here to compare a date '
        'against, so it falls back to the backoff instead of being read as a '
        'number nobody could have checked')
