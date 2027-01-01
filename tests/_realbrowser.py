"""Driving a real Chrome with the unpacked extension loaded."""
import contextlib
import errno
import json
import shutil
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _deliveries import real_eval  # noqa: E402
from _realbrowser_errors import (CDPEvaluationError, CDPTimeout,  # noqa: E402
                                 FirstNavigationTimeout)
from _realbrowser_pages import (_fixture_request_arrived,  # noqa: E402
                                _fixture_request_marker, eval_page_server)
from _realbrowser_workers import (  # noqa: E402
    CONTROL_WORKER_PROBE, CONTROL_WORKER_SCRIPT,
    CDP_RESPONSE_DEADLINE_MS, CDP_TIMEOUT_EXIT_CODE,
    WORKER_ABSENCE_DEADLINE, _WORKER_READY_PROBE, _WORKER_STATE_PROBE,
    _absence_guilt, _browser_args, _browser_version, _control_extension,
    _control_worker_answered, _devtools_port, _devtools_targets,
    _listed_workers, _retire_browser, _start_browser, _worker_absence_verdict,
    _worker_targets, cdp_call, cdp_eval, ready_worker, worker_state)
from _node_launch_routing import (  # noqa: E402
    SITE_HANG_MULTIPLE, node_bound_expiry)
from _repo import EXTENSION_ROOT, ROOT  # noqa: E402


__all__ = (
    'CDPEvaluationError', 'CONTROL_WORKER_PROBE', 'CONTROL_WORKER_SCRIPT',
    'CDP_RESPONSE_DEADLINE_MS', 'CDP_TIMEOUT_EXIT_CODE',
    'WORKER_ABSENCE_DEADLINE', '_WORKER_READY_PROBE', '_WORKER_STATE_PROBE',
    '_absence_guilt', '_browser_args', '_browser_version',
    '_control_extension', '_control_worker_answered', '_devtools_port',
    '_devtools_targets', '_listed_workers', '_worker_absence_verdict',
    '_worker_targets', 'cdp_call', 'cdp_eval', 'ready_worker', 'worker_state',
)


WEBSOCKET_PRESENT_TOKEN = 'websocket-present'
WEBSOCKET_ABSENT_TOKEN = 'websocket-absent'
NODE_WEBSOCKET_PROBE = (
    "process.stdout.write(typeof WebSocket === 'function' ? "
    f'{json.dumps(WEBSOCKET_PRESENT_TOKEN)} : '
    f'{json.dumps(WEBSOCKET_ABSENT_TOKEN)})')
WINDOWS_COMMAND_TOO_LONG = 206

# Hang detectors for the two children bounded here; the browser itself
# (`_start_browser`) has no timeout. Neither child can reach outside the suite,
# so a bound is for a WEDGED child, never a slow one: SITE_HANG_MULTIPLE times
# the slowest sample, measured with the machine busy. The bare 10 these replace
# sat under the minimal spawn it guarded: at three processes per core on a
# 12-core host that child reached 15.9s. The minimal-spawn site is reached only
# after an E2BIG launch failure that no kept suite triggers, so nothing waits
# its full bound.
NODE_PROBE_SAMPLES_S = (0.654, 0.300, 0.173, 0.379,
                        2.944, 0.846, 1.899, 0.984)
NODE_PROBE_SLOWEST_S = max(NODE_PROBE_SAMPLES_S)
NODE_PROBE_DEADLINE_S = round(NODE_PROBE_SLOWEST_S * SITE_HANG_MULTIPLE)
MINIMAL_SPAWN_SAMPLES_S = (0.533, 0.746, 0.642, 0.413, 0.209, 1.358,
                           2.294, 3.634, 0.674, 0.354, 0.641, 2.123,
                           6.304, 3.110,
                           14.585, 2.584, 8.424, 7.282, 14.065, 15.904,
                           2.874, 8.076)
