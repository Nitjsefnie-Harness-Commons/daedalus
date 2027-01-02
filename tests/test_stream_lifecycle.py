#!/usr/bin/env python3
"""An ended SSE stream must close its socket, not go silent."""
import http.client
import importlib.util
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _util  # noqa: E402

SUITE_BOUND = _util.load(_util.ROOT / 'scripts' / 'ci' / 'suite_bound.py')

MAX_AGE = 3.0
# Generous: it asserts nothing about speed, and only a lost signal expires it.
MCP_STATE_TIMEOUT = 60.0


def _open_stream(base, tab):
    port = int(base.rsplit(':', 1)[1])
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
    conn.request(
        'GET', f'/stream?token=lifecycle-test&tab={tab}')
    response = conn.getresponse()
    assert response.status == 200, f'/stream returned {response.status}'
    return conn, response


def _first_stream_data(response):
    # The connection's socket timeout bounds the wait, so a command that never
    # arrives fails here rather than hanging.
    while True:
        line = response.readline()
        assert line, 'the stream closed before delivering a command'
        if line.startswith(b'data: '):
            return json.loads(line[len(b'data: '):])


def test_a_command_lost_in_a_dead_stream_reaches_its_replacement(tmp):
    token = 'lifecycle-test'

    def send(name):
        status, sent = _util.request(base + '/command', 'PUT', body={
            'token': token, 'tab': '7', 'id': name, 'code': '1'})
        assert (status, json.loads(sent)['browser']) == (200, 'connected')
        return json.loads(sent)['did']

    with _util.bridge(tmp, env={'DAEDALUS_TOKEN': token}) as (base, _):
        dead, unread = _open_stream(base, 'extension')
        lost = send('lost')
        # Read here only to know it was written; its peer never answers.
        assert _first_stream_data(unread)['_did'] == lost
        live, response = _open_stream(base, 'extension')
        send('next')
        frames = [_first_stream_data(response) for _ in range(2)]
        dead.close()
        live.close()
    assert [frame['id'] for frame in frames] == ['lost', 'next'], frames
    assert (frames[0]['_did'], frames[0]['chromeTab']) == (lost, '7'), frames


def test_a_second_browser_is_refused_on_every_route_of_an_extension(tmp):
    plain = {'Authorization': 'Bearer lifecycle-test'}
    first, second = (
        {**plain, 'X-Daedalus-Browser': name} for name in 'ab')
    stream, tabs = '/stream?tab=extension', '/tabs?browser=1'
    routes = ('/register', '/unregister', '/sync-tabs')
    body = {'tabId': '1', 'tabs': [{'tabId': '1'}]}
    with _util.bridge(tmp, env={'DAEDALUS_TOKEN': 'lifecycle-test'}) as (
            base, _):
        held, _ = _util.header_stream(base, stream, first.items())
        for route in routes:
            assert _util.post_json(
                base + route, body, headers=first)[0] == 200, route
        seen = _util.get_json(base + tabs, headers=first)
        assert (seen[0], seen[1]['browser']) == (200, 'connected'), seen
        conn, refused = _util.header_stream(base, stream, second.items())
        assert refused.status == 409
        assert b'in use by another browser' in refused.read()
        conn.close()
        for route in routes:
            assert _util.post_json(
                base + route, body, headers=second)[0] == 409, route
        assert _util.get_json(base + tabs, headers=second)[0] == 409
        seen = _util.get_json(base + tabs, headers=plain)[1]
        held.close()
    assert seen['browser'] == 'contested', seen
    assert [tab['tabId'] for tab in seen['tabs']] == ['1'], seen


def _wait_for_stream_count(base, expected):
    deadline = time.time() + 5
    while True:
        status, health = _util.get_json(base + '/health')
        assert status == 200, (status, health)
        if health['active_streams'] == expected:
            return health
        assert time.time() < deadline, health
        time.sleep(0.01)


