"""The bridge command each registered MCP tool is pinned to put on the
bridge."""
# The refusal floor (_mcp_guard_floor) witnesses raises only: a refusal written
# as `return {'error': ...}` (as tools_css.py `unblock_requests` does) never
# raises, so rewriting a raise into such a return with its pins deleted ships
# green.
MARKER = 'pinned'


def _ext(cmd_id, cmd_type, **fields):
    return ('ext_cmd', {'args': (cmd_id, cmd_type), 'kwargs': fields})


def _get(path, **params):
    return ('get', {'path': path, 'params': params})


def _put(path, payload):
    return ('put', {'path': path, 'payload': payload})


def _post(path, body):
    return ('post', {'path': path, 'body': body})


def _delete(path, body):
    return ('delete', {'path': path, 'body': body})


def _get_raw(endpoint, **params):
    return ('get_raw', {'endpoint': endpoint, 'params': params})


def _client_get(path, headers, **params):
    return ('http_client.get',
            {'path': path, 'params': params, 'headers': headers})


def _poll(tab, timeout, cmd_id):
    return ('poll_result', {'args': (tab, timeout),
                            'kwargs': {'expect_id': cmd_id,
                                       'expect_delivery': MARKER,
                                       'browser': None}})


def _waited(cmd_id, code, tab, timeout):
    payload = {'id': cmd_id, 'code': code}
    if tab:
        payload['tab'] = tab
    return [('checked_timeout', {'timeout': timeout}),
            _put('/command', payload),
            _poll(tab, timeout, cmd_id)]


