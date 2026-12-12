"""Daedalus MCP server: the extension command surface as MCP tools."""
import asyncio
import contextlib
import os, socket, sys, threading, time
from email.utils import formatdate
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError, UnexpectedToolError
from mcp.server.transport_security import TransportSecuritySettings

if __name__ == '__main__' and __package__ in (None, ''):
    sys.path.insert(
        0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

from daedalus_mcp import auth
from daedalus_mcp import request_guard
from daedalus_mcp import tools_cookies
from daedalus_mcp import tools_css
from daedalus_mcp import tools_eval
from daedalus_mcp import tools_hotfixes
from daedalus_mcp import tools_media
from daedalus_mcp import tools_network
from daedalus_mcp import tools_tabs
from daedalus_mcp.transport import BridgeSession, BridgeTransport
from daedalus_cli.output import configure_stdio
from daedalus_bridge.env_config import env_int
from daedalus_bridge.log_safe import log_safe

# Crash lines carry values this process did not choose, as in the bridge.
configure_stdio()

# Standalone entry point only: the in-process server passes the bridge's bound
# URL to start_in_thread, which matters when DAEDALUS_PORT=0.
LOCAL_URL = os.environ.get(
    'DAEDALUS_LOCAL_URL',
    f'http://127.0.0.1:{os.environ.get("DAEDALUS_PORT", "8081")}')


MCP_PORT = env_int('DAEDALUS_MCP_PORT', 8086, 0, 65535)
# Mirrors the bridge's DAEDALUS_MAX_BODY_SIZE, default and bound alike.
MAX_BODY_SIZE = env_int(
    'DAEDALUS_MCP_MAX_BODY_SIZE', 64 * 1024 * 1024, 0)
_token = request_guard.request_token
# Settings are passed explicitly, so the list must include the public hostname
# the reverse proxy fronts us with or proxied requests get a 421.
ALLOWED_HOSTS = [h.strip() for h in os.environ.get(
    'DAEDALUS_MCP_ALLOWED_HOSTS',
    '127.0.0.1:*,localhost:*'
).split(',') if h.strip()]

bridge = BridgeSession(LOCAL_URL, _token)

CARRIED_REFUSALS = {
    ValueError: '', RuntimeError: '', TimeoutError: 'timed out: '}


def _carried(error):
    """Whether `error` is a refusal: exactly a carried type (a subclass such
    as JSONDecodeError is a crash) raised from this package, so a library's
    error of a carried type (httpx's RuntimeError on a closed client) stays a
    crash."""
    if type(error) not in CARRIED_REFUSALS:
        return False
    raised = error.__traceback__
    while raised.tb_next is not None:
        raised = raised.tb_next
    return raised.tb_frame.f_globals.get('__name__', '').startswith(
        'daedalus_mcp.')


class ReasonCarryingServer(MCPServer):
    """MCPServer whose tool refusals reach the client with their reason.

    The SDK reports a tool's crash as a bare `Error executing tool <name>`.
    """

    async def call_tool(self, name, arguments, context=None):
        try:
            return await super().call_tool(name, arguments, context)
        except UnexpectedToolError as crash:
            refusal = crash.__cause__
            if not _carried(refusal):
                raise
            raise ToolError(
                f'{crash}: {CARRIED_REFUSALS[type(refusal)]}{refusal}'
            ) from refusal


mcp = ReasonCarryingServer('daedalus')
tool_module_inventory = []


def _register_tool_module(module):
    """Bind nested tool closures to this composition's bridge."""
    tools = module.register(mcp, bridge)
    tool_module_inventory.append((module, tools))
    return tools


tabs_tools = _register_tool_module(tools_tabs)
list_tabs = tabs_tools['list_tabs']
open_tab = tabs_tools['open_tab']
open_tabs = tabs_tools['open_tabs']
focus_tab = tabs_tools['focus_tab']
close_tab = tabs_tools['close_tab']
ext_navigate = tabs_tools['ext_navigate']
ext_reload = tabs_tools['ext_reload']

eval_tools = _register_tool_module(tools_eval)
exec = eval_tools['exec']
put = eval_tools['put']
result = eval_tools['result']
ping = eval_tools['ping']
navigate = eval_tools['navigate']
reload = eval_tools['reload']
title = eval_tools['title']
url = eval_tools['url']
ext_self_reload = eval_tools['ext_self_reload']

media_tools = _register_tool_module(tools_media)
screenshot = media_tools['screenshot']
uploads = media_tools['uploads']
delete_upload = media_tools['delete_upload']
segment_job = media_tools['segment_job']
segment_status = media_tools['segment_status']
allow_segment_origin = media_tools['allow_segment_origin']
revoke_segment_origin = media_tools['revoke_segment_origin']
list_segment_origins = media_tools['list_segment_origins']

cookies_tools = _register_tool_module(tools_cookies)
get_cookies = cookies_tools['get_cookies']
set_cookie = cookies_tools['set_cookie']
remove_cookie = cookies_tools['remove_cookie']
clear_cookies = cookies_tools['clear_cookies']

css_tools = _register_tool_module(tools_css)
inject_css = css_tools['inject_css']
remove_css = css_tools['remove_css']
block_requests = css_tools['block_requests']
unblock_requests = css_tools['unblock_requests']
list_block_rules = css_tools['list_block_rules']

hotfix_tools = _register_tool_module(tools_hotfixes)
store_hotfix = hotfix_tools['store_hotfix']
clear_hotfix = hotfix_tools['clear_hotfix']
clear_hotfixes = hotfix_tools['clear_hotfixes']
list_hotfixes = hotfix_tools['list_hotfixes']
set_permanent = hotfix_tools['set_permanent']

network_tools = _register_tool_module(tools_network)
net_capture = network_tools['net_capture']
net_capture_stop = network_tools['net_capture_stop']
net_capture_get = network_tools['net_capture_get']
cdp = network_tools['cdp']
fetch_timings = network_tools['fetch_timings']


# A cell, not a rebound global: a global written only there reads as dead.
_start_state = {'started': False}

# With DAEDALUS_MCP_PORT=0 the kernel picks, so anything printed or probed must
# come from the bound socket, not the configured value. The child-process
# variant travels on the startup line.
bound_port = 0
startup_error = ''
_bound = threading.Event()


# Windows: SO_REUSEADDR would let a second front end share a live port, so
# the listener uses SO_EXCLUSIVEADDRUSE, as the bridge does. Patchable name.
WIN32 = sys.platform == 'win32'


def _default_headers(config):
    if config.date_header:
        date = [(b'date', formatdate(time.time(), usegmt=True).encode())]
    else:
        date = []
    return date + config.encoded_headers


class _TickMiddleware:
    """The per-request tick, ahead of every HTTP request.

    Must stay outermost: a refusal's Date comes from the cached header list,
    which a tick inside auth would leave as old as the last accepted request.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        # Before the app: the response is assembled from the cached list when
        # the app sends its start message.
        if scope['type'] == 'http':
            await scope['app'].state.server.request_tick()
        await self.app(scope, receive, send)


def _refreshing_protocol_class(base):
    """`base` with the cached response headers refreshed per connection.

    A request uvicorn refuses below ASGI (a malformed request line, answered
    by `httptools_impl.send_400_response` from `server_state.default_headers`)
    never reaches the middleware, so without this its Date is as old as the
    last request.
    """

    class Refreshing(base):
        def connection_made(self, transport):
            self.server_state.default_headers[:] = _default_headers(
                self.config)
            super().connection_made(transport)

    return Refreshing


def _idle_server_class():
    """uvicorn.Server whose serve loop arms no timer while nothing is asked.

    Stock, that loop wakes every 0.1 s for the life of the process. This one
    waits on an Event that only a request, a connection or a shutdown wakes.

    Built here, not at module scope, because the suites drive `_serve` with a
    fake `uvicorn` in sys.modules.

    Uvicorn names with rename risk, each failing its own way:
    `main_loop` and `startup` are overridden, so a rename leaves ours dead
    code with no error. A renamed `main_loop` is the 0.1 s poll back. A
    renamed `startup` skips refresh_default_headers, so uvicorn-refused
    requests ship with no Date and no server header, and the readiness
    announcement (printed by our override) never appears, so the harness's
    readiness wait fails at its 900s bound. `should_exit` is replaced by a
    property here, so a rename leaves it permanently False and a graceful
    exit never happens. `on_tick` is called, not overridden, so a rename is
    an AttributeError on the first request. `config.http_protocol_class` is
    the silent one: if uvicorn cached the class elsewhere, the per-connection
    refresh would quietly stop.
    """
    import uvicorn

    class IdleServer(uvicorn.Server):
        # Server.__init__ assigns should_exit, so the setter's members must
        # exist first.
        def __init__(self, config):
            self._should_exit = False
            self._wake = asyncio.Event()
            self._counter = 0
            super().__init__(config)

        @property
        def should_exit(self):
            return self._should_exit

        @should_exit.setter
        def should_exit(self, value):
            self._should_exit = value
            self._wake.set()

        async def main_loop(self):
            # No timeout: a timer is the cost this class removes. The check
            # precedes the clear, which would drop the constructor's set.
            if self.should_exit:
                return
            self._wake.clear()
            await self._wake.wait()

        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            self.refresh_default_headers()
            print(f'[MCP] streamable-http on 127.0.0.1:{bound_port}',
                  flush=True)

        def refresh_default_headers(self):
            """Rebuild `default_headers` the way uvicorn's own tick does.

            Through a slice, with `request_tick` restoring the identity: the
            protocols capture this list at RequestReceived and use that object
            when the response starts, so a rebind orphans the response.
            """
            self.server_state.default_headers[:] = _default_headers(
                self.config)

        async def request_tick(self):
            """The work uvicorn's on_tick did ten times a second.

            The counter advances once per request, so on_tick's
            once-per-ten branch (max-requests, callback_notify, the exit
            decision) still runs. Not wrapped as uvicorn does: on_tick sees
            `counter % 10`, and 864000 % 10 == 0.
            """
            self._counter += 1
            pinned = self.server_state.default_headers
            self.refresh_default_headers()
            try:
                if await self.on_tick(self._counter):
                    self.should_exit = True
            finally:
                # on_tick rebinds the attribute every tenth tick, or on raise,
                # orphaning the in-flight cycles' list.
                if self.server_state.default_headers is not pinned:
                    pinned[:] = self.server_state.default_headers
                    self.server_state.default_headers = pinned

    return IdleServer


def _serve():
    global bound_port, startup_error
    try:
        app = mcp.streamable_http_app(
            # SDK needs >0; auth enforces 0.
            max_request_body_size=max(MAX_BODY_SIZE, 1),
            transport_security=TransportSecuritySettings(
                enable_dns_rebinding_protection=True,
                allowed_hosts=ALLOWED_HOSTS,
            ),
        )
        app.add_middleware(
            auth.BearerAuth,
            max_body_size=MAX_BODY_SIZE,
        )
        # Added last, so it is outermost.
        app.add_middleware(_TickMiddleware)

        inner_lifespan = app.router.lifespan_context

        @contextlib.asynccontextmanager
        async def lifespan_context(_app):
            try:
                async with inner_lifespan(_app):
                    yield
            finally:
                await BridgeTransport.close_current_loop_clients()

        app.router.lifespan_context = lifespan_context
        import uvicorn
        # Bind here: the port is known synchronously (0 included), and a
        # collision raises where the catch below reports it, not silently
        # inside uvicorn.
        config = uvicorn.Config(
            app, host='127.0.0.1', port=MCP_PORT, log_level='warning')
        # load() resolves `http`; startup builds its protocol from the result.
        config.load()
        config.http_protocol_class = _refreshing_protocol_class(
            config.http_protocol_class)
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if WIN32:
            sock.setsockopt(
                socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(('127.0.0.1', MCP_PORT))
        bound_port = sock.getsockname()[1]
        _bound.set()
        # The middleware reads the server from `scope['app']`.
        app.state.server = server = _idle_server_class()(config)
        server.run(sockets=[sock])
    except Exception as e:
        startup_error = f'[MCP] serve crashed: {log_safe(e)}'
        print(startup_error, file=sys.stderr, flush=True)


def start_in_thread(local_url: str | None = None) -> threading.Thread:
    if _start_state['started']:
        raise RuntimeError(
            'start_in_thread called more than once for this module')
    _start_state['started'] = True
    bridge.rebind(local_url)
    t = threading.Thread(target=_serve, daemon=True, name='mcp-server')
    t.start()
    return t


if __name__ == '__main__':
    start_in_thread().join()