def test_port_zero_binds_an_ephemeral_port_and_announces_it(tmp):
    env = {name: value for name, value in os.environ.items()
           if not name.startswith('DAEDALUS_')}
    env.update({
        'DAEDALUS_DIR': str(Path(tmp) / 'docroot'),
        'DAEDALUS_PORT': '0',
        'DAEDALUS_MCP_PORT': '0',
        'DAEDALUS_TOKEN': 'lifecycle-test',
        'DAEDALUS_TOKEN_OVERRIDE': '',
        'PYTHONDONTWRITEBYTECODE': '1',
        'PYTHONUNBUFFERED': '1',
    })
    proc = subprocess.Popen(
        [sys.executable, str(_util.ROOT / 'server.py')],
        cwd=_util.ROOT, env=env, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True)
    try:
        port = _util.await_listening_line(proc, _util.drain_lines(proc))
        assert port, 'no Listening line carrying an actual port'
        status, health = _util.get_json(f'http://127.0.0.1:{port}/health')
        assert status == 200 and health['ok'] is True, (status, health)
    finally:
        proc.terminate()
        proc.wait(timeout=SUITE_BOUND.CLEANUP_TIMEOUT_S)


def _noise_path(tmp, name, body):
    directory = Path(tmp) / name
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'sitecustomize.py').write_text(body, encoding='utf-8')
    return str(directory)


def test_a_failed_mcp_bootstrap_names_the_extra_that_supplies_it(tmp):
    blocked = 'import sys\nsys.modules["daedalus_mcp.server"] = None\n'
    output = []
    child = []
    with _util.bridge(tmp,
                      env={'PYTHONPATH': _noise_path(tmp, 'nomcp', blocked)},
                      output=output, proc_out=child) as (base, _docroot):
        status, health = _util.get_json(base + '/health')
        assert status == 200 and health['ok'] is True, (status, health)
        # The bootstrap runs on a thread, so its failure line is not ordered
        # against readiness and must be waited for.
        reported = _await_alive(
            child[0], output,
            lambda: [line for line in output
                     if 'MCP bootstrap failed' in line],
            'the bridge died without reporting the failed MCP bootstrap')
        status, health = _util.get_json(base + '/health')
        assert health['mcp'] == 'down', health
    assert any('.[mcp]' in line for line in reported), reported


def _await_mcp_state(base, drained, wanted):
    # A lost signal fails here with the child's output attached, not as an
    # unnamed timeout-minutes kill.
    started = time.time()
    while time.time() - started < MCP_STATE_TIMEOUT:
        status, health = _util.get_json(base + '/health')
        assert status == 200, (status, health)
        if health.get('mcp') == wanted:
            return health
        time.sleep(0.05)
    raise AssertionError(
        f'/health never reported mcp {wanted!r}:\n' + ''.join(drained))


def test_an_mcp_bind_crash_surfaces_in_the_health_payload(tmp):
    if not all(importlib.util.find_spec(name) is not None
               for name in ('httpx', 'mcp', 'starlette')):
        _util.skip('the MCP front end\'s dependencies are not installed')
    # No SO_REUSEADDR: on Windows it would let the child's bind coexist and the
    # crash would never happen.
    squatter = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    squatter.bind(('127.0.0.1', 0))
    squatter.listen(1)
    output = []
    try:
        with _util.bridge(tmp,
                          env={'DAEDALUS_MCP_PORT':
                               str(squatter.getsockname()[1])},
                          output=output) as (base, _docroot):
            health = _await_mcp_state(base, output, 'down')
            assert health['ok'] is True and health['mcp'] == 'down', health
        assert any('serve crashed' in line for line in output), output
    finally:
        squatter.close()


def test_a_healthy_child_reports_the_mcp_front_end_up(tmp):
    if not all(importlib.util.find_spec(name) is not None
               for name in ('httpx', 'mcp', 'starlette')):
        _util.skip('the MCP front end\'s dependencies are not installed')
    output = []
    with _util.bridge(tmp, output=output) as (base, _docroot):
        health = _await_mcp_state(base, output, 'up')
        assert health['ok'] is True and health['mcp'] == 'up', health


def _held_mcp_import(tmp, entered, release, left):
    # The finder sits ahead of the real ones on sys.meta_path, so it blocks
    # where the bridge asks for the module; `entered` and `left` mark the
    # block's two edges.
    body = (
        'import os, sys, time\n'
        'class _Held:\n'
        '    @staticmethod\n'
        '    def find_spec(name, path=None, target=None):\n'
        '        if name.split(".")[0] != "daedalus_mcp":\n'
        '            return None\n'
        f'        open({str(entered)!r}, "w").close()\n'
        f'        while not os.path.exists({str(release)!r}):\n'
        '            time.sleep(0.01)\n'
        f'        open({str(left)!r}, "w").close()\n'
        'sys.meta_path.insert(0, _Held)\n'
    )
    return _noise_path(tmp, 'held-mcp-import', body)


