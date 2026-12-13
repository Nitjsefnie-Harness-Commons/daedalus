#!/usr/bin/env python3
"""The listeners refuse to share a port a live listener already holds."""
import asyncio
import contextlib
import io
import socket
import sys
import types
from email.utils import formatdate
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _daedalus_env  # noqa: E402
import _mcp_load  # noqa: E402
import _util  # noqa: E402

suite_scope = _mcp_load.token_env
# 2001-09-09T01:46:40Z: a Date assertion compares bytes with no margin.
FROZEN = 1000000000.0


def _frozen_date(at):
    return formatdate(at, usegmt=True).encode()


class _StubSocket:
    def __init__(self, created):
        self.events = []
        self.created = created
        self.bound = ('127.0.0.1', 0)
        created.append(self)

    def setsockopt(self, level, option, value):
        self.events.append(('setsockopt', level, option, value))

    def bind(self, address):
        self.events.append(('bind', address))
        self.bound = address

    def getsockname(self):
        return self.bound


class _StubSocketModule:
    # SO_EXCLUSIVEADDRUSE exists only in Windows CPython; the value never
    # reaches an OS, the assertions pin only that the branch read this name.
    AF_INET = socket.AF_INET
    SOCK_STREAM = socket.SOCK_STREAM
    SOL_SOCKET = socket.SOL_SOCKET
    SO_EXCLUSIVEADDRUSE = -5

    def __init__(self, created):
        self.created = created
        self.socket = lambda _family, _type: _StubSocket(created)


def _exclusive_events():
    return [('setsockopt', socket.SOL_SOCKET,
             _StubSocketModule.SO_EXCLUSIVEADDRUSE, 1)]


def _reuse_events(port):
    return [('setsockopt', socket.SOL_SOCKET, socket.SO_REUSEADDR, 1),
            ('bind', ('127.0.0.1', port))]


def _load_server(tmp):
    with _daedalus_env.isolated({
            'DAEDALUS_DIR': str(tmp), 'DAEDALUS_PORT': '0'}):
        return _util.load(_util.ROOT / 'server.py', 'server_exclusive_bind')


def _bridge_instance(mod, created, address):
    server = mod.ThreadingHTTPServer.__new__(mod.ThreadingHTTPServer)
    server.socket = _StubSocket(created)
    server.server_address = address
    return server


def test_the_windows_bridge_arm_excludes_the_port(tmp):
    for windows in (True, False):
        mod = _load_server(Path(tmp) / str(windows))
        created = []
        if windows:
            mod.socket = _StubSocketModule(created)
        mod.WIN32 = windows
        address = ('127.0.0.1', 64738)
        server = _bridge_instance(mod, created, address)
        server.server_bind()
        if windows:
            assert not server.allow_reuse_address
            assert server.socket.events == _exclusive_events() + [
                ('bind', address)], server.socket.events
        else:
            assert bool(server.allow_reuse_address) is True
            assert server.socket.events == _reuse_events(64738), (
                server.socket.events)
        assert server.server_address == address
        assert server.server_name == '127.0.0.1'
        assert server.server_port == 64738


def test_the_posix_bridge_listener_keeps_reuse_address(tmp):
    # getsockopt is the only proof: the standard library applies the flag
    # inside the bind the bridge overrides. Darwin reports 4, Linux 1.
    if sys.platform == 'win32':
        _util.skip('the Windows arm is pinned by the recorded binds')
    with _daedalus_env.isolated({
            'DAEDALUS_DIR': str(tmp), 'DAEDALUS_PORT': '0'}):
        mod = _util.load(_util.ROOT / 'server.py', 'server_exclusive_live')
    server = mod.ThreadingHTTPServer(('127.0.0.1', 0), mod.Handler)
    try:
        observed = server.socket.getsockopt(
            socket.SOL_SOCKET, socket.SO_REUSEADDR)
        assert observed != 0, (
            sys.platform, observed, socket.SO_REUSEADDR,
            socket.SOL_SOCKET, server.allow_reuse_address)
    finally:
        server.server_close()