MINIMAL_SPAWN_SLOWEST_S = max(MINIMAL_SPAWN_SAMPLES_S)
MINIMAL_SPAWN_DEADLINE_S = round(MINIMAL_SPAWN_SLOWEST_S * SITE_HANG_MULTIPLE)


class BrowserEnvironmentSkipped(_util.Skipped):
    """The browser installation could not reach a usable fixture state."""


def _raise_start_failure(label, executable, why):
    if (why.errno != errno.E2BIG
            and getattr(why, 'winerror', None)
            == WINDOWS_COMMAND_TOO_LONG):
        raise AssertionError(
            f'{label} command was too large to start: {executable}') from why
    if why.errno == errno.E2BIG:
        # E2BIG covers argv plus environment; a minimal spawn shows whether the
        # environment alone crosses the limit.
        try:
            minimal = subprocess.run(
                [sys.executable, '-c', ''], cwd=ROOT, capture_output=True,
                text=True, timeout=MINIMAL_SPAWN_DEADLINE_S)
        except OSError as minimal_failure:
            if minimal_failure.errno == errno.E2BIG:
                raise BrowserEnvironmentSkipped(
                    f'{label} could not be launched: {executable}; a minimal '
                    'spawn under the same inherited environment also failed '
                    'with E2BIG') from why
            raise AssertionError(
                f'{label} command was too large to start: {executable}; '
                'the cause is undetermined because a minimal spawn failed'
            ) from minimal_failure
        except subprocess.TimeoutExpired as minimal_failure:
            # Before the `SubprocessError` arm: `TimeoutExpired` is a subclass,
            # and a known deadline is reported as such.
            raise node_bound_expiry(
                minimal_failure, MINIMAL_SPAWN_DEADLINE_S,
                f' while diagnosing {label}: {executable}') from why
        except subprocess.SubprocessError as minimal_failure:
            raise AssertionError(
                f'{label} command was too large to start: {executable}; '
                'the cause is undetermined because a minimal spawn failed'
            ) from minimal_failure
        if minimal.returncode != 0:
            raise AssertionError(
                f'{label} command was too large to start: {executable}; '
                'the cause is undetermined because a minimal spawn failed')
        raise AssertionError(
            f'{label} command was too large to start: {executable}') from why
    raise BrowserEnvironmentSkipped(
        f'{label} could not be launched: {executable} — '
        f'{type(why).__name__}: {why}') from why


def browser_requirements():
    node = shutil.which('node')
    browser = next((path for name in (
        'chromium', 'chromium-browser', 'google-chrome',
        'google-chrome-stable', 'chrome')
        if (path := shutil.which(name))), None)
    if not node or not browser:
        raise BrowserEnvironmentSkipped(
            'Chromium and Node are required for the real-page eval test')
    try:
        websocket = subprocess.run(
            [node, '-e', NODE_WEBSOCKET_PROBE], cwd=ROOT,
            capture_output=True, text=True, timeout=NODE_PROBE_DEADLINE_S)
    except OSError as why:
        _raise_start_failure('Node WebSocket probe', node, why)
    except subprocess.TimeoutExpired as why:
        # Node started, so a hang is the harness's defect, not a missing
        # capability; `NodeBoundExceeded` is an `AssertionError`, so it fails
        # rather than skips.
        raise node_bound_expiry(why, NODE_PROBE_DEADLINE_S) from why
    # Exit status says only whether our program ran; the tokens carry the
    # capability answer.
    if websocket.returncode != 0:
        raise AssertionError(
            f'Node WebSocket probe failed: {node}; '
            f'exit={websocket.returncode}, stdout={websocket.stdout!r}, '
            f'stderr={websocket.stderr!r}')
    if websocket.stdout == WEBSOCKET_ABSENT_TOKEN:
        raise BrowserEnvironmentSkipped(
            'this Node runtime has no WebSocket client for CDP')
    if websocket.stdout != WEBSOCKET_PRESENT_TOKEN:
        raise AssertionError(
            f'Node WebSocket probe returned an invalid answer: {node}; '
            f'stdout={websocket.stdout!r}')
    return node, browser