def _await_alive(proc, drained, probe, what):
    # No deadline: an ordering is waited for, and a loaded machine must not
    # fail it. The launcher's suite bound ends a regression.
    while True:
        value = probe()
        if value:
            return value
        assert proc.poll() is None, f'{what}:\n' + ''.join(drained)
        time.sleep(0.01)


def test_readiness_does_not_wait_for_the_mcp_front_end_to_import(tmp):
    # The import is held open, not timed: an announcement arriving while the
    # finder is still blocked shows the bootstrap is off the main thread.
    entered = Path(tmp) / 'mcp-import-entered'
    release = Path(tmp) / 'mcp-import-released'
    left = Path(tmp) / 'mcp-import-left'
    env = {name: value for name, value in os.environ.items()
           if not name.startswith('DAEDALUS_')}
    env.update({
        'DAEDALUS_DIR': str(Path(tmp) / 'docroot'),
        'DAEDALUS_PORT': '0',
        'DAEDALUS_MCP_PORT': '0',
        'DAEDALUS_TOKEN': 'lifecycle-test',
        'DAEDALUS_TOKEN_OVERRIDE': '',
        'PYTHONDONTWRITEBYTECODE': '1',
        'PYTHONUNBUFFERED': '1',
        'PYTHONPATH': _held_mcp_import(tmp, entered, release, left),
    })
    proc = subprocess.Popen(
        [sys.executable, str(_util.ROOT / 'server.py')],
        cwd=_util.ROOT, env=env, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True)
    drained = _util.drain_lines(proc)
    try:
        _await_alive(proc, drained, entered.exists,
                     'the bridge never asked for daedalus_mcp')
        port = _await_alive(
            proc, drained, lambda: _util.listening_port(drained),
            'the bridge announced no port while the import was held')
        assert not left.exists(), 'the import was let go before readiness'
        status, health = _util.get_json(f'http://127.0.0.1:{port}/health')
        assert status == 200 and health['ok'] is True, (status, health)
        assert health['mcp'] == 'starting', health
    finally:
        release.write_text('go', encoding='utf-8')
        proc.terminate()
        proc.wait(timeout=SUITE_BOUND.CLEANUP_TIMEOUT_S)


def test_the_unbound_front_end_thread_reports_starting(tmp):
    del tmp
    sys.path.insert(0, str(_util.ROOT))
    from daedalus_bridge import mcp_bootstrap
    bound = threading.Event()
    thread = threading.Thread(target=bound.wait)
    thread.start()
    saved = dict(mcp_bootstrap._record)
    try:
        mcp_bootstrap._record.update(
            thread=thread, bound=bound, import_failed=False)
        assert mcp_bootstrap.state() == 'starting', dict(
            mcp_bootstrap._record)
    finally:
        mcp_bootstrap._record.clear()
        mcp_bootstrap._record.update(saved)
        bound.set()
        thread.join()


def test_the_announcement_does_not_wait_on_a_reverse_dns_lookup(tmp):
    # HTTPServer.server_bind calls socket.getfqdn once the socket is already
    # listening; a hanging lookup must not stall the announcement.
    stall = ('import socket, time\n'
             'socket.getfqdn = lambda name="": time.sleep(600) or name\n')
    with _util.bridge(
            tmp,
            env={'PYTHONPATH': _noise_path(tmp, 'stalled-dns', stall)},
    ) as (base, _docroot):
        status, health = _util.get_json(base + '/health')
        assert status == 200 and health['ok'] is True, (status, health)