def test_the_windows_mcp_arm_excludes_the_port(tmp):
    del tmp
    _mcp_load._need_deps()
    mod = _mcp_load._load_mcp_at_port('http://127.0.0.1:1', 59981)
    created = []
    mod.socket = _StubSocketModule(created)
    mod.WIN32 = True
    handed, banner, _built = _mcp_load._serve_with_fake_uvicorn(mod)
    assert not mod.startup_error, mod.startup_error
    assert '[MCP] streamable-http on 127.0.0.1:59981' in banner, banner
    assert handed == [created[0]], (handed, created)
    assert created[0].events == _exclusive_events() + [
        ('bind', ('127.0.0.1', 59981))], created[0].events


def test_the_posix_mcp_arm_keeps_the_reuse_path(tmp):
    del tmp
    _mcp_load._need_deps()
    mod = _mcp_load._load_mcp_at_port('http://127.0.0.1:1', 0)
    mod.WIN32 = False
    handed, banner, _built = _mcp_load._serve_with_fake_uvicorn(mod)
    assert not mod.startup_error, mod.startup_error
    assert f'127.0.0.1:{mod.bound_port}' in banner, banner
    assert len(handed) == 1, handed
    sock = handed[0]
    assert mod.bound_port == sock.getsockname()[1]
    assert mod.bound_port > 0
    observed = sock.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR)
    assert observed != 0, (
        sys.platform, observed, socket.SO_REUSEADDR, socket.SOL_SOCKET)
    sock.close()


def test_the_armed_bridge_platform_value_matches_the_host(tmp):
    # Every other test overwrites WIN32, so only this fresh load catches a
    # corrupted platform read.
    mod = _load_server(Path(tmp) / 'armed-bridge')
    expected = sys.platform == 'win32'
    assert mod.WIN32 == expected, (mod.WIN32, sys.platform)


def test_the_armed_mcp_platform_value_matches_the_host(tmp):
    del tmp
    _mcp_load._need_deps()
    mod = _mcp_load._load_mcp_at_port('http://127.0.0.1:1', 59980)
    expected = sys.platform == 'win32'
    assert mod.WIN32 == expected, (mod.WIN32, sys.platform)


def _idle_front_end():
    _mcp_load._need_deps()
    return _mcp_load._load_mcp_at_port('http://127.0.0.1:1', 0)


def _spin(turns):
    # A fixed number of loop turns, never wall time.
    async def spin():
        for _ in range(turns):
            await asyncio.sleep(0)
    return spin()


def _send_http(app, headers=(), path='/mcp'):
    sent = []
    scope = {
        'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1',
        'method': 'POST', 'scheme': 'http', 'path': path,
        'raw_path': path.encode(), 'query_string': b'', 'root_path': '',
        'headers': [(b'content-length', b'0')] + list(headers),
    }

    async def receive():
        return {'type': 'http.request', 'body': b'', 'more_body': False}

    async def send(message):
        sent.append(message)

    async def drive():
        await app(scope, receive, send)
        return sent

    return drive()


def _armed_timer_delays(build):
    # `wait_for(x, 0.1)` arms a timer and an Event wait arms none; both go
    # through `call_at`, which `call_soon` does not touch. The loop's clock
    # moves only to an armed deadline, so no runner delay enters a reading.
    loop = asyncio.new_event_loop()
    armed, now = [], [0.0]
    original = loop.call_at

    def call_at(when, callback, *args, context=None):
        armed.append(round(when - now[-1], 3))
        now.append(when)
        return original(when, callback, *args, context=context)

    loop.time, loop.call_at = lambda: now[-1], call_at
    try:
        return loop.run_until_complete(build(armed)), armed
    finally:
        loop.close()


class _WaitCounter:
    # A re-waiting loop counts more than one wait and a sleep(0) spin counts
    # none, so the count needs no clock.

    def __init__(self, event):
        self._event = event
        self.waits = 0

    def clear(self):
        return self._event.clear()

    def set(self):
        return self._event.set()

    def wait(self):
        self.waits += 1
        return self._event.wait()


