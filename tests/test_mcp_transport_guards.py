#!/usr/bin/env python3
"""Focused branch coverage for the extracted MCP bridge transport."""
import asyncio
import importlib.util
import sys
import time
from contextvars import ContextVar
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _frontend import (  # noqa: E402
    TruncatingFrontEndHandler, truncating_front_end)
from _mcp_transport_probes import (  # noqa: E402
    UNANSWERED, ClientProbe, clock_script)

sys.path.insert(0, str(_util.ROOT))

from daedalus_cli.transport import CHECK_FIRST  # noqa: E402


DEPS = importlib.util.find_spec('httpx') is not None


def _transport():
    if not DEPS:
        _util.skip('daedalus_mcp.transport dependency (httpx) not installed')
    return _util.load(
        _util.ROOT / 'daedalus_mcp' / 'transport.py',
        'mcp_transport_guards_' + str(time.time_ns()))


def _session(transport, token='mcptok', url='http://127.0.0.1:18001'):
    token_var = ContextVar(
        'mcp_transport_guard_token_' + str(time.time_ns()),
        default=token)
    return transport.BridgeSession(url, token_var)


def _capture(coroutine, transport=None):
    async def run():
        try:
            return await coroutine
        finally:
            if transport is not None:
                await transport.BridgeTransport.close_current_loop_clients()

    try:
        return asyncio.run(run())
    except Exception as failure:  # noqa: BLE001
        return f'raised {type(failure).__name__}: {failure}'


FIRST = {'id': 'command', 'deliveryId': 'wanted',
         'resultGeneration': 'generation-1', 'result': {'value': 1}}
DEEP = b'[' * 200000 + b']' * 200000  # past the JSON decoder's recursion
SECOND = {**FIRST, 'resultGeneration': 'generation-2', 'result': {'value': 2}}


def _answer(transport, status, text):
    return transport.httpx.Response(status, text=text, request=(
        transport.httpx.Request('GET', 'http://127.0.0.1:18001/result')))


def test_explicit_http_client_uses_the_explicit_url(tmp):
    del tmp
    transport = _transport()

    async def exercise():
        session = _session(transport)
        client = session.http_client('http://127.0.0.1:18002')
        actual = str(client.base_url)
        await transport.BridgeTransport.close_current_loop_clients()
        return actual

    actual = asyncio.run(exercise())
    expected = 'http://127.0.0.1:18002'
    assert actual == expected, (actual, expected)


def test_empty_token_context_is_rejected(tmp):
    del tmp
    transport = _transport()
    session = _session(transport, token='')
    try:
        result = session.token()
    except RuntimeError as failure:
        result = f'raised RuntimeError: {failure}'
    expected = 'raised RuntimeError: no token in context'
    assert result == expected, (result, expected)


def test_body_verbs_authorize_and_propagate_http_status_errors(tmp):
    del tmp
    transport = _transport()
    refused = _answer(transport, 502, '<html>no JSON</html>')
    for verb, name, path, answer in (
            ('post', 'post', '/segment-job', {'ok': True}),
            ('delete', 'DELETE', '/upload', {'deleted': True})):
        for client, expected in (
                (ClientProbe(), answer),
                (ClientProbe(**{f'{verb}_response': refused}),
                 'raised RuntimeError: HTTP 502: Bad Gateway')):
            session = _session(transport)
            session.http_client = lambda client=client: client

            result = _capture(getattr(session, verb)(path, {'id': 'x'}))

            assert result == expected, (verb, result)
            method, called, kwargs = client.calls[0]
            assert (method, called, kwargs.get('headers')) == (
                name, path, {'Authorization': 'Bearer mcptok'}), client.calls