def _wait_for_devtools(profile, process, declared):
    # Waiting on the browser starting, not the extension: a miss skips.
    port_file = Path(profile) / 'DevToolsActivePort'
    # A cold runner's first browser start is slower than every later one.
    deadline = time.time() + 30
    seen = 'it never wrote a DevTools port'
    while time.time() < deadline:
        if process.poll() is not None:
            raise BrowserEnvironmentSkipped(
                'Chromium exited before DevTools became available')
        if port_file.exists():
            lines = port_file.read_text(encoding='utf-8').splitlines()
            if lines:
                port = lines[0]
                try:
                    targets = _devtools_targets(port)
                    page = next((item for item in targets
                                 if item.get('type') == 'page'), None)
                    workers = _worker_targets(targets, declared)
                    if page and workers:
                        return page, workers, port
                    seen = (f'{len(targets)} targets on port {port}, '
                            f'a page: {page is not None}, '
                            f'background workers: {len(workers)}')
                except (OSError, ValueError) as why:
                    seen = f'listing its targets failed: {why}'
        time.sleep(0.05)
    # `raise` rather than `_util.skip(...)`, which is
    # annotated NoReturn and pylint honours it, but a reader — and at least
    # one scanner — sees a path that falls off a function returning a triple.
    raise BrowserEnvironmentSkipped(
        'this browser never exposed the fixture page and an '
        f'extension service worker over DevTools — {seen}')


def declared_worker(extension):
    extension = Path(extension).resolve()
    manifest_path = extension / 'manifest.json'
    try:
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    except (OSError, ValueError) as why:
        raise AssertionError(
            f'extension manifest is unreadable: {manifest_path}: {why}'
        ) from why
    background = (manifest.get('background')
                  if isinstance(manifest, dict) else None)
    declared = (background.get('service_worker')
                if isinstance(background, dict) else None)
    if not isinstance(declared, str) or not declared:
        raise AssertionError(
            f'extension manifest declares no service worker: {manifest_path}')
    worker_path = (extension / declared).resolve()
    if not worker_path.is_relative_to(extension):
        raise AssertionError(
            'extension manifest declares a service worker outside the '
            f'extension: {worker_path}')
    if not worker_path.is_file():
        raise AssertionError(
            'extension manifest declares a missing service worker: '
            f'{worker_path}')
    return worker_path.relative_to(extension).as_posix()


@contextlib.contextmanager
def _environment_verdicts_closed():
    try:
        yield
    except BrowserEnvironmentSkipped as why:
        raise AssertionError(
            'browser environment skip escaped after extension configuration: '
            + str(why)) from why


def _launch_and_reach(node, browser, loaded, profile, worker_script,
                      page_url, started, worker_ready_patience=30.0):
    try:
        process = _start_browser(browser, loaded, profile)
    except OSError as why:
        _raise_start_failure('Chromium', browser, why)
    started.append(process)
    page, workers, devtools_port = _wait_for_devtools(
        profile, process, worker_script)
    page_target = page['webSocketDebuggerUrl']
    # Load the page first: an MV3 worker goes dormant after about 30 idle
    # seconds and CDP evaluation does not wake it, but the content script's
    # keepalive port does.
    request_marker = _fixture_request_marker(page_url)
    try:
        cdp_call(node, page_target, 'Page.navigate', {'url': page_url})
    except CDPTimeout as why:
        request_arrived = _fixture_request_arrived(
            page_url, request_marker)
        # Arrival cannot tell whether the browser, CDP transport or repository
        # withheld the reply.
        raise FirstNavigationTimeout(
            page_url, request_arrived) from why
    worker_target = _reached_worker(
        node, browser, workers, devtools_port, worker_script,
        patience=worker_ready_patience)
    return process, worker_target, devtools_port, page_target


