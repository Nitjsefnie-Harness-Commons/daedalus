#!/usr/bin/env python3
"""What the service worker owes the bridge, across restarts and overlaps."""
import json
import os
import re
import shutil
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _noderun  # noqa: E402
import _overlap  # noqa: E402
from _boundary import HARNESS, run_extension_result_boundary  # noqa: E402
from _boundary_env import ENVIRONMENT  # noqa: E402
from _node_harness_fixtures import _command_line_length  # noqa: E402
from _repo import EXTENSION_ROOT, ROOT  # noqa: E402
from _worker_sources import worker_source_paths  # noqa: E402

# Windows CreateProcess caps one command line at 32,767 characters.
WINDOWS_COMMAND_LINE_LIMIT = 32767
# The harness length on main when the command-line defect was filed.
MAIN_HARNESS_CHARS = 32171


_QUERY_TIMING_PROBE = ENVIRONMENT + r"""
async function probe() {
  let called = 0;
  chrome.tabs.query({}, () => { called++; });
  const synchronous = called;
  await new Promise((resolve) => setImmediate(resolve));
  return { synchronous, afterMicrotask: called };
}
probe().then((result) => {
  process.stdout.write(JSON.stringify(result));
}).catch((error) => {
  process.stderr.write((error.stack || String(error)) + '\n');
  process.exitCode = 1;
});
"""


def test_v8_coverage_attributes_the_shipped_background_script(tmp):
    coverage = Path(tmp) / 'v8-coverage'
    coverage.mkdir()
    node = shutil.which('node')
    assert node, 'node is required to collect V8 coverage'
    background_path = EXTENSION_ROOT / 'background.js'
    # run_node_program reads the child environment at launch. `-e` would put
    # the whole harness on the command line, over the Windows limit.
    previous = os.environ.get('NODE_V8_COVERAGE')
    os.environ['NODE_V8_COVERAGE'] = str(coverage)
    try:
        result = _noderun.run_node_program(
            node, HARNESS, [str(background_path), 'capacity'], ROOT)
    finally:
        if previous is None:
            os.environ.pop('NODE_V8_COVERAGE', None)
        else:
            os.environ['NODE_V8_COVERAGE'] = previous
    assert result.returncode == 0, (
        result.returncode, result.stdout, result.stderr)
    dumps = sorted(coverage.glob('*.json'))
    assert dumps, 'Node emitted no V8 coverage dump'
    urls = []
    for dump in dumps:
        payload = json.loads(dump.read_text(encoding='utf-8'))
        urls.extend(item.get('url') for item in payload.get('result', [])
                    if item.get('url'))
    shipped_url = background_path.resolve().as_uri()
    shipped = [url for url in urls if url == shipped_url]
    assert shipped, urls


def test_the_tabs_query_callback_is_delivered_on_a_microtask(tmp):
    # Chrome delivers the callback asynchronously; a double that calls it
    # inline would hide an ordering defect in `registerAllTabs`.
    del tmp
    result = _noderun.run_node_program(
        shutil.which('node'), _QUERY_TIMING_PROBE,
        [str(EXTENSION_ROOT / 'background.js'), 'query-timing'], ROOT)
    assert result.returncode == 0, (
        result.returncode, result.stdout, result.stderr)
    observed = json.loads(result.stdout)
    assert observed == {'synchronous': 0, 'afterMicrotask': 1}, observed


