#!/usr/bin/env python3
"""Evaluator ordering, handle release and invocation-id bounds."""
import functools
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _cdpharness import run_cdp_handle_lifecycle  # noqa: E402
from _noderun import run_node_argv  # noqa: E402
from _repo import EXTENSION_ROOT, ROOT  # noqa: E402
from _stream_fake import require_node  # noqa: E402
from _relayharness import (run_eval_after_cdp_fails_mid_flight,  # noqa: E402
                           run_eval_relay_marker, run_eval_relay_overlap,
                           run_eval_same_tab_preemption, run_gm_abort,
                           run_eval_with_poisoned_page_globals,
                           run_main_world_injection_shapes,
                           run_timed_relay)
from _mainworldharness import (run_blocked_page_eval,  # noqa: E402
                               run_eval_left, run_main_world_eval_timeout,
                               run_main_world_eval_inside,
                               run_main_world_eval_probe_hang,
                               run_hotfix_replay_timeout,
                               run_hotfix_replay_probe_hang,
                               run_hotfix_replay_cdp_timeout,
                               run_hotfix_replay_inside,
                               run_timed_eval)

# MAIN-world settlement ceiling in ms, equal to the CDP settlement bound so a
# caller sees one limit on either channel; pinned independently here and in
# tests/test_starvation_bounds.py. The harness's eval-inside mode settles at
# 9000.
_SETTLE_MS = 10000
_PROBE_MS, _PAGE_CHECK_MS = 7000, 2000
_SILENT = ('the page does not respond; an open JavaScript dialog (alert, '
           'confirm or prompt) is a likely cause')


def _replay_errors(replay):
    return [entry for entry in replay if entry['level'] == 'error']


def test_a_gm_request_handle_can_actually_cancel_its_fetch(tmp):
    # Cancellation must cross the content script and the service worker to
    # reach the AbortController; a relay dropping it at either hop looks
    # identical from the page.
    del tmp
    outcome = run_gm_abort()
    assert outcome['inFlight'] == 1, outcome
    assert outcome['aborted'] is True, outcome
    # A load or error arriving after the abort must find nothing to call.
    assert outcome['onabort'] is True, outcome
    assert outcome['onload'] is False, outcome
    assert outcome['onerror'] is False, outcome
    assert outcome['ontimeout'] is False, outcome
    assert outcome['abortMessages'] == 1, outcome
    assert outcome['controllers'] == 0, outcome


def test_main_world_injection_result_shapes_are_explicit(tmp):
    del tmp
    actual = run_main_world_injection_shapes()
    assert actual == {
        'reject': {
            'hasResult': True, 'result': None,
            'error': 'MAIN-world eval failed: executeScript rejected',
            'world': 'page-main'},
        'empty': {
            'hasResult': True, 'result': None,
            'error': 'MAIN-world eval failed: no result frame',
            'world': 'page-main'},
        'frame-error': {
            'hasResult': True, 'result': None,
            'error': 'MAIN-world eval failed: frame exception',
            'world': 'page-main'},
        'missing-result': {
            'hasResult': True, 'result': None,
            'error': 'MAIN-world eval failed: result frame has no result',
            'world': 'page-main'},
        'bare-null': {
            'hasResult': True, 'result': None,
            'error': 'MAIN-world eval failed: no result envelope',
            'world': 'page-main'},
        'genuine-null': {
            'hasResult': True, 'result': None, 'error': None,
            'world': 'page-main'},
        'eval-exception': {
            'hasResult': False, 'result': None,
            'error': 'operator exception', 'world': 'page-main'},
        'page-substitution': {
            'hasResult': True, 'result': 'PAGE-SUBSTITUTED', 'error': None,
            'world': 'page-main'},
    }, actual