def _freeze_the_front_end_clock(mod, at=FROZEN):
    # The server reads only `time.time()` from `time`. Byte comparison makes
    # `usegmt=False` observable: under `TZ=UTC` local time renders identically.
    mod.time = types.SimpleNamespace(time=lambda: at)
    return at


def test_serve_hands_uvicorn_a_derived_server(tmp):
    del tmp
    _mcp_load._need_deps()
    mod = _mcp_load._load_mcp_at_port('http://127.0.0.1:1', 0)
    handed, _banner, built = _mcp_load._serve_with_fake_uvicorn(mod)
    assert not mod.startup_error, mod.startup_error
    assert len(built) == 1, built
    derived = type(built[0])
    assert issubclass(derived, _mcp_load._FakeUvicornServer), derived
    assert hasattr(derived, 'main_loop'), derived
    assert hasattr(derived, 'request_tick'), derived
    assert len(handed) == 1, handed
    handed[0].close()


def _idle_server(mod, config=None, date_header=True):
    import uvicorn
    if config is None:
        config = uvicorn.Config(mod.mcp.streamable_http_app(),
                                log_level='warning',
                                date_header=date_header)
    config.load()
    server = mod._idle_server_class()(config)
    server.refresh_default_headers()
    return server


def _config_with_probe_headers():
    import uvicorn
    from starlette.applications import Starlette
    return uvicorn.Config(Starlette(), log_level='warning',
                          headers=[('x-probe', '1')])


def test_the_tick_omits_the_date_when_the_config_disables_it(tmp):
    del tmp
    server = _idle_server(_idle_front_end(), date_header=False)
    headers = dict(server.server_state.default_headers)
    assert set(headers) == {b'server'}, headers


def test_the_serve_loop_parks_on_one_wait_and_arms_no_timer(tmp):
    # The exit arrives after entry in the first drive and before it in the
    # second, which the clear at entry would otherwise swallow.
    del tmp
    mod = _idle_front_end()

    async def drive_after(armed):
        server = _idle_server(mod)
        counter = _WaitCounter(server._wake)
        server._wake = counter
        task = asyncio.ensure_future(server.main_loop())
        await _spin(4)
        assert not task.done(), 'the loop returned before should_exit'
        idle = list(armed)
        server.should_exit = True
        await _spin(4)
        return idle, counter.waits, task.done()

    async def drive_first(_armed):
        server = _idle_server(mod)
        server.should_exit = True
        task = asyncio.ensure_future(server.main_loop())
        await _spin(4)
        return task.done()

    (idle, waits, after), _armed = _armed_timer_delays(drive_after)
    assert idle == [], ('the loop armed a timer while idle', idle)
    assert waits == 1, waits
    assert after, 'the loop did not return once should_exit was set'
    first, _armed = _armed_timer_delays(drive_first)
    assert first, 'the loop waited on an exit that was already set'


def test_the_timer_recorder_sees_a_timer_when_one_is_armed(tmp):
    # Positive control: without it the idle assertion passes against a recorder
    # that records nothing.
    del tmp
    _result, armed = _armed_timer_delays(lambda _armed: asyncio.sleep(0.1))
    assert armed == [0.1], armed


def test_a_request_refreshes_the_date_header_the_cycle_already_holds(tmp):
    # Protocols concatenate the list they captured when the response starts, so
    # a refresh that rebinds never reaches it.
    del tmp
    from starlette.applications import Starlette
    mod = _idle_front_end()
    frozen = _freeze_the_front_end_clock(mod)
    server = _idle_server(mod, _config_with_probe_headers())
    app = Starlette()
    app.state.server = server
    app.add_middleware(mod._TickMiddleware)
    server.server_state.default_headers[:] = [(b'server', b'stale')]
    captured = server.server_state.default_headers

    asyncio.run(_send_http(app))
    assert server.server_state.default_headers is captured, (
        'the refresh rebound the attribute instead of updating it')
    headers = dict(captured)
    assert set(headers) == {b'date', b'server', b'x-probe'}, headers
    assert headers[b'server'] == b'uvicorn', headers
    assert headers[b'x-probe'] == b'1', headers
    assert headers[b'date'] == _frozen_date(frozen), headers


