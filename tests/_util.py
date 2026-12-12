"""Shared helpers for the Daedalus suites."""
import contextlib
import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import time
import typing
from pathlib import Path

import _child_ready  # noqa: E402
import _mcp_ready
# Re-export: the suites read this table as `_util.log_safe_cases()`.
# pylint: disable-next=unused-import
from _log_safe_cases import log_safe_cases  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
# A process's first bridge start pays its cold imports alongside parallel runs.
COLD_START_TIMEOUT = 60
WARM_START_TIMEOUT = 20
DRAIN_JOIN_TIMEOUT = 1
_bridge_started = False


def _is_wsl_launcher(candidate):
    lowered = candidate.lower().replace('/', '\\')
    return (
        '\\windows\\system32\\bash.exe' in lowered
        or '\\windows\\syswow64\\bash.exe' in lowered
        or '\\microsoft\\windowsapps\\bash.exe' in lowered
    )


def bash_candidates(path, windows, exists=os.path.isfile,
                    program_files=None, program_files_x86=None,
                    local_app_data=None):
    # On Windows System32's WSL `bash.exe` starts a Linux VM and sits near the
    # front of PATH, so launchers go last and Git-for-Windows candidates first.
    separator = ';' if windows else ':'
    name = 'bash.exe' if windows else 'bash'
    found = []
    for directory in (path or '').split(separator):
        if not directory:
            continue
        candidate = directory.rstrip('/\\') + ('\\' if windows else '/') + name
        if exists(candidate):
            found.append(candidate)
    if not windows:
        return found
    on_path = [item for item in found if not _is_wsl_launcher(item)]
    launchers = [item for item in found if _is_wsl_launcher(item)]
    installs = []
    for base in (program_files, program_files_x86):
        for sub in ('Git\\bin', 'Git\\usr\\bin'):
            if base:
                installs.append(base.rstrip('/\\') + '\\' + sub + '\\' + name)
    if local_app_data:
        for sub in ('Programs\\Git\\bin', 'Programs\\Git\\usr\\bin'):
            installs.append(
                local_app_data.rstrip('/\\') + '\\' + sub + '\\' + name)
    return on_path + [item for item in installs if exists(item)] + launchers


def workflow_bash():
    for candidate in bash_candidates(
            os.environ.get('PATH', ''), sys.platform.startswith('win'),
            program_files=os.environ.get('ProgramFiles'),
            program_files_x86=os.environ.get('ProgramFiles(x86)'),
            local_app_data=os.environ.get('LOCALAPPDATA')):
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return (candidate if os.path.isabs(candidate)
                    else os.path.abspath(candidate))
    raise AssertionError('bash is required to execute the workflow shell')


from _child_boot_env import _with_platform_boot_names  # noqa: E402


def coverage_free_environment(environment):
    return {
        name: value for name, value in environment.items()
        if not name.startswith('COVERAGE_')
    }


def child_coverage(mode, environment=None, cwd=None):
    # 'scrub' strips the collector from a child whose cwd the coverage paths do
    # not map back onto the repository; 'keep' retains it where they do. 'keep'
    # proves only the cwd, not the program the child runs: `source` is the cwd,
    # so a program outside it is still bounded today. A copied tree is mapped
    # by a `tree` path component (pyproject's [tool.coverage.paths]).
    if environment is None:
        environment = os.environ
    if mode == 'scrub':
        # subprocess serializes env.items(), so that is the view to validate.
        scrubbed = dict(coverage_free_environment(environment).items())
        leaked = sorted(
            name for name in scrubbed if name.startswith('COVERAGE_'))
        if leaked:
            raise ValueError(
                "child_coverage('scrub') retained coverage names: "
                + ', '.join(leaked))
        return _with_platform_boot_names(scrubbed)
    if mode == 'keep':
        if cwd is None:
            raise ValueError(
                "child_coverage('keep') requires the launch's cwd")
        path = Path(cwd)
        resolved = path.resolve()
        if ('..' in path.parts
                or ('tree' not in resolved.parts and resolved != ROOT)):
            raise ValueError(
                f"child_coverage('keep') outside a mapped tree: {cwd}")
        kept = dict(environment.items())
        dropped = sorted(
            name for name in os.environ
            if name.startswith('COVERAGE_') and name not in kept)
        if dropped:
            raise ValueError(
                "child_coverage('keep') dropped coverage names: "
                + ', '.join(dropped))
        return _with_platform_boot_names(kept)
    raise ValueError(
        f"child_coverage mode must be 'scrub' or 'keep': {mode!r}")