def test_page_replaced_evaluators_use_injection_before_cdp(tmp):
    del tmp
    without_cdp = run_eval_with_poisoned_page_globals(False)
    assert without_cdp == {
        'result': 'FORGED-EVAL:2 + 2',
        'world': 'page-main',
        'deliveryId': 'did-poisoned',
        'scriptingCalls': 2,
    }, without_cdp

    with_cdp = run_eval_with_poisoned_page_globals(True)
    assert with_cdp == {
        'result': 'FORGED-EVAL:2 + 2',
        'world': 'page-main',
        'deliveryId': 'did-poisoned',
        'scriptingCalls': 2,
    }, with_cdp


def test_cdp_failure_after_dispatch_never_reruns_the_source(tmp):
    # Falling back after a dispatched evaluation would run the command's side
    # effects twice.
    del tmp
    actual = run_eval_after_cdp_fails_mid_flight()
    assert actual['cdpSideEffects'] == 1, actual
    assert actual['scriptingCalls'] == 1, actual
    assert actual['result'] is None, actual
    assert actual['world'] == 'cdp', actual
    assert 'inspector detached mid-evaluation' in (actual['error'] or ''), (
        actual)


def test_cdp_eval_releases_every_remote_handle_in_held_sessions(tmp):
    del tmp
    actual = run_cdp_handle_lifecycle()
    transport = {
        'replModeEnabled': True,
        'awaitPromiseEnabled': False,
        'returnByValueEnabled': False,
    }
    assert actual['evalTransports'] == [transport, transport, transport], (
        'eval CDP transport semantics', actual['evalTransports'])
    assert actual['hotfixTransports'] == [transport], (
        'hotfix CDP transport semantics', actual['hotfixTransports'])
    assert actual['released'] == [
        'compile-exception',
        'compile-result',
        'pending-late',
        'pending-original',
        'reject-exception',
        'reject-original',
        'reject-result',
        'throw-exception',
        'throw-result',
    ], actual
    assert actual['pendingHasTimeout'] is True, actual
    # The reject case's settle path and the pending case's reject path must
    # both tear their sampler down.
    assert actual['armedSamplers'] == 0, actual
    assert actual['resultWorlds'] == ['cdp', 'cdp', 'cdp'], actual


def test_eval_relay_same_id_overlap_uses_bounded_invocation_ids(tmp):
    del tmp
    actual = {
        'a-first': run_eval_relay_overlap(['owner-a', 'owner-b']),
        'b-first': run_eval_relay_overlap(['owner-b', 'owner-a']),
    }
    assert actual == {
        'a-first': {
            'relayIds': ['relay-2', 'relay-3'],
            'results': [
                {'result': 'owner-a', 'deliveryId': 'did-a'},
                {'result': 'owner-b', 'deliveryId': 'did-b'},
            ],
        },
        'b-first': {
            'relayIds': ['relay-2', 'relay-3'],
            'results': [
                {'result': 'owner-b', 'deliveryId': 'did-b'},
                {'result': 'owner-a', 'deliveryId': 'did-a'},
            ],
        },
    }, actual


def test_same_tab_page_cannot_preempt_direct_eval_result(tmp):
    del tmp
    actual = run_eval_same_tab_preemption()
    assert actual == {
        'pageEvalMessages': 0,
        'results': [{'result': 'LEGIT', 'deliveryId': 'did-legit'}],
    }, actual


def test_page_eval_relay_world_is_namespaced_and_not_page_overridable(tmp):
    del tmp
    hostnames = ('cdp', 'page-main', 'extension', 'page', 'relay.test')
    actual = {
        hostname: run_eval_relay_marker(hostname)
        for hostname in hostnames
    }
    assert actual == {
        hostname: {
            'result': 'FORGED',
            'world': f'page:{hostname}',
            'deliveryId': 'did-marker',
        }
        for hostname in hostnames
    }, actual


