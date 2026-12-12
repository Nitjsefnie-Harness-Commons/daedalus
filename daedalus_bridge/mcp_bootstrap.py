"""Start the optional MCP front end on a thread so its import cost (over a
second) does not delay the bridge's Listening line."""
import os
import sys
import threading

from daedalus_bridge.log_safe import log_safe

_record = {'thread': None, 'bound': None, 'import_failed': False}


def state():
    # /health is unauthenticated, so only the state is exposed; the bind error
    # stays on stderr.
    if _record['import_failed']:
        return 'down'
    t = _record['thread']
    if t is None:
        return 'starting'
    if not t.is_alive():
        return 'down'
    if _record['bound'].is_set():
        return 'up'
    return 'starting'


def _bootstrap(local_url):
    try:
        from daedalus_mcp import server as mcp_server
        t = mcp_server.start_in_thread(local_url)
    except SystemExit as e:
        # The settings parser refuses a value with SystemExit, which a thread
        # discards,
        # so stop the process here.
        print(f'[Daedalus] {log_safe(e)}', file=sys.stderr, flush=True)
        os._exit(1)
    except Exception as e:
        # Names the install, since a missing extra otherwise reads as a client
        # problem.
        _record['import_failed'] = True
        print('[Daedalus] MCP bootstrap failed, so /mcp is not served - '
              'install its dependencies with: pip install ".[mcp]" - '
              f'{log_safe(e)}', flush=True)
        return
    # bound before thread, so a reader that sees the thread has the event.
    _record['bound'] = mcp_server._bound
    _record['thread'] = t


def start(bridge_port):
    threading.Thread(
        target=_bootstrap, args=(f'http://127.0.0.1:{bridge_port}',),
        name='mcp-bootstrap', daemon=True).start()
