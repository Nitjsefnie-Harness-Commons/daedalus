"""Loads the MCP front end for every suite, so a shell's `DAEDALUS_*` cannot
redirect a load."""
import asyncio
import contextlib
import http.client
import importlib.util
import io
import json
import logging
import os
import socket
import sys
import time
import types
from unittest import mock

import _daedalus_env
import _util

# find_spec avoids an import kept only for its truthiness, which linters read
# as dead.
DEPS = all(importlib.util.find_spec(name) is not None
           for name in ('httpx', 'mcp', 'starlette'))

TOK = 'mcptok'
BRIDGE_ENV = {'DAEDALUS_TOKEN': TOK, 'DAEDALUS_TOKEN_OVERRIDE': TOK}


def token_env():
    # Requests resolve credentials after load isolation ends; a nonempty
    # override
    # keeps a legacy shell alias from replacing TOK.
    return mock.patch.dict(os.environ, BRIDGE_ENV)


@contextlib.contextmanager
def quiet_token_env():
    loggers = [logging.getLogger(name) for name in ('httpx', 'mcp')]
    levels = [logger.level for logger in loggers]
    try:
        for logger in loggers:
            logger.setLevel(logging.WARNING)  # quiet per-request INFO logs
        with token_env():
            yield
    finally:
        for logger, level in zip(loggers, levels):
            logger.setLevel(level)


class _FakeUvicornServer:
    # `handed` and `built` are class state because `_serve` subclasses whatever
    # `uvicorn.Server` names, and a lambda is not a base class.
    handed = []
    built = []

    def __init__(self, config):
        self.config = config
        self.server_state = types.SimpleNamespace(default_headers=[])
        self.should_exit = False
        type(self).built.append(self)

    async def on_tick(self, counter):
        del counter
        return False

    async def startup(self, sockets=None):
        pass

    def run(self, sockets=None):
        type(self).handed.extend(sockets or ())

        async def serve():
            await self.startup(sockets)
            self.should_exit = True
        asyncio.run(serve())


class _FakeConfig:
    # `date_header` and `encoded_headers` are what the tick reads to rebuild
    # the
    # cached headers.

    def __init__(self, app, **settings):
        self.app = app
        self.settings = settings
        self.date_header = True
        self.encoded_headers = [(b'server', b'uvicorn')]
        self.loaded = False
        self.http_protocol_class = _FakeProtocol

    def load(self):
        self.loaded = True


class _FakeProtocol:
    def __init__(self, config=None, server_state=None, app_state=None,
                 _loop=None):
        self.config = config
        self.server_state = server_state
        self.app_state = app_state
        self.connections = 0

    def connection_made(self, transport):
        self.connections += 1


def _serve_with_fake_uvicorn(mod):
    # Returns (handed sockets, banner text, built Servers); the caller closes
    # any
    # real socket in the first.
    handed, built, banner = [], [], io.StringIO()
    names = {'Config': _FakeConfig,
             'Server': type('Server', (_FakeUvicornServer,),
                            {'handed': handed, 'built': built})}
    previous = sys.modules.get('uvicorn')
    fake = types.ModuleType('uvicorn')
    fake.__dict__.update(names)
    sys.modules['uvicorn'] = fake
    try:
        with contextlib.redirect_stdout(banner):
            mod._serve()
    finally:
        if previous is None:
            sys.modules.pop('uvicorn', None)
        else:
            sys.modules['uvicorn'] = previous
    return handed, banner.getvalue(), built


def _refusal_date(port):
    sock = socket.create_connection(('127.0.0.1', port), timeout=10)
    try:
        sock.sendall(b'NOT-A-REQUEST\r\n\r\n')
        raw = b''
        while b'\r\n\r\n' not in raw:
            raw += sock.recv(4096)
    finally:
        sock.close()
    assert raw.startswith(b'HTTP/1.1 400'), raw[:120]
    for line in raw.split(b'\r\n'):
        if line[:5].lower() == b'date:':
            return line.split(b':', 1)[1].strip()
    raise AssertionError(f'the refusal carried no Date: {raw[:200]!r}')


def _need_deps():
    if not DEPS:
        _util.skip('daedalus_mcp.server dependencies (httpx/mcp/starlette) '
                   'not installed')


def _load_mcp(base_url, mcp_port=None, max_body_size=None):
    applied = dict(BRIDGE_ENV, DAEDALUS_LOCAL_URL=base_url)
    if mcp_port is not None:
        applied['DAEDALUS_MCP_PORT'] = str(mcp_port)
    if max_body_size is not None:
        applied['DAEDALUS_MCP_MAX_BODY_SIZE'] = str(max_body_size)
    with _daedalus_env.isolated(applied):
        return _util.load(_util.ROOT / 'daedalus_mcp' / 'server.py',
                          'mcp_server_under_test_' + str(time.time_ns()))


def _start_in_thread(mod, local_url=None):
    # Rebinding reads the environment again after import isolation has ended.
    with _daedalus_env.isolated({}):
        return mod.start_in_thread(local_url)


