#!/usr/bin/env python3
"""Hotfix delivery binds to the requesting document and honours the stored site
scope; each control reads which document received which fix."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _hotfixharness import run_hotfix_case  # noqa: E402
from _hotfix_outcome import _delivered, _errors  # noqa: E402

SITE = 'https://shop.example.com/cart'
ELSEWHERE = 'https://other.example.com/page'
SCOPE = '*://shop.example.com/*'
LOCAL_PAGE = 'file:///Users/op/page.html'
FILE_SCOPE = 'file:///*'
# The fix announces itself to the document that received it, so `delivered`
# shows which document got it.
FIX = "daedalusHits.push('fix1')"


def _logs(outcome):
    return [entry['text'] for entry in outcome['replay']
            if entry['level'] == 'log']


def test_a_fix_reaches_the_document_that_asked_and_only_that_one(tmp):
    # C1: a prerendered document asks for replay while another is on screen;
    # only the document the request carried tells them apart, not the tab id.
    outcome = run_hotfix_case({
        'documents': [SITE, 'https://shop.example.com/home'],
        'current': 1,
        'asker': 0,
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    # The on-screen document has a live recorder that recorded nothing, so the
    # empty array is a fact, not a broken oracle.
    assert outcome['documentUrls'] == {
        'doc-1': SITE, 'doc-2': 'https://shop.example.com/home'}, outcome
    assert outcome['delivered'].get('doc-2') == [], outcome
    assert _delivered(outcome) == {'doc-1': ['fix1']}, outcome
    # Both browser calls name the requesting document, which is not the one on
    # screen.
    assert outcome['current'] == 'doc-2', outcome
    assert outcome['injections'] == [
        {'documentId': 'doc-1', 'world': 'MAIN', 'probe': True},
        {'documentId': 'doc-1', 'world': 'MAIN', 'probe': False},
    ], outcome
    assert not _errors(outcome), outcome


def test_a_fix_does_not_reach_the_document_that_replaced_the_asker(tmp):
    # C2: a tab-bound target would deliver to the document that replaced the
    # asker.
    outcome = run_hotfix_case({
        'documents': [SITE],
        'current': 0,
        'asker': 0,
        'navigateAt': 'first-script-call',
        'navigateTo': 'https://shop.example.com/next',
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    # The new document has a live recorder, so a tab-bound delivery would show
    # here.
    assert outcome['documentUrls'].get('doc-2') == (
        'https://shop.example.com/next'), outcome
    assert outcome['delivered'].get('doc-2') == [], outcome
    assert _delivered(outcome) == {}, outcome
    assert len(_errors(outcome)) == 1, outcome
    assert 'fix1' in _errors(outcome)[0], outcome


def test_a_navigation_between_the_probe_and_the_injection_also_refuses(tmp):
    # C2 at the probe-to-injection gap: binding only the probe would still
    # deliver.
    outcome = run_hotfix_case({
        'documents': [SITE],
        'current': 0,
        'asker': 0,
        'navigateAt': 'after-probe',
        'navigateTo': 'https://shop.example.com/next',
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    assert _delivered(outcome) == {}, outcome
    assert len(_errors(outcome)) == 1, outcome
    assert 'fix1' in _errors(outcome)[0], outcome


def test_a_refused_probe_does_not_fall_through_to_the_cdp_channel(tmp):
    # The CDP channel is tab-bound, so falling through to it after a refused
    # probe is the delivery this boundary stops.
    outcome = run_hotfix_case({
        'documents': [SITE],
        'current': 0,
        'asker': 0,
        'probe': 'throw',
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    assert _delivered(outcome) == {}, outcome
    assert outcome['submitted'] == [], outcome
    assert len(_errors(outcome)) == 1, outcome
    assert 'fix1' in _errors(outcome)[0], outcome


def test_a_fix_scoped_to_a_site_does_not_run_on_another_site(tmp):
    # C3
    del tmp
    outcome = run_hotfix_case({
        'documents': [ELSEWHERE],
        'current': 0,
        'asker': 0,
        'fixes': [{'id': 'fix1', 'code': FIX, 'match': SCOPE}],
    })
    assert outcome['delivered'].get('doc-1') == [], outcome
    assert _delivered(outcome) == {}, outcome
    # The replayed count and the skip are separate lines.
    assert len(_logs(outcome)) == 2, outcome
    assert _logs(outcome)[0] == (
        '[Daedalus] replayed 0 hotfix(es) on tab 7'), outcome
    assert 'skipped 1 hotfix(es) by site scope' in _logs(outcome)[1], outcome
    assert SCOPE in _logs(outcome)[1], outcome
    assert 'fix1' in _logs(outcome)[1], outcome


def test_a_fix_scoped_to_a_site_does_run_on_that_site(tmp):
    # C4: anti-vacuity half of C3, which a scope filter matching nothing would
    # satisfy.
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE],
        'current': 0,
        'asker': 0,
        'fixes': [{'id': 'fix1', 'code': FIX, 'match': SCOPE}],
    })
    assert _delivered(outcome) == {'doc-1': ['fix1']}, outcome
    assert not _errors(outcome), outcome


def test_a_scope_that_does_not_parse_is_refused_at_store_time(tmp):
    # C5: the acceptance half stops the refusal being satisfied by refusing
    # every scope.
    outcome = run_hotfix_case({
        'documents': [SITE],
        'ask': False,
        'store': [
            {'id': 'store-bad', 'fixId': 'bad', 'code': FIX,
             'match': 'ht!tp:/nonsense'},
            {'id': 'store-good', 'fixId': 'good', 'code': FIX,
             'match': SCOPE},
        ],
    })
    by_id = {row['id']: row for row in outcome['posted']}
    assert by_id['store-bad']['error'], outcome
    assert by_id['store-bad']['result'] is None, outcome
    assert by_id['store-good']['error'] is None, outcome
    assert by_id['store-good']['result'] == {
        'stored': 'good', 'total': 1, 'permanent': False, 'match': SCOPE,
    }, outcome
    assert outcome['stored'] == [{'id': 'good', 'match': SCOPE}], outcome


def test_the_cdp_channel_runs_nothing_when_the_live_document_differs(tmp):
    # C6: the CDP channel is tab-bound, so it checks `window.location`
    # (unforgeable in Chrome) inside the same evaluation that runs the fix,
    # leaving no window between check and run.
    outcome = run_hotfix_case({
        'documents': [SITE, ELSEWHERE],
        'current': 1,
        'asker': 0,
        'probe': False,
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    # A tab-bound CDP channel would have run the fix in the other document.
    assert outcome['current'] == 'doc-2', outcome
    assert _delivered(outcome) == {}, outcome
    # One submission refused inside the evaluation, not a second round trip.
    assert len(outcome['submitted']) == 1, outcome
    assert outcome['submitted'][0]['replMode'] is True, outcome
    # The MAIN probe answered false and never injected, so CDP carried the fix.
    assert [row['probe'] for row in outcome['injections']] == [True], outcome
    assert len(_errors(outcome)) == 1, outcome
    assert _errors(outcome) == [
        '[Daedalus] hotfix replay failed on tab 7: fix1: Error: '
        + "the document that asked for this fix is no longer the tab's"
        + ' live document'], outcome


def test_a_fix_with_a_top_level_var_and_await_still_reaches_global_scope(tmp):
    # C7: an IIFE guard would move the fix's `var` and function declarations
    # out of global scope and turn top-level `await` into a syntax error,
    # silently, on the channel that reaches CSP-restricted pages.
    outcome = run_hotfix_case({
        'documents': [SITE],
        'current': 0,
        'asker': 0,
        'probe': False,
        'globals': ['daedalusTopLevel'],
        'fixes': [{'id': 'fix1', 'code':
                   "var daedalusTopLevel = 'kept';\n"
                   + "daedalusHits.push('fix1');\n"
                   + 'await Promise.resolve();'}],
    })
    assert _delivered(outcome) == {'doc-1': ['fix1']}, outcome
    assert outcome['globals'] == {'doc-1.daedalusTopLevel': 'kept'}, outcome
    assert not _errors(outcome), outcome


def test_the_replayed_count_names_the_fixes_that_ran(tmp):
    # The success count must be what ran, not the whole eligible set.
    del tmp
    outcome = run_hotfix_case({
        'documents': [ELSEWHERE],
        'current': 0,
        'asker': 0,
        'fixes': [
            {'id': 'fix1', 'code': FIX, 'match': SCOPE},
            {'id': 'fix2', 'code': "daedalusHits.push('fix2')"},
        ],
    })
    # One fix really ran, so a zero count would be a broken counter.
    assert _delivered(outcome) == {'doc-1': ['fix2']}, outcome
    assert _logs(outcome)[0] == (
        '[Daedalus] replayed 1 hotfix(es) on tab 7'), outcome
    assert 'skipped 1 hotfix(es)' in _logs(outcome)[1], outcome


def test_re_storing_a_scoped_fix_keeps_the_scope_it_had(tmp):
    # `permanent` carries over when a store omits it; a scope is a boundary, so
    # omitting `match` (as the dashboard's edit does) must not widen the fix to
    # every site.
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE],
        'ask': False,
        'store': [
            {'id': 'store-scoped', 'fixId': 'scoped', 'code': '1',
             'match': SCOPE},
            {'id': 'store-again', 'fixId': 'scoped', 'code': '2'},
            # Anti-vacuity: a named scope still replaces the old one.
            {'id': 'store-rescoped', 'fixId': 'scoped', 'code': '3',
             'match': '*://*.example.com/*'},
        ],
    })
    posted = {row['id']: row for row in outcome['posted']}
    assert posted['store-again']['error'] is None, outcome
    assert posted['store-again']['result']['match'] == SCOPE, outcome
    assert posted['store-rescoped']['error'] is None, outcome
    assert posted['store-rescoped']['result']['match'] == (
        '*://*.example.com/*'), outcome
    assert outcome['stored'] == [
        {'id': 'scoped', 'match': '*://*.example.com/*'}], outcome


def test_a_wildcard_host_scope_covers_the_domain_and_its_subdomains(tmp):
    # Chrome's host wildcard covers the domain itself and its subdomains; a
    # required leading label would never fire on the named domain.
    del tmp
    for page in ('https://example.com/cart',
                 'https://shop.example.com/cart',
                 'https://a.b.example.com/cart'):
        outcome = run_hotfix_case({
            'documents': [page],
            'current': 0,
            'asker': 0,
            'fixes': [{'id': 'fix1', 'code': FIX,
                       'match': '*://*.example.com/*'}],
        })
        assert _delivered(outcome) == {'doc-1': ['fix1']}, (page, outcome)


def test_a_scope_matches_a_host_whatever_case_it_is_written_in(tmp):
    # Hosts are case-insensitive and the reported url is already folded, so a
    # case-sensitive match would make `*://EXAMPLE.com/*` never fire.
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE],
        'current': 0,
        'asker': 0,
        'fixes': [{'id': 'fix1', 'code': FIX,
                   'match': '*://SHOP.Example.COM/*'}],
    })
    assert _delivered(outcome) == {'doc-1': ['fix1']}, outcome
    assert not _errors(outcome), outcome


def test_a_request_the_worker_cannot_bind_runs_nothing(tmp):
    # Chrome always supplies all three on a content-script message; this
    # exercises the production refusal branch.
    del tmp
    for omitted, sender in (
            ({'senderOmits': ['documentId']}, 'no documentId'),
            ({'senderOmits': ['url']}, 'no url'),
            ({'senderUrl': '/relative/path'}, 'no absolute url')):
        outcome = run_hotfix_case({
            'documents': [SITE],
            'current': 0,
            'asker': 0,
            'fixes': [{'id': 'fix1', 'code': FIX}],
            **omitted,
        })
        assert _delivered(outcome) == {}, (sender, outcome)
        assert outcome['submitted'] == [], (sender, outcome)
        assert outcome['injections'] == [], (sender, outcome)
        assert _errors(outcome) == [
            '[Daedalus] hotfix replay on tab 7 ran nothing: the request '
            'named no document, or a url that names no page'], (sender,
                                                                outcome)


def test_a_fragment_change_does_not_refuse_a_cdp_routed_fix(tmp):
    # A fragment change is not a navigation, and the MAIN channel would
    # deliver; comparing the whole `location.href` would wrongly refuse here.
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE],
        'current': 0,
        'asker': 0,
        'probe': False,
        'relocateAt': 'before-cdp-evaluate',
        'relocateTo': SITE + '#checkout',
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    assert set(outcome['delivered']) == {'doc-1'}, outcome
    assert outcome['current'] == 'doc-1', outcome
    assert len(outcome['submitted']) == 1, outcome
    assert _delivered(outcome) == {'doc-1': ['fix1']}, outcome
    assert not _errors(outcome), outcome


def test_a_file_scope_reaches_a_local_page_on_both_channels(tmp):
    # `URL.origin` is `"null"` for `file:` urls, so an identity built from
    # origin would never match `file:///*`. Both channels compare identity, so
    # both run.
    del tmp
    for probe in (True, False):
        outcome = run_hotfix_case({
            'documents': [LOCAL_PAGE],
            'current': 0,
            'asker': 0,
            'probe': probe,
            'fixes': [{'id': 'fix1', 'code': FIX, 'match': FILE_SCOPE}],
        })
        channel = 'MAIN' if probe else 'CDP'
        assert _delivered(outcome) == {'doc-1': ['fix1']}, (channel, outcome)
        assert not _errors(outcome), (channel, outcome)
        # The selected channel is the one that ran.
        assert outcome['current'] == 'doc-1', (channel, outcome)
        assert outcome['submitted'] == ([] if probe
                                        else [{'replMode': True,
                                               'awaitPromise': False}]
                                        ), (channel, outcome)


PORTED = 'https://shop.example.com:8443/cart'
QUERY_PAGE = 'https://shop.example.com/search?q=1'
QUERY_SCOPE = '*://shop.example.com/search?q=1'


def test_a_scoped_fix_reaches_a_page_on_another_port(tmp):
    # A Chrome match pattern has no port, so scope matching drops it. The
    # document binding keeps the port, a real discriminator; the CDP run pins
    # both at once.
    del tmp
    for probe in (True, False):
        outcome = run_hotfix_case({
            'documents': [PORTED],
            'current': 0,
            'asker': 0,
            'probe': probe,
            'fixes': [{'id': 'fix1', 'code': FIX, 'match': SCOPE}],
        })
        channel = 'MAIN' if probe else 'CDP'
        assert _delivered(outcome) == {'doc-1': ['fix1']}, (channel, outcome)
        assert not _errors(outcome), (channel, outcome)
        assert outcome['submitted'] == ([] if probe
                                        else [{'replMode': True,
                                               'awaitPromise': False}]
                                        ), (channel, outcome)


def test_a_scope_may_name_the_query_it_wants(tmp):
    # The query is part of the identity a scope matches; without it a `?q=1`
    # pattern is accepted at store time and matches nothing.
    del tmp
    for page, delivers in ((QUERY_PAGE, True),
                           ('https://shop.example.com/search', False)):
        outcome = run_hotfix_case({
            'documents': [page],
            'current': 0,
            'asker': 0,
            'fixes': [{'id': 'fix1', 'code': FIX, 'match': QUERY_SCOPE}],
        })
        assert _delivered(outcome) == ({'doc-1': ['fix1']} if delivers
                                       else {}), (page, outcome)
        # A non-matching scope is a reported skip, not an error.
        skipped = [line for line in _logs(outcome) if 'by site scope' in line]
        assert len(skipped) == (0 if delivers else 1), (page, outcome)
        assert not _errors(outcome), (page, outcome)


def test_a_stored_scope_that_does_not_parse_runs_nothing(tmp):
    # A record written outside the store (`chrome.storage.local` is writable
    # from extension pages) must not read an unusable scope as none, which
    # would widen the fix to every site.
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE],
        'current': 0,
        'asker': 0,
        'fixes': [
            {'id': 'unusable', 'code': "daedalusHits.push('unusable')",
             'match': 'ht!tp:/nonsense'},
            {'id': 'plain', 'code': "daedalusHits.push('plain')"},
        ],
    })
    # Anti-vacuity: the unscoped fix runs, so the refusal is a decision, not a
    # dead page.
    assert _delivered(outcome) == {'doc-1': ['plain']}, outcome
    assert not _errors(outcome), outcome
    assert len(_logs(outcome)) == 2, outcome
    assert 'replayed 1 hotfix(es)' in _logs(outcome)[0], outcome
    assert 'skipped 1 hotfix(es) by site scope' in _logs(outcome)[1], outcome
    assert 'does not parse' in _logs(outcome)[1], outcome


def test_a_file_scope_naming_a_host_is_refused_at_store_time(tmp):
    # `_parseMatch` requires an empty host for `file:`, so `file://localhost/*`
    # is not a pattern; this arm gives that branch meaning.
    del tmp
    outcome = run_hotfix_case({
        'documents': [LOCAL_PAGE],
        'ask': False,
        'store': [
            {'id': 'store-hosted', 'fixId': 'hosted', 'code': FIX,
             'match': 'file://localhost/*'},
            {'id': 'store-plain', 'fixId': 'plain', 'code': FIX,
             'match': FILE_SCOPE},
        ],
    })
    posted = {row['id']: row for row in outcome['posted']}
    assert posted['store-hosted']['error'], outcome
    assert posted['store-hosted']['result'] is None, outcome
    assert posted['store-plain']['error'] is None, outcome
    assert outcome['stored'] == [{'id': 'plain', 'match': FILE_SCOPE}], outcome


UNUSABLE_HOST_SCOPES = (
    '*:///*', 'https:///search', 'http://*shop.example.com/*',
    'https://shop..example.com/*', 'https://-shop.example.com/*',
)


def test_a_scope_naming_no_usable_host_is_refused_at_store_time(tmp):
    # `file:` is the one scheme that requires an empty host; every other needs
    # a compilable one.
    del tmp
    for match in UNUSABLE_HOST_SCOPES:
        outcome = run_hotfix_case({
            'documents': [SITE], 'ask': False,
            'store': [
                {'id': 'bad', 'fixId': 'bad', 'code': FIX, 'match': match},
                {'id': 'ok', 'fixId': 'ok', 'code': FIX, 'match': FILE_SCOPE},
            ],
        })
        posted = {row['id']: row for row in outcome['posted']}
        assert posted['bad']['error'], (match, outcome)
        assert posted['bad']['result'] is None, (match, outcome)
        assert posted['ok']['error'] is None, (match, outcome)
        assert outcome['stored'] == [
            {'id': 'ok', 'match': FILE_SCOPE}], (match, outcome)


# `true` is the sharpest: the clear's own value must never be storable in the
# scope slot.
NON_STRING_SCOPES = (123, True, ['*'], {'a': 1})


def test_a_stored_scope_that_is_not_a_string_runs_nothing(tmp):
    # `_scopeRefusal` separates absent spellings from an unreadable value;
    # reading a number, boolean, list or object `match` as unscoped would run
    # the fix on every site it was scoped away from.
    del tmp
    for value in NON_STRING_SCOPES:
        outcome = run_hotfix_case({
            'documents': [SITE],
            'current': 0,
            'asker': 0,
            'fixes': [
                {'id': 'unreadable',
                 'code': "daedalusHits.push('unreadable')",
                 'match': value},
                # Anti-vacuity: a missing key and a null `match` are both
                # unscoped and run.
                {'id': 'nulled', 'code': "daedalusHits.push('nulled')",
                 'match': None},
                {'id': 'plain', 'code': "daedalusHits.push('plain')"},
            ],
        })
        assert _delivered(outcome) == {'doc-1': ['nulled', 'plain']}, (
            value, outcome)
        assert not _errors(outcome), (value, outcome)
        assert _logs(outcome)[0] == (
            '[Daedalus] replayed 2 hotfix(es) on tab 7'), (value, outcome)
        skipped = [line for line in _logs(outcome) if 'by site scope' in line]
        assert len(skipped) == 1, (value, outcome)
        assert 'unreadable' in skipped[0], (value, outcome)


CONTAINED_SCOPE_PAGE = ('https://other.example.com/'
                        '?u=https://shop.example.com/cart')
EXACT_SCOPE = '*://shop.example.com/cart'


def test_a_scope_does_not_match_a_query_carrying_its_own_text(tmp):
    # The matcher is anchored at both ends. Unanchored,
    # `*://shop.example.com/cart` would match another host's page whose query
    # quotes it; no other control has a negative page with the pattern inside
    # it.
    del tmp
    for page, delivers in ((CONTAINED_SCOPE_PAGE, False), (SITE, True)):
        outcome = run_hotfix_case({
            'documents': [page],
            'current': 0,
            'asker': 0,
            'fixes': [{'id': 'fix1', 'code': FIX, 'match': EXACT_SCOPE}],
        })
        assert _delivered(outcome) == ({'doc-1': ['fix1']} if delivers
                                       else {}), (page, outcome)
        # The refusal is a skip line, not an error.
        skipped = [line for line in _logs(outcome) if 'by site scope' in line]
        assert len(skipped) == (0 if delivers else 1), (page, outcome)
        assert not _errors(outcome), (page, outcome)
