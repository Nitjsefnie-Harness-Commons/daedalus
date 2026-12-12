#!/usr/bin/env python3
"""Where each journey's work runs."""
import contextlib
import contextvars
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _journey_contract  # noqa: E402


def test_rendering_of_runs_a_journey_on_the_main_thread(tmp):
    del tmp
    # A `rendering_of` that called the journey on a worker would lose its
    # main-thread work, which a test of `mcp_exec` alone cannot see.
    journeys = _journey_contract.journeys()
    called = []

    def run(base, docroot):
        del docroot
        called.append((base, threading.current_thread()))
        return {'journey': 'mcp-exec'}

    @contextlib.contextmanager
    def bridge(_directory, env=None, await_mcp=False):
        # `await_mcp=True` makes a count comparable and `env` must carry the
        # journey's own token, so the double refuses either being dropped.
        assert await_mcp is True, await_mcp
        assert env == {'DAEDALUS_TOKEN': 'planted',
                       'DAEDALUS_TOKEN_OVERRIDE': ''}, env
        yield 'http://127.0.0.1:1', None

    with _journey_contract.planting(
            journeys, JOURNEYS={'mcp-exec': ('planted', run)}), \
            _journey_contract.planting(journeys._util, bridge=bridge):
        rendering = journeys.rendering_of('mcp-exec')
    assert rendering == {'journey': 'mcp-exec'}, rendering
    assert called and called[0][1] is threading.main_thread(), called


def test_the_mcp_round_trip_runs_on_the_journeys_main_thread(tmp):
    del tmp
    # `role_of` reads thread 1 as `MAIN`, so the round trip counts only if the
    # journey makes its calls on the main thread. The stand-in refuses any
    # other payload, so a changed journey is told from a moved one.
    journeys = _journey_contract.journeys()
    seen = []

    class FrontEnd:
        _token = contextvars.ContextVar('journey_thread_test', default='')

        async def exec(self, **sent):
            seen.append(('exec', threading.current_thread()))
            assert sent == {'tab_id': journeys.MCP_TAB,
                            'cmd_id': journeys.MCP_COMMAND_ID,
                            'code': journeys.MCP_CODE, 'wait': False}, sent
            return {'command': {'id': journeys.MCP_COMMAND_ID,
                                '_did': 'journey-did'}}

        async def result(self, **read):
            seen.append(('result', threading.current_thread()))
            assert read == {'tab_id': journeys.MCP_TAB}, read
            return {'id': journeys.MCP_COMMAND_ID,
                    'tabId': journeys.MCP_TAB,
                    'value': journeys.MCP_RESULT, 'error': None}

    def load(_base):
        return FrontEnd()

    def post(_url, body):
        assert body == {'token': journeys._mcp_load.TOK,
                        'tabId': journeys.MCP_TAB,
                        'id': journeys.MCP_COMMAND_ID,
                        'result': journeys.MCP_RESULT, 'error': None,
                        'ts': 1, '_did': 'journey-did'}, body
        return 200, b'{}'

    with _journey_contract.planting(journeys, _load_front_end=load), \
            _journey_contract.planting(journeys._util, post_json=post):
        rendering = journeys.mcp_exec('http://127.0.0.1:1', None)
    assert rendering['journey'] == 'mcp-exec', rendering
    assert {'exec', 'result'} <= {name for name, _thread in seen}, seen
    assert all(thread is threading.main_thread()
               for _name, thread in seen), seen


def test_the_mcp_front_end_is_loaded_off_the_journeys_main_thread(tmp):
    del tmp
    # An import on the main thread would count as the journey's own work, so
    # the front end loads on a worker; the module reached is the same either
    # way.
    journeys = _journey_contract.journeys()
    loaded = []

    def load(_base):
        loaded.append(threading.current_thread())
        return 'front end'

    with _journey_contract.planting(journeys._mcp_load, _load_mcp=load):
        front = journeys._load_front_end('http://127.0.0.1:1')
    assert front == 'front end', front
    assert loaded and loaded[0] is not threading.main_thread(), loaded