def test_a_unix_socket_subclass_binds_the_way_the_stdlib_binds_it(tmp):
    # HTTPServer.server_bind assigns address[1] as it stands; coercing it with
    # int() would raise ValueError for an AF_UNIX path, which the stdlib binds.
    if not hasattr(socket, 'AF_UNIX'):
        _util.skip('no AF_UNIX on this platform')
    docroot = Path(tmp) / 'docroot'
    # Bound by a bare relative name from inside tmp: an AF_UNIX path is
    # limited to about a hundred bytes, and macOS runners hand out temp
    # directories long enough to exceed that on their own.
    probe = (
        'import os, socket\n'
        'from http.server import BaseHTTPRequestHandler\n'
        'import server\n'
        f'os.chdir({str(tmp)!r})\n'
        'class UnixServer(server.ThreadingHTTPServer):\n'
        '    address_family = socket.AF_UNIX\n'
        'srv = UnixServer("s.sock", BaseHTTPRequestHandler)\n'
        'try:\n'
        '    print("bound", repr(srv.server_name), repr(srv.server_port))\n'
        'finally:\n'
        '    srv.server_close()\n'
    )
    env = {name: value for name, value in os.environ.items()
           if not name.startswith('DAEDALUS_')}
    env.update({
        'DAEDALUS_DIR': str(docroot),
        # The probe binds its own AF_UNIX socket; this one is never bound.
        'DAEDALUS_PORT': '0',
        'PYTHONDONTWRITEBYTECODE': '1',
    })
    proc = subprocess.run(
        [sys.executable, '-c', probe], cwd=_util.ROOT, env=env,
        capture_output=True, text=True, timeout=60)
    output = (proc.stdout + proc.stderr).strip()
    assert proc.returncode == 0, output
    expected = "bound 's' '.'"  # the address is the path; [:2] splits it
    assert expected in output, (expected, output)