def test_the_v8_control_keeps_the_harness_off_the_command_line(tmp):
    # run_node_program writes the program to a file, so the command line does
    # not grow with it. Measured on every platform.
    del tmp
    node = shutil.which('node')
    assert node, 'node is required to measure the command line'
    background = str(EXTENSION_ROOT / 'background.js')
    captured = {}

    class FakeChild:
        def wait(self, timeout=None):
            captured['wait_timeout'] = timeout
            return 0

    def capture(argv, **_options):
        captured['argv'] = argv
        return FakeChild()

    for label, size in (('main', MAIN_HARNESS_CHARS),
                        ('grown', WINDOWS_COMMAND_LINE_LIMIT * 2)):
        program = 'x' * size
        captured.clear()
        with mock.patch.object(_noderun.subprocess, 'Popen', capture):
            _noderun.run_node_program(
                node, program, [background, 'capacity'], ROOT)
        argv = captured['argv']
        assert program not in argv, (
            f'the {label} program rode the command line: {argv}')
        assert _command_line_length(argv) < WINDOWS_COMMAND_LINE_LIMIT, (
            f'the {label} command line is too long: {argv}')
        inline = [node, '-e', program, background, 'capacity']
        if size > WINDOWS_COMMAND_LINE_LIMIT:
            assert _command_line_length(inline) > WINDOWS_COMMAND_LINE_LIMIT


def test_extension_same_id_overlap_keeps_each_delivery_id(tmp):
    del tmp
    commands = [
        {'id': '_cookies', 'type': 'cookies', 'domain': 'owner-a',
         '_did': 'did-a'},
        {'id': '_cookies', 'type': 'cookies', 'domain': 'owner-b',
         '_did': 'did-b'},
    ]
    actual = {
        'a-first': _overlap.run_background_overlap(
            ROOT / 'extension' / 'background.js', commands,
            ['owner-a', 'owner-b']),
        'b-first': _overlap.run_background_overlap(
            ROOT / 'extension' / 'background.js', commands,
            ['owner-b', 'owner-a']),
    }
    expected = {
        'a-first': [
            {'id': '_cookies', 'owner': 'owner-a', 'deliveryId': 'did-a'},
            {'id': '_cookies', 'owner': 'owner-b', 'deliveryId': 'did-b'},
        ],
        'b-first': [
            {'id': '_cookies', 'owner': 'owner-b', 'deliveryId': 'did-b'},
            {'id': '_cookies', 'owner': 'owner-a', 'deliveryId': 'did-a'},
        ],
    }
    assert actual == expected, actual


def test_eval_relay_capacity_rejects_1001st_and_preserves_first(tmp):
    del tmp
    actual = run_extension_result_boundary('capacity')
    assert actual == {
        'firstId': 'existing-0',
        'sentMessages': 0,
        'results': [{
            'kind': 'result',
            'url': 'https://initial.example.com/result',
            'token': 'initial-token',
            'id': 'new-at-capacity',
            'error': 'Eval relay capacity exceeded',
        }],
    }, actual


def test_eval_relay_expiry_posts_one_timeout_at_300000_ms(tmp):
    del tmp
    actual = run_extension_result_boundary('expiry')
    assert actual == {
        'stillPending': False,
        'results': [{
            'kind': 'result',
            'url': 'https://initial.example.com/result',
            'token': 'initial-token',
            'id': 'slow-eval',
            'error': 'Eval relay timed out after 300000 ms',
        }],
    }, actual


def test_stream_timers_drive_reconnect_watchdog_and_keepalive(tmp):
    del tmp
    actual = run_extension_result_boundary('stream-timers')
    assert actual == {
        'reconnectDelays': [5000, 1000],
        'reconnectFetches': 2,
        'watchdogDelays': [5000],
        'watchdogAborted': True,
        'watchdogFetches': 1,
        'keepaliveDelay': 20000,
        'keepaliveCalls': 1,
    }, actual