def test_a_command_no_browser_can_take_says_so(tmp):
    del tmp
    transport = _transport()
    state = {}

    def answer(request):
        return transport.httpx.Response(200, json={
            'PUT': {'did': 'd1', 'browser': state['browser']},
            'GET': {'pending': True}}[request.method])

    for browser, expected in (
            ('absent', f'raised RuntimeError: {transport.STILL_QUEUED}'),
            ('reconnecting', UNANSWERED.format(
                '0.01s (no browser was connected to the bridge when the '
                'command was sent)')),
            ('contested', UNANSWERED.format(
                f'0.01s ({transport.CONTESTED})')),
            ('connected', UNANSWERED.format('0.01s'))):
        state['browser'] = browser
        session = _session(transport)
        client = transport.httpx.AsyncClient(
            base_url='http://127.0.0.1:18001', transport=(
                transport.httpx.MockTransport(answer)))
        session.http_client = lambda client=client: client
        result = _capture(session.ext_cmd('_nav', 'navigate', timeout=0.01))
        assert result == expected, (browser, result)


def test_an_error_names_the_browser_refused_beside_it(tmp):
    del tmp
    transport = _transport()
    session = _session(transport)
    client = ClientProbe(({**FIRST, 'error': 'gone'}, {'consumed': True}))
    session.http_client = lambda: client
    result = _capture(session.poll_result(
        '', 1, interval=0, expect_id='command', expect_delivery='wanted',
        browser='contested'))
    assert result == {
        **FIRST, 'error': f'gone ({transport.CONTESTED})'}, result


def test_poll_skips_a_foreign_delivery_and_a_missing_generation(tmp):
    del tmp
    transport = _transport()
    for skipped in ({'id': 'other', 'deliveryId': 'stale',
                     'resultGeneration': 'generation-1'},
                    {'id': 'command', 'deliveryId': 'wanted'}):
        session = _session(transport)
        client = ClientProbe((skipped, SECOND, {'consumed': True}))
        session.http_client = lambda client=client: client

        result = _capture(session.poll_result(
            '', 1, interval=0, expect_id='command',
            expect_delivery='wanted'))

        assert result == SECOND, (skipped, result)


def test_poll_returns_the_result_whatever_its_consume_brings(tmp):
    del tmp
    transport = _transport()
    for receipt in ({'consumed': False}, {'pending': True},
                    _answer(transport, 500, '{"error": "internal"}'),
                    transport.httpx.RemoteProtocolError('peer closed'),
                    transport.httpx.ReadTimeout(''),
                    _answer(transport, 200, '<html>sign in</html>'),
                    _answer(transport, 200, '[]')):
        session = _session(transport)
        client = ClientProbe((FIRST, receipt))
        session.http_client = lambda client=client: client

        result = _capture(session.poll_result(
            '', 1, interval=0, expect_id='command',
            expect_delivery='wanted'))

        assert result == FIRST, (receipt, result)
        takes = [call[2]['params'].get('consume') for call in client.calls]
        assert takes == [None, '1'], (receipt, client.calls)


def test_poll_survives_the_transport_error_family_on_the_peek(tmp):
    # The poll's except clause must admit TransportError itself, not only the
    # members met so far.
    del tmp
    transport = _transport()
    session = _session(transport)
    wanted = FIRST
    client = ClientProbe((
        transport.httpx.TransportError('any transport failure'),
        wanted,
        {'consumed': True, 'resultGeneration': 'generation-1'},
    ))
    session.http_client = lambda: client

    result = _capture(session.poll_result(
        '', 1, interval=0, expect_id='command',
        expect_delivery='wanted'))

    assert result == wanted, (result, wanted)
    peeks = [call for call in client.calls if call[1] == '/result']
    assert len(peeks) == 3, client.calls


UNKNOWN = ('raised TimeoutError: no result within {}s, outcome unknown: '
           'a result request failed ({}). ' + CHECK_FIRST).format


