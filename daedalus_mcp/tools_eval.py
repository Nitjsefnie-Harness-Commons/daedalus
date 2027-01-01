"""Eval and debug tools for the Daedalus MCP front end."""

import json
import time
from typing import overload

from daedalus_cli.result_view import public_result
from daedalus_cli.transport import scheme_error
from daedalus_mcp import timing_view

NO_TAB = ('a tab_id is needed: `list_tabs` names the open tabs, `open_tab` '
          'opens a new one; exec, put and reload take `broadcast=True` for '
          'the active tab')


def register(mcp, bridge):
    window = timing_view.Window()

    @overload
    def _flatten_eval(body: dict) -> dict:
        ...

    @overload
    def _flatten_eval(body: None) -> None:
        ...

    def _flatten_eval(body: dict | None) -> dict | None:
        """Rename `result` to `value`, avoiding the MCP client's
        `result.result` nesting. Overloaded so a dict caller is not typed to
        get `None` back."""
        if isinstance(body, dict):
            body = public_result(body)
        if isinstance(body, dict) and 'result' in body:
            v = body.pop('result')
            if isinstance(v, str) and v.lstrip().startswith(('{', '[')):
                try:
                    decoded = json.loads(v)
                    # JSON has no NaN or 1e999.
                    json.dumps(decoded, allow_nan=False)
                    v = decoded
                except (ValueError, RecursionError):
                    pass
            body['value'] = v
        return body

    async def _send_eval(cmd_id: str, code: str, tab_id: str, wait: bool,
                         timeout: float, broadcast: bool = False) -> dict:
        """Send an eval; answer its result, or with wait=False the command the
        bridge enqueued (no timeout check, polling or flattening)."""
        if not cmd_id:
            raise ValueError('cmd_id is required')
        if not code:
            raise ValueError('code is empty')
        if broadcast:
            tab_id = ''
        elif not tab_id:
            raise ValueError(NO_TAB)
        if wait:
            bridge.checked_timeout(timeout)
        payload: dict = {'id': cmd_id, 'code': code}
        if tab_id:
            payload['tab'] = tab_id
        sent = await bridge.put('/command', payload)
        if not wait:
            return {'command': sent.get('command')}
        body = _flatten_eval(await bridge.poll_result(
            tab_id, timeout, expect_id=cmd_id,
            expect_delivery=sent.get('did'), browser=sent.get('browser')))
        if '_timing' in body:
            body['timing'] = timing_view.render(
                body.pop('_timing'), time.time_ns() // 1000, window)
        return body

    @mcp.tool()
    async def exec(cmd_id: str, code: str, tab_id: str = '',
                   broadcast: bool = False, wait: bool = True,
                   timeout: float = 15.0) -> dict:
        """Evaluate JS in a tab, for 10 seconds at most whatever `timeout` is.
    `broadcast=True` instead of a `tab_id` runs it once, in the browser's
    active tab. Waited results retain the server's exact `world` marker,
    including `page:<hostname>`."""
        return await _send_eval(
            cmd_id, code.strip(), tab_id, wait, timeout, broadcast)

    @mcp.tool()
    async def put(cmd_id: str, code: str, tab_id: str = '',
                  broadcast: bool = False, wait: bool = True,
                  timeout: float = 15.0) -> dict:
        """Evaluate inline JS source in the tab, as `exec` does. MCP callers
    read their own files; the bridge server opens no caller-named path."""
        return await _send_eval(
            cmd_id, code.strip(), tab_id, wait, timeout, broadcast)

    @mcp.tool()
    async def result(tab_id: str = '', consume: bool = False) -> dict:
        """Fetch the newest unconsumed result for `tab_id` (or the broadcast
    slot). A waited exec/put consumes its own result, so this only finds one
    after `wait=False` (or a raw command-file drop). `consume=True` deletes
    after read.
    The returned result retains the server's exact `world` marker, including
    `page:<hostname>`."""
        params: dict = {}
        if tab_id:
            params['tab'] = tab_id
        if consume:
            params['consume'] = '1'
        body = await bridge.get('/result', **params)
        if isinstance(body, dict) and body.get('pending'):
            return {'no_result': True,
                    'note': 'no unconsumed result for this target — '
                            'a waited exec/put consumes its own result; '
                            'send with wait=false to leave one readable'}
        return _flatten_eval(body) or {}

    @mcp.tool()
    async def ping(tab_id: str = '', wait: bool = True) -> dict:
        """Round-trip a `document.title` eval to `tab_id` (or, with no tab,
    the browser's active tab). `wait=False` sends it and returns the command
    the bridge enqueued, measuring nothing."""
        t0 = time.time()
        payload: dict = {'id': '_ping', 'code': 'document.title'}
        if tab_id:
            payload['tab'] = tab_id
        sent = await bridge.put('/command', payload)
        if not wait:
            return {'command': sent.get('command')}
        res = await bridge.poll_result(
            tab_id, 10.0, expect_id='_ping',
            expect_delivery=sent.get('did'), browser=sent.get('browser'))
        if res.get('error'):
            raise RuntimeError(f'ping: {res["error"]}')
        return {'ms': int((time.time() - t0) * 1000),
                'title': res.get('result', ''),
                'world': res.get('world', '')}

    @mcp.tool()
    async def navigate(url: str, tab_id: str = '') -> dict:
        """Set `location.href = url` in the required `tab_id`, via eval,
        not waiting for the page as `ext_navigate` does. Returns the command
        the bridge enqueued."""
        problem = scheme_error(url)
        if problem:
            raise ValueError(problem)
        code = f'location.href = {json.dumps(url)}'
        return await _send_eval(
            '_nav', code, tab_id, wait=False, timeout=0)

    @mcp.tool()
    async def reload(tab_id: str = '', broadcast: bool = False) -> dict:
        """Call `location.reload()` in `tab_id`, or with `broadcast=True` in
    the browser's active tab. Returns the command the bridge enqueued."""
        return await _send_eval(
            '_reload', 'location.reload()', tab_id, wait=False, timeout=0,
            broadcast=broadcast)

    @mcp.tool()
    async def title(tab_id: str = '', wait: bool = True) -> dict:
        """Return `document.title` for `tab_id`. `wait=False` returns the
        command the bridge enqueued instead."""
        return await _send_eval(
            '_title', 'document.title', tab_id, wait=wait, timeout=10)

    @mcp.tool()
    async def url(tab_id: str = '', wait: bool = True) -> dict:
        """Return `location.href` for `tab_id`. `wait=False` returns the
        command the bridge enqueued instead."""
        return await _send_eval(
            '_url', 'location.href', tab_id, wait=wait, timeout=10)

    @mcp.tool()
    async def ext_self_reload(wait: bool = True) -> dict:
        """Reload the Chrome extension from disk via
        chrome.runtime.reload(). `wait=False` returns the command the bridge
        enqueued instead."""
        return await bridge.ext_cmd(
            '_ext_reload', 'ext-reload', wait=wait)

    return {
        'exec': exec,
        'put': put,
        'result': result,
        'ping': ping,
        'navigate': navigate,
        'reload': reload,
        'title': title,
        'url': url,
        'ext_self_reload': ext_self_reload,
    }
