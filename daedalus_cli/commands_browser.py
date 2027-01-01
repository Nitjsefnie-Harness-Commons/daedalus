"""Commands that drive the browser itself — tabs, cookies, CDP, timings."""
import json
import sys

from .invoke import ext_cmd
from .output import MARK, print_result
from .transport import api, tab_field, token, wait_for_result


def do_cookies(args):
    cmd = {'id': '_cookies', 'type': 'cookies', 'token': token(),
           'tab': 'extension'}
    if args.domain:
        cmd['domain'] = args.domain
    if args.url:
        cmd['url'] = args.url
    sent = api('PUT', '/command', cmd)
    timeout = args.timeout or 10
    res = wait_for_result('_cookies', 'extension', sent.get('did'), timeout)
    if res is None:
        sys.exit(f'Timeout ({timeout}s)')
    if res.get('error'):
        sys.exit(f'Cookie error: {res["error"]}')
    cookies = res.get('result', [])
    if args.raw:
        print(json.dumps(cookies, indent=2, ensure_ascii=False))
    else:
        for c in cookies:
            print(f'  {c.get("domain", "")}  '
                  f'{c.get("name", "")}={c.get("value", "")}')
    print(f'{len(cookies)} cookies')


def do_set_cookie(args):
    cmd = {'id': '_set_cookie', 'type': 'set-cookie', 'token': token(),
           'tab': 'extension',
           'url': args.url, 'name': args.name, 'value': args.value}
    if args.domain: cmd['domain'] = args.domain
    if args.path: cmd['path'] = args.path
    if args.http_only: cmd['httpOnly'] = True
    if args.secure: cmd['secure'] = True
    if args.same_site: cmd['sameSite'] = args.same_site
    if args.expires is not None: cmd['expirationDate'] = args.expires
    sent = api('PUT', '/command', cmd)
    res = wait_for_result(
        '_set_cookie', 'extension', sent.get('did'), 10)
    if res is None:
        sys.exit('Timeout (10s)')
    if res.get('error'):
        sys.exit(f'Error: {res["error"]}')
    if (res.get('result') or {}).get('deleted'):
        print(f'Deleted: {args.name} on {args.url} (the expiry is past)')
        return
    print(f'Set: {args.name}={args.value[:60]} on {args.url}')


def do_remove_cookie(args):
    cmd = {'id': '_rm_cookie', 'type': 'remove-cookie', 'token': token(),
           'tab': 'extension',
           'url': args.url, 'name': args.name}
    sent = api('PUT', '/command', cmd)
    res = wait_for_result(
        '_rm_cookie', 'extension', sent.get('did'), 10)
    if res is None:
        sys.exit('Timeout (10s)')
    if res.get('error'):
        sys.exit(f'Error: {res["error"]}')
    print(f'Removed: {args.name} from {args.url}')


def do_clear_cookies(args):
    if not (args.domain or args.url or args.all):
        sys.exit('clear-cookies needs -d DOMAIN or -u URL, or --all to clear '
                 'every cookie of the browser')
    cmd: dict = {'id': '_clear_cookies', 'type': 'clear-cookies',
                 'token': token(), 'tab': 'extension'}
    if args.domain: cmd['domain'] = args.domain
    if args.url: cmd['url'] = args.url
    if args.all: cmd['all'] = True
    sent = api('PUT', '/command', cmd)
    timeout = args.timeout or 10
    res = wait_for_result(
        '_clear_cookies', 'extension', sent.get('did'), timeout)
    if res is None:
        sys.exit(f'Timeout ({timeout}s)')
    if res.get('error'):
        sys.exit(f'Error: {res["error"]}')
    result = res.get('result', {})
    print(f'Cleared {result.get("removed", 0)} cookies')
    failed = result.get('failed') or []
    if failed:
        # Not folded into the count: a refused cookie is still there.
        print(f'Could not remove {len(failed)}: {", ".join(failed)}')


def do_cdp(args):
    cmd = {'id': '_cdp', 'type': 'cdp', 'method': args.method,
           'params': {} if args.params is None else args.params,
           'token': token(), 'tab': 'extension', **tab_field(args.chrome_tab)}
    if args.keep_session:
        cmd['keep_session'] = True
    if args.release_session:
        cmd['release_session'] = True
    sent = api('PUT', '/command', cmd)
    res = wait_for_result('_cdp', 'extension', sent.get('did'), 30)
    if res is None:
        sys.exit('Timeout (30s)')
    print_result(res, raw=args.raw)


def do_close_tab(args):
    ids = args.chrome_tabs
    cmd: dict = {'id': '_close_tab', 'type': 'close-tab', 'token': token(),
                 'tab': 'extension'}
    if len(ids) == 1:
        cmd['tabId'] = ids[0]
    else:
        cmd['tabIds'] = ids
    sent = api('PUT', '/command', cmd)
    res = wait_for_result(
        '_close_tab', 'extension', sent.get('did'), 10)
    if res is None:
        sys.exit('Timeout (10s)')
    if res.get('error'):
        sys.exit(f'Error: {res["error"]}')
    result = res.get('result', {})
    closed = result.get('closed', [])
    errs = result.get('errors', [])
    if closed:
        print(f'Closed {len(closed)} tab(s): {closed}')
    for e in errs:
        print(f'Failed tab {e.get("id", "?")}: {e.get("error", "")}')
    if not closed and not errs:
        print('No tabs affected')


