#!/usr/bin/env python3
"""The hotfix tool's site scope, driven through the real registration.

The scope an operator sets is a value the MCP surface forwards and then
reads back out of the extension's own record, so both directions are
pinned here against the tool that registration actually produced — not
against a re-implementation of it. Absence is pinned alongside, because a
surface that always sends the field would satisfy the forward direction
while narrowing every unscoped fix to a pattern nobody wrote.
"""
import asyncio
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _daedalus_env  # noqa: E402
import _mcp_tool_commands  # noqa: E402
import _util  # noqa: E402

sys.path.insert(0, str(_util.ROOT))

SCOPE = '*://*.example.com/*'


def _load_composition(marker):
    import importlib
    mcpserver = importlib.import_module('mcp.server.mcpserver')
    mcp_transport = importlib.import_module('daedalus_mcp.transport')

    def bridge_session(*_args, **_kwargs):
        return _BridgeProbe(marker)

    with mock.patch.object(mcpserver, 'MCPServer', _ToolRegistry), \
            mock.patch.object(
                mcp_transport, 'BridgeSession', bridge_session):
        with _daedalus_env.isolated({}):
            return _util.load(_util.ROOT / 'daedalus_mcp' / 'server.py',
                              f'mcp_server_hotfix_{marker}')


class _ToolRegistry:
    def __init__(self, *_args, **_kwargs):
        self.registered = {}

    def tool(self):
        def decorate(fn):
            self.registered[fn.__name__] = fn
            return fn

        return decorate


class _BridgeProbe:
    def __init__(self, marker):
        self.marker = marker
        self.calls = []

    def record(self, kind, **payload):
        self.calls.append((kind, payload))

    async def ext_cmd(self, *args, **kwargs):
        self.record('ext_cmd', args=args, kwargs=kwargs)
        return {'bridge': self.marker}


def test_store_hotfix_carries_a_scope_out_and_hands_the_record_back(_tmp):
    # The extension keeps a re-stored fix's scope only when the field is
    # absent; an empty string or null would be refused or read as a scope the
    # operator never set.
    scope = '*://*.example.com/*'
    composition = _load_composition('hotfix-scope')
    registered = composition.mcp.registered

    asyncio.run(registered['store_hotfix']('fix', 'console.log(1)',
                                           match=scope))

    assert composition.bridge.calls == [
        _mcp_tool_commands._ext('_store_hf', 'store-hotfix', fixId='fix',
                                code='console.log(1)', match=scope, wait=True),
    ]

    composition.bridge.calls.clear()
    asyncio.run(registered['store_hotfix']('fix', 'console.log(1)'))

    assert composition.bridge.calls == [
        _mcp_tool_commands._ext('_store_hf', 'store-hotfix', fixId='fix',
                                code='console.log(1)', wait=True),
    ]

    record = {'version': '1.0', 'fixes': [
        {'id': 'fix', 'ts': 1, 'code': 'console.log(1)', 'match': scope},
        {'id': 'bare', 'ts': 2, 'code': 'console.log(2)'},
    ]}

    async def answer(*args, **kwargs):
        composition.bridge.record('ext_cmd', args=args, kwargs=kwargs)
        return record

    with mock.patch.object(composition.bridge, 'ext_cmd', answer):
        listed = asyncio.run(registered['list_hotfixes']())

    # The tool rewrites nothing it reads back from the extension's record.
    assert listed == record, listed
    assert listed['fixes'][0]['match'] == scope, listed
    assert 'match' not in listed['fixes'][1], listed


def test_store_hotfix_forwards_the_empty_pattern_it_cannot_swallow(_tmp):
    # The extension owns the pattern grammar and refuses an empty string; a
    # truthy guard here would drop it, so the store would keep the old scope
    # and report success. No other control sees that mutant.
    composition = _load_composition('hotfix-empty-match')
    registered = composition.mcp.registered

    asyncio.run(registered['store_hotfix']('fix', 'console.log(1)',
                                           match=''))

    assert composition.bridge.calls == [
        _mcp_tool_commands._ext('_store_hf', 'store-hotfix', fixId='fix',
                                code='console.log(1)', match='', wait=True),
    ]

    # Anti-vacuity: a real pattern and an unstated one differ from the empty
    # one.
    composition.bridge.calls.clear()
    asyncio.run(registered['store_hotfix']('fix', 'console.log(1)',
                                           match=SCOPE))
    asyncio.run(registered['store_hotfix']('fix', 'console.log(1)'))

    assert composition.bridge.calls == [
        _mcp_tool_commands._ext('_store_hf', 'store-hotfix', fixId='fix',
                                code='console.log(1)', match=SCOPE, wait=True),
        _mcp_tool_commands._ext('_store_hf', 'store-hotfix', fixId='fix',
                                code='console.log(1)', wait=True),
    ], composition.bridge.calls


def test_store_hotfix_carries_a_clear_out_and_refuses_a_contradiction(_tmp):
    # The extension reads an absent field as "leave the scope alone", so an
    # unstated clear must not be sent as `False`.
    composition = _load_composition('hotfix-clear')
    registered = composition.mcp.registered

    asyncio.run(registered['store_hotfix']('fix', 'console.log(1)',
                                           clear_scope=True))

    assert composition.bridge.calls == [
        _mcp_tool_commands._ext('_store_hf', 'store-hotfix', fixId='fix',
                                code='console.log(1)', clearScope=True,
                                wait=True),
    ]

    composition.bridge.calls.clear()
    asyncio.run(registered['store_hotfix']('fix', 'console.log(1)'))

    assert composition.bridge.calls == [
        _mcp_tool_commands._ext('_store_hf', 'store-hotfix', fixId='fix',
                                code='console.log(1)', wait=True),
    ], composition.bridge.calls

    refused = False
    composition.bridge.calls.clear()
    try:
        asyncio.run(registered['store_hotfix'](
            'fix', 'console.log(1)', match=SCOPE, clear_scope=True))
    except ValueError:
        refused = True
    # Anti-vacuity: the refusal is the pair, so the call without the clear is
    # still forwarded.
    assert refused, 'clear_scope with a match was not refused'
    assert composition.bridge.calls == [], composition.bridge.calls
    asyncio.run(registered['store_hotfix']('fix', 'console.log(1)',
                                           match=SCOPE, clear_scope=False))

    assert composition.bridge.calls == [
        _mcp_tool_commands._ext('_store_hf', 'store-hotfix', fixId='fix',
                                code='console.log(1)', match=SCOPE, wait=True),
    ], composition.bridge.calls