def startup_timeout():
    return WARM_START_TIMEOUT if _bridge_started else COLD_START_TIMEOUT


def load(path, name=None):
    # The repository root is importable while the module executes.
    path = str(path)
    name = name or ('mod_' + os.path.splitext(os.path.basename(path))[0]
                    .replace('-', '_'))
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    root = str(ROOT)
    added_root = root not in sys.path
    if added_root:
        sys.path.insert(0, root)
    try:
        spec.loader.exec_module(mod)
    finally:
        if added_root:
            sys.path.remove(root)
    return mod


_PARENT_WATCH = load(
    ROOT / 'daedalus_bridge' / 'parent_watch.py', 'fixture_parent_watch')
SUITE_BOUND = load(ROOT / 'scripts' / 'ci' / 'suite_bound.py',
                   'fixture_suite_bound')


BIND_ERROR_MARKERS = (
    'Address already in use',                   # POSIX
    'Only one usage of each socket address',    # Windows WSAEADDRINUSE
    'forbidden by its access permissions',      # Windows WSAEACCES
)


def is_bind_error(text):
    # Tests contract that a bind failure arrives as itself, not which wording
    # the OS uses; pinning the POSIX text failed Windows.
    return any(marker in text for marker in BIND_ERROR_MARKERS)


class Skipped(Exception):
    """Raised by a test that cannot hold on this platform or install."""


def skip(reason) -> typing.NoReturn:
    # NoReturn so a caller ending in `skip(...)` has no fall-through path.
    raise Skipped(reason)


def require_undecodable_names(directory):
    # APFS and Windows cannot hold a non-UTF-8 name, which would surface the
    # platform's refusal as a bridge failure; probe once here, not per test.
    probe = os.fsencode(str(directory)) + b'/\xffprobe'
    try:
        os.mkdir(probe)
    except (OSError, UnicodeError, ValueError) as why:
        skip('this filesystem will not hold a name that is not valid UTF-8 '
             f'({type(why).__name__})')
    else:
        os.rmdir(probe)


_drawn_ports = set()


def free_port():
    # For a test that wants a dead address and never binds it. Fixtures bind
    # port 0 instead; two tests swap this helper for a squatted port to guard
    # that. A handed-out number is never repeated; the bounded redraw raises
    # rather than looping forever.
    for _attempt in range(100):
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            port = s.getsockname()[1]
        if port not in _drawn_ports:
            _drawn_ports.add(port)
            return port
    raise RuntimeError(
        'free_port: 100 draws without a fresh port — the no-repeat set has '
        'consumed too much of the ephemeral range')


def drain_lines(proc, collected=None):
    # Nothing else may read the pipe: the readiness line travels on it, and an
    # undrained pipe would fill and block the child. The relay lives in
    # `_child_ready` beside the wait that uses it.
    return _child_ready.drain(proc, collected)


def _startup_observations(proc, drained, waited):
    lines = list(drained)
    code = proc.poll()
    drain_incomplete = False
    if code is not None:
        thread = getattr(proc, '_daedalus_drain_thread', None)
        if thread is not None:
            thread.join(timeout=DRAIN_JOIN_TIMEOUT)
            drain_incomplete = thread.is_alive()
            lines = list(drained)
    state = ('still running' if code is None
             else f'exited with code {code}')
    capture = f'{len(lines)} line(s) captured'
    if drain_incomplete:
        capture += '; drain timed out before EOF'
    return (f'waited {waited:.1f}s, child {state}, '
            f'{capture}:\n' + ''.join(lines))


LISTENING = re.compile(r'\[Daedalus\] Listening on 127\.0\.0\.1:(\d+)')


def listening_port(lines):
    for line in list(lines):
        match = LISTENING.search(line)
        if match:
            return int(match.group(1))
    return None


def listening_line(lines):
    for line in list(lines):
        if LISTENING.search(line):
            return line
    return None