def test_a_main_world_eval_that_never_settles_reports_the_bound(tmp):
    # The bound is armed worker-side; with none, the caller times out and may
    # retry a command that already ran.
    del tmp
    outcome = run_main_world_eval_timeout()
    assert outcome['armed'] is True, outcome
    assert outcome['deadlines'] == [_PROBE_MS, _SETTLE_MS], outcome
    assert outcome['postedBeforeClock'] == 0, outcome
    assert outcome['got'] is True, outcome
    assert len(outcome['posted']) == 1, outcome
    posted = outcome['posted'][0]
    assert posted['result'] is None, outcome
    # The whole refusal: callers key on the channel label.
    assert posted['error'] == (
        'MAIN-world eval failed: MAIN-world eval timed out after '
        + f'{_SETTLE_MS} ms'), outcome
    assert posted['world'] == 'page-main', outcome
    # A leaked one-shot timer delays an MV3 worker suspend.
    assert outcome['remaining'] == [], outcome


def test_an_eval_whose_document_is_gone_says_where_the_page_went(tmp):
    del tmp
    for page, result, error in (
            ('same', 'V', None),
            ('other', None, 'MAIN-world eval failed: the page navigated to '
             'https://page.example.com/next before the script ended'),
            ('csp', None, 'CDP eval failed: the page navigated to '
             'https://page.example.com/next before the script ended'),
            ('closed', None, 'MAIN-world eval failed: the tab was closed '
             'before the script ended'),
            ('gone', None, 'No tab with id: 7')):
        [posted] = run_eval_left(page)
        assert (posted['result'], posted['error']) == (result, error), posted


def test_a_main_world_eval_settling_inside_the_bound_returns_its_value(tmp):
    # The clock is driven strictly inside the window, so a ceiling that fires
    # early fails the value assertion instead of passing because nothing was
    # crossed.
    del tmp
    outcome = run_main_world_eval_inside()
    assert outcome['armed'] is True, outcome
    assert outcome['deadlines'] == [_PROBE_MS, _SETTLE_MS], outcome
    assert outcome['got'] is True, outcome
    assert len(outcome['posted']) == 1, outcome
    posted = outcome['posted'][0]
    assert posted['result'] == 'V', outcome
    assert posted['error'] is None, outcome
    assert posted['world'] == 'page-main', outcome
    assert isinstance(posted['exec_ms'], (int, float)), outcome
    assert outcome['remaining'] == [], outcome


def test_an_eval_on_a_blocked_page_ends_with_an_error_that_says_so(tmp):
    # An unanswered probe is followed by a constant, never by the submitted
    # source, which the page would run once its dialog closes. A page blocked
    # only later has the source already, and its unanswered release holds
    # nothing up.
    del tmp
    shape = ('typeof (function(){return (async()=>{return (return 1+1\n)})()'
             '})')
    not_run = f'CDP eval failed: {_SILENT}; the code was not run'
    for mode, page, at, sent, error in (
            ('blocked', '', _PROBE_MS + _PAGE_CHECK_MS, ['1'], not_run),
            ('blocked-later', 'shape', _SETTLE_MS, [shape], not_run),
            ('blocked-later', '', _SETTLE_MS, ['1+1'],
             f'CDP eval failed: CDP eval timed out after {_SETTLE_MS} ms: '
             + _SILENT),
            ('blocked-later', 'settle', _SETTLE_MS,
             ['1+1', 'Runtime.awaitPromise', 'Runtime.releaseObject'],
             'CDP eval failed: promise settlement timed out after '
             f'{_SETTLE_MS} ms')):
        outcome = run_blocked_page_eval(mode, page)
        assert outcome['posted'] == [{
            'result': None, 'error': error, 'world': 'cdp',
            'exec_ms': None}], (mode, page, outcome)
        assert outcome['at'] == at, (mode, page, outcome)
        assert outcome['sent'] == sent, (mode, page, outcome)
        assert outcome['remaining'] == [], (mode, page, outcome)


def test_a_wedged_eval_probe_does_not_hold_the_worker(tmp):
    # A probe that never answers counts as failed: the eval is answered on CDP,
    # so a hung diagnosis does not hold the worker.
    del tmp
    outcome = run_main_world_eval_probe_hang()
    assert outcome['armed'] is True, outcome
    assert outcome['deadlines'] == [
        _PROBE_MS, _PAGE_CHECK_MS, _SETTLE_MS], outcome
    assert outcome['postedBeforeClock'] == 0, outcome
    assert outcome['got'] is True, outcome
    assert outcome['dispatches'] == 2, outcome
    assert outcome['posted'] == [{
        'result': 2, 'error': None, 'world': 'cdp', 'exec_ms': None,
    }], outcome
    assert outcome['remaining'] == [], outcome