def _wait_for_mcp(port, deadline=20):
    probe = {'jsonrpc': '2.0', 'id': 'wait-for-mcp',
             'method': 'initialize', 'params': {}}
    url = f'http://127.0.0.1:{port}/mcp'
    deadline = time.time() + deadline
    while True:
        try:
            status, raw = _util.request(url, 'POST', body=probe, timeout=1)
        except (OSError, http.client.HTTPException):
            if time.time() > deadline:
                raise AssertionError('MCP port never came up') from None
            time.sleep(0.1)
            continue
        try:
            error = json.loads(raw).get('error')
        except json.JSONDecodeError:
            error = None
        if status == 401 and error == 'missing Bearer token':
            return
        raise AssertionError(
            f'port {port} is answered by something that is not the MCP '
            f'server: {status} {raw[:200]!r}')


def _load_mcp_at_port(base_url, port, max_body_size=None):
    return _load_mcp(base_url, mcp_port=port, max_body_size=max_body_size)


def _start_mcp_in_process(base, max_body_size=None, diagnostics=None):
    # `diagnostics`, when given, receives the captured (stdout, stderr).
    # Neither is
    # raced: the banner precedes the first accepted request and the crash print
    # precedes the serve thread's exit.
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        mod = _load_mcp_at_port(base, 0, max_body_size=max_body_size)
        thread = _start_in_thread(mod)
        deadline = time.time() + 10
        try:
            while time.time() < deadline:
                if mod._bound.wait(timeout=0.05):
                    port = mod.bound_port
                    _wait_for_mcp(port)
                    return mod, port
                if mod.startup_error:
                    thread.join()
                    raise AssertionError(mod.startup_error)
            raise AssertionError(
                'MCP listener did not announce its port in 10s')
        finally:
            if diagnostics is not None:
                diagnostics.append((out.getvalue(), err.getvalue()))


def _mcp_request(port, body, authorizations=None, session_ids=None,
                 hosts=None, origins=None):
    # Repeated headers are sent as repeated physical headers.
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    connection = http.client.HTTPConnection(
        '127.0.0.1', port, timeout=10)
    connection.putrequest('POST', '/mcp', skip_host=hosts is not None)
    connection.putheader('Content-Type', 'application/json')
    connection.putheader('Accept', 'application/json, text/event-stream')
    connection.putheader('Content-Length', str(len(raw)))
    values = ([f'Bearer {TOK}'] if authorizations is None
              else authorizations)
    for authorization in values:
        connection.putheader('Authorization', authorization)
    for session_id in session_ids or ():
        connection.putheader('Mcp-Session-Id', session_id)
    for host in hosts or ():
        connection.putheader('Host', host)
    for origin in origins or ():
        connection.putheader('Origin', origin)
    connection.endheaders(raw)
    response = connection.getresponse()
    status = response.status
    session_id = response.getheader('Mcp-Session-Id')
    response_body = response.read()
    connection.close()
    return status, session_id, response_body


def _mcp_payload(raw):
    for line in raw.splitlines():
        if line.startswith(b'data: '):
            return json.loads(line[6:])
    return json.loads(raw)


def _open_mcp_session(port):
    initialize = {
        'jsonrpc': '2.0', 'id': 'initialize', 'method': 'initialize',
        'params': {'protocolVersion': '2024-11-05', 'capabilities': {},
                   'clientInfo': {'name': 'security-regression',
                                  'version': '0'}}}
    status, session_id, raw = _mcp_request(port, initialize)
    assert status == 200 and session_id, (status, session_id, raw)
    status, _unused, raw = _mcp_request(
        port, {'jsonrpc': '2.0', 'method': 'notifications/initialized'},
        session_ids=(session_id,))
    assert status == 202, (status, raw)
    return session_id


def _call_mcp_tool(port, session_id, request_id, name, arguments=None):
    status, _unused, raw = _mcp_request(
        port,
        {'jsonrpc': '2.0', 'id': request_id, 'method': 'tools/call',
         'params': {'name': name, 'arguments': arguments or {}}},
        session_ids=(session_id,))
    assert status == 200, (status, raw)
    return _mcp_payload(raw)


def _mcp_tool_text(reply):
    return ''.join(
        item.get('text', '')
        for item in reply.get('result', {}).get('content', [])
        if isinstance(item, dict))


@contextlib.contextmanager
def surface_responder_errors(thread, errors, timeout, stop=None):
    # A responder failing in its own thread would leave the caller reporting a
    # timeout, so the responder's exception is re-raised instead.
    try:
        yield
    finally:
        if stop is not None:
            stop.set()
        thread.join(timeout=timeout)
        failure = next((item for item in errors
                        if isinstance(item, Exception)), None)
        if failure is not None:
            raise failure from None


def _answer_mcp_command(base, docroot, mod, call, result, tab='extension'):
    # `call` runs with `wait=False`, so the bridge returns the enqueued command
    # and
    # nothing blocks or polls. Returns (tool result, payload the bridge got).
    # `docroot` is unused; it stays so call sites passing the fixture keep
    # working.
    del docroot
    # The token is a ContextVar, as BearerAuth sets it per request.
    mod._token.set(TOK)
    value = asyncio.run(call())
    queued = value.get('command') if isinstance(value, dict) else None
    # Checked here so a command missing a field fails with a message, not a
    # bare KeyError.
    if not isinstance(queued, dict) or not {'id', '_did'} <= set(queued):
        raise AssertionError(
            "a wait=False send answers {'command': <the enqueued command>}"
            f' with its id and delivery id; got {value!r}')
    status, _ = _util.post_json(base + '/result', {
        'token': TOK, 'tabId': tab, 'id': queued['id'], 'result': result,
        'error': None, 'ts': 1, '_did': queued['_did']})
    assert status == 200, status
    return value, queued