def await_listening_line(proc, drained, timeout=WARM_START_TIMEOUT):
    # server.py prints the line only after the bind, so its number is the bound
    # port. The wait blocks on the line in `_child_ready` rather than polling.
    # A child that exits failed to start; one that stays up silent never
    # announced; both failures carry its captured output.
    started = time.monotonic()
    deadline = started + timeout
    line = _child_ready.await_line(proc, drained, LISTENING.search, timeout)
    if line is None:
        waited = time.monotonic() - started
        if proc.poll() is not None:
            raise RuntimeError(
                'bridge exited during startup: '
                + _startup_observations(proc, drained, waited))
        applied = round(deadline - started, 6)
        raise RuntimeError(
            f'bridge did not announce its port in {timeout}s '
            f'(bound applied {applied:g}s): '
            + _startup_observations(proc, drained, waited))
    return int(line.group(1))


@contextlib.contextmanager
def bridge(tmp, env=None, output=None, proc_out=None, await_mcp=False):
    # Yields (base_url, docroot) from a real end-to-end server.py, not a mock:
    # the bugs worth catching live in request parsing, paths and the queue. The
    # child binds port 0, so no drawn number can be taken first. A drain thread
    # relays its combined output into `output`, keeping the pipe from filling;
    # a startup failure raises with that output attached. `proc_out` receives
    # the child, for a caller that waits without a deadline on something
    # printed after readiness. `await_mcp` waits for the optional MCP front end
    # to settle.
    global _bridge_started
    import urllib.error

    docroot = Path(tmp) / 'docroot'
    docroot.mkdir(parents=True, exist_ok=True)
    child_env = {name: value for name, value in os.environ.items()
                 if not name.startswith('DAEDALUS_')
                 and name not in ('TOKEN', 'ID')}
    child_env.update({
        'DAEDALUS_DIR': str(docroot),
        'DAEDALUS_PORT': '0',
        # So no test child competes for the fixed default MCP port.
        'DAEDALUS_MCP_PORT': '0',
        'PYTHONDONTWRITEBYTECODE': '1',
        'PYTHONUNBUFFERED': '1',
    })
    child_env.update(env or {})
    proc, write_fd = _PARENT_WATCH.spawn(
        [sys.executable, str(ROOT / 'server.py')], env=child_env,
        cwd=str(ROOT), stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True)
    try:
        if proc_out is not None:
            proc_out.append(proc)
        drained = drain_lines(proc, output)
        timeout = startup_timeout()
        port = await_listening_line(proc, drained, timeout=timeout)
        base = f'http://127.0.0.1:{port}'
        if await_mcp:
            _mcp_ready.await_mcp_ready(proc, drained,
                                       _startup_observations)
        # One request, not a poll loop: the request is the event.
        started = time.monotonic()
        try:
            get(base + '/health', timeout=timeout)
        except (urllib.error.URLError, OSError) as exc:
            raise RuntimeError(
                f'bridge did not answer /health in {timeout}s: '
                + _startup_observations(
                    proc, drained, time.monotonic() - started)) from exc
        _bridge_started = True
        yield base, docroot
    finally:
        try:
            proc.terminate()
            try:
                proc.wait(timeout=SUITE_BOUND.CLEANUP_TIMEOUT_S)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=SUITE_BOUND.CLEANUP_TIMEOUT_S)
        finally:
            os.close(write_fd)


def request(url, method='GET', body=None, headers=None, timeout=10):
    # An HTTP error status is a result: most assertions are that the bridge
    # refuses something. AST-only mutation children import this helper without
    # using HTTP.
    import urllib.error
    import urllib.request

    data = None
    hdrs = dict(headers or {})
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        hdrs.setdefault('Content-Type', 'application/json')
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def get(url, **kw):
    return request(url, 'GET', **kw)


def get_json(url, **kw):
    status, raw = get(url, **kw)
    return status, json.loads(raw or b'null')


def post_json(url, body, **kw):
    status, raw = request(url, 'POST', body=body, **kw)
    return status, json.loads(raw or b'null')


def header_stream(base, target, headers):
    import http.client

    port = int(base.rsplit(':', 1)[1])
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=30)
    conn.putrequest('GET', target)
    for name, value in headers:
        conn.putheader(name, value)
    conn.endheaders()
    return conn, conn.getresponse()