def do_fetch_timings(args):
    fields = {}
    if args.reset:
        fields['reset'] = True
    result = ext_cmd('_fetch_timings', 'fetch-timings', **fields)
    timings = result.get('timings', [])
    count = result.get('count', 0)
    has_native = result.get('hasNativeToBase64', False)
    print(f'Fetch timings: {count} entries  nativeToBase64={has_native}')
    if args.raw:
        print(json.dumps(timings, indent=2, ensure_ascii=False))
        return
    if not timings:
        print('(empty)')
        return
    tail = timings[-args.n:]
    print(f'{"method":6} {"status":6} {"size":>10} {"decode":>8} '
          f'{"fetch":>8} {"encode":>8} {"total":>8}  url')
    for t in tail:
        if 'error' in t:
            print(f'{t.get("method", ""):6} {"ERR":6} {"":>10} {"":>8} '
                  f'{"":>8} {"":>8} {t.get("ms_total", ""):>8}  '
                  f'{t.get("url", "")[:80]} ({t["error"]})')
        else:
            size_mb = t.get('bodySize', 0) / 1024 / 1024
            print(f'{t.get("method", ""):6} {t.get("status", ""):6} '
                  f'{size_mb:>9.2f}M {t.get("ms_bodyDecode", ""):>8} '
                  f'{t.get("ms_fetch", ""):>8} {t.get("ms_encode", ""):>8} '
                  f'{t.get("ms_total", ""):>8}  {t.get("url", "")[:80]}')
    completed = [t for t in timings if 'error' not in t]
    if completed:
        import statistics
        totals = [t['ms_total'] for t in completed]
        fetches = [t['ms_fetch'] for t in completed]
        encodes = [t['ms_encode'] for t in completed]
        print(f'\n{len(completed)} successful: '
              f'total median={statistics.median(totals):.0f}ms '
              f'mean={statistics.mean(totals):.0f}ms '
              f'fetch median={statistics.median(fetches):.0f}ms '
              f'encode median={statistics.median(encodes):.0f}ms')


def do_ext_self_reload(args):
    result = ext_cmd('_ext_reload', 'ext-reload')
    print(f'Extension reloading from v{result.get("version", "?")} '
          '— will reconnect SSE automatically')


def _open_unconfirmed(cmd, timeout, opened):
    """Like `ext_cmd`, but no result in time is an unknown outcome: the
    extension may have opened `opened` already."""
    sent = api('PUT', '/command', cmd)
    res = wait_for_result(cmd['id'], 'extension', sent.get('did'), timeout)
    if res is None:
        sys.exit(f'Timeout ({timeout}s), outcome unknown: the {opened} may '
                 'have opened. Run `tabs` to check before retrying.')
    if res.get('error'):
        sys.exit(f'Error: {res["error"]}')
    return res.get('result', {})


def do_open_tab(args):
    fields = {'url': args.url}
    if args.background:
        fields['active'] = False
    if args.pinned:
        fields['pinned'] = True
    result = _open_unconfirmed(
        {'id': '_open_tab', 'type': 'open-tab', 'token': token(),
         'tab': 'extension', **fields}, args.timeout or 10, 'tab')
    print(f'Opened tab {result.get("tabId", "?")} {MARK["out"]} {args.url}')


def do_open_tabs(args):
    fields: dict = {'urls': list(args.urls)}
    if args.background:
        fields['active'] = False
    if args.pinned:
        fields['pinned'] = True
    result = _open_unconfirmed(
        {'id': '_open_tabs', 'type': 'open-tabs', 'token': token(),
         'tab': 'extension', **fields}, 30, 'tabs')
    opened = result.get('opened', [])
    errors = result.get('errors', [])
    for o in opened:
        print(f'Opened tab {o.get("tabId", "?")} '
              f'{MARK["out"]} {o.get("url", "")}')
    for e in errors:
        print(f'FAILED {e.get("url", "?")}: {e.get("error", "")}')
    print(f'{len(opened)} opened, {len(errors)} failed')


def do_focus_tab(args):
    result = ext_cmd('_focus', 'focus-tab', tabId=args.chrome_tab)
    print(f'Focused tab {result.get("tabId", "?")} '
          f'window={result.get("windowId", "?")}')


def _still_there(result):
    return ' (the old page is still there)' if result.get('pending') else ''


def do_ext_navigate(args):
    # Works on any page including chrome://.
    fields = {'url': args.url, **tab_field(args.chrome_tab)}
    if 'tabId' not in fields:
        sys.exit('No tab named: pass --chrome-tab or set DAEDALUS_ID to one '
                 'of the ids `tabs` lists')
    result = ext_cmd('_nav', 'navigate', **fields)
    print(f'Navigated tab {result.get("tabId", "?")} {MARK["out"]} '
          + result.get('url', args.url) + _still_there(result))


def do_ext_reload(args):
    fields: dict = tab_field(args.chrome_tab)
    if args.bypass_cache:
        fields['bypassCache'] = True
    result = ext_cmd('_reload', 'reload', **fields)
    print(f'Reloaded tab {result.get("tabId", "?")}'
          + (' (bypass cache)' if args.bypass_cache else '')
          + _still_there(result))
