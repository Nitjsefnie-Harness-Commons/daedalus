"""Commands that change what a page loads: CSS, blocking, capture, hotfixes."""
import argparse
import json
import os
import sys
import time

from .invoke import ext_cmd
from .transport import (
    api, named_tab_field, tab_field, token, wait_for_result)


def _read_css(path):
    try:
        with open(path, encoding='utf-8') as f:
            return f.read()
    except OSError as exc:
        sys.exit(f'Cannot read {path}: {exc.strerror}')


def do_inject_css(args):
    css = _read_css(args.file) if args.file else args.css
    fields: dict = {'css': css, **named_tab_field(args.chrome_tab)}
    if args.all_frames:
        fields['allFrames'] = True
    result = ext_cmd('_inject_css', 'inject-css', **fields)
    print(f'Injected {result.get("injected", "?")} chars CSS into tab '
          f'{result.get("tabId", "?")}')


def do_remove_css(args):
    css = _read_css(args.file) if args.file else args.css
    fields: dict = {'css': css, **named_tab_field(args.chrome_tab)}
    if args.all_frames:
        fields['allFrames'] = True
    result = ext_cmd('_remove_css', 'remove-css', **fields)
    print(f'Asked Chrome to remove the CSS from tab '
          f'{result.get("tabId", "?")}; it does not say whether any matched')


def do_block_requests(args):
    cmd = {'id': '_block', 'type': 'block-requests', 'token': token(),
           'tab': 'extension',
           'pattern': args.pattern, **tab_field(args.chrome_tab)}
    sent = api('PUT', '/command', cmd)
    res = wait_for_result('_block', 'extension', sent.get('did'), 10)
    if res.get('error'):
        sys.exit(f'Error: {res["error"]}')
    result = res.get('result', {})
    print(f'Blocked: {result.get("pattern", "")}  '
          f'ruleId={result.get("ruleId", "")}  '
          f'tabs={result.get("tabIds", "?")}')


def _positive_rule_id(value):
    """Zero would reach the extension as a present-but-invalid id, read as
    absent and widen into removing every rule. """
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f'{value!r} is not an integer') from None
    if number <= 0:
        raise argparse.ArgumentTypeError(
            f'rule ids are positive; got {number}')
    return number


def do_unblock_requests(args):
    cmd: dict = {'id': '_unblock', 'type': 'unblock-requests',
                 'token': token(), 'tab': 'extension'}
    if args.rule_id is not None:
        cmd['ruleId'] = args.rule_id
    sent = api('PUT', '/command', cmd)
    res = wait_for_result('_unblock', 'extension', sent.get('did'), 10)
    if res.get('error'):
        sys.exit(f'Error: {res["error"]}')
    removed = res.get('result', {}).get('removed', [])
    print(f'Removed {len(removed)} rule(s): {removed}')


def do_list_block_rules(args):
    cmd = {'id': '_list_rules', 'type': 'list-block-rules', 'token': token(),
           'tab': 'extension'}
    sent = api('PUT', '/command', cmd)
    res = wait_for_result(
        '_list_rules', 'extension', sent.get('did'), 10)
    if res.get('error'):
        sys.exit(f'Error: {res["error"]}')
    rules = res.get('result', [])
    if not rules:
        print('No active block rules')
        return
    for r in rules:
        cond = r.get('condition', {})
        print(f'  id={r["id"]}  pattern={cond.get("urlFilter", "")}  '
              f'tabs={cond.get("tabIds", "all")}')
    print(f'{len(rules)} rule(s)')


def _print_dropped(result):
    if result.get('dropped'):
        print(f'{result["dropped"]} older requests were dropped; '
              '--max of net-capture sets how many are kept')


def do_net_capture(args):
    fields: dict = tab_field(args.chrome_tab)
    if args.max:
        fields['maxRequests'] = args.max
    result = ext_cmd('_net_cap', 'net-capture', timeout=15, **fields)
    if result.get('already'):
        limit = result.get('maxRequests')
        print(f'Already capturing on tab {result.get("tabId", "?")} '
              f'({result.get("buffered", 0)} requests buffered'
              + (f', at most {limit})' if limit else ')'))
    else:
        print(f'Capturing network on tab {result.get("tabId", "?")}')


def do_net_capture_stop(args):
    fields: dict = tab_field(args.chrome_tab)
    if args.bodies:
        fields['bodies'] = True
    result = ext_cmd('_net_stop', 'net-capture-stop', timeout=30, **fields)
    if not result.get('stopped'):
        sys.exit(f'Not capturing: {result.get("reason", "?")}')
    requests = result.get('requests', [])
    if args.raw:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return
    print(f'Captured {len(requests)} requests from tab '
          f'{result.get("tabId", "?")}')
    _print_dropped(result)
    for r in requests:
        status = r.get('status') or r.get('error', '???')
        method = r.get('method', '?')
        url = r.get('url', '')[:120]
        rtype = r.get('type', '')
        print(f'  {status} {method} {rtype:<12} {url}')


def do_net_capture_get(args):
    fields: dict = tab_field(args.chrome_tab)
    if args.filter:
        fields['filter'] = args.filter
    if args.bodies:
        fields['bodies'] = True
    result = ext_cmd('_net_get', 'net-capture-get', timeout=30, **fields)
    requests = result.get('requests', [])
    if args.raw:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return
    print(f'{len(requests)} requests on tab {result.get("tabId", "?")}')
    _print_dropped(result)
    for r in requests:
        status = r.get('status') or r.get('error', '???')
        method = r.get('method', '?')
        url = r.get('url', '')[:120]
        rtype = r.get('type', '')
        print(f'  {status} {method} {rtype:<12} {url}')


