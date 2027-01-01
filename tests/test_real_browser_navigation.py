#!/usr/bin/env python3
"""What navigate and reload answer, against what a real Chrome then shows."""
import _util
from _deliveries import real_eval, real_ext_command
from _realbrowser import (BrowserEnvironmentSkipped, eval_page_server,
                          real_extension_page)

REQUIRES = 'Chromium and Node'
ALLOWED_SKIPS = (BrowserEnvironmentSkipped,)
TOKEN = 'navtok'


def test_navigation_answers_match_the_browser(tmp):
    env = {'DAEDALUS_TOKEN_OVERRIDE': '', 'DAEDALUS_TOKEN': TOKEN,
           'DAEDALUS_MCP_PORT': '0'}
    with _util.bridge(tmp, env=env) as (bridge, _docroot), \
            eval_page_server() as pages, \
            real_extension_page(tmp, bridge, TOKEN,
                                pages + '/slow.html') as (_node, _page, tab):
        def run(kind, **fields):
            return real_ext_command(bridge, TOKEN, kind, {
                'type': kind, 'tabId': int(tab), **fields})

        real_eval(bridge, TOKEN, tab, 'mark', 'globalThis.old = true; 1')
        reloaded = run('reload')
        assert reloaded['result']['url'] == pages + '/slow.html', reloaded
        seen = real_eval(bridge, TOKEN, tab, 'seen', 'typeof globalThis.old')
        assert seen['result'] == 'undefined', seen

        dead = f'http://127.0.0.1:{_util.free_port()}/'
        for address, reached in (('/away', '/plain.html'),
                                 ('/plain.html#end', '/plain.html#end')):
            answer = run('navigate', url=pages + address)
            assert answer['result'] == {
                'tabId': int(tab), 'url': pages + reached}, answer
        answer = run('navigate', url=dead)
        assert answer['error'] == (
            f'{dead} could not be loaded: net::ERR_CONNECTION_REFUSED'), answer
