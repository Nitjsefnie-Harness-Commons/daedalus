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
RELOADED = 'https://reloaded.example.com/'
A, B, OLD = (f'https://{name}.example.com/' for name in ('a', 'b', 'old'))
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


def test_navigate_updates_the_named_tab(tmp):
    del tmp
    outcome = run_tabs([command(
        type='navigate', tabId='5', url='https://new.example.com')])
    assert apis(outcome, UPDATE) == [
        [UPDATE, [5, {'url': 'https://new.example.com'}]]], outcome
    assert _result(outcome) == {
        'tabId': 5, 'url': 'https://new.example.com'}, outcome


def test_navigate_and_reload_answer_what_became_of_the_page(tmp):
    del tmp
    begun, error = ['onBeforeNavigate'], 'onErrorOccurred'
    stopped = [error, {'error': 'net::ERR_ABORTED', 'url': OLD}]
    for navigation, answer in (
            # A redirect, and one whose start stopped an earlier page.
            ([stopped, begun, ['onCommitted', {'url': B}]],
             {'url': B}),
            ([['onReferenceFragmentUpdated', {'url': B + '#c'}]],
             {'url': B + '#c'}),
            # Another tab's page and a frame's are not this tab's.
            ([begun, ['onCommitted', {'tabId': 6}], [error, {'frameId': 3}]],
             {'pending': True}),
            ([begun, [error, {'error': 'net::ERR_FAILED',
                              'url': B}]],
             f'{B} could not be loaded: net::ERR_FAILED'),
            ([begun, stopped],
             f'{OLD} could not be loaded: net::ERR_ABORTED (the address '
             'gave no page, such as a download, or the load was stopped)')):
        outcome = run_tabs(
            [command(type='navigate', tabId=5, url=A),
             command(type='reload', tabId=5)], navigation=navigation,
            runTimers='pending' in answer)
        assert outcome['listening'] == 0, outcome
        for posted, asked in zip(outcome['posted'], (
                {'url': A}, {'bypassCache': False}), strict=True):
            if isinstance(answer, str):
                assert posted['error'] == answer, (navigation, posted)
            else:
                assert posted['result'] == {
                    'tabId': 5, **asked, **answer}, (navigation, posted)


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


def test_reload_passes_bypass_cache_true(tmp):
    del tmp
    outcome = run_tabs([command(
        type='reload', tabId=5, bypassCache=True)])
    assert apis(outcome, RELOAD) == [
        [RELOAD, [5, {'bypassCache': True}]]], outcome
    assert _result(outcome) == {
        'tabId': 5, 'bypassCache': True, 'url': RELOADED}, outcome


def test_reload_uses_the_active_tab_when_none_is_named(tmp):
    del tmp
    outcome = run_tabs([command(type='reload', bypassCache=True)])
    assert apis(outcome, RELOAD) == [
        [RELOAD, [7, {'bypassCache': True}]]], outcome
    assert _result(outcome) == {
        'tabId': 7, 'bypassCache': True, 'url': RELOADED}, outcome


def test_reload_coerces_a_string_tab_id(tmp):
    del tmp
    outcome = run_tabs([command(type='reload', tabId='5')])
    assert apis(outcome, RELOAD) == [
        [RELOAD, [5, {'bypassCache': False}]]], outcome
    assert _result(outcome) == {
        'tabId': 5, 'bypassCache': False, 'url': RELOADED}, outcome


def test_css_loads_a_discarded_tab_first_within_a_bound(tmp):
    del tmp
    for loads in (True, False):
        for kind, api in (('inject-css', INSERT), ('remove-css', REMOVE)):
            outcome = run_tabs([command(type=kind, tabId=5, css=CSS)],
                               discarded=True, loads=loads, runTimers=True)
            assert [call['api'] for call in outcome['calls']] == [
                RELOAD, api], outcome
            assert _result(outcome)['tabId'] == 5, outcome


def test_css_goes_to_the_named_or_active_tab_and_its_frames_on_demand(tmp):
    del tmp
    for kind, api, said in (
            ('inject-css', INSERT, {'injected': len(CSS)}),
            ('remove-css', REMOVE, {'note': 'Chrome does not say whether'
                                    ' injected CSS matched this text'})):
        for fields, tab, frames in (
                ({'tabId': 5, 'allFrames': True}, 5, True),
                ({'tabId': 5}, 5, False), ({}, 7, False)):
            outcome = run_tabs([command(type=kind, css=CSS, **fields)])
            assert apis(outcome, api) == [[api, [{
                'target': {'tabId': tab, 'allFrames': frames},
                'css': CSS}]]], outcome
            assert _result(outcome) == {'tabId': tab, **said}, outcome


def test_a_command_lacking_its_subject_is_refused_untouched(tmp):
    del tmp
    page = {'url': 'https://new.example.com'}
    for kind, fields, lacking in (
            ('open-tab', {}, 'Missing url'),
            ('open-tabs', {}, 'Missing urls'),
            ('open-tabs', {'urls': []}, 'Missing urls'),
            ('focus-tab', {}, 'Missing tabId'),
            ('navigate', {}, 'Missing url'),
            ('inject-css', {'tabId': 5}, 'Missing css'),
            ('remove-css', {'tabId': 5}, 'Missing css'),
            ('navigate', page, 'No active tab'),
            ('reload', {}, 'No active tab'),
            ('inject-css', {'css': CSS}, 'No active tab'),
            ('remove-css', {'css': CSS}, 'No active tab')):
        outcome = run_tabs([command(type=kind, **fields)], activeTabs=[])
        assert _error(outcome) == lacking, (kind, outcome)
        # The boot-time callback-form query is off the record.
        asked = [QUERY] if lacking == 'No active tab' else []
        assert [call['api'] for call in outcome['calls']] == asked, outcome


def test_a_refusal_of_chrome_is_the_only_answer(tmp):
    del tmp
    css = {'target': {'tabId': 5, 'allFrames': False}, 'css': CSS}
    for kind, fields, api, arguments in (
            ('open-tab', {'url': A}, CREATE,
             [{'url': A}]),
            ('focus-tab', {'tabId': 5}, UPDATE, [5, {'active': True}]),
            ('navigate', {'tabId': 5, 'url': A}, UPDATE,
             [5, {'url': A}]),
            ('reload', {'tabId': 5}, RELOAD, [5, {'bypassCache': False}]),
            ('inject-css', {'tabId': 5, 'css': CSS}, INSERT, [css]),
            ('remove-css', {'tabId': 5, 'css': CSS}, REMOVE, [css])):
        outcome = run_tabs(
            [command(type=kind, **fields)], chromeReject={api: 'planned'},
            createReject={A: 'planned'})
        # _error pins exactly one post.
        assert _error(outcome) == 'planned', (kind, outcome)
        assert [[call['api'], call['args']] for call in outcome['calls']] == [
            [api, arguments]], outcome
        assert outcome['listening'] == 0, outcome