def test_result_route_snapshot_covers_retries_and_side_operations(tmp):
    del tmp
    actual = run_extension_result_boundary('route')
    assert actual == {
        'requests': [
            {
                'kind': 'request',
                'url': 'https://initial.example.com/sync-tabs',
                'token': 'initial-token',
            },
            {
                'kind': 'upload',
                'url': 'https://initial.example.com/upload',
                'token': 'initial-token',
                'id': 'route-snapshot',
            },
            {
                'kind': 'result',
                'url': 'https://initial.example.com/result',
                'token': 'initial-token',
                'id': 'route-snapshot',
                'error': None,
            },
            {
                'kind': 'result',
                'url': 'https://initial.example.com/result',
                'token': 'initial-token',
                'id': 'route-snapshot',
                'error': None,
            },
            {
                'kind': 'result',
                'url': 'https://initial.example.com/result',
                'token': 'initial-token',
                'id': 'block-route-snapshot',
                'error': None,
            },
        ],
        'excludedRequestDomains': ['initial.example.com'],
    }, actual


def test_a_targeted_screenshot_captures_the_tab_it_names(tmp):
    # captureVisibleTab captures the active tab of the WINDOW, so naming a tab
    # must activate it.
    del tmp
    actual = run_extension_result_boundary('screenshot-target')
    assert actual['captured'] == 'captured:8', actual
    assert actual['posted'] == [
        {'tabUrl': 'about:blank#target', 'error': None}], actual
    # The window is restored afterwards.
    assert actual['activeAfter'] == 7, actual
    assert actual['activations'] == [8, 7], actual


def test_rejected_screenshot_upload_is_reported_as_an_error(tmp):
    del tmp
    actual = run_extension_result_boundary('screenshot-reject')
    assert actual == {
        'uploads': 1,
        'posted': [{
            'result': None,
            'error': 'Screenshot upload failed: invalid path component',
        }],
    }, actual


def test_failed_net_capture_setup_leaves_no_capture_and_no_attachment(tmp):
    del tmp
    actual = run_extension_result_boundary('net-capture')
    assert actual == {
        'outcomes': [
            {
                'step': 'attach-fails',
                'result': None,
                'error': 'Another debugger is already attached',
            },
            {
                'step': 'enable-fails',
                'result': None,
                'error': 'Network.enable failed',
            },
            {
                'step': 'succeeds',
                'result': {'capturing': True, 'tabId': 7},
                'error': None,
            },
            {
                'step': 'after-detach',
                'result': {'capturing': True, 'tabId': 7},
                'error': None,
            },
        ],
        # One attach per call — a failed setup never answers `already: true`.
        'attachCalls': 4,
        # Only the enable failure had an attachment to give back.
        'detachCalls': 1,
    }, actual


def test_cdp_and_net_capture_share_one_attachment_per_tab(tmp):
    # Each ordering runs on its own tab so it starts from a clean attachment.
    del tmp
    actual = run_extension_result_boundary('net-capture-ownership')
    held = {'cdpSession': False, 'netCapture': False}
    assert actual == {
        # Tab 7
        'capture': {
            'result': {'capturing': True, 'tabId': 7}, 'error': None,
            'calls': {'attachCalls': 1, 'detachCalls': 0},
            'attached': True,
            'state': {'cdpSession': False, 'netCapture': True},
        },
        'cdpOverCapture': {
            'result': {}, 'error': None,
            'calls': {'attachCalls': 1, 'detachCalls': 0},
            'attached': True,
            'state': {'cdpSession': False, 'netCapture': True},
        },
        # Nothing else holds the attachment, so this stop releases it.
        'stopCapture': {
            'result': {'stopped': True, 'tabId': 7, 'count': 0,
                       'dropped': 0, 'requests': []},
            'error': None,
            'calls': {'attachCalls': 1, 'detachCalls': 1},
            'attached': False,
            'state': held,
        },
        # Tab 8
        'keepSession': {
            'result': {}, 'error': None,
            'calls': {'attachCalls': 2, 'detachCalls': 1},
            'attached': True,
            'state': {'cdpSession': True, 'netCapture': False},
        },
        'transientOverKept': {
            'result': {}, 'error': None,
            'calls': {'attachCalls': 2, 'detachCalls': 1},
            'attached': True,
            'state': {'cdpSession': True, 'netCapture': False},
        },
        'captureOverKept': {
            'result': {'capturing': True, 'tabId': 8}, 'error': None,
            'calls': {'attachCalls': 2, 'detachCalls': 1},
            'attached': True,
            'state': {'cdpSession': True, 'netCapture': True},
        },
        'stopOverKept': {
            'result': {'stopped': True, 'tabId': 8, 'count': 0,
                       'dropped': 0, 'requests': []},
            'error': None,
            'calls': {'attachCalls': 2, 'detachCalls': 1},
            'attached': True,
            'state': {'cdpSession': True, 'netCapture': False},
        },
        # Tab 9: a different tab attaches while tab 8's kept session is held.
        'captureTab9': {
            'result': {'capturing': True, 'tabId': 9}, 'error': None,
            'calls': {'attachCalls': 3, 'detachCalls': 1},
            'attached': True,
            'state': {'cdpSession': False, 'netCapture': True},
        },
        # The keep-session record survives reuse of the capture's attachment.
        'keepSessionOverCapture': {
            'result': {}, 'error': None,
            'calls': {'attachCalls': 3, 'detachCalls': 1},
            'attached': True,
            'state': {'cdpSession': True, 'netCapture': True},
        },
        # That record survived, so the stop leaves the kept session standing.
        'stopCaptureOverKept': {
            'result': {'stopped': True, 'tabId': 9, 'count': 0,
                       'dropped': 0, 'requests': []},
            'error': None,
            'calls': {'attachCalls': 3, 'detachCalls': 1},
            'attached': True,
            'state': {'cdpSession': True, 'netCapture': False},
        },
    }, actual


