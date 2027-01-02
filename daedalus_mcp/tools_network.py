"""Network and CDP tools for the Daedalus MCP front end."""
from daedalus_mcp.transport import named_tab

# Matches NET_CAPTURE_MAX in extension/worker/netcapture.js and the CLI.
NET_CAPTURE_MAX = 20000


def register(mcp, bridge):
    @mcp.tool()
    async def net_capture(chrome_tab: int | None = None,
                          max_requests: int = 1000,
                          wait: bool = True) -> dict:
        """Start CDP network capture on a tab. Returns {tabId, already?,
        buffered?, maxRequests?}, or the enqueued command with
        `wait=False`."""
        fields: dict = {}
        if chrome_tab is not None:
            fields['tabId'] = int(chrome_tab)
        # The extension enforces the same range on arrival; the buffer is a
        # service-worker memory budget.
        if not isinstance(max_requests, int):
            raise ValueError('max_requests must be an integer')
        if isinstance(max_requests, bool):
            raise ValueError('max_requests must be an integer')
        if max_requests < 1:
            raise ValueError(
                f'max_requests must be an integer from 1 to '
                f'{NET_CAPTURE_MAX}; got {max_requests}')
        if max_requests > NET_CAPTURE_MAX:
            raise ValueError(
                f'max_requests must be an integer from 1 to '
                f'{NET_CAPTURE_MAX}; got {max_requests}')
        fields['maxRequests'] = int(max_requests)
        return await bridge.ext_cmd(
            '_net_cap', 'net-capture', timeout=15, wait=wait, **fields)

    @mcp.tool()
    async def net_capture_stop(chrome_tab: int | None = None,
                               bodies: bool = False,
                               wait: bool = True) -> dict:
        """Stop capture and return buffered requests; `dropped` counts the
        older ones past `max_requests`. `bodies=True` fetches
        response bodies. `wait=False` returns the command the bridge
        enqueued."""
        fields: dict = {}
        if chrome_tab is not None:
            fields['tabId'] = int(chrome_tab)
        if bodies:
            fields['bodies'] = True
        return await bridge.ext_cmd(
            '_net_stop', 'net-capture-stop', timeout=30, wait=wait,
            **fields)

    @mcp.tool()
    async def net_capture_get(chrome_tab: int | None = None,
                              url_filter: str = '',
                              bodies: bool = False,
                              wait: bool = True) -> dict:
        """Return current capture buffer (does not stop). Optional regex
        `url_filter` on URL or type; `dropped` as on stop. A failed request
        has `error`. `wait=False` returns the enqueued command."""
        fields: dict = {}
        if chrome_tab is not None:
            fields['tabId'] = int(chrome_tab)
        if url_filter:
            fields['filter'] = url_filter
        if bodies:
            fields['bodies'] = True
        return await bridge.ext_cmd(
            '_net_get', 'net-capture-get', timeout=30, wait=wait, **fields)

    @mcp.tool()
    async def cdp(method: str, params: dict | None = None,
                  chrome_tab: int | None = None,
                  keep_session: bool = False,
                  release_session: bool = False,
                  wait: bool = True) -> dict:
        """Send a raw CDP command. Example: method='Page.captureScreenshot'.

    Pass keep_session=True to keep the chrome.debugger session attached after
    the call returns — required for CDP domains that hold state across calls
    (Profiler.enable → Profiler.start → … → Profiler.stop, HeapProfiler,
    Tracing).
    It stays until a call with release_session=True has run, or the tab closes.
    `wait=False` returns the command the bridge enqueued.
    """
        fields: dict = {'method': method, 'params': params or {},
                        **named_tab(chrome_tab)}
        if keep_session:
            fields['keep_session'] = True
        if release_session:
            fields['release_session'] = True
        return await bridge.ext_cmd(
            '_cdp', 'cdp', timeout=30, wait=wait, **fields)

    @mcp.tool()
    async def fetch_timings(reset: bool = False,
                            wait: bool = True) -> dict:
        """Relay timing ring; `reset=True` clears it, `wait=False`
        returns the enqueued command; a sliced body's `ms_encode`
        includes ack waits."""
        fields: dict = {}
        if reset:
            fields['reset'] = True
        return await bridge.ext_cmd(
            '_fetch_timings', 'fetch-timings', wait=wait, **fields)

    return {
        'net_capture': net_capture,
        'net_capture_stop': net_capture_stop,
        'net_capture_get': net_capture_get,
        'cdp': cdp,
        'fetch_timings': fetch_timings,
    }