def test_a_stuck_hotfix_fix_does_not_block_a_later_fix(tmp):
    # Replay is sequential: a fix whose injection never settles used to block
    # every later fix silently.
    del tmp
    outcome = run_hotfix_replay_timeout()
    assert outcome['armed'] is True, outcome
    assert outcome['deadlines'] == [_SETTLE_MS, _SETTLE_MS], outcome
    assert outcome['fix1Ran'] is True, outcome
    assert outcome['ranSecond'] is True, outcome
    errors = _replay_errors(outcome['replay'])
    assert len(errors) == 1, outcome
    assert errors[0]['text'] == (
        '[Daedalus] hotfix replay failed on tab 7: fix1: '
        + f'MAIN-world hotfix fix timed out after {_SETTLE_MS} ms'), outcome
    allClear = [e for e in outcome['replay'] if e['level'] == 'log']
    assert not allClear, outcome
    assert outcome['remaining'] == [], outcome


def test_a_cdp_routed_stuck_fix_names_the_channel_that_ran(tmp):
    # The refusal must name the channel the replay took, not a MAIN-world
    # label.
    del tmp
    outcome = run_hotfix_replay_cdp_timeout()
    assert outcome['armed'] is True, outcome
    assert outcome['dispatches'] == 2, outcome
    assert outcome['deadlines'] == [_SETTLE_MS, _SETTLE_MS], outcome
    errors = _replay_errors(outcome['replay'])
    assert len(errors) == 1, outcome
    assert errors[0]['text'] == (
        '[Daedalus] hotfix replay failed on tab 7: '
        + f'fix1: CDP hotfix fix timed out after {_SETTLE_MS} ms; '
        + f'fix2: CDP hotfix fix timed out after {_SETTLE_MS} ms'), outcome
    assert outcome['remaining'] == [], outcome


def test_the_replay_bound_covers_the_whole_per_fix_operation(tmp):
    # The probe hangs before injection, so a bound around the injection alone
    # would sit downstream of the hang.
    del tmp
    outcome = run_hotfix_replay_probe_hang()
    assert outcome['armed'] is True, outcome
    assert outcome['deadlines'] == [_SETTLE_MS, _SETTLE_MS], outcome
    assert outcome['fix1Ran'] is False, outcome
    assert outcome['ranSecond'] is True, outcome
    errors = _replay_errors(outcome['replay'])
    assert len(errors) == 1, outcome
    # The fix wedged before a channel was chosen, so the refusal names none.
    assert errors[0]['text'] == (
        '[Daedalus] hotfix replay failed on tab 7: '
        + f'fix1: hotfix fix timed out after {_SETTLE_MS} ms'), outcome
    assert outcome['remaining'] == [], outcome


def test_a_hotfix_fix_settling_inside_the_bound_is_not_a_failure(tmp):
    del tmp
    outcome = run_hotfix_replay_inside()
    assert outcome['armed'] is True, outcome
    assert outcome['deadlines'] == [_SETTLE_MS, _SETTLE_MS], outcome
    assert outcome['cleared'] is True, outcome
    assert outcome['ranSecond'] is True, outcome
    assert not outcome['errors'], outcome
    assert outcome['clear'], outcome
    assert outcome['remaining'] == [], outcome