def test_poll_reports_an_unknown_outcome_after_a_failed_request(tmp):
    # Past a failed request the deadline cannot say whether the command ran.
    del tmp
    transport = _transport()
    for replies, expected in (
            ([transport.httpx.ReadError('connection reset by peer')] * 3,
             UNKNOWN(0.001, 'Connection failed: connection reset by peer')),
            ([_answer(transport, 502, '<html>502 Bad Gateway</html>')] * 3,
             UNKNOWN(0.001, 'HTTP 502')),
            ([_answer(transport, 200, '<html>sign in</html>')] * 3,
             UNKNOWN(0.001, 'Connection failed: Expecting value: line 1 '
                     'column 1 (char 0)')),
            ([_answer(transport, 200, DEEP.decode())] * 3,
             UNKNOWN(0.001, 'Connection failed: the answer nests too deep to '
                     'decode')),
            ([_answer(transport, 200, '[]')] * 3,
             UNKNOWN(0.001, 'Connection failed: the answer is JSON but not '
                     'an object')),
            ([transport.httpx.ReadTimeout('')] + [{'pending': True}] * 2,
             UNKNOWN(0.001, 'Connection failed: ReadTimeout')),
            ([{'pending': True}] * 2 + [transport.httpx.ReadError('reset')],
             UNKNOWN(0.001, 'Connection failed: reset')),
            # A peek's timeout landing on the deadline is that deadline.
            *(([{'pending': True}] * 2 + [late('')],
               UNANSWERED.format('0.001s'))
              for late in (transport.httpx.ReadTimeout,
                           transport.httpx.ConnectTimeout,
                           transport.httpx.PoolTimeout,
                           transport.httpx.WriteTimeout))):
        session = _session(transport)
        client = ClientProbe(replies)
        session.http_client = lambda client=client: client
        # The deadline passes as the scripted replies run out.
        session.monotonic = lambda client=client: (
            100.5 if not client.replies else 100.0)

        result = _capture(session.poll_result(
            '', 0.001, interval=0, expect_id='command',
            expect_delivery='wanted'))

        assert client.replies == [], (expected, client.replies)
        assert result == expected, (result, expected)


def test_poll_deadline_is_not_the_wall_clock(tmp):
    # The wall clock reads once and then steps back an hour: a poll that used
    # it for the deadline would run the reply script dry.
    del tmp
    transport = _transport()
    session = _session(transport)
    client = ClientProbe([{'pending': True}] * 1000)
    session.http_client = lambda: client
    first = time.time()
    reads = []

    def stepped_back():
        reads.append(1)
        return first if len(reads) == 1 else first - 3600

    # The session clock admits exactly one peek; a wall-clock deadline
    # sits an epoch past every scripted read, so entry never ends.
    session.monotonic = clock_script(100.0, 100.0, 100.0, 100.5)
    with mock.patch.object(time, 'time', stepped_back):
        result = _capture(session.poll_result(
            '', 0.001, interval=0, expect_id='command',
            expect_delivery='wanted'))

    peeks = [call for call in client.calls if call[1] == '/result']
    assert len(peeks) == 1, client.calls
    expected = UNANSWERED.format('0.001s')
    assert result == expected, (result, expected)


def test_poll_reports_timeout_when_no_attempt_is_admitted(tmp):
    del tmp
    transport = _transport()
    session = _session(transport)

    result = _capture(session.poll_result('', 0))

    expected = UNANSWERED.format('0s')
    assert result == expected, (result, expected)


def test_poll_sends_no_peek_at_or_past_the_deadline(tmp):
    del tmp
    transport = _transport()
    for timeout, reads in (
            (0.001, (100.0, 100.5)),  # past it on entering the loop
            # Both reads equal 100.0 + timeout: the wait turns on < vs <=.
            (0.001, (100.0, 100.001, 100.001, 100.5)),
            (0.05, (100.0, 100.0, 100.5))):  # the ramp spent the whole wait
        session = _session(transport)
        client = ClientProbe(({'pending': True},))
        session.http_client = lambda client=client: client
        session.monotonic = clock_script(*reads)

        result = _capture(session.poll_result(
            '', timeout, interval=0, expect_id='command',
            expect_delivery='wanted'))

        assert client.calls == [], (reads, client.calls)
        assert result == UNANSWERED.format(f'{timeout}s'), result


def test_poll_bounds_an_admitted_peek_by_the_time_remaining(tmp):
    # The shared client's 30s default would let a late peek outlive the
    # caller's timeout against a stalled bridge.
    del tmp
    transport = _transport()
    for timeout, peeked_at in (
            (0.5, 100.25), (0.5, 100.4999),
            # Inside 100.001, but outside a deadline shortened by 10%.
            (0.001, 100.0009)):
        session = _session(transport)
        client = ClientProbe((FIRST, {'consumed': True}))
        session.http_client = lambda client=client: client
        session.monotonic = clock_script(100.0, 100.0, peeked_at, 100.5)

        result = _capture(session.poll_result(
            '', timeout, interval=0, expect_id='command',
            expect_delivery='wanted'))

        assert result == FIRST, (peeked_at, result)
        assert [call[2]['params'].get('consume')
                for call in client.calls] == [None, '1'], client.calls
        assert client.calls[0][2]['timeout'] == 100.0 + timeout - peeked_at


