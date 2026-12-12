#!/usr/bin/env python3
"""The handlers in extension/worker/tabs.js that call no chrome API."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _netcapture_harness import apis  # noqa: E402
from _repo import declared_version  # noqa: E402
from _tabs_harness import command, run_tabs  # noqa: E402

RUNTIME_RELOAD = 'runtime.reload'

# Read from background.js's source, not from the VM readout outcome['version'].
VERSION = declared_version()

# Ring entries the handler reads out of _fetchTimings, not values it echoes.
TIMINGS_2 = [
    {'url': 'https://alpha.example.com/a', 'method': 'GET',
     'status': 200, 'bodySize': 11, 'ms_total': 12.5,
     'ts': 1700000000000},
    {'url': 'https://beta.example.com/b', 'method': 'POST',
     'status': 503, 'bodySize': 0, 'ms_total': 34.0,
     'ts': 1700000001000},
]
TIMINGS_3 = TIMINGS_2 + [
    {'url': 'https://gamma.example.com/c', 'method': 'GET',
     'status': 200, 'bodySize': 7, 'ms_total': 5.5,
     'ts': 1700000002000},
]


def _posted_results(outcome):
    assert all(o == {'settled': 'resolved'}
               for o in outcome['outcomes']), outcome
    assert len(outcome['posted']) == len(outcome['outcomes']), outcome
    results = []
    for post in outcome['posted']:
        assert post['error'] is None, post
        assert post['tabId'] == 'extension', post
        results.append(post['result'])
    return results


def _result(outcome):
    results = _posted_results(outcome)
    assert len(results) == 1, outcome
    return results[0]


def test_fetch_timings_posts_the_empty_ring(tmp):
    del tmp
    outcome = run_tabs([command(type='fetch-timings')],
                       hasNativeToBase64=True)
    result = _result(outcome)
    assert result['timings'] == [], outcome
    assert result['count'] == 0, outcome
    assert result['hasNativeToBase64'] is True, outcome
    assert outcome['hasNativeToBase64'] is True, outcome


def test_fetch_timings_posts_the_populated_ring(tmp):
    del tmp
    outcome = run_tabs([command(type='fetch-timings')],
                       fetchTimings=TIMINGS_2,
                       hasNativeToBase64=False)
    result = _result(outcome)
    assert result['timings'] == TIMINGS_2, outcome
    assert result['count'] == 2, outcome
    assert result['hasNativeToBase64'] is False, outcome


def test_fetch_timings_count_agrees_with_the_timings_it_ships(tmp):
    del tmp
    outcome = run_tabs([command(type='fetch-timings')],
                       fetchTimings=TIMINGS_3)
    result = _result(outcome)
    assert result['timings'] == TIMINGS_3, outcome
    assert result['count'] == len(result['timings']) == 3, outcome


def test_fetch_timings_reset_clears_the_ring_but_ships_the_copy(tmp):
    del tmp
    outcome = run_tabs([
        command(type='fetch-timings', reset=True),
        command(type='fetch-timings'),
    ], fetchTimings=TIMINGS_2)
    reads = _posted_results(outcome)
    # The copy is taken before the clear, so the reset still ships the ring.
    assert reads[0]['timings'] == TIMINGS_2, outcome
    assert reads[0]['count'] == 2, outcome
    assert reads[1]['timings'] == [], outcome
    assert reads[1]['count'] == 0, outcome


def test_ext_reload_defers_the_reload_and_posts_the_version(tmp):
    del tmp
    # Timers are inert (runTimers unset), so the timer-borne reload never runs.
    outcome = run_tabs([command(type='ext-reload')])
    assert _result(outcome) == {
        'reloading': True, 'version': VERSION}, outcome
    assert apis(outcome, RUNTIME_RELOAD) == [], outcome


def test_ext_reload_runs_the_reload_when_the_timer_fires(tmp):
    del tmp
    outcome = run_tabs([command(type='ext-reload')], runTimers=True)
    assert _result(outcome) == {
        'reloading': True, 'version': VERSION}, outcome
    assert apis(outcome, RUNTIME_RELOAD) == [
        [RUNTIME_RELOAD, []]], outcome
    assert outcome['version'] == VERSION, outcome


def test_ext_reload_defers_the_reload_by_the_margin_that_lands_the_post(tmp):
    del tmp
    # The 500 ms lets the result POST reach the bridge before reload() kills
    # the MV3 worker. Select the timer by ranReload: boot also schedules
    # reconnect backoffs.
    outcome = run_tabs([command(type='ext-reload')], runTimers=True)
    reload_timers = [t for t in outcome['timers'] if t['ranReload']]
    assert len(reload_timers) == 1, outcome['timers']
    assert reload_timers[0]['delay'] == 500, reload_timers
