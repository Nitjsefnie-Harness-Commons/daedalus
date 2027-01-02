"""Shared HTTP clients with a bridge-bound view for each MCP caller."""
import asyncio
from contextvars import ContextVar
import math
import os
import threading
import time
from typing import Any
import weakref

import httpx

from daedalus_cli.transport import CHECK_FIRST, CONTESTED, STILL_QUEUED

NO_TAB = ('no tab named: `list_tabs` names the open tabs, `open_tab` opens a '
          'new one; exec, put and reload take `broadcast=True` for the active '
          'tab')


def named_tab(chrome_tab: int | None) -> dict:
    """The `tabId` of a command that changes the page: it has no default."""
    if chrome_tab is None:
        raise ValueError(NO_TAB)
    return {'tabId': int(chrome_tab)}


def raise_refusal(response: httpx.Response) -> None:
    """Raise an error status as the reason the bridge gave, without the
    address httpx names."""
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as status:
        try:
            reason = response.json()['error']
        except (ValueError, TypeError, KeyError):
            reason = response.reason_phrase
        raise RuntimeError(
            f'HTTP {response.status_code}: {reason}') from status


class BridgeTransport:
    """Own one caller's bridge URL while sharing loop-keyed client caches."""

    clients: weakref.WeakKeyDictionary[
        asyncio.AbstractEventLoop, dict[str, httpx.AsyncClient]
    ] = weakref.WeakKeyDictionary()
    lock = threading.Lock()

    def __init__(self, base_url: str):
        self._base_url = base_url

    @classmethod
    async def close_current_loop_clients(cls):
        loop = asyncio.get_running_loop()
        with cls.lock:
            loop_clients = cls.clients.pop(loop, None)
            clients = (() if loop_clients is None
                       else tuple(loop_clients.values()))
        # The entry is already gone, so close every client before raising the
        # first failure.
        outcomes = await asyncio.gather(
            *(client.aclose() for client in clients), return_exceptions=True)
        for outcome in outcomes:
            if isinstance(outcome, BaseException):
                raise outcome

    def client(self) -> httpx.AsyncClient:
        loop = asyncio.get_running_loop()
        normalized_url = str(httpx.URL(self._base_url))
        with self.lock:
            loop_clients = self.clients.get(loop)
            if loop_clients is None:
                loop_clients = {}
                self.clients[loop] = loop_clients
            client = loop_clients.get(normalized_url)
            if client is None:
                client = httpx.AsyncClient(
                    base_url=self._base_url, timeout=30.0)
                loop_clients[normalized_url] = client
            return client