def test_poll_bounds_the_consume_by_the_budget_or_one_second(tmp):
    del tmp
    transport = _transport()
    for budget, expected in ((0.5, 1.0), (5, 4.75)):
        session = _session(transport)
        client = ClientProbe((FIRST, {'consumed': True}))
        session.http_client = lambda client=client: client
        session.monotonic = clock_script(100.0, 100.0, 100.25)

        result = _capture(session.poll_result(
            '', budget, interval=0, expect_id='command',
            expect_delivery='wanted'))

        assert result == FIRST, result
        assert client.calls[1][2]['timeout'] == expected, client.calls


def test_extension_command_surfaces_result_error(tmp):
    del tmp
    transport = _transport()
    session = _session(transport)

    async def put(_path, _payload):
        return {'did': 'delivery'}

    async def poll_result(*_args, **_kwargs):
        return {'error': 'capture failed', 'result': {}}

    session.put = put
    session.poll_result = poll_result
    result = _capture(session.ext_cmd('_ss', 'screenshot'))

    expected = 'raised RuntimeError: ext screenshot: capture failed'
    assert result == expected, (result, expected)


def _shielded_environment():
    return mock.patch.dict('os.environ', {}, clear=False)


def test_poll_survives_a_failed_peek_from_a_real_front_end(tmp):
    # The scripted controls raise ReadError; a real cut-off body is httpx's
    # RemoteProtocolError, a TransportError that is no ReadError.
    del tmp
    transport = _transport()
    for status, body in ((200, None), (502, b'<html>502 Bad Gateway</html>'),
                         (200, b'<html>sign in</html>'), (200, b'[]'),
                         (200, DEEP)):
        with _shielded_environment() as environ, truncating_front_end(
                1, status, body) as base:
            environ.pop('DAEDALUS_LOCAL_URL', None)
            environ.pop('DAEDALUS_PORT', None)
            session = _session(transport, url=base)
            result = _capture(session.poll_result(
                '', 10, interval=0, expect_id='job4', expect_delivery='d1'),
                transport)
            seen = list(TruncatingFrontEndHandler.seen)
        assert result == TruncatingFrontEndHandler.result, (status, result)
        assert seen == [
            ('GET', '/result?delivery=d1'),
            ('GET', '/result?delivery=d1'),
            ('GET', '/result?delivery=d1&consume=1&expected=g1'),
        ], seen


def test_poll_reports_timeout_when_a_real_front_end_cuts_every_peek(tmp):
    # The direct probe pins the exception family, which an httpx that changed
    # it would move out of the poll's except clause.
    del tmp
    transport = _transport()

    async def probe(session):
        try:
            await session.http_client().get(
                '/result', headers=session.auth())
        except transport.httpx.TransportError as failure:
            return type(failure).__name__
        return 'no failure'

    with _shielded_environment() as environ, truncating_front_end(None) as (
            base):
        environ.pop('DAEDALUS_LOCAL_URL', None)
        environ.pop('DAEDALUS_PORT', None)
        session = _session(transport, url=base)
        # Two admitted attempts, then the clock steps past the deadline.
        session.monotonic = clock_script(*[100.0] * 5, 200.0)
        result = _capture(session.poll_result(
            '', 30, interval=0, expect_id='job4', expect_delivery='d1'),
            transport)
        raised = _capture(probe(session), transport)
        seen = list(TruncatingFrontEndHandler.seen)
    assert result == UNKNOWN(30, 'Connection failed: peer closed connection '
                             'without sending complete message body '
                             '(received 5 bytes, expected 40)'), result
    assert raised == 'RemoteProtocolError', raised
    assert seen == [('GET', '/result?delivery=d1')] * 2 + [
        ('GET', '/result')], seen