def test_the_tick_runs_before_the_app_reads_the_headers(tmp):
    # The response is assembled from the cached list at the app's start
    # message, so a tick after the app returns stale headers.
    del tmp
    from starlette.applications import Starlette
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route
    mod = _idle_front_end()
    frozen = _freeze_the_front_end_clock(mod)
    server = _idle_server(mod, _config_with_probe_headers())
    seen = []

    async def endpoint(_request):
        seen.append(dict(server.server_state.default_headers))
        return PlainTextResponse('ok')

    app = Starlette(routes=[Route('/probe', endpoint, methods=['POST'])])
    app.state.server = server
    app.add_middleware(mod._TickMiddleware)
    server.server_state.default_headers[:] = [(b'server', b'stale')]

    asyncio.run(_send_http(app, path='/probe'))
    assert len(seen) == 1, seen
    assert seen[0][b'date'] == _frozen_date(frozen), seen


def test_the_request_tick_keeps_the_list_the_cycles_captured(tmp):
    # uvicorn's own on_tick rebinds default_headers on every tenth counter,
    # orphaning the list in-flight cycles captured.
    del tmp
    mod = _idle_front_end()
    frozen = _freeze_the_front_end_clock(mod)
    server = _idle_server(mod, _config_with_probe_headers())
    captured = server.server_state.default_headers

    async def drive():
        for _ in range(12):
            await server.request_tick()

    asyncio.run(drive())
    assert server.server_state.default_headers is captured, (
        'a tick rebound the list the in-flight cycles hold')
    headers = dict(captured)
    assert set(headers) == {b'date', b'server', b'x-probe'}, headers
    assert headers[b'date'] == _frozen_date(frozen), headers


def test_a_connection_refreshes_the_headers_a_parser_refusal_answers(tmp):
    # A malformed request line is answered by the protocol from the cached
    # list, never reaching the middleware.
    del tmp
    _mcp_load._need_deps()
    mod = _mcp_load._load_mcp_at_port('http://127.0.0.1:1', 0)
    handed, _banner, built = _mcp_load._serve_with_fake_uvicorn(mod)
    assert not mod.startup_error, mod.startup_error
    server = built[0]
    frozen = _freeze_the_front_end_clock(mod)
    protocol = server.config.http_protocol_class
    assert issubclass(protocol, _mcp_load._FakeProtocol), protocol
    assert protocol is not _mcp_load._FakeProtocol, protocol
    server.server_state.default_headers[:] = [(b'server', b'stale')]
    captured = server.server_state.default_headers

    connection = protocol(
        config=server.config, server_state=server.server_state)
    transport = type('T', (), {
        'get_extra_info': lambda _s, _n, default=None: default})()
    connection.connection_made(transport)

    assert connection.connections == 1, connection.connections
    assert server.server_state.default_headers is captured
    headers = dict(captured)
    assert headers[b'date'] == _frozen_date(frozen), headers
    handed[0].close()


def test_the_serve_loop_honours_the_max_requests_limit(tmp):
    # uvicorn decides the limit inside `on_tick`; a request tick that stopped
    # calling it would silently drop the limit.
    del tmp
    import uvicorn
    from starlette.applications import Starlette
    mod = _idle_front_end()
    config = uvicorn.Config(
        Starlette(), log_level='warning', limit_max_requests=2,
        limit_max_requests_jitter=0)
    server = _idle_server(mod, config)
    assert server.limit_max_requests == 2, server.limit_max_requests

    async def drive():
        seen = []
        for total in range(3):
            server.server_state.total_requests = total
            await server.request_tick()
            seen.append(server.should_exit)
        return seen

    assert asyncio.run(drive()) == [False, False, True]


