#!/usr/bin/env python3
"""Screenshots of tabs that are not in front, in a real Chrome."""
import contextlib
import struct
import sys
import time
import urllib.parse
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _deliveries import real_eval, real_ext_command  # noqa: E402
from _realbrowser import (BrowserEnvironmentSkipped,  # noqa: E402
                          _devtools_targets, cdp_eval, declared_worker,
                          eval_page_server, real_extension_page)
from _realbrowser_workers import _worker_targets  # noqa: E402
from _repo import EXTENSION_ROOT  # noqa: E402

REQUIRES = 'Chromium and Node'
ALLOWED_SKIPS = (BrowserEnvironmentSkipped,)
TOKEN = 'realshottok'
COLOURS = ('#ff0000', '#00ff00', '#0000ff')


def _first_pixel(png):
    # The filter of the first row leaves the first pixel as it is.
    at, packed = 8, b''
    while at < len(png):
        size = struct.unpack('>I', png[at:at + 4])[0]
        if png[at + 4:at + 8] == b'IDAT':
            packed += png[at + 8:at + 8 + size]
        at += 12 + size
    return '#' + zlib.decompress(packed)[1:4].hex()


@contextlib.contextmanager
def _second_tab(tmp):
    with _util.bridge(
            tmp, env={'DAEDALUS_TOKEN_OVERRIDE': '', 'DAEDALUS_TOKEN': TOKEN,
                      'DAEDALUS_MCP_PORT': '0'}) as (bridge, _docroot), \
            eval_page_server() as pages, \
            real_extension_page(tmp, bridge, TOKEN,
                                pages + '/plain.html') as (node, page, front):

        def run(kind, **fields):
            return real_ext_command(
                bridge, TOKEN, kind, {'type': kind, **fields})

        tab = run('open-tab', url=pages + '/plain.html',
                  active=True)['result']['tabId']
        ready = real_eval(bridge, TOKEN, str(tab), 'ready', '1')
        assert ready.get('result') == 1, ready
        yield bridge, run, tab, node, page, int(front)


def test_a_background_tab_is_photographed_as_it_is_now(tmp):
    with _second_tab(tmp) as (bridge, run, tab, _node, _page, front):
        seen = []
        for colour in ('#ffffff', *COLOURS):
            painted = real_eval(
                bridge, TOKEN, str(tab), 'paint',
                f'document.body.style.background = "{colour}"; 1')
            assert painted.get('result') == 1, painted
            taken = run('screenshot', tabId=tab)
            assert taken.get('error') is None, taken
            status, image = _util.request(
                bridge + '/screenshot?' + urllib.parse.urlencode(
                    {'token': TOKEN, 'path': taken['result']['path']}))
            assert status == 200, status
            seen.append(_first_pixel(image))
            run('focus-tab', tabId=front)
    assert seen == ['#ffffff', *COLOURS], seen


def test_a_tab_of_a_minimized_window_is_refused_by_that_name(tmp):
    with _second_tab(tmp) as (_bridge, run, tab, node, page, _front):
        worker = _worker_targets(
            _devtools_targets(urllib.parse.urlsplit(page).port),
            declared_worker(EXTENSION_ROOT))[0]
        state = cdp_eval(
            node, worker['webSocketDebuggerUrl'],
            f'chrome.tabs.get({tab}).then((t) => chrome.windows'
            '.update(t.windowId, { state: "minimized" }))'
            '.then((w) => w.state)')
        assert state == 'minimized', state
        started = time.monotonic()
        answer = run('screenshot', tabId=tab)
        assert 'minimized' in str(answer.get('error')), (
            answer, time.monotonic() - started)
