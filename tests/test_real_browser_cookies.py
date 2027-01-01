#!/usr/bin/env python3
"""What the cookie commands answer, against what a real Chrome then holds."""
import time
import urllib.parse

import _util
from _deliveries import real_ext_command
from _realbrowser import (BrowserEnvironmentSkipped, declared_worker,
                          eval_page_server, real_extension_page)
from _realbrowser_workers import (_devtools_targets, _worker_targets,
                                  cdp_eval, ready_worker)
from _repo import EXTENSION_ROOT

REQUIRES = 'Chromium and Node'
ALLOWED_SKIPS = (BrowserEnvironmentSkipped,)
TOKEN = 'cookietok'
SITE = 'https://shop.example.com/'
PARTITIONED = (
    f'chrome.cookies.set({{url: "{SITE}", name: "part", value: "1",'
    ' secure: true, sameSite: "no_restriction",'
    ' partitionKey: {topLevelSite: "https://example.com"}}).then(() => 1)')


def test_cookie_answers_match_the_browser(tmp):
    env = {'DAEDALUS_TOKEN_OVERRIDE': '', 'DAEDALUS_TOKEN': TOKEN,
           'DAEDALUS_MCP_PORT': '0'}
    with _util.bridge(tmp, env=env) as (bridge, _docroot), \
            eval_page_server() as pages, \
            real_extension_page(tmp, bridge, TOKEN,
                                pages + '/plain.html') as (node, page, _tab):
        def run(kind, **fields):
            return real_ext_command(bridge, TOKEN, kind,
                                    {'type': kind, **fields})

        def names():
            listed = run('cookies', url=SITE)['result']
            return sorted(cookie['name'] for cookie in listed)

        def put(name, **fields):
            return run('set-cookie', url=SITE, name=name, value='1', **fields)

        put('plain')
        port = urllib.parse.urlsplit(page).port
        worker, _reached, why = ready_worker(node, _worker_targets(
            _devtools_targets(port), declared_worker(EXTENSION_ROOT)))
        assert worker, why
        cdp_eval(node, worker, PARTITIONED)
        assert names() == ['part', 'plain']
        assert run('clear-cookies').get('error')
        assert run('remove-cookie', url=SITE, name='nosuch').get('error')
        assert names() == ['part', 'plain']

        removed = run('remove-cookie', url=SITE, name='part')
        assert removed['result']['removed'] == 1, removed
        assert names() == ['plain']
        for expiry in (0, 1):
            put('short')
            answer = put('short', expirationDate=expiry)
            assert answer['result'] == {'deleted': True}, answer
            assert names() == ['plain']
        kept = put('short', expirationDate=time.time() + 3600)
        assert kept['result']['name'] == 'short', kept
        assert run('clear-cookies', all=True)['result']['removed'] == 2
        assert names() == []