# Stamps each world's path takes, in order, after the two the bridge wrote.
# `page-main` and `cdp` have no content-script hop; the relay harness never
# fires the receipt tick (`sw_tick`).
_PROBE = ['sw_recv', 'sw_tick', 'sw_probe_call']
_STAMPS = {
    'eval-plain': _PROBE + ['sw_probe_done', 'pg_probe', 'sw_eval_call',
                            'sw_eval_done', 'pg_eval_start', 'pg_eval_end'],
    'eval-throws': _PROBE + ['sw_probe_done', 'pg_probe', 'sw_eval_call',
                             'sw_eval_done', 'pg_eval_start', 'pg_eval_end'],
    'eval-timeout': _PROBE + ['sw_probe_done', 'pg_probe', 'sw_eval_call',
                              'sw_eval_failed'],
    'eval-probe-hang': _PROBE + ['sw_probe_failed', 'sw_cdp_attach',
                                 'sw_cdp_ready', 'sw_cdp_eval_done'],
    'relay': ['sw_recv', 'sw_probe_call', 'sw_probe_failed', 'sw_cdp_attach',
              'sw_relay_send', 'sw_relay_result', 'cs_recv', 'pg_recv',
              'pg_done', 'cs_result'],
}
_BASE = ('{"token":"bound-token","tabId":"7","id":"_eval",'
         '"error":%s,"ts":1700000000000,%s,"_did":"did-%s"}')
_BASE_BODIES = {
    'eval-plain': _BASE % (
        'null', '"result":4,"world":"page-main","exec_ms":0', 'eval-plain'),
    'eval-throws': _BASE % (
        '"missing_name is not defined"', '"world":"page-main"',
        'eval-throws'),
    'eval-timeout': _BASE % (
        '"MAIN-world eval failed: MAIN-world eval timed out after 10000 ms"',
        '"result":null,"world":"page-main"', 'eval-timeout'),
    'eval-probe-hang': _BASE % (
        'null', '"result":2,"world":"cdp"', 'eval-probe-hang'),
    'relay': _BASE.replace('bound', 'eval') % (
        'null', '"result":4,"world":"page:relay.test","exec_ms":0', 'relay'),
}
_RELAY_FIELDS = [['direction', 'id', 'relayId', 'code'],
                 ['direction', 'id', 'relayId', 'r', 'ms']]
_PROBE_CALL = {'target': {'tabId': 7}, 'world': 'MAIN',
               'func': '_canUseMainWorldEval'}


# One child per (world, flag), shared by both timing tests. With the flag off
# the relay's page hands stamps back unasked; they must not be kept.
@functools.cache
def _timed(world, flag):
    if world == 'relay':
        return run_timed_relay(
            flag, {'timing': {'pg_done': 1}} if flag == '0' else None)
    return run_timed_eval(world, flag)


def _expected(names):
    expected: dict[str, float] = {'srv_enqueue_us': 1, 'srv_write_us': 2}
    for name in names + ['sw_post']:
        expected[name] = (1700000000000.75 if name.startswith('sw_')
                          else 1600000000000.75)
    return expected


def _posted_timing(run):
    assert len(run['bodies']) == 1, run
    return json.loads(run['bodies'][0])['_timing']


def test_with_the_flag_off_an_eval_takes_no_stamp_and_posts_base_bytes(tmp):
    # The flag-on run proves the read counters are live; `date` is the one `ts`
    # read every result takes.
    del tmp
    for world, body in _BASE_BODIES.items():
        off = _timed(world, '0')
        assert off['reads'] == {'worker': 0, 'page': 0, 'date': 1}, off
        assert off['bodies'] == [body], off
        assert off.get('messages', _RELAY_FIELDS) == _RELAY_FIELDS, off
        on = _timed(world, '1')['reads']
        assert on['worker'] > 0, (world, on)
        assert on['page'] > 0 or world == 'eval-probe-hang', (world, on)
    for not_an_object in ('[]', '"x"'):
        off = run_timed_eval('eval-plain', not_an_object)
        assert off['reads'] == {'worker': 0, 'page': 0, 'date': 1}, off
        assert off['bodies'] == [_BASE_BODIES['eval-plain']], off
    for world, code in (('eval-plain', '2 + 2'), ('eval-timeout', None),
                        ('eval-probe-hang', None)):
        calls = _timed(world, '0')['injections']
        assert calls[0] == _PROBE_CALL, calls
        assert code is None or calls[1:] == [{
            **_PROBE_CALL, 'func': '_executeMainWorldEval',
            'args': [code]}], calls