def test_a_child_that_never_announces_fails_on_the_deadline(tmp):
    del tmp
    # Built before the list: adjacent literals between commas read as a missing
    # comma.
    marker = 'nothing to do with the port\n'
    program = ('import sys, time; '
               'print("nothing to do with the port", flush=True); '
               'time.sleep(600)')
    proc = subprocess.Popen(
        [sys.executable, '-c', program],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        drained = _util.drain_lines(proc)
        # A handshake, so the bound below is not spent on interpreter startup.
        _await_alive(proc, drained, lambda: marker in drained,
                     'the child never printed its one line')
        # The drain is non-empty only because the handshake returned, so this
        # pins the ordering, not a duration.
        assert drained, 'the window opened before the child printed'
        failure = ''
        try:
            _util.await_listening_line(proc, drained, timeout=1)
        except RuntimeError as e:
            failure = str(e)
        assert failure, 'a silent child was read as an announcement'
        # A literal, since a constant would move both sides of the comparison.
        # The helper builds its deadline as `started + timeout`, so applied and
        # requested bound are one number: this does not certify which one it
        # printed.
        assert '(bound applied 1s)' in failure, failure
        assert 'did not announce its port in 1s' in failure, failure
        assert 'nothing to do with the port' in failure, failure
    finally:
        proc.terminate()
        proc.wait(timeout=SUITE_BOUND.CLEANUP_TIMEOUT_S)


def test_an_ended_stream_closes_its_socket(tmp):
    env = {
        'DAEDALUS_STREAM_MAX_AGE': str(MAX_AGE),
        'DAEDALUS_TOKEN_OVERRIDE': '',
        'DAEDALUS_TOKEN': 'lifecycle-test',
        # The MCP thread would otherwise try the default port, which another
        # bridge in this suite may already hold; 0 lets the kernel pick.
        'DAEDALUS_MCP_PORT': '0',
    }
    with _util.bridge(tmp, env=env) as (base, _docroot):
        conn, resp = _open_stream(base, 'probe')
        # Only a hang guard, under the 15 s keepalive that would keep an open
        # socket readable.
        resp.fp.raw._sock.settimeout(MAX_AGE + 8)
        _wait_for_stream_count(base, 1)

        left_open = False
        try:
            while resp.read(4096):
                pass
        except TimeoutError:
            left_open = True
        except (http.client.IncompleteRead, ConnectionError, OSError):
            pass  # a reset or short read is a close too
        conn.close()
        _wait_for_stream_count(base, 0)

    assert not left_open, (
        f'stream ended at max age {MAX_AGE}s but the client read on until its '
        'own socket timeout — the socket was left open')


def test_same_key_reconnect_replaces_and_closes_the_first_stream(tmp):
    env = {'DAEDALUS_TOKEN_OVERRIDE': '', 'DAEDALUS_TOKEN': 'lifecycle-test'}
    with _util.bridge(tmp, env=env) as (base, _docroot):
        first_conn, first = _open_stream(base, 'same')
        second_conn, second = _open_stream(base, 'same')
        first.fp.raw._sock.settimeout(5)
        try:
            try:
                while first.read(4096):
                    pass
            except socket.timeout as error:
                raise AssertionError(
                    'same-key reconnect left the first stream open') from error
            except (http.client.IncompleteRead, ConnectionError, OSError):
                pass  # replacement may surface as any of these close errors
            health = _wait_for_stream_count(base, 1)
            assert health['stream_tabs'] == ['same'], health
        finally:
            first.close()
            first_conn.close()
            second.close()
            second_conn.close()


def test_the_bridge_refuses_to_start_without_its_docroot(tmp):
    # A bridge that defaulted its docroot would write somewhere nobody chose.
    for missing in ('DAEDALUS_DIR', 'DAEDALUS_PORT'):
        env = dict(os.environ)
        # The port is never bound (startup fails first), so 0 reserves nothing.
        env.update({'DAEDALUS_DIR': tmp, 'DAEDALUS_PORT': '0',
                    'PYTHONDONTWRITEBYTECODE': '1'})
        del env[missing]
        proc = subprocess.run(
            [sys.executable, str(_util.ROOT / 'server.py')],
            env=env, capture_output=True, text=True, timeout=60)
        assert proc.returncode != 0, f'the bridge started without {missing}'
        assert missing in (proc.stdout + proc.stderr), (
            f'the failure for a missing {missing} does not name it: '
            f'{(proc.stdout + proc.stderr).strip()[:200]}')


def test_inherited_daedalus_variables_do_not_reach_a_bridge_child(tmp):
    # `bridge()` strips inherited `DAEDALUS_*` variables, so a poisoned export
    # around the suite cannot kill the child.
    prior = os.environ.get('DAEDALUS_STREAM_KEEPALIVE')
    os.environ['DAEDALUS_STREAM_KEEPALIVE'] = '0'
    try:
        with _util.bridge(tmp) as (base, _docroot):
            status, health = _util.get_json(base + '/health')
            assert status == 200, (status, health)
    finally:
        if prior is None:
            del os.environ['DAEDALUS_STREAM_KEEPALIVE']
        else:
            os.environ['DAEDALUS_STREAM_KEEPALIVE'] = prior
    assert os.environ.get('DAEDALUS_STREAM_KEEPALIVE') == prior


def test_numeric_environment_settings_fail_cleanly_at_startup(tmp):
    cases = (
        ('DAEDALUS_PORT', 'not-an-integer', 'integer from 0 to 65535'),
        ('DAEDALUS_PORT', '70000', 'integer from 0 to 65535'),
        ('DAEDALUS_STREAM_MAX_AGE', 'nan', 'finite positive number'),
        ('DAEDALUS_STREAM_KEEPALIVE', 'inf', 'finite positive number'),
        ('DAEDALUS_MAX_BODY_SIZE', '-1', 'non-negative integer'),
        ('DAEDALUS_MAX_SEGMENT_INDEX', '-1', 'non-negative integer'),
        ('DAEDALUS_MAX_SEGMENTS_PER_JOB', '-1', 'non-negative integer'),
        ('DAEDALUS_MAX_SEGMENT_JOB_SIZE', '-1', 'non-negative integer'),
        ('DAEDALUS_SEGMENT_JOB_RETENTION', '0', 'finite positive number'),
        ('DAEDALUS_CMD_TTL', '0', 'finite positive number'),
        ('DAEDALUS_CMD_TTL', 'not-a-number', 'finite positive number'),
        ('DAEDALUS_REQUEST_TIMEOUT', '0', 'finite positive number'),
        ('DAEDALUS_MAX_REQUEST_WORKERS', '0', 'integer from 1 to 4096'),
    )
    failures = []
    for name, value, requirement in cases:
        env = {name: value for name, value in os.environ.items()
               if not name.startswith('DAEDALUS_')}
        env.update({
            'DAEDALUS_DIR': str(Path(tmp) / name.lower()),
            # Overridden by the DAEDALUS_PORT cases below; never bound, so 0.
            'DAEDALUS_PORT': '0',
            'PYTHONDONTWRITEBYTECODE': '1',
            name: value,
        })
        proc = subprocess.run(
            [sys.executable, '-c', 'import server'], cwd=_util.ROOT,
            env=env, capture_output=True, text=True, timeout=60)
        output = (proc.stdout + proc.stderr).strip()
        if (proc.returncode == 0 or 'Traceback' in output
                or name not in output or requirement not in output):
            failures.append(
                f'{name}={value!r}: exit={proc.returncode}, output={output!r}')
    assert not failures, '\n'.join(failures)


def test_an_invalid_mcp_setting_stops_the_bridge_naming_it(tmp):
    # `import server` never runs __main__, and the front end's settings are
    # read on a thread where `threading` discards the parser's SystemExit, so
    # this drives the real entry point.
    if not all(importlib.util.find_spec(name) is not None
               for name in ('httpx', 'mcp', 'starlette')):
        _util.skip('the MCP front end\'s dependencies are not installed')
    failures = []
    for name, value, requirement in (
            ('DAEDALUS_MCP_PORT', 'abc', 'integer from 0 to 65535'),
            ('DAEDALUS_MCP_MAX_BODY_SIZE', '-1', 'non-negative integer')):
        env = {name: value for name, value in os.environ.items()
               if not name.startswith('DAEDALUS_')}
        env.update({
            'DAEDALUS_DIR': str(Path(tmp) / name.lower()),
            'DAEDALUS_PORT': '0',
            'DAEDALUS_TOKEN': 'lifecycle-test',
            'DAEDALUS_TOKEN_OVERRIDE': '',
            'PYTHONDONTWRITEBYTECODE': '1',
            name: value,
        })
        proc = subprocess.run(
            [sys.executable, str(_util.ROOT / 'server.py')], cwd=_util.ROOT,
            env=env, capture_output=True, text=True, timeout=60)
        output = (proc.stdout + proc.stderr).strip()
        if (proc.returncode == 0 or 'Traceback' in output
                or name not in output or requirement not in output):
            failures.append(
                f'{name}={value!r}: exit={proc.returncode}, '
                f'output={output!r}')
    assert not failures, '\n'.join(failures)


def test_non_finite_command_ttl_cannot_disable_the_collector(tmp):
    failures = []
    for value in ('nan', 'inf'):
        docroot = Path(tmp) / value
        queued = docroot / 'commands' / 'queue' / 'old.json'
        queued.parent.mkdir(parents=True)
        queued.write_text('{"id":"old"}', encoding='utf-8')
        os.utime(queued, (0, 0))
        env = {name: value for name, value in os.environ.items()
               if not name.startswith('DAEDALUS_')}
        env.update({
            'DAEDALUS_DIR': str(docroot),
            # Never bound (TTL validation fails at import), so 0.
            'DAEDALUS_PORT': '0',
            'DAEDALUS_CMD_TTL': value,
            'PYTHONDONTWRITEBYTECODE': '1',
        })
        probe = (
            'import server\n'
            'server.command_queue.collect_expired('
            'server.CMD_DIR, server.CMD_TTL)\n'
            'artifact = server.CMD_DIR / "queue" / "old.json"\n'
            'print(f"collector-returned retained={artifact.exists()}")\n'
        )
        proc = subprocess.run(
            [sys.executable, '-c', probe], cwd=_util.ROOT, env=env,
            capture_output=True, text=True, timeout=60)
        output = (proc.stdout + proc.stderr).strip()
        if (proc.returncode == 0 or 'DAEDALUS_CMD_TTL' not in output
                or 'finite positive number' not in output):
            failures.append(
                f'DAEDALUS_CMD_TTL={value!r}: exit={proc.returncode}, '
                f'output={output!r}, retained={queued.exists()}')
    assert not failures, '\n'.join(failures)


def test_the_stream_expires_a_command_by_the_ttl_not_the_max_age(tmp):
    # Both bounds reach `serve_stream` as keyword floats from one call, so a
    # swap is invisible to types; distinct values make it show.
    env = {
        'DAEDALUS_TOKEN_OVERRIDE': '',
        'DAEDALUS_TOKEN': 'lifecycle-test',
        'DAEDALUS_CMD_TTL': '60',
        'DAEDALUS_STREAM_MAX_AGE': '3600',
    }
    with _util.bridge(tmp, env=env) as (base, docroot):
        name = _util.token_name('lifecycle-test')
        qdir = Path(docroot) / 'commands' / f'{name}_extension'
        qdir.mkdir(parents=True)
        stale = qdir / '0000000000001_000001.json'
        fresh = qdir / '0000000000002_000002.json'
        stale.write_text('{"id":"older-than-the-ttl"}', encoding='utf-8')
        fresh.write_text('{"id":"inside-the-ttl"}', encoding='utf-8')
        now = time.time()
        # Past the 60s TTL, far inside the 3600s max age.
        os.utime(stale, (now - 300, now - 300))
        os.utime(fresh, (now, now))

        conn, response = _open_stream(base, 'extension')
        try:
            delivered = _first_stream_data(response)
        finally:
            response.close()
            conn.close()

        assert delivered['id'] == 'inside-the-ttl', delivered
        assert not stale.exists(), stale
