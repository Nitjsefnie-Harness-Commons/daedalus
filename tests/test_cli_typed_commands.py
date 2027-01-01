#!/usr/bin/env python3
"""Wire payloads of the typed subcommands (segment-origin ones are in
test_cli_segment_origins.py)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _cli_helpers import (  # noqa: E402
    BRIDGE_ENV, TOK, _answer_one_ext_command, cli_env)


def test_every_typed_subcommand_sends_its_documented_command(tmp):
    # The failure mode is a wrong `type`, or a browser tab id sent as `tab`,
    # which the bridge would queue where nobody reads. Only commands
    # that work in a tab take DAEDALUS_ID.
    hotfix = Path(tmp) / 'fix.js'
    hotfix.write_text('console.log(1)\n', encoding='utf-8')
    cases = (
        (['cookies'], 'cookies', {}, []),
        (['set-cookie', 'https://example.com', 'sid', 'abc'], 'set-cookie',
         {'url': 'https://example.com', 'name': 'sid', 'value': 'abc'}, {}),
        (['remove-cookie', 'https://example.com', 'sid'], 'remove-cookie',
         {'url': 'https://example.com', 'name': 'sid'}, {}),
        (['clear-cookies', '-d', 'example.com'], 'clear-cookies',
         {'domain': 'example.com'}, {}),
        (['cdp', 'Page.enable'], 'cdp',
         {'method': 'Page.enable', 'params': {}, 'tabId': 7}, {}),
        (['close-tab', '5'], 'close-tab', {'tabId': 5},
         {'closed': [5]}),
        (['close-tab', '5', '6'], 'close-tab', {'tabIds': [5, 6]},
         {'closed': [5, 6]}),
        (['open-tab', 'https://example.com'], 'open-tab',
         {'url': 'https://example.com'}, {}),
        (['open-tabs', 'https://example.com/a', 'https://example.com/b'],
         'open-tabs',
         {'urls': ['https://example.com/a', 'https://example.com/b']}, {}),
        (['focus-tab', '8'], 'focus-tab', {'tabId': 8}, {}),
        (['ext-navigate', 'https://example.com'], 'navigate',
         {'url': 'https://example.com', 'tabId': 7}, {}),
        (['ext-reload'], 'reload', {'tabId': 7}, {}),
        (['navigate', 'https://example.com'], 'navigate',
         {'url': 'https://example.com', 'tabId': 7}, {}),
        (['reload', '-b'], 'reload', {}, {}),
        (['ext-self-reload'], 'ext-reload', {}, {}),
        (['inject-css', '--css', 'a{color:red}'], 'inject-css',
         {'css': 'a{color:red}', 'tabId': 7}, {}),
        (['remove-css', '--css', 'a{color:red}'], 'remove-css',
         {'css': 'a{color:red}', 'tabId': 7}, {}),
        (['block-requests', '*.example/*'], 'block-requests',
         {'pattern': '*.example/*', 'tabId': 7}, {}),
        (['unblock-requests'], 'unblock-requests', {}, {}),
        (['list-block-rules'], 'list-block-rules', {}, {}),
        (['net-capture'], 'net-capture', {'tabId': 7}, {}),
        (['net-capture-stop'], 'net-capture-stop', {'tabId': 7},
         {'stopped': True}),
        (['net-capture-get'], 'net-capture-get', {'tabId': 7}, {}),
        (['store-hotfix', 'fix1', '--file', str(hotfix)], 'store-hotfix',
         {'fixId': 'fix1', 'code': 'console.log(1)\n'}, {}),
        (['store-hotfix', 'fix2', '--code', 'console.log(2)'], 'store-hotfix',
         {'fixId': 'fix2', 'code': 'console.log(2)'}, {}),
        (['clear-hotfixes'], 'clear-all-hotfixes', {}, {}),
        (['list-hotfixes'], 'list-hotfixes', {}, {}),
        # Without `found` these say that no such hotfix exists, and fail.
        (['clear-hotfix', 'fix1'], 'clear-hotfix', {'fixId': 'fix1'},
         {'found': True}),
        (['set-permanent', 'fix1', 'true'], 'set-permanent',
         {'fixId': 'fix1', 'permanent': True}, {'found': True}),
        (['fetch-timings'], 'fetch-timings', {}, {}),
    )
    with _util.bridge(tmp, env=BRIDGE_ENV) as (base, docroot):
        env = cli_env(
            DAEDALUS_URL=base, DAEDALUS_TOKEN=TOK, DAEDALUS_ID='7')
        for argv, cmd_type, fields, result in cases:
            code, out, err, queued = _answer_one_ext_command(
                base, docroot, argv, result, env)
            assert code == 0, (argv, code, out, err)
            assert queued.get('type') == cmd_type, (argv, queued)
            # The bridge consumes `tab` and `token` when it enqueues; routing
            # is proved by the queue directory _answer_one_ext_command read.
            assert 'tab' not in queued, (argv, queued)
            for key, value in ({'tabId': None} | fields).items():
                assert queued.get(key) == value, (argv, key, queued)
