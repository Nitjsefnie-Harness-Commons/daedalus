#!/usr/bin/env python3
"""The chrome-calling handlers in extension/worker/tabs.js."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _netcapture_harness import apis  # noqa: E402
from _tabs_harness import command, run_tabs  # noqa: E402

CSS = 'body{color:red}'

CREATE = 'tabs.create'
QUERY = 'tabs.query'
UPDATE = 'tabs.update'
RELOAD = 'tabs.reload'
WINDOW = 'windows.update'
INSERT = 'scripting.insertCSS'
REMOVE = 'scripting.removeCSS'


def _posted(outcome):
    assert outcome['outcomes'] == [{'settled': 'resolved'}], outcome
    assert len(outcome['posted']) == 1, outcome
    return outcome['posted'][0]


def _result(outcome):
    posted = _posted(outcome)
    assert posted['error'] is None, posted
    assert posted['tabId'] == 'extension', posted
    return posted['result']


def _error(outcome):
    posted = _posted(outcome)
    assert posted['result'] is None, posted
    assert posted['tabId'] == 'extension', posted
    return posted['error']


def _timed_result(outcome):
    result = _result(outcome)
    value = result.pop('create_ms')
    # type() is deliberate: isinstance(True, int) is also True.
    # pylint: disable=unidiomatic-typecheck
    assert type(value) is int and value >= 0, result
    return result


def test_open_tab_creates_the_url_and_posts_the_new_tab(tmp):
    del tmp
    outcome = run_tabs([
        command(type='open-tab', url='https://a.example.com')])
    assert apis(outcome, CREATE) == [
        [CREATE, [{'url': 'https://a.example.com'}]]], outcome
    assert _timed_result(outcome) == {
        'tabId': 100,
        'url': 'https://a.example.com#resolved',
        'windowId': 1,
    }, outcome


def test_open_tab_carries_active_pinned_and_window_options(tmp):
    del tmp
    outcome = run_tabs([command(
        type='open-tab', url='https://a.example.com', active=False,
        pinned=True, windowId='7')])
    assert apis(outcome, CREATE) == [[CREATE, [{
        'url': 'https://a.example.com',
        'active': False,
        'pinned': True,
        'windowId': 7,
    }]]], outcome
    assert _timed_result(outcome) == {
        'tabId': 100,
        'url': 'https://a.example.com#resolved',
        'windowId': 1,
    }, outcome


def test_open_tab_create_rejection_posts_the_message(tmp):
    del tmp
    outcome = run_tabs(
        [command(type='open-tab', url='https://a.example.com')],
        createReject={'https://a.example.com': 'planned create rejection'})
    assert _error(outcome) == 'planned create rejection', outcome


def test_open_tab_missing_url_is_refused_without_creating(tmp):
    del tmp
    outcome = run_tabs([command(type='open-tab')])
    assert _error(outcome) == 'Missing url', outcome
    assert apis(outcome, CREATE) == [], outcome


def test_open_tabs_creates_every_url_in_order(tmp):
    del tmp
    outcome = run_tabs([command(
        type='open-tabs',
        urls=['https://a.example.com', 'https://b.example.com'])])
    assert apis(outcome, CREATE) == [
        [CREATE, [{'url': 'https://a.example.com'}]],
        [CREATE, [{'url': 'https://b.example.com'}]],
    ], outcome
    assert _timed_result(outcome) == {
        'opened': [
            {'tabId': 100, 'url': 'https://a.example.com#resolved',
             'windowId': 1},
            {'tabId': 101, 'url': 'https://b.example.com#resolved',
             'windowId': 1},
        ],
        'errors': [],
    }, outcome


def test_open_tabs_carries_options_into_every_create(tmp):
    del tmp
    outcome = run_tabs([command(
        type='open-tabs',
        urls=['https://a.example.com', 'https://b.example.com'],
        active=False, pinned=True, windowId='7')])
    opts = {'active': False, 'pinned': True, 'windowId': 7}
    assert apis(outcome, CREATE) == [
        [CREATE, [dict(opts, url='https://a.example.com')]],
        [CREATE, [dict(opts, url='https://b.example.com')]],
    ], outcome
    assert _timed_result(outcome) == {
        'opened': [
            {'tabId': 100, 'url': 'https://a.example.com#resolved',
             'windowId': 1},
            {'tabId': 101, 'url': 'https://b.example.com#resolved',
             'windowId': 1},
        ],
        'errors': [],
    }, outcome


def test_open_tabs_partial_rejection_carries_the_reason(tmp):
    del tmp
    outcome = run_tabs(
        [command(type='open-tabs', urls=['https://a.example.com',
                                         'https://b.example.com'])],
        createReject={'https://b.example.com': 'cannot open b'})
    assert _timed_result(outcome) == {
        'opened': [
            {'tabId': 100, 'url': 'https://a.example.com#resolved',
             'windowId': 1},
        ],
        'errors': [{'url': 'https://b.example.com',
                    'error': 'cannot open b'}],
    }, outcome


def test_open_tabs_non_error_rejection_is_stringified(tmp):
    del tmp
    outcome = run_tabs(
        [command(type='open-tabs', urls=['https://a.example.com',
                                         'https://b.example.com'])],
        createReject={'https://b.example.com': 42})
    assert _timed_result(outcome) == {
        'opened': [
            {'tabId': 100, 'url': 'https://a.example.com#resolved',
             'windowId': 1},
        ],
        'errors': [{'url': 'https://b.example.com', 'error': '42'}],
    }, outcome


def test_open_tabs_missing_urls_is_refused_without_creating(tmp):
    del tmp
    outcome = run_tabs([command(type='open-tabs')])
    assert _error(outcome) == 'Missing urls', outcome
    assert apis(outcome, CREATE) == [], outcome


def test_open_tabs_empty_urls_is_refused_without_creating(tmp):
    del tmp
    outcome = run_tabs([command(type='open-tabs', urls=[])])
    assert _error(outcome) == 'Missing urls', outcome
    assert apis(outcome, CREATE) == [], outcome


def test_an_address_without_a_scheme_is_refused_before_any_tab_changes(tmp):
    del tmp
    good = 'https://a.example.com'
    for bad in ('example.com/start', 'localhost:3000', '/start', '//a.b'):
        for fields in ({'type': 'open-tab', 'url': bad},
                       {'type': 'open-tabs', 'urls': [good, bad]},
                       {'type': 'navigate', 'tabId': 7, 'url': bad}):
            outcome = run_tabs([command(**fields)])
            assert _error(outcome) == (
                f'The address "{bad}" has no scheme such as https:')
            assert apis(outcome, CREATE, UPDATE) == [], outcome
    pages = ['about:blank', 'chrome://version', 'data:text/html,1',
             'HTTP://a.example.com:80']
    outcome = run_tabs([command(type='open-tabs', urls=pages)])
    assert [made[1][0]['url'] for made in apis(outcome, CREATE)] == pages


def test_open_tabs_outer_catch_posts_the_create_failure(tmp):
    del tmp
    # A synchronous create rejection aborts the map() before allSettled sees
    # it, so the outer catch posts the message; createReject lands in errors[].
    outcome = run_tabs(
        [command(type='open-tabs',
                 urls=['https://a.example.com', 'https://b.example.com'])],
        createSyncReject={'https://a.example.com': 'planned sync failure'})
    assert _error(outcome) == 'planned sync failure', outcome
    # The map aborted on the first url.
    assert apis(outcome, CREATE) == [
        [CREATE, [{'url': 'https://a.example.com'}]]], outcome


def test_focus_tab_activates_the_tab_then_focuses_the_window(tmp):
    del tmp
    outcome = run_tabs([command(type='focus-tab', tabId=5)])
    assert apis(outcome, UPDATE, WINDOW) == [
        [UPDATE, [5, {'active': True}]],
        [WINDOW, [4, {'focused': True}]],
    ], outcome
    assert _result(outcome) == {'tabId': 5, 'windowId': 4}, outcome


def test_focus_tab_missing_tab_id_is_refused_without_updating(tmp):
    del tmp
    outcome = run_tabs([command(type='focus-tab')])
    assert _error(outcome) == 'Missing tabId', outcome
    assert apis(outcome, UPDATE, WINDOW) == [], outcome


def test_focus_tab_update_rejection_posts_the_message(tmp):
    del tmp
    outcome = run_tabs([command(type='focus-tab', tabId=5)],
                       chromeReject={'tabs.update': 'planned update failure'})
    assert _error(outcome) == 'planned update failure', outcome
    assert apis(outcome, UPDATE, WINDOW) == [
        [UPDATE, [5, {'active': True}]]], outcome


def test_navigate_updates_the_named_tab(tmp):
    del tmp
    outcome = run_tabs([command(
        type='navigate', tabId='5', url='https://new.example.com')])
    assert apis(outcome, UPDATE) == [
        [UPDATE, [5, {'url': 'https://new.example.com'}]]], outcome
    assert _result(outcome) == {
        'tabId': 5, 'url': 'https://new.example.com'}, outcome


def test_navigate_says_when_the_old_page_is_still_there(tmp):
    del tmp
    outcome = run_tabs([command(type='navigate', tabId=5,
                                url='https://new.example.com')],
                       loads=False, runTimers=True)
    assert _result(outcome) == {
        'tabId': 5, 'url': 'https://new.example.com', 'pending': True}, outcome


def test_navigate_resolves_the_active_tab_when_none_is_named(tmp):
    del tmp
    outcome = run_tabs([command(
        type='navigate', url='https://new.example.com')])
    assert apis(outcome, QUERY) == [
        [QUERY, [{'active': True, 'currentWindow': True}]]], outcome
    assert apis(outcome, UPDATE) == [
        [UPDATE, [7, {'url': 'https://new.example.com'}]]], outcome
    assert _result(outcome) == {
        'tabId': 7, 'url': 'https://new.example.com'}, outcome


def test_navigate_no_active_tab_is_refused_without_updating(tmp):
    del tmp
    outcome = run_tabs(
        [command(type='navigate', url='https://new.example.com')],
        activeTabs=[])
    assert _error(outcome) == 'No active tab', outcome
    assert apis(outcome, UPDATE) == [], outcome


def test_navigate_missing_url_is_refused_before_any_handler_query(tmp):
    del tmp
    # The boot-time callback-form query is off the record.
    outcome = run_tabs([command(type='navigate')])
    assert _error(outcome) == 'Missing url', outcome
    assert apis(outcome, QUERY, UPDATE) == [], outcome


def test_navigate_update_rejection_posts_the_message(tmp):
    del tmp
    outcome = run_tabs([command(type='navigate', tabId=5,
                                url='https://new.example.com')],
                       chromeReject={'tabs.update': 'planned update failure'})
    assert _error(outcome) == 'planned update failure', outcome
    assert apis(outcome, UPDATE) == [
        [UPDATE, [5, {'url': 'https://new.example.com'}]]], outcome


def test_reload_passes_bypass_cache_true(tmp):
    del tmp
    outcome = run_tabs([command(
        type='reload', tabId=5, bypassCache=True)])
    assert apis(outcome, RELOAD) == [
        [RELOAD, [5, {'bypassCache': True}]]], outcome
    assert _result(outcome) == {
        'tabId': 5, 'bypassCache': True}, outcome


def test_reload_defaults_bypass_cache_to_false(tmp):
    del tmp
    outcome = run_tabs([command(type='reload', tabId=5)])
    assert apis(outcome, RELOAD) == [
        [RELOAD, [5, {'bypassCache': False}]]], outcome
    assert _result(outcome) == {
        'tabId': 5, 'bypassCache': False}, outcome


def test_reload_uses_the_active_tab_when_none_is_named(tmp):
    del tmp
    outcome = run_tabs([command(type='reload', bypassCache=True)])
    assert apis(outcome, RELOAD) == [
        [RELOAD, [7, {'bypassCache': True}]]], outcome
    assert _result(outcome) == {
        'tabId': 7, 'bypassCache': True}, outcome


def test_reload_no_active_tab_is_refused_without_reloading(tmp):
    del tmp
    outcome = run_tabs([command(type='reload')], activeTabs=[])
    assert _error(outcome) == 'No active tab', outcome
    assert apis(outcome, RELOAD) == [], outcome


def test_reload_coerces_a_string_tab_id(tmp):
    del tmp
    outcome = run_tabs([command(type='reload', tabId='5')])
    assert apis(outcome, RELOAD) == [
        [RELOAD, [5, {'bypassCache': False}]]], outcome
    assert _result(outcome) == {
        'tabId': 5, 'bypassCache': False}, outcome


def test_reload_rejection_posts_the_message(tmp):
    del tmp
    outcome = run_tabs([command(type='reload', tabId=5)],
                       chromeReject={'tabs.reload': 'planned reload failure'})
    assert _error(outcome) == 'planned reload failure', outcome
    assert apis(outcome, RELOAD) == [
        [RELOAD, [5, {'bypassCache': False}]]], outcome


def test_inject_css_reports_the_length_and_carries_all_frames(tmp):
    del tmp
    outcome = run_tabs([command(
        type='inject-css', tabId=5, css=CSS, allFrames=True)])
    assert apis(outcome, INSERT) == [[INSERT, [{
        'target': {'tabId': 5, 'allFrames': True},
        'css': CSS,
    }]]], outcome
    assert _result(outcome) == {
        'tabId': 5, 'injected': len(CSS)}, outcome


def test_inject_css_loads_a_discarded_tab_first_within_a_bound(tmp):
    del tmp
    for loads in (True, False):
        outcome = run_tabs([command(type='inject-css', tabId=5, css=CSS)],
                           discarded=True, loads=loads, runTimers=True)
        assert [call['api'] for call in outcome['calls']] == [
            RELOAD, INSERT], outcome
        assert _result(outcome)['injected'] == len(CSS), outcome


def test_inject_css_defaults_all_frames_to_false(tmp):
    del tmp
    outcome = run_tabs([command(
        type='inject-css', tabId=5, css=CSS)])
    assert apis(outcome, INSERT) == [[INSERT, [{
        'target': {'tabId': 5, 'allFrames': False},
        'css': CSS,
    }]]], outcome
    assert _result(outcome) == {
        'tabId': 5, 'injected': len(CSS)}, outcome


def test_inject_css_resolves_the_active_tab_when_none_is_named(tmp):
    del tmp
    outcome = run_tabs([command(type='inject-css', css=CSS)])
    assert apis(outcome, INSERT) == [[INSERT, [{
        'target': {'tabId': 7, 'allFrames': False},
        'css': CSS,
    }]]], outcome
    assert _result(outcome) == {'tabId': 7, 'injected': len(CSS)}, outcome


def test_inject_css_missing_css_is_refused_without_inserting(tmp):
    del tmp
    outcome = run_tabs([command(type='inject-css', tabId=5)])
    assert _error(outcome) == 'Missing css', outcome
    assert apis(outcome, INSERT) == [], outcome


def test_inject_css_no_active_tab_is_refused_without_inserting(tmp):
    del tmp
    outcome = run_tabs(
        [command(type='inject-css', css=CSS)], activeTabs=[])
    assert _error(outcome) == 'No active tab', outcome
    assert apis(outcome, INSERT) == [], outcome


def test_inject_css_insert_rejection_posts_only_the_error(tmp):
    del tmp
    # _error pins exactly one post, so posting success before the insert fails.
    outcome = run_tabs([command(type='inject-css', tabId=5, css=CSS)],
                       chromeReject={
                           'scripting.insertCSS': 'planned insert failure'})
    assert _error(outcome) == 'planned insert failure', outcome
    assert apis(outcome, INSERT) == [[INSERT, [{
        'target': {'tabId': 5, 'allFrames': False},
        'css': CSS,
    }]]], outcome


def test_remove_css_reports_the_length_and_carries_all_frames(tmp):
    del tmp
    outcome = run_tabs([command(
        type='remove-css', tabId=5, css=CSS, allFrames=True)])
    assert apis(outcome, REMOVE) == [[REMOVE, [{
        'target': {'tabId': 5, 'allFrames': True},
        'css': CSS,
    }]]], outcome
    assert _result(outcome) == {
        'tabId': 5, 'removed': len(CSS)}, outcome


def test_remove_css_defaults_all_frames_to_false(tmp):
    del tmp
    outcome = run_tabs([command(
        type='remove-css', tabId=5, css=CSS)])
    assert apis(outcome, REMOVE) == [[REMOVE, [{
        'target': {'tabId': 5, 'allFrames': False},
        'css': CSS,
    }]]], outcome
    assert _result(outcome) == {
        'tabId': 5, 'removed': len(CSS)}, outcome


def test_remove_css_resolves_the_active_tab_when_none_is_named(tmp):
    del tmp
    outcome = run_tabs([command(type='remove-css', css=CSS)])
    assert apis(outcome, REMOVE) == [[REMOVE, [{
        'target': {'tabId': 7, 'allFrames': False},
        'css': CSS,
    }]]], outcome
    assert _result(outcome) == {'tabId': 7, 'removed': len(CSS)}, outcome


def test_remove_css_missing_css_is_refused_without_removing(tmp):
    del tmp
    outcome = run_tabs([command(type='remove-css', tabId=5)])
    assert _error(outcome) == 'Missing css', outcome
    assert apis(outcome, REMOVE) == [], outcome


def test_remove_css_no_active_tab_is_refused_without_removing(tmp):
    del tmp
    outcome = run_tabs(
        [command(type='remove-css', css=CSS)], activeTabs=[])
    assert _error(outcome) == 'No active tab', outcome
    assert apis(outcome, REMOVE) == [], outcome


def test_remove_css_removal_rejection_posts_the_message(tmp):
    del tmp
    outcome = run_tabs([command(type='remove-css', tabId=5, css=CSS)],
                       chromeReject={
                           'scripting.removeCSS': 'planned removal failure'})
    assert _error(outcome) == 'planned removal failure', outcome
    assert apis(outcome, REMOVE) == [[REMOVE, [{
        'target': {'tabId': 5, 'allFrames': False},
        'css': CSS,
    }]]], outcome