def test_concurrent_hotfix_stores_both_survive(tmp):
    del tmp
    actual = run_extension_result_boundary('hotfix-race')
    assert actual == {
        'posted': [
            {
                'result': {'stored': 'fix-a', 'total': 1, 'permanent': False,
                           'match': None},
                'error': None,
            },
            {
                'result': {'stored': 'fix-b', 'total': 2, 'permanent': False,
                           'match': None},
                'error': None,
            },
        ],
        'storedIds': ['fix-a', 'fix-b'],
    }, actual


def test_a_delivery_id_is_spent_once_across_worker_restarts(tmp):
    # The bridge redelivers a command whose socket write succeeded but whose
    # unlink did not, so the spent-id ledger must outlive an MV3 restart.
    del tmp
    actual = run_extension_result_boundary('dedup-restart')
    assert actual['created'] == 1, actual
    assert actual['posted'].count('did-dedup-1') == 1, actual


def test_cookie_answers_say_what_happened_to_the_cookies(tmp):
    # Chrome lists and removes a partitioned (CHIPS) cookie only when
    # `partitionKey` is passed; the removed count follows actual removals.
    del tmp
    actual = run_extension_result_boundary('clear-partitioned')
    assert actual == {
        'listed': ['ordinary', 'kept', 'chips'], 'remaining': ['kept'],
        'partitions': [
            {'topLevelSite': 'http://example.test'}, None, None, None],
        'answers': [
            ('clear-cookies needs a domain or a url, or all to remove every'
             ' cookie of the browser'),
            {'deleted': True}, 'No cookie "nosuch" at http://example.test/',
            {'url': 'http://example.test/', 'name': 'chips', 'removed': 1},
            'Chrome did not remove 1 of 1 cookies',
            {'removed': 1, 'failed': ['kept']}]}, actual


def test_a_block_rule_covers_every_request_of_its_tabs_until_removed(tmp):
    # An id of 0 must not fall through to the branch that removes every rule.
    del tmp
    every = {'resourceTypes': ['main_frame', 'image'],
             'excludedRequestDomains': ['initial.example.com']}
    block = {'priority': 1, 'action': {'type': 'block'}}
    assert run_extension_result_boundary('block-rules') == {
        'rules': [{'id': 9002, **block, 'condition': {
            'urlFilter': 'b', 'tabIds': [7], **every}}],
        'posted': [
            {'ruleId': 9001, 'pattern': 'a', 'tabIds': 'all'},
            {'ruleId': 9002, 'pattern': 'b', 'tabIds': [7]},
            'No tab with id: 999.',
            'ruleId must be a positive integer',
            'No block rule with id 12345',
            {'removed': [9001]}]}


