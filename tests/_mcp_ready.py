"""Wait for the bridge's optional MCP front end, a second listener on its own
thread."""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _child_ready  # noqa: E402  pylint: disable=wrong-import-position

MCP_BOUND = _child_ready.MCP_BOUND
MCP_FAILED = _child_ready.MCP_FAILED
MCP_READY_TIMEOUT = _child_ready.MCP_READY_TIMEOUT
mcp_state = _child_ready.mcp_state


def await_mcp_ready(proc, drained, observations, timeout=MCP_READY_TIMEOUT):
    # `observations` is the caller's failure renderer, passed in because
    # `_util`
    # imports this module.
    started = time.monotonic()
    try:
        return _child_ready.await_state(proc, drained, timeout)
    except RuntimeError as refused:
        waited = time.monotonic() - started
        raise RuntimeError(
            f'{refused}; '
            + observations(proc, drained, waited)) from None