def test_the_serve_loop_runs_the_configured_callback_notify(tmp):
    # `on_tick` reaches the callback only on a counter divisible by ten, so a
    # tick passing a constant would never notify or always notify.
    del tmp
    import uvicorn
    from starlette.applications import Starlette
    mod = _idle_front_end()
    notified = []

    async def callback_notify():
        notified.append(1)

    config = uvicorn.Config(Starlette(), log_level='warning',
                            callback_notify=callback_notify,
                            timeout_notify=0)
    server = _idle_server(mod, config)

    async def drive():
        for _ in range(10):
            await server.request_tick()

    asyncio.run(drive())
    assert notified, 'callback_notify never ran'
    assert len(notified) == 1, notified


def test_startup_populates_the_headers_a_below_asgi_refusal_sends(tmp):
    # A request uvicorn refuses below ASGI never reaches the middleware, so the
    # cache must be filled at startup.
    del tmp
    import uvicorn
    mod = _idle_front_end()
    frozen = _freeze_the_front_end_clock(mod)
    server = _idle_server(mod, _config_with_probe_headers())
    server.server_state.default_headers[:] = []
    reached = []

    async def base_startup(_self, sockets=None):
        reached.append(sockets)

    original = uvicorn.Server.startup
    uvicorn.Server.startup = base_startup
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            asyncio.run(server.startup(sockets=None))
    finally:
        uvicorn.Server.startup = original
    assert reached == [None], reached
    headers = dict(server.server_state.default_headers)
    assert set(headers) == {b'date', b'server', b'x-probe'}, headers
    assert headers[b'date'] == _frozen_date(frozen), headers


def test_the_tick_middleware_skips_a_non_http_scope(tmp):
    # Starlette routes every scope type through the stack, lifespan included.
    del tmp
    from starlette.applications import Starlette
    mod = _idle_front_end()
    server = _idle_server(mod, _config_with_probe_headers())
    calls = []

    async def spy():
        calls.append(1)

    server.request_tick = spy
    app = Starlette()
    app.state.server = server
    app.add_middleware(mod._TickMiddleware)
    down = []

    async def receive():
        return {'type': 'lifespan.startup'}

    async def send(message):
        down.append(message['type'])

    asyncio.run(app({'type': 'lifespan', 'asgi': {'version': '3.0'}},
                    receive, send))
    assert calls == [], calls
    assert 'lifespan.startup.complete' in down, down


def test_the_tick_middleware_sits_outside_the_bearer_auth_middleware(tmp):
    # Read off the built stack, not off the order the two are added in.
    del tmp
    _mcp_load._need_deps()
    mod = _mcp_load._load_mcp_at_port('http://127.0.0.1:1', 0)
    handed, _banner, built = _mcp_load._serve_with_fake_uvicorn(mod)
    assert not mod.startup_error, mod.startup_error
    names, node = [], built[0].config.app.build_middleware_stack()
    while node is not None:
        names.append(type(node).__name__)
        node = getattr(node, 'app', None)
    assert names.index('_TickMiddleware') < names.index('BearerAuth'), names
    handed[0].close()


def test_a_refused_request_still_refreshes_the_date_header(tmp):
    del tmp
    _mcp_load._need_deps()
    mod = _mcp_load._load_mcp_at_port('http://127.0.0.1:1', 0)
    handed, _banner, built = _mcp_load._serve_with_fake_uvicorn(mod)
    assert not mod.startup_error, mod.startup_error
    app = built[0].config.app
    server = built[0]
    stale = _freeze_the_front_end_clock(mod)
    server.server_state.default_headers[:] = [(b'server', b'stale')]
    captured = server.server_state.default_headers
    fresh = _freeze_the_front_end_clock(mod, FROZEN + 3600)

    sent = asyncio.run(_send_http(app))

    assert sent and sent[0]['status'] == 401, sent
    assert server.server_state.default_headers is captured
    headers = dict(captured)
    assert headers[b'date'] == _frozen_date(fresh), headers
    assert headers[b'date'] != _frozen_date(stale), headers
    handed[0].close()