TOOL_COMMANDS = {
    # tools_tabs
    'list_tabs': [({}, [_get('/tabs', browser='1')])],
    'open_tab': [
        ({}, [_ext('_open_tab', 'open-tab', include_roundtrip=True,
                   url='https://example.com', wait=True)]),
        ({'background': True, 'pinned': True},
         [_ext('_open_tab', 'open-tab', include_roundtrip=True,
               url='https://example.com', active=False, pinned=True,
               wait=True)]),
        ({'wait': False},
         [_ext('_open_tab', 'open-tab', include_roundtrip=True,
               url='https://example.com', wait=False)]),
    ],
    'open_tabs': [
        ({}, [_ext('_open_tabs', 'open-tabs', timeout=30,
                   include_roundtrip=True,
                   urls=['https://example.com'], wait=True)]),
        ({'background': True, 'pinned': True},
         [_ext('_open_tabs', 'open-tabs', timeout=30, include_roundtrip=True,
               urls=['https://example.com'], active=False,
               pinned=True, wait=True)]),
        ({'wait': False},
         [_ext('_open_tabs', 'open-tabs', timeout=30, include_roundtrip=True,
               urls=['https://example.com'], wait=False)]),
    ],
    'focus_tab': [
        ({}, [_ext('_focus', 'focus-tab', tabId=7, wait=True)]),
        ({'wait': False},
         [_ext('_focus', 'focus-tab', tabId=7, wait=False)]),
    ],
    'close_tab': [
        ({}, [_ext('_close_tab', 'close-tab', tabId=7, wait=True)]),
        ({'chrome_tabs': [7, 8]},
         [_ext('_close_tab', 'close-tab', tabIds=[7, 8], wait=True)]),
        ({'wait': False},
         [_ext('_close_tab', 'close-tab', tabId=7, wait=False)]),
    ],
    'ext_navigate': [
        ({'chrome_tab': 7},
         [_ext('_nav', 'navigate', url='https://example.com', tabId=7,
               wait=True)]),
        ({'chrome_tab': 7, 'wait': False},
         [_ext('_nav', 'navigate', url='https://example.com', tabId=7,
               wait=False)]),
    ],
    'ext_reload': [
        ({'chrome_tab': 7, 'bypass_cache': True},
         [_ext('_reload', 'reload', tabId=7, bypassCache=True, wait=True)]),
        ({'chrome_tab': 7, 'wait': False},
         [_ext('_reload', 'reload', tabId=7, wait=False)]),
    ],

    # tools_eval
    'exec': [
        ({'tab_id': 'tab'}, _waited('cmd', '1 + 1', 'tab', 15.0)),
        ({'broadcast': True, 'tab_id': 'tab'},
         _waited('cmd', '1 + 1', '', 15.0)),
        ({'broadcast': True, 'wait': False},
         [_put('/command', {'id': 'cmd', 'code': '1 + 1'})]),
    ],
    'put': [
        ({'tab_id': 'tab'}, _waited('cmd', '1 + 1', 'tab', 15.0)),
        ({'broadcast': True, 'wait': False},
         [_put('/command', {'id': 'cmd', 'code': '1 + 1'})]),
    ],
    'result': [
        ({}, [_get('/result')]),
        ({'tab_id': 'tab', 'consume': True},
         [_get('/result', tab='tab', consume='1')]),
    ],
    'ping': [
        ({}, [_put('/command', {'id': '_ping', 'code': 'document.title'}),
              _poll('', 10.0, '_ping')]),
        ({'tab_id': 'tab'},
         [_put('/command', {'id': '_ping', 'code': 'document.title',
                            'tab': 'tab'}),
          _poll('tab', 10.0, '_ping')]),
        ({'wait': False},
         [_put('/command', {'id': '_ping', 'code': 'document.title'})]),
    ],
    'navigate': [
        ({'tab_id': 'tab'},
         [_put('/command',
               {'id': '_nav', 'tab': 'tab',
                'code': 'location.href = "https://example.com"'})]),
    ],
    'reload': [
        ({'broadcast': True},
         [_put('/command', {'id': '_reload', 'code': 'location.reload()'})]),
        ({'tab_id': 'tab'},
         [_put('/command', {'id': '_reload', 'code': 'location.reload()',
                            'tab': 'tab'})]),
    ],
    'title': [
        ({'tab_id': 'tab'},
         _waited('_title', 'document.title', 'tab', 10)),
        ({'tab_id': 'tab', 'wait': False},
         [_put('/command', {'id': '_title', 'code': 'document.title',
                            'tab': 'tab'})]),
    ],
    'url': [
        ({'tab_id': 'tab'}, _waited('_url', 'location.href', 'tab', 10)),
        ({'tab_id': 'tab', 'wait': False},
         [_put('/command', {'id': '_url', 'code': 'location.href',
                            'tab': 'tab'})]),
    ],
    'ext_self_reload': [
        ({}, [_ext('_ext_reload', 'ext-reload', wait=True)]),
        ({'wait': False},
         [_ext('_ext_reload', 'ext-reload', wait=False)]),
    ],

    # tools_media
    'screenshot': [
        ({}, [_ext('_ss', 'screenshot', timeout=15.0, format='png',
                   wait=True)]),
        ({'chrome_tab': 7, 'format': 'jpeg', 'quality': 60},
         [_ext('_ss', 'screenshot', timeout=15.0, format='jpeg', quality=60,
               tabId=7, wait=True)]),
        ({'chrome_tab': 7, 'format': 'jpeg', 'quality': 1},
         [_ext('_ss', 'screenshot', timeout=15.0, format='jpeg', quality=1,
               tabId=7, wait=True)]),
        ({'chrome_tab': 7, 'format': 'jpeg', 'quality': 100},
         [_ext('_ss', 'screenshot', timeout=15.0, format='jpeg', quality=100,
               tabId=7, wait=True)]),
        ({'format': ''}, [_ext('_ss', 'screenshot', timeout=15.0, wait=True)]),
        ({'include_image': True},
         [_ext('_ss', 'screenshot', timeout=15.0, format='png', wait=True),
          _get_raw('/screenshot', path=MARKER + '/shot.png')]),
        ({'wait': False},
         [_ext('_ss', 'screenshot', timeout=15.0, format='png', wait=False)]),
    ],
    'segment_job': [({}, [_post('/segment-job', {'job': 'job'})])],
    'segment_status': [
        ({}, [('http_client', {}), ('auth', {}),
              _client_get('/segment-job', {'Authorization': MARKER},
                          job='job'),
              _client_get('/segment-status',
                          {'X-Daedalus-Segment-Sig': MARKER}, job='job')]),
    ],
    'uploads': [
        ({}, [_get('/upload')]),
        ({'upload_id': 'up', 'limit': 5, 'offset': 10},
         [_get('/upload', id='up', limit=5, offset=10)]),
    ],
    'delete_upload': [
        ({}, [_delete('/upload', {})]),
        ({'upload_id': 'up'}, [_delete('/upload', {'id': 'up'})]),
        ({'upload_id': 'up', 'filename': 'shot.png'},
         [_delete('/upload', {'id': 'up', 'filename': 'shot.png'})]),
    ],
    'allow_segment_origin': [
        ({}, [_ext('_allow_seg_origin', 'allow-segment-origin',
                   origin='https://example.com', wait=True)]),
        ({'wait': False},
         [_ext('_allow_seg_origin', 'allow-segment-origin',
               origin='https://example.com', wait=False)]),
    ],
    'revoke_segment_origin': [
        ({}, [_ext('_revoke_seg_origin', 'revoke-segment-origin',
                   origin='https://example.com', wait=True)]),
        ({'wait': False},
         [_ext('_revoke_seg_origin', 'revoke-segment-origin',
               origin='https://example.com', wait=False)]),
    ],
    'list_segment_origins': [
        ({}, [_ext('_list_seg_origins', 'list-segment-origins', wait=True)]),
        ({'wait': False},
         [_ext('_list_seg_origins', 'list-segment-origins', wait=False)]),
    ],

    # tools_cookies
    'get_cookies': [
        ({}, [_ext('_cookies', 'cookies', wait=True)]),
        ({'domain': 'example.com', 'target_url': 'https://example.com'},
         [_ext('_cookies', 'cookies', domain='example.com',
               url='https://example.com', wait=True)]),
        ({'wait': False},
         [_ext('_cookies', 'cookies', wait=False)]),
    ],
    'set_cookie': [
        ({}, [_ext('_set_cookie', 'set-cookie', url='https://example.com',
                   name='name', value='value', wait=True)]),
        ({'domain': 'example.com', 'path': '/', 'http_only': True,
          'secure': True, 'same_site': 'Lax', 'expires': 1.5},
         [_ext('_set_cookie', 'set-cookie', url='https://example.com',
               name='name', value='value', domain='example.com',
               path='/', httpOnly=True, secure=True, sameSite='Lax',
               expirationDate=1.5, wait=True)]),
        ({'wait': False},
         [_ext('_set_cookie', 'set-cookie', url='https://example.com',
               name='name', value='value', wait=False)]),
    ],
    'remove_cookie': [
        ({}, [_ext('_rm_cookie', 'remove-cookie', url='https://example.com',
                   name='name', wait=True)]),
        ({'wait': False},
         [_ext('_rm_cookie', 'remove-cookie', url='https://example.com',
               name='name', wait=False)]),
    ],
    'clear_cookies': [
        ({'all_cookies': True},
         [_ext('_clear_cookies', 'clear-cookies', all=True, wait=True)]),
        ({'domain': 'example.com', 'target_url': 'https://example.com'},
         [_ext('_clear_cookies', 'clear-cookies', domain='example.com',
               url='https://example.com', wait=True)]),
        ({'all_cookies': True, 'wait': False},
         [_ext('_clear_cookies', 'clear-cookies', all=True, wait=False)]),
    ],

    # tools_css
    'inject_css': [
        ({'chrome_tab': 7, 'all_frames': True},
         [_ext('_inject_css', 'inject-css', css='body {}', tabId=7,
               allFrames=True, wait=True)]),
        ({'chrome_tab': 7, 'wait': False},
         [_ext('_inject_css', 'inject-css', css='body {}', tabId=7,
               wait=False)]),
    ],
    'remove_css': [
        ({'chrome_tab': 7, 'all_frames': True},
         [_ext('_remove_css', 'remove-css', css='body {}', tabId=7,
               allFrames=True, wait=True)]),
        ({'chrome_tab': 7, 'wait': False},
         [_ext('_remove_css', 'remove-css', css='body {}', tabId=7,
               wait=False)]),
    ],
    'block_requests': [
        ({}, [_ext('_block', 'block-requests', pattern='*://example.com/*',
                   wait=True)]),
        ({'chrome_tab': 7},
         [_ext('_block', 'block-requests', pattern='*://example.com/*',
               tabId=7, wait=True)]),
        ({'wait': False},
         [_ext('_block', 'block-requests', pattern='*://example.com/*',
               wait=False)]),
    ],
    'unblock_requests': [
        ({}, [_ext('_unblock', 'unblock-requests', wait=True)]),
        ({'rule_id': 3}, [_ext('_unblock', 'unblock-requests', ruleId=3,
                               wait=True)]),
        ({'wait': False},
         [_ext('_unblock', 'unblock-requests', wait=False)]),
    ],
    'list_block_rules': [
        ({}, [_ext('_list_rules', 'list-block-rules', wait=True)]),
        ({'wait': False},
         [_ext('_list_rules', 'list-block-rules', wait=False)]),
    ],

    # tools_hotfixes An unstated `permanent` is not sent: the extension keeps a
    # re-stored fix's flag only when the field is absent.
    'store_hotfix': [
        ({}, [_ext('_store_hf', 'store-hotfix', fixId='fix', code='1 + 1',
                   wait=True)]),
        ({'permanent': True},
         [_ext('_store_hf', 'store-hotfix', fixId='fix', code='1 + 1',
               permanent=True, wait=True)]),
        ({'permanent': False},
         [_ext('_store_hf', 'store-hotfix', fixId='fix', code='1 + 1',
               permanent=False, wait=True)]),
        ({'match': '*://*.example.com/*'},
         [_ext('_store_hf', 'store-hotfix', fixId='fix', code='1 + 1',
               match='*://*.example.com/*', wait=True)]),
        # The empty pattern is the extension's refusal, not this surface's.
        ({'match': ''},
         [_ext('_store_hf', 'store-hotfix', fixId='fix', code='1 + 1',
               match='', wait=True)]),
        # The clear travels beside the scope, never in its place.
        ({'clear_scope': True},
         [_ext('_store_hf', 'store-hotfix', fixId='fix', code='1 + 1',
               clearScope=True, wait=True)]),
        ({'clear_scope': False},
         [_ext('_store_hf', 'store-hotfix', fixId='fix', code='1 + 1',
               wait=True)]),
        ({'wait': False},
         [_ext('_store_hf', 'store-hotfix', fixId='fix', code='1 + 1',
               wait=False)]),
    ],
    'clear_hotfix': [
        ({}, [_ext('_clear_hf', 'clear-hotfix', fixId='fix', wait=True)]),
        ({'wait': False},
         [_ext('_clear_hf', 'clear-hotfix', fixId='fix', wait=False)]),
    ],
    'clear_hotfixes': [
        ({}, [_ext('_clear_all_hf', 'clear-all-hotfixes',
                   includePermanent=False, wait=True)]),
        ({'include_permanent': True},
         [_ext('_clear_all_hf', 'clear-all-hotfixes', includePermanent=True,
               wait=True)]),
        ({'wait': False},
         [_ext('_clear_all_hf', 'clear-all-hotfixes', includePermanent=False,
               wait=False)]),
    ],
    'list_hotfixes': [
        ({}, [_ext('_list_hf', 'list-hotfixes', wait=True)]),
        ({'wait': False},
         [_ext('_list_hf', 'list-hotfixes', wait=False)]),
    ],
    'set_permanent': [
        ({}, [_ext('_set_perm', 'set-permanent', fixId='fix', permanent=True,
                   wait=True)]),
        ({'wait': False},
         [_ext('_set_perm', 'set-permanent', fixId='fix', permanent=True,
               wait=False)]),
    ],

    # tools_network
    'net_capture': [
        ({}, [_ext('_net_cap', 'net-capture', timeout=15, maxRequests=1000,
                   wait=True)]),
        ({'chrome_tab': 7, 'max_requests': 1},
         [_ext('_net_cap', 'net-capture', timeout=15, tabId=7, maxRequests=1,
               wait=True)]),
        ({'max_requests': 20000},
         [_ext('_net_cap', 'net-capture', timeout=15, maxRequests=20000,
               wait=True)]),
        ({'wait': False},
         [_ext('_net_cap', 'net-capture', timeout=15, maxRequests=1000,
               wait=False)]),
    ],
    'net_capture_stop': [
        ({}, [_ext('_net_stop', 'net-capture-stop', timeout=30, wait=True)]),
        ({'chrome_tab': 7, 'bodies': True},
         [_ext('_net_stop', 'net-capture-stop', timeout=30, tabId=7,
               bodies=True, wait=True)]),
        ({'wait': False},
         [_ext('_net_stop', 'net-capture-stop', timeout=30, wait=False)]),
    ],
    'net_capture_get': [
        ({}, [_ext('_net_get', 'net-capture-get', timeout=30, wait=True)]),
        ({'chrome_tab': 7, 'url_filter': 'png', 'bodies': True},
         [_ext('_net_get', 'net-capture-get', timeout=30, tabId=7,
               filter='png', bodies=True, wait=True)]),
        ({'wait': False},
         [_ext('_net_get', 'net-capture-get', timeout=30, wait=False)]),
    ],
    'cdp': [
        ({'chrome_tab': 7, 'params': {'depth': 1}, 'keep_session': True},
         [_ext('_cdp', 'cdp', timeout=30, method='Page.getFrameTree',
               params={'depth': 1}, tabId=7, keep_session=True,
               wait=True)]),
        ({'chrome_tab': 7, 'release_session': True},
         [_ext('_cdp', 'cdp', timeout=30, method='Page.getFrameTree',
               params={}, tabId=7, release_session=True,
               wait=True)]),
        ({'chrome_tab': 7, 'wait': False},
         [_ext('_cdp', 'cdp', timeout=30, method='Page.getFrameTree',
               params={}, tabId=7, wait=False)]),
    ],
    'fetch_timings': [
        ({}, [_ext('_fetch_timings', 'fetch-timings', wait=True)]),
        ({'reset': True}, [_ext('_fetch_timings', 'fetch-timings', reset=True,
                                wait=True)]),
        ({'wait': False},
         [_ext('_fetch_timings', 'fetch-timings', wait=False)]),
    ],
}

