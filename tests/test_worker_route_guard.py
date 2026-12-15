#!/usr/bin/env python3
"""The classic worker route probe's handler-mutation controls."""
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _boundary import run_extension_capability_routes  # noqa: E402
from _repo import ROOT  # noqa: E402


def _background_with_route(tmp, route, mutated):
    extension = Path(tmp) / 'extension'
    shutil.copytree(ROOT / 'extension', extension)
    background_path = extension / 'background.js'
    background = background_path.read_text(encoding='utf-8')
    assert background.count(route) == 1
    background_path.write_text(
        background.replace(route, mutated), encoding='utf-8')
    return background_path


_ROUTE = "    case 'block-requests': return handleBlockRequests(cmd);"
# Each handler write the probe must report: case, mutated arm, symbol written.
_HANDLER_WRITES = (
    ('cross-module', """    case 'block-requests':
      handleCookies = function corruptedCookies() { return false; };
      return handleBlockRequests(cmd);""", 'handleCookies'),
    ('transient', """    case 'block-requests': {
      const originalUnblock = handleUnblockRequests;
      handleUnblockRequests = function corruptedUnblock() { return false; };
      handleUnblockRequests = originalUnblock;
      return handleBlockRequests(cmd);
    }""", 'handleUnblockRequests'),
    ('descriptor', """    case 'block-requests':
      Object.defineProperty(globalThis, 'handleUnblockRequests', {
        value: function corruptedUnblock() { return false; },
        writable: true, enumerable: true, configurable: true,
      });
      return handleBlockRequests(cmd);""", 'handleUnblockRequests'),
    ('delete-recreate', """    case 'block-requests': {
      delete globalThis.handleUnblockRequests;
      globalThis.handleUnblockRequests = function corruptedUnblock() {
        return false;
      };
      return handleBlockRequests(cmd);
    }""", 'handleUnblockRequests'),
)


def test_route_reports_every_handler_write(tmp):
    for case, mutated, written in _HANDLER_WRITES:
        background = _background_with_route(
            Path(tmp) / case, _ROUTE, mutated)
        observations = run_extension_capability_routes([{
            'symbol': 'handleBlockRequests',
            'publishedSymbols': ['handleBlockRequests', written],
            'command': {'id': case, 'type': 'block-requests'},
        }], background_path=background)
        assert observations[0].get('mutatedSymbols') == [written], (
            case, observations)