class BridgeSession:
    """Own one MCP module instance's bridge binding and credentials."""

    def __init__(self, local_url: str, token_var: ContextVar[str]):
        self._local_url = local_url
        self._token_var = token_var
        self._started_local_url: str | None = None
        self._transport = BridgeTransport(self.resolved_local_url())

    @property
    def transport(self) -> BridgeTransport:
        return self._transport

    def resolved_local_url(self, local_url: str | None = None) -> str:
        """Keeps the import-time fallback for path-loaded callers that restore
        the environment after loading this module."""
        override = os.environ.get('DAEDALUS_LOCAL_URL')
        if override:
            return override
        if local_url:
            return local_url
        if self._started_local_url:
            return self._started_local_url
        if 'DAEDALUS_PORT' in os.environ:
            return f'http://127.0.0.1:{os.environ["DAEDALUS_PORT"]}'
        return self._local_url

    def rebind(self, local_url: str | None = None):
        if local_url is not None:
            self._started_local_url = local_url
        self._transport = BridgeTransport(self.resolved_local_url())

    def http_client(self, local_url: str | None = None) -> httpx.AsyncClient:
        if local_url is not None:
            return BridgeTransport(self.resolved_local_url(local_url)).client()
        return self._transport.client()

    def token(self) -> str:
        t = self._token_var.get()
        if not t:
            raise RuntimeError('no token in context')
        return t

    def auth(self) -> dict[str, str]:
        """The bridge's pre-body credential carrier.

        The bridge settles credentials before reading a body, so a body token
        alone caps what may be sent at the unauthenticated window. A header
        also keeps the token out of the URL, which reverse-proxy logs retain.
        """
        return {'Authorization': f'Bearer {self.token()}'}

    async def get(self, path: str, **params) -> Any:
        r = await self.http_client().get(
            path, params=params, headers=self.auth())
        raise_refusal(r)
        return r.json()

    async def put(self, path: str, body: dict) -> dict:
        body = {**body, 'token': self.token()}
        r = await self.http_client().put(
            path, json=body, headers=self.auth())
        raise_refusal(r)
        answer = r.json()
        if answer.get('browser') == 'absent':
            raise RuntimeError(STILL_QUEUED)
        return answer

    async def post(self, path: str, body: dict) -> dict:
        body = {**body, 'token': self.token()}
        r = await self.http_client().post(
            path, json=body, headers=self.auth())
        raise_refusal(r)
        return r.json()

    async def delete(self, path: str, body: dict) -> dict:
        body = {**body, 'token': self.token()}
        r = await self.http_client().request(
            'DELETE', path, json=body, headers=self.auth())
        raise_refusal(r)
        return r.json()

    async def get_raw(self, route: str, **params) -> bytes:
        """Fetch one bridge route as raw bytes. Named `route`, not `path`, so a
        caller can pass a `path` query parameter (the screenshot download
        does)."""
        r = await self.http_client().get(
            route, params=params, headers=self.auth())
        raise_refusal(r)
        return r.content

    def monotonic(self) -> float:
        """The poll loop's clock, injectable for tests.

        Monotonic: time.time() steps backwards under NTP and the wait would
        outlive its timeout. """
        return time.monotonic()

    async def pause(self, seconds: float) -> None:
        await asyncio.sleep(seconds)

    async def _result(self, params: dict, auth: dict, **timeout) -> dict:
        r = await self.http_client().get(
            '/result', params=params, headers=auth, **timeout)
        r.raise_for_status()
        try:
            answer = r.json()
        except RecursionError as error:
            raise ValueError('the answer nests too deep to decode') from error
        if not isinstance(answer, dict):
            raise ValueError('the answer is JSON but not an object')
        return answer

    async def poll_result(self, tab: str, timeout: float,
                          interval: float = 0.5,
                          expect_id: str | None = None,
                          expect_delivery: str | None = None,
                          browser: str | None = None) -> dict:
        """Poll until the named command delivery is conditionally consumed.

        The delivery id rejects stale results from an earlier invocation even
        when its command id is reused, so the first match is the answer
        whatever its consume brings. The result generation makes peek then
        consume safe when another caller replaces the shared slot between those
        requests. An absent or empty delivery id never matches, so a poll
        without an expectation always times out.

        The wait ramps 20ms -> `interval`: most commands finish in tens of ms,
        and a fixed first sleep would add half a second to every tool call.

        A timeout after a failed peek, except one landing at the deadline, is
        chained to it and names the outcome unknown. `browser` is what the
        bridge answered to the command."""
        peek = {}
        if tab:
            peek['tab'] = tab
        if expect_delivery:
            peek['delivery'] = expect_delivery
        auth = self.auth()
        deadline = self.monotonic() + timeout
        wait = 0.02
        failure = None
        while True:
            remaining = deadline - self.monotonic()
            if remaining <= 0:
                break
            await self.pause(min(wait, remaining))
            wait = min(wait * 2, interval)
            remaining = deadline - self.monotonic()
            if remaining <= 0:
                break
            try:
                data = await self._result(peek, auth, timeout=remaining)
            except (httpx.HTTPError, ValueError) as error:
                # The bridge answers /result at once, so a failed peek is the
                # proxy's and the queued command still runs: wait on. A timeout
                # past the deadline is that deadline, not a failure.
                if not (isinstance(error, httpx.TimeoutException)
                        and self.monotonic() >= deadline):
                    failure = error
                continue
            if data.get('pending'):
                continue
            if (expect_id is not None and data.get('id') != expect_id
                    or not expect_delivery
                    or data.get('deliveryId') != expect_delivery):
                continue
            generation = data.get('resultGeneration')
            if not generation:
                continue
            take = {**peek, 'consume': '1', 'expected': generation}
            try:
                await self._result(take, auth, timeout=max(1.0, remaining))
            except (httpx.HTTPError, ValueError):
                pass  # the bridge evicts an unconsumed result
            if browser == 'contested' and isinstance(data.get('error'), str):
                data['error'] += f' ({CONTESTED})'
            return data
        if failure is not None:
            # httpx's status text names the URL.
            named = (f'HTTP {failure.response.status_code}'
                     if isinstance(failure, httpx.HTTPStatusError)
                     else 'Connection failed: '
                     f'{str(failure) or type(failure).__name__}')
            raise TimeoutError(
                f'no result within {timeout}s, outcome unknown: a result '
                f'request failed ({named}). {CHECK_FIRST}'
            ) from failure
        unseen = {
            'reconnecting': ' (no browser was connected to the bridge when '
                            'the command was sent)',
            'contested': f' ({CONTESTED})'}.get(browser or '', '')
        raise TimeoutError(f'no result within {timeout}s{unseen}, outcome '
                           f'unknown. {CHECK_FIRST}')

    @staticmethod
    def checked_timeout(timeout: float) -> float:
        """Refuse a wait that cannot wait, BEFORE the command is submitted.

        The command is PUT first, so a non-positive or non-finite timeout would
        poll zero times and report a timeout for a command the browser already
        has; a retry would run its side effect twice. """
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError(
                'timeout must be a finite positive number of seconds; '
                f'got {timeout!r}')
        return timeout

    async def ext_cmd(self, cmd_id: str, cmd_type: str,
                      timeout: float = 10.0,
                      include_roundtrip: bool = False, wait: bool = True,
                      **fields) -> Any:
        """Send a typed extension command (tab=extension) and return
        result.result.

        The server's `roundtrip_ms` is a sibling of `result`, so
        include_roundtrip merges it back in.

        `wait=False` returns `{'command': <the command the bridge enqueued>}`
        without validating `timeout`, polling, raising the bridge error or
        grafting `roundtrip_ms`: there is no result to read. """
        if wait:
            self.checked_timeout(timeout)
        payload = {
            'id': cmd_id, 'type': cmd_type, 'tab': 'extension', **fields}
        sent = await self.put('/command', payload)
        if not wait:
            return {'command': sent.get('command')}
        res = await self.poll_result(
            'extension', timeout, expect_id=cmd_id,
            expect_delivery=sent.get('did'), browser=sent.get('browser'))
        if res.get('error'):
            raise RuntimeError(f'ext {cmd_type}: {res["error"]}')
        out = res.get('result', {})
        if (include_roundtrip and isinstance(out, dict)
                and 'roundtrip_ms' in res):
            out = {**out, 'roundtrip_ms': res['roundtrip_ms']}
        return out