@contextlib.contextmanager
def real_extension_page(tmp, bridge_url, token, page_url,
                        extension_root=None, extra_extensions=(),
                        worker_ready_patience=30.0, page_ready_timeout=15.0):
    """Yield (node, page target, tab id) for a real page under the extension.

    The one environment boundary: a browser that cannot launch, expose
    DevTools, run an MV3 worker (decided by a control extension, never assumed
    from the absence) or get a profile skips with the reason. From
    configuration on, the browser has demonstrably worked, so failures
    (__evalPageReady included, its script is ours) are hard; a timeout in the
    first navigation stays undetermined (FirstNavigationTimeout). The ready
    waits default to production deadlines; a test pinning a classification
    passes smaller values. """
    node, browser = browser_requirements()
    extension = (extension_root or EXTENSION_ROOT).resolve()
    worker_script = declared_worker(extension)
    # Ours last: a browser's own extension lists first, as on the CI legs.
    loaded = ','.join(str(Path(item).resolve())
                      for item in (*extra_extensions, extension))
    started = []
    try:
        started_before_launch = len(started)
        try:
            launch = _launch_and_reach(
                node, browser, loaded, Path(tmp) / 'chromium-profile',
                worker_script, page_url, started,
                worker_ready_patience=worker_ready_patience)
        except BrowserEnvironmentSkipped as first_absence:
            if len(started) == started_before_launch:
                raise
            contention, observed = _worker_absence_verdict(
                node, browser, extension, worker_script, tmp)
            if not contention:
                first_absence.args = (f'{first_absence} — {observed}',)
                raise
            started_before_recovery = len(started)
            try:
                launch = _launch_and_reach(
                    node, browser, loaded,
                    Path(tmp) / 'chromium-profile-recovery', worker_script,
                    page_url, started,
                    worker_ready_patience=worker_ready_patience)
            except BrowserEnvironmentSkipped as recovery_absence:
                if len(started) == started_before_recovery:
                    recovery_observation = (
                        'the recovery browser could not be launched')
                else:
                    recovery_observation = (
                        'the recovery relaunch saw the extension worker '
                        'absent again')
                recovery_absence.args = (
                    f'{recovery_absence} — diagnosis launch demonstrated '
                    f'{observed}; {recovery_observation}',)
                raise
            _retire_browser(started.pop(0))
        _process, worker_target, devtools_port, page_target = launch
        with _environment_verdicts_closed():
            yield from _configured_fixture(
                node, bridge_url, token, worker_target, devtools_port,
                worker_script, page_target, page_url,
                page_ready_timeout=page_ready_timeout)
    finally:
        for process in started:
            _retire_browser(process)


def _reached_worker(node, browser, workers, devtools_port, worker_script,
                    patience=30.0):
    # Two clocks: until a worker answers, the machine question stays open and
    # keeps a fixed 30 s (deliberately not a parameter, so a cold runner is not
    # read as a broken extension); after the first answer the extension's own
    # boot gets `patience` seconds.
    never_answered_deadline = time.time() + 30
    answered_deadline = None
    last_error = 'no evaluation was attempted'
    answered = False
    while (time.time() < never_answered_deadline
           and (answered_deadline is None
                or time.time() < answered_deadline)):
        worker_target, reached, error = ready_worker(node, workers)
        answered = answered or reached
        if worker_target:
            return worker_target
        if reached and answered_deadline is None:
            answered_deadline = time.time() + patience
        last_error = error
        try:
            workers = _worker_targets(
                _devtools_targets(devtools_port), worker_script)
        except (OSError, ValueError) as why:
            last_error = f'listing DevTools targets failed: {why}'
        time.sleep(0.5)
    if answered:
        states = [worker_state(node, item['webSocketDebuggerUrl'])
                  for item in workers]
        raise AssertionError(
            'the extension service worker never finished loading: '
            'DevTools exposed its target and the fixture page was '
            f'loaded to wake it. Last: {last_error}. Worker states: '
            f'{states}')
    raise BrowserEnvironmentSkipped(
        'this browser never let the extension worker be reached '
        f'over the debugger: {_browser_version(browser)} — {last_error}')