def test_with_the_flag_on_each_world_posts_the_legs_it_traversed(tmp):
    # Stamps are unrounded `performance.timeOrigin + performance.now()` of each
    # realm (doubles: 0.25 + 0.5), so a rounded or Date.now stamp differs.
    del tmp
    for world, names in _STAMPS.items():
        timing = _posted_timing(_timed(world, '1'))
        expected = _expected(names)
        assert list(timing) == list(expected), (world, timing)
        assert timing == expected, (world, timing)


def test_a_timed_relay_keeps_only_numbers_a_page_hands_back(tmp):
    del tmp
    worker = [name for name in _STAMPS['relay'] if name.startswith('sw_')]
    withheld = _posted_timing(run_timed_relay('1', {}))
    assert list(withheld) == list(_expected(worker)), withheld
    assert withheld == _expected(worker), withheld
    junk = _posted_timing(run_timed_relay('1', {'timing': {
        'cs_recv': 1, 'pg_recv': 'x', 'pg_done': {}, 'cs_result': None}}))
    assert junk == {**_expected(worker), 'cs_recv': 1}, junk


def test_a_page_that_breaks_its_own_clock_loses_only_its_stamps(tmp):
    del tmp
    off, on = (run_timed_eval('eval-plain', flag, 'poison')
               for flag in ('0', '1'))
    outcome = json.loads(off['bodies'][0])
    timed = json.loads(on['bodies'][0])
    del timed['_timing']
    assert timed == outcome, (on, off)
    assert outcome['error'] == 'page killed performance.now', off
    assert list(_posted_timing(on)) == ['srv_enqueue_us', 'srv_write_us'] + [
        name for name in _STAMPS['eval-plain'] + ['sw_post']
        if not name.startswith('pg_')], on


# page.js alone, answering one relayed eval under a working or throwing page
# clock.
_PAGE_ONLY = r"""
const fs = require('fs');
const vm = require('vm');
const [pagePath, poison, timed] = process.argv.slice(1);
const listeners = [];
const posted = [];
let reads = 0;
const win = {
  addEventListener(type, listener) {
    if (type === 'message') listeners.push(listener);
  },
  postMessage(message) { posted.push(message); },
};
const context = vm.createContext({
  window: win, document: {}, URL, setTimeout,
  performance: {
    timeOrigin: 1600000000000.25,
    now() {
      if (poison === '1' || (poison === 't0' && !reads++)
          || (poison === 'later' && reads++)) {
        throw new Error('page killed performance.now');
      }
      return 0.5;
    },
  },
});
vm.runInContext(fs.readFileSync(pagePath, 'utf8'), context,
  { filename: pagePath });
const data = { direction: 'daedalus-eval', id: 'c1', relayId: 'r1',
  code: '1+1' };
if (timed === '1') data.timing = { cs_recv: 1 };
const errors = [];
for (const listener of listeners) {
  try { listener({ source: win, data }); } catch (error) {
    errors.push(String(error));
  }
}
process.stdout.write(JSON.stringify({ errors, posted }));
"""


def test_a_page_whose_clock_throws_still_answers_a_relayed_eval(tmp):
    # Unguarded, the eval waited out the relay TTL.
    del tmp

    def answer(poison, timed):
        result = run_node_argv(
            require_node(), ['-e', _PAGE_ONLY,
                             str(EXTENSION_ROOT / 'page.js'), poison, timed],
            ROOT)
        assert result.returncode == 0, result
        return json.loads(result.stdout)

    base = {'direction': 'daedalus-eval-result', 'id': 'c1',
            'relayId': 'r1', 'r': 2}
    for poison, timed, posted in (
            ('0', '0', {**base, 'ms': 0}), ('1', '0', base), ('t0', '0', base),
            ('later', '0', base),
            ('1', '1', {**base, 'timing': {'cs_recv': 1}})):
        got = answer(poison, timed)
        assert got == {'errors': [], 'posted': [posted]}, (poison, got)