UNPINNED_PARAMETERS = {
    # Per tool: parameters no TOOL_COMMANDS override exercises, each with why
    # that is safe.
    'exec': {
        'timeout',
    },
    'put': {
        'timeout',
    },
    'screenshot': {
        # the default id is the ext_cmd args[0] in every case's expectation
        'cmd_id',
        'timeout',
    },
}


def unpinned_parameter_gaps(tool_name, optional, covered):
    # A stale allowlist entry is refused too, so a signature or forwarding
    # change surfaces instead of the entry rotting.
    allowed = set(UNPINNED_PARAMETERS.get(tool_name, ()))
    optional = set(optional)
    covered = set(covered)
    return (
        [f'UNPINNED_PARAMETERS names {name!r}, which the signature does not '
         'have' for name in sorted(allowed - optional)]
        + [f'UNPINNED_PARAMETERS names {name!r}, which a case already '
           'witnesses' for name in sorted(allowed & covered)]
        + [f'no case witnesses {name!r}'
           for name in sorted(optional - covered - allowed)])


TOOL_REFUSALS = {
    'navigate': [
        ({}, ValueError, 'no tab named'),
        ({'tab_id': '7', 'url': 'example.com'}, ValueError,
         'The address "example.com" has no scheme such as https:'),
    ],
    'reload': [({}, ValueError, 'no tab named')],
    'title': [({}, ValueError, 'no tab named')],
    'url': [({}, ValueError, 'no tab named')],
    'exec': [
        ({}, ValueError, 'no tab named'),
        ({'cmd_id': ''}, ValueError, 'cmd_id is required'),
        ({'code': ''}, ValueError, 'code is empty'),
    ],
    'put': [
        ({}, ValueError, 'no tab named'),
        ({'cmd_id': ''}, ValueError, 'cmd_id is required'),
        ({'code': ''}, ValueError, 'code is empty'),
    ],
    'clear_cookies': [({}, ValueError, 'all_cookies=True')],
    'inject_css': [({'css': ''}, ValueError, 'css required'),
                   ({}, ValueError, 'no tab named')],
    'remove_css': [({'css': ''}, ValueError, 'css required'),
                   ({}, ValueError, 'no tab named')],
    'ext_navigate': [({}, ValueError, 'no tab named')],
    'ext_reload': [({}, ValueError, 'no tab named')],
    'cdp': [({}, ValueError, 'no tab named')],
    'store_hotfix': [
        ({'code': ''}, ValueError, 'code required'),
        ({'match': '*://*.example.com/*', 'clear_scope': True}, ValueError,
         'clear_scope asks for the scope to go'),
    ],
    'net_capture': [
        ({'max_requests': 'many'}, ValueError,
         'max_requests must be an integer'),
        ({'max_requests': True}, ValueError,
         'max_requests must be an integer'),
        ({'max_requests': 0}, ValueError,
         'max_requests must be an integer from 1 to 20000; got 0'),
        ({'max_requests': 20001}, ValueError,
         'max_requests must be an integer from 1 to 20000; got 20001'),
    ],
    'screenshot': [
        ({'quality': 60}, ValueError, "quality needs format='jpeg'"),
        ({'quality': 'many'}, ValueError, 'quality must be an integer'),
        ({'quality': True}, ValueError, 'quality must be an integer'),
        ({'quality': 0}, ValueError,
         'quality must be an integer from 1 to 100; got 0'),
        ({'quality': 101}, ValueError,
         'quality must be an integer from 1 to 100; got 101'),
    ],
}