def _configured_fixture(node, bridge_url, token, worker_target,
                        devtools_port, worker_script, page_target, page_url,
                        page_ready_timeout=15.0):
    storage = json.dumps({
        'daedalus-token': token,
        'daedalus-server': bridge_url, 'daedalus-browser': 'fixture',
    })
    # loadConfig() is memoized, so a storage write reaches `config` only via
    # onChanged. Awaiting loadConfig() first settles any in-flight boot, so the
    # write is the last writer; the other order lets a slow boot read clobber
    # `config` for good (storage already holds the target, so onChanged never
    # re-fires).
    configure = (
        '(async () => { await loadConfig(); config.browserId = "fixture"; '
        + 'await chrome.storage.local.set(' + storage
        + '); ensureKeepAlive(); stopStream(); '
        + 'startStream(); '
        + 'return config.token === ' + json.dumps(token)
        + ' && config.serverUrl === ' + json.dumps(bridge_url)
        + '; })()')
    deadline = time.time() + 30
    while True:
        try:
            configured = cdp_eval(node, worker_target, configure)
        except AssertionError as failure:
            configured = f'the call failed: {failure}'
        if configured is True or time.time() >= deadline:
            break
        time.sleep(0.5)
        try:
            workers = _worker_targets(
                _devtools_targets(devtools_port), worker_script)
        except (OSError, ValueError):
            workers = []
        replacement, _reached, _error = ready_worker(node, workers)
        if replacement:
            worker_target = replacement
    assert configured is True, (
        f'extension worker did not load test configuration ({configured!r}'
        f'). Worker state: {worker_state(node, worker_target)}')
    cdp_call(node, page_target, 'Page.navigate', {'url': page_url})

    deadline = time.time() + page_ready_timeout
    while time.time() < deadline:
        if cdp_eval(
                node, page_target,
                'globalThis.__evalPageReady === true') is True:
            break
        time.sleep(0.25)
    else:
        raise AssertionError(
            'the fixture page never set __evalPageReady: ' + page_url)

    cdp_eval(node, worker_target, 'registerAllTabs()')
    deadline = time.time() + 15
    last_tabs = None
    while time.time() < deadline:
        query = urllib.parse.urlencode({'token': token})
        status, tabs = _util.get_json(bridge_url + '/tabs?' + query)
        last_tabs = (status, tabs)
        match = next((item for item in tabs
                      if page_url in item.get('url', '')), None) \
            if status == 200 and isinstance(tabs, list) else None
        if match:
            yield node, page_target, match['tabId']
            return
        time.sleep(0.05)
    raise AssertionError(
        f'extension did not register the eval fixture tab: {last_tabs!r}')


def hostile_eval_matrix(tmp):
    token = 'cdpevaltok'
    matrix = {}
    with _util.bridge(
            tmp, env={'DAEDALUS_TOKEN_OVERRIDE': '', 'DAEDALUS_TOKEN': token,
                      'DAEDALUS_MCP_PORT': '0'}) as (bridge_url, _docroot):
        with eval_page_server() as pages:
            page_url = pages + '/hostile.html'
            with real_extension_page(
                    tmp, bridge_url, token, page_url) as (node, page, tab_id):
                poison = cdp_eval(
                    node, page, 'globalThis.__poisonError || "none"')
                assert poison == 'none', poison
                cases = (
                    ('expression', '2 + 2'),
                    ('function-body', 'const value = 4; return value'),
                    ('top-level-await', 'await 0, 4'),
                    ('object-result', '({ value: 4 })'),
                    ('page-promise', 'await Promise.resolve(4)'),
                )
                for label, code in cases:
                    actual = real_eval(
                        bridge_url, token, tab_id, 'cdp-' + label, code)
                    matrix[label] = actual
    return matrix
