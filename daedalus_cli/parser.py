"""The command-line surface: every subcommand and its arguments."""
import argparse

from . import __version__
from .commands_content import (_boolean_argument,  # noqa: F401
                               _positive_rule_id)
from .transport import (NET_CAPTURE_MAX, capture_limit, chrome_tab_id,
                        expiration_timestamp, json_params, positive_count,
                        positive_timeout, quality_limit)

_TAB_HELP = 'Chrome tab ID (default: DAEDALUS_ID, else the active tab)'
_EVAL_TIMEOUT_HELP = ('Seconds to wait for the result (default 15); the '
                      'script itself is ended after 10')
_NAMED_TAB_HELP = 'Chrome tab ID (default: DAEDALUS_ID)'


def _add_broadcast(parser):
    parser.add_argument('-b', '--broadcast', action='store_true',
                        help='Send with no tab (ignore DAEDALUS_ID): runs in '
                             "the browser's active tab")


def build_parser():
    p = argparse.ArgumentParser(
        prog='daedalus',
        description='Daedalus bridge CLI',
        epilog='Env: DAEDALUS_TOKEN (bridge token), '
               'DAEDALUS_ID (the tab to act on), '
               'DAEDALUS_URL (default http://127.0.0.1:8081)',
    )
    p.add_argument('--version', action='version',
                   version=f'daedalus {__version__}')
    sub = p.add_subparsers(dest='cmd', required=True)

    p_tabs = sub.add_parser('tabs', help='List active tabs')
    p_tabs.add_argument('--json', action='store_true',
                        help='Emit JSON array of tab objects')

    s = sub.add_parser('put', help='Send JS file as command')
    s.add_argument('id', help='Command ID')
    s.add_argument('file', help='JS file path (or - for stdin)')
    s.add_argument('--no-result', action='store_true',
                   help="Don't wait for result")
    _add_broadcast(s)
    s.add_argument('-t', '--timeout', type=positive_timeout, default=15,
                   help=_EVAL_TIMEOUT_HELP)

    s = sub.add_parser('exec', help='Send inline JS code')
    s.add_argument('id', help='Command ID')
    s.add_argument('code', help='JS code string')
    s.add_argument('--no-result', action='store_true',
                   help="Don't wait for result")
    _add_broadcast(s)
    s.add_argument('-t', '--timeout', type=positive_timeout, default=15,
                   help=_EVAL_TIMEOUT_HELP)

    s = sub.add_parser('result', help='Fetch latest result')
    s.add_argument('-c', '--consume', action='store_true',
                   help='Delete result after reading')
    s.add_argument('--raw', action='store_true', help='Print raw JSON')

    sub.add_parser('ping', help='Test round-trip to tab')

    s = sub.add_parser('navigate', help='Navigate tab to URL')
    s.add_argument('url', help='Target URL')
    _add_broadcast(s)

    s = sub.add_parser('reload', help='Reload tab page')
    _add_broadcast(s)

    sub.add_parser('title', help='Get tab document.title')

    sub.add_parser('url', help='Get tab location.href')

    s = sub.add_parser('segment-job',
                       help='Mint (or re-fetch) the HLS segment capability '
                            'for a job and print it')
    s.add_argument('job', help='Job name')

    s = sub.add_parser('segment-status', help='HLS segment job status')
    s.add_argument('job', help='Job name')

    s = sub.add_parser('screenshot', help='Capture screenshot via extension')
    s.add_argument('--id', default='_ss', help='Command ID (default _ss)')
    s.add_argument('-o', '--output',
                   help='Save screenshot to local file; .png, .jpg or .jpeg '
                        'chooses the format')
    s.add_argument('-f', '--format', choices=['png', 'jpeg'],
                   help='Image format (default: by the ending of -o, else '
                        'png)')
    s.add_argument('-q', '--quality', type=quality_limit,
                   help='JPEG quality (1-100); refused for a PNG')
    s.add_argument('--chrome-tab', type=chrome_tab_id,
                   help=_TAB_HELP)
    s.add_argument('-t', '--timeout', type=positive_timeout, default=15,
                   help='Timeout seconds')

    s = sub.add_parser('cookies', help='Get cookies via extension')
    s.add_argument('-d', '--domain', help='Filter by domain')
    s.add_argument('-u', '--url', help='Filter by URL')
    s.add_argument('--raw', action='store_true',
                   help='Print full JSON (no truncation)')
    s.add_argument('-t', '--timeout', type=positive_timeout, default=0,
                   help='Result timeout seconds (default 10)')

    s = sub.add_parser('set-cookie', help='Set a cookie via extension')
    s.add_argument('url', help='URL for the cookie (e.g. https://example.com)')
    s.add_argument('name', help='Cookie name')
    s.add_argument('value', help='Cookie value')
    s.add_argument('-d', '--domain', help='Cookie domain')
    s.add_argument('--path', help='Cookie path')
    s.add_argument('--http-only', action='store_true', help='HttpOnly flag')
    s.add_argument('--secure', action='store_true', help='Secure flag')
    s.add_argument('--same-site', choices=['no_restriction', 'lax', 'strict'],
                   help='SameSite policy')
    s.add_argument('--expires', type=expiration_timestamp,
                   help='Expiration as Unix timestamp; one in the past '
                        'deletes the cookie')

    s = sub.add_parser('remove-cookie', help='Remove a specific cookie')
    s.add_argument('url', help='URL for the cookie')
    s.add_argument('name', help='Cookie name')

    s = sub.add_parser('clear-cookies',
                       help='Clear all cookies for a domain or URL')
    s.add_argument('-d', '--domain', help='Domain to clear')
    s.add_argument('-u', '--url', help='URL to clear')
    s.add_argument('--all', action='store_true',
                   help='Without -d and -u: clear every cookie of the '
                        'browser, logging it out of every site')
    s.add_argument('-t', '--timeout', type=positive_timeout, default=0,
                   help='Result timeout seconds (default 10)')

    s = sub.add_parser('cdp', help='Send raw CDP command via extension')
    s.add_argument('method', help='CDP method (e.g. Page.captureScreenshot)')
    s.add_argument('-p', '--params', type=json_params,
                   help='JSON params string')
    s.add_argument('--chrome-tab', type=chrome_tab_id, help=_NAMED_TAB_HELP)
    session = s.add_mutually_exclusive_group()
    session.add_argument('--keep-session', action='store_true',
                         help='Hold the chrome.debugger session after this '
                              'call (for Profiler.enable/start/stop, '
                              'HeapProfiler, Tracing)')
    session.add_argument('--release-session', action='store_true',
                         help='End a held session once this call has run')
    s.add_argument('--raw', action='store_true', help='Print raw JSON')

    s = sub.add_parser('fetch-timings',
                       help='Fetch background fetch-relay timing ring buffer')
    s.add_argument('-n', type=positive_count, default=30,
                   help='Show last N entries (default 30)')
    s.add_argument('--reset', action='store_true',
                   help='Clear ring buffer after reading')
    s.add_argument('--raw', action='store_true', help='Print raw JSON')

    sub.add_parser('ext-self-reload',
                   help='Reload extension from disk (chrome.runtime.reload)')

    s = sub.add_parser('open-tab', help='Open a new tab via extension')
    s.add_argument('url', help='URL to open')
    s.add_argument('--background', action='store_true',
                   help='Open in background (inactive)')
    s.add_argument('--pinned', action='store_true', help='Pin the tab')
    s.add_argument('-t', '--timeout', type=positive_timeout, default=0,
                   help='Result timeout seconds (default 10)')

    s = sub.add_parser('open-tabs', help='Open many tabs in one round-trip')
    s.add_argument('urls', nargs='+', help='URLs to open')
    s.add_argument('--background', action='store_true',
                   help='Open in background (inactive)')
    s.add_argument('--pinned', action='store_true', help='Pin the tabs')

    s = sub.add_parser('focus-tab', help='Focus a Chrome tab via extension')
    s.add_argument('chrome_tab', type=chrome_tab_id,
                   help='Chrome tab ID to focus')

    s = sub.add_parser('ext-navigate',
                       help='Navigate tab to URL via extension '
                            '(works on chrome:// pages)')
    s.add_argument('url', help='Target URL')
    s.add_argument('--chrome-tab', type=chrome_tab_id,
                   help=_NAMED_TAB_HELP)

    s = sub.add_parser('ext-reload',
                       help='Reload tab via extension (supports cache bypass)')
    s.add_argument('--chrome-tab', type=chrome_tab_id,
                   help=_NAMED_TAB_HELP)
    s.add_argument('--bypass-cache', action='store_true',
                   help='Bypass cache on reload')

    s = sub.add_parser('close-tab', help='Close Chrome tab(s) via extension')
    s.add_argument('chrome_tabs', nargs='+', type=chrome_tab_id,
                   help='Chrome tab ID(s) to close')

    s = sub.add_parser('inject-css', help='Inject CSS into a tab')
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument('--css', help='CSS string to inject')
    g.add_argument('--file', help='CSS file to inject')
    s.add_argument('--chrome-tab', type=chrome_tab_id,
                   help=_NAMED_TAB_HELP)
    s.add_argument('--all-frames', action='store_true',
                   help='Inject into all frames')

    s = sub.add_parser('remove-css',
                       help='Remove injected CSS from a tab; only the exact '
                            'text that was injected matches')
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument('--css', help='CSS string to remove (must match injected)')
    g.add_argument('--file', help='CSS file to remove')
    s.add_argument('--chrome-tab', type=chrome_tab_id,
                   help=_NAMED_TAB_HELP)
    s.add_argument('--all-frames', action='store_true',
                   help='Remove from all frames')

    s = sub.add_parser('block-requests',
                       help='Block every request of a tab, pages included, '
                            'that matches a URL pattern')
    s.add_argument('pattern',
                   help='URL filter pattern '
                        '(e.g. "*.cdn.example.com/vod/*/seg-*")')
    s.add_argument('--chrome-tab', type=chrome_tab_id,
                   help='Restrict to this Chrome tab ID (default: '
                        'DAEDALUS_ID, else every tab, later ones included)')

    s = sub.add_parser('unblock-requests', help='Remove block rules')
    s.add_argument('--rule-id', type=_positive_rule_id,
                   help='Specific rule ID to remove (default: all)')

    sub.add_parser('list-block-rules', help='List active block rules')

    s = sub.add_parser('net-capture',
                       help='Start CDP network capture on a tab')
    s.add_argument('--chrome-tab', type=chrome_tab_id,
                   help=_TAB_HELP)
    s.add_argument('--max', type=capture_limit, default=1000,
                   help=f'Max requests to buffer, 1-{NET_CAPTURE_MAX} '
                   '(default: 1000)')

    s = sub.add_parser('net-capture-stop',
                       help='Stop network capture and dump results')
    s.add_argument('--chrome-tab', type=chrome_tab_id,
                   help=_TAB_HELP)
    s.add_argument('--bodies', action='store_true',
                   help='Fetch response bodies before stopping')
    s.add_argument('--raw', action='store_true', help='Print raw JSON')

    s = sub.add_parser('net-capture-get',
                       help='Get current network capture buffer')
    s.add_argument('--chrome-tab', type=chrome_tab_id,
                   help=_TAB_HELP)
    s.add_argument('--filter', help='Regex filter on URL or type')
    s.add_argument('--bodies', action='store_true',
                   help='Fetch response bodies')
    s.add_argument('--raw', action='store_true', help='Print raw JSON')

    s = sub.add_parser('store-hotfix',
                       help='Store a persistent hotfix in the extension')
    s.add_argument('fix_id', help='Hotfix identifier')
    # Two named modes, not one positional resolved by checking the filesystem:
    # that would turn a mistyped path into persistent page code, silently.
    source = s.add_mutually_exclusive_group(required=True)
    source.add_argument('--file', help='Read the hotfix source from this path')
    source.add_argument('--code', help='Use this string as the hotfix source')
    s.add_argument('--permanent', action='store_true',
                   help='Mark fix as permanent '
                        '(survives extension version bumps)')
    # Exclusive: both flags write the same record field.
    scope = s.add_mutually_exclusive_group()
    scope.add_argument('--match', metavar='PATTERN',
                       help='Scope the fix to the documents whose URL this '
                            'Chrome match pattern matches (default: every '
                            'site)')
    scope.add_argument('--clear-scope', action='store_true',
                       help="Remove the fix's site scope, leaving its code "
                            'and its permanent flag as they are')

    s = sub.add_parser('clear-hotfix', help='Remove a specific hotfix')
    s.add_argument('fix_id', help='Hotfix identifier to remove')

    s = sub.add_parser('clear-hotfixes',
                       help='Remove all hotfixes '
                            '(permanents skipped by default)')
    s.add_argument('--include-permanent', action='store_true',
                   help='Also remove permanent hotfixes')

    sub.add_parser('list-hotfixes', help='List stored hotfixes')

    s = sub.add_parser('set-permanent',
                       help='Toggle the permanent flag on an existing hotfix')
    s.add_argument('fix_id', help='Hotfix identifier')
    s.add_argument('permanent', type=_boolean_argument,
                   help='true|1|yes|y|on or false|0|no|n|off')

    s = sub.add_parser('allow-segment-origin',
                       help='Allow a page origin to mint segment jobs')
    s.add_argument('origin', help='Page origin (e.g. https://example.com)')

    s = sub.add_parser('revoke-segment-origin',
                       help='Remove a page origin from the '
                            'segment-job allowlist')
    s.add_argument('origin', help='Page origin to revoke')

    sub.add_parser('list-segment-origins',
                   help='List origins allowed to mint segment jobs')

    s = sub.add_parser('uploads', help='List or delete uploads')
    s.add_argument('--id', help='Filter by upload ID')
    s.add_argument('--filename', help='Specific filename (for delete)')
    s.add_argument('--delete', action='store_true',
                   help='Delete instead of list')
    return p