def do_store_hotfix(args):
    if args.file is not None:
        if not os.path.isfile(args.file):
            sys.exit(f'File not found: {args.file}')
        with open(args.file, encoding='utf-8') as f:
            code = f.read()
    else:
        code = args.code
    fields: dict = {'fixId': args.fix_id, 'code': code}
    # Only an asked-for flag travels: the extension keeps a re-stored fix's
    # flag when the field is absent, and store_true is never absent, so
    # sending False would demote a permanent hotfix updated without
    # --permanent.
    if args.permanent:
        fields['permanent'] = True
    # Scope likewise; an empty one would be refused. The parser refuses a scope
    # and a clear together.
    if args.clear_scope:
        fields['clearScope'] = True
    elif args.match is not None:
        fields['match'] = args.match
    result = ext_cmd('_store_hf', 'store-hotfix', **fields)
    perm = ' [PERM]' if result.get('permanent') else ''
    # Shown so a clear and a plain store do not print the same line.
    scope = result.get('match')
    scope = ' [unscoped]' if scope is None else f' [{scope}]'
    print(f'Stored hotfix "{result.get("stored", "?")}"{perm}{scope} '
          f'({result.get("total", "?")} total)')


def do_clear_hotfix(args):
    result = ext_cmd('_clear_hf', 'clear-hotfix', fixId=args.fix_id)
    if not result.get('found', False):
        sys.exit(f'No hotfix with id "{args.fix_id}"')
    print(f'Cleared hotfix "{result.get("cleared", "?")}" '
          f'(remaining={result.get("remaining", 0)})')


def do_clear_hotfixes(args):
    result = ext_cmd('_clear_all_hf', 'clear-all-hotfixes',
                     includePermanent=args.include_permanent)
    if args.include_permanent:
        print('All hotfixes cleared (incl. permanent)')
    else:
        kept = result.get('kept', 0)
        removed = result.get('removed', 0)
        print(f'Cleared {removed} hotfix(es); {kept} permanent kept')


def _minute(ms):
    return time.strftime('%Y-%m-%d %H:%M', time.localtime(ms / 1000))


def do_list_hotfixes(args):
    result = ext_cmd('_list_hf', 'list-hotfixes')
    fixes = result.get('fixes', [])
    if not fixes:
        print('No hotfixes stored')
        return
    print(f'Version: {result.get("version", "?")}')
    for hf in fixes:
        ts = _minute(hf.get('ts', 0))
        code_preview = hf['code'][:80].replace('\n', '\\n')
        marker = '[PERM]' if hf.get('permanent') else '      '
        # No scope means it runs wherever it was asked for.
        scope = hf.get('match') or '(none)'
        print(f'  {marker} {hf["id"]}  {scope}  {ts}  {code_preview}')
        if 'lastRun' not in hf:
            print('         no run known since the browser started')
            continue
        print(f'         last ran {_minute(hf["lastRun"])}')
        if 'lastError' in hf:
            error = hf['lastError'].replace('\n', '\\n')
            print(f'         last error {_minute(hf["lastErrorAt"])}: {error}')
    print(f'{len(fixes)} hotfix(es)')


_TRUE_SPELLINGS = ('true', '1', 'yes', 'y', 'on')


_FALSE_SPELLINGS = ('false', '0', 'no', 'n', 'off')


def _boolean_argument(value):
    """An unknown spelling is refused, not read as false: `set-permanent <id>
    ture` would otherwise make a permanent hotfix version-gated and report
    success. argparse rejects it before any mutation is sent. """
    lowered = value.lower()
    if lowered in _TRUE_SPELLINGS:
        return True
    if lowered in _FALSE_SPELLINGS:
        return False
    accepted = ', '.join(_TRUE_SPELLINGS + _FALSE_SPELLINGS)
    raise argparse.ArgumentTypeError(
        f'{value!r} is not one of {accepted}')


def do_set_permanent(args):
    val = args.permanent
    result = ext_cmd('_set_perm', 'set-permanent', fixId=args.fix_id,
                     permanent=val)
    found = result.get('found', False)
    if not found:
        sys.exit(f'No hotfix with id "{args.fix_id}"')
    print(f'Set permanent={val} on "{args.fix_id}"')


def do_allow_segment_origin(args):
    result = ext_cmd(
        '_allow_seg_origin', 'allow-segment-origin', origin=args.origin)
    origin = result['origin']
    if result.get('added'):
        print(f'Allowed {origin}')
    else:
        print(f'Already allowed {origin}')
    for stored in result.get('origins', []):
        print(stored)


def do_revoke_segment_origin(args):
    result = ext_cmd(
        '_revoke_seg_origin', 'revoke-segment-origin', origin=args.origin)
    origin = result['origin']
    if not result.get('found', False):
        sys.exit(f'No such origin "{origin}"')
    print(f'Revoked {origin}')


def do_list_segment_origins(args):
    result = ext_cmd('_list_seg_origins', 'list-segment-origins')
    origins = result.get('origins', [])
    if not origins:
        print('(no origins allowed)')
        return
    for origin in origins:
        print(origin)