def test_block_rule_ids_survive_a_worker_restart(tmp):
    # Session rules outlive the worker, so ids must not restart at the base.
    del tmp
    actual = run_extension_result_boundary('block-rule-restart')
    assert actual == {
        'posted': [
            {'ruleId': 9001, 'error': None},
            {'ruleId': 9002, 'error': None},
            {'ruleId': 9003, 'error': None},
            {'ruleId': 9004, 'error': None},
        ],
        'installedIds': [9001, 9002, 9003, 9004],
    }, actual


def test_the_gm_fetch_relay_bounds_the_response_while_it_reads(tmp):
    # The shim is injected into every matching page, so any site can invoke
    # this relay. The size is counted while reading: a check after
    # `arrayBuffer()` learns it only once the worker holds every byte.
    del tmp
    actual = run_extension_result_boundary('fetch-bound')
    steps = {step['name']: step for step in actual['steps']}
    assert len(steps) == 4, actual

    mib = 1024 * 1024
    # Exactly the default is allowed: the limit is a ceiling, not a threshold.
    at_default = steps['at the default']
    assert at_default['error'] is None, at_default
    assert at_default['dataLength'] == 8 * mib, at_default
    assert at_default['cancelled'] is False, at_default

    over = steps['over the default']
    assert over['tooLarge'] is True, over
    assert '8388608' in (over['error'] or ''), over
    assert over['dataLength'] is None, over
    # The read stops at the chunk that crossed the limit and cancels the body.
    assert over['chunksRead'] == 9, over
    assert over['cancelled'] is True, over

    raised = steps['raised by opt-in']
    assert raised['error'] is None, raised
    assert raised['dataLength'] == 12 * mib, raised

    # The binary path base64s: sendMessage is JSON-serialized and an
    # ArrayBuffer does not survive it.
    binary = steps['binary under the default']
    assert binary['error'] is None, binary
    assert binary['dataLength'] > mib, binary

    assert actual['limits'] == {
        # Anything that is not a usable positive number means "no preference".
        'omitted': 8 * mib,
        'zero': 8 * mib,
        'negative': 8 * mib,
        'text': 8 * mib,
        # A caller may ask for less, including the floor of a fraction.
        'fractional': 1,
        'below the default': 1024,
        'above the ceiling': 64 * mib,
    }, actual['limits']

    # The ring records the refusal as its own outcome and raw byte counts.
    assert [entry['error'] for entry in actual['timings']] == [
        None, 'too-large', None, None], actual['timings']
    assert [entry['bodySize'] for entry in actual['timings']] == [
        8 * mib, None, 12 * mib, mib], actual['timings']


def test_the_relay_ceiling_is_declared_once_and_bounds_the_default(tmp):
    del tmp
    source = '\n'.join(
        path.read_text(encoding='utf-8') for path in worker_source_paths())
    found = dict(re.findall(
        r'const (GM_FETCH_MAX_RESPONSE|GM_FETCH_RESPONSE_CEILING) = '
        r'([0-9 *]+);', source))
    assert set(found) == {'GM_FETCH_MAX_RESPONSE',
                          'GM_FETCH_RESPONSE_CEILING'}, found
    values = {}
    for name, expression in found.items():
        product = 1
        for factor in expression.split('*'):
            product *= int(factor.strip())
        values[name] = product
    assert values['GM_FETCH_MAX_RESPONSE'] > 0, values
    assert (values['GM_FETCH_RESPONSE_CEILING']
            >= values['GM_FETCH_MAX_RESPONSE']), values
