#!/usr/bin/env python3
"""Hotfix replay binding to the asking document: the CDP channel's page-planted
token and the replay failure arms."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _hotfixharness import run_hotfix_case  # noqa: E402
from _hotfix_outcome import _delivered, _errors  # noqa: E402

SITE = 'https://shop.example.com/cart'
# A page where `crypto.randomUUID` is [SecureContext] and absent.
HTTP_PAGE = 'http://shop.example.com/cart'
# The fix announces itself to the document that received it, so `delivered`
# shows which document got it.
FIX = "daedalusHits.push('fix1')"


def test_a_cdp_routed_fix_does_not_reach_a_twin_document_in_the_same_tab(tmp):
    # D1. A prerender and the live document share one url, so the `location`
    # guard passes for both and only the page-planted token can refuse. The
    # token is page-readable and page-writable by design: a hostile page can
    # suppress its own fix but cannot make one run in a document the evaluation
    # does not read (it resolves to the tab's top frame).
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE, SITE],
        'current': 1,
        'asker': 0,
        'probe': False,
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    # Same url in both, so only the token can tell them apart.
    assert outcome['documentUrls'] == {
        'doc-1': SITE, 'doc-2': SITE}, outcome
    assert outcome['current'] == 'doc-2', outcome
    # The live document's attribute is present but wrong, which an absence-only
    # guard would pass. Assert the relation, not the double's spelling.
    assert None not in outcome['minted'].values(), outcome
    assert outcome['minted']['doc-1'] != outcome['minted']['doc-2'], outcome
    assert _delivered(outcome) == {}, outcome
    assert len(_errors(outcome)) == 1, outcome
    assert _errors(outcome) == [
        '[Daedalus] hotfix replay failed on tab 7: fix1: Error: '
        + "the document that asked for this fix is no longer the tab's"
        + ' live document'], outcome


def test_a_cdp_routed_fix_runs_in_the_document_that_asked(tmp):
    # D2: anti-vacuity half of D1; a guard refusing everything would satisfy D1
    # and deliver nothing.
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE, SITE],
        'current': 1,
        'asker': 1,
        'probe': False,
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    assert outcome['current'] == 'doc-2', outcome
    assert outcome['delivered'].get('doc-1') == [], outcome
    assert _delivered(outcome) == {'doc-2': ['fix1']}, outcome
    assert not _errors(outcome), outcome


def test_the_guard_compares_the_value_and_not_only_its_absence(tmp):
    # F1: a PRESENT but WRONG attribute is refused; an absence-only guard would
    # run the prerender's fix in the live document (#1111).
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE, SITE],
        'current': 1,
        'asker': 0,
        'copiedToken': False,
        'probe': False,
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    # The live attribute is not null, so an absence-only guard would not be
    # caught by absence.
    live_token = outcome['minted']['doc-2']
    assert live_token is not None, outcome
    assert live_token != outcome['minted']['doc-1'], outcome
    assert _delivered(outcome) == {}, outcome
    assert len(_errors(outcome)) == 1, outcome
    assert 'no longer the tab\'s live document' in _errors(outcome)[0], outcome


def test_the_live_document_holding_the_askers_own_token_still_runs(tmp):
    # F1, other side: the comparison must PASS for a matching value, which
    # catches a guard refusing on inequality.
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE, SITE],
        'current': 1,
        'asker': 0,
        'copiedToken': [1],
        'probe': False,
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    assert outcome['afterAnswer']['doc-2'] == (
        outcome['minted']['doc-1']), outcome
    assert _delivered(outcome) == {'doc-2': ['fix1']}, outcome
    assert not _errors(outcome), outcome


def test_each_document_mints_its_own_token(tmp):
    # F1 producer half: a constant or shared token from the shipped
    # `content.js` would leave the downstream controls green.
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE, SITE, SITE],
        'current': 2,
        'asker': 0,
        'copiedToken': False,
        'probe': False,
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    minted = [outcome['minted'][key]
              for key in sorted(outcome['minted'])]
    assert None not in minted, outcome
    assert len(set(minted)) == 3, minted
    assert _delivered(outcome) == {}, outcome


def test_a_plain_http_page_mints_a_token_without_crypto_randomuuid(tmp):
    # F1: `crypto.randomUUID` is [SecureContext] and the content script runs on
    # `<all_urls>`; this is the only case running the producer's fallback.
    del tmp
    outcome = run_hotfix_case({
        'documents': [HTTP_PAGE, HTTP_PAGE],
        'current': 1,
        'asker': 0,
        'copiedToken': False,
        'cryptoFrame': 'http',
        'probe': False,
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    minted = [outcome['minted'][key]
              for key in sorted(outcome['minted'])]
    assert None not in minted, outcome
    assert minted[0] != minted[1], minted
    # The ordinary positive case still delivers under the fallback.
    positive = run_hotfix_case({
        'documents': [HTTP_PAGE, HTTP_PAGE],
        'current': 1,
        'asker': 1,
        'copiedToken': False,
        'cryptoFrame': 'http',
        'probe': False,
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    assert _delivered(positive) == {'doc-2': ['fix1']}, positive
    assert not _errors(positive), positive


def test_a_document_with_no_root_defers_its_replay_to_the_dom_being_ready(
        tmp):
    # At `document_start` `documentElement` is null, so the producer defers its
    # replay to `DOMContentLoaded`; no other double reaches that arm.
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE],
        'current': 0,
        'asker': 0,
        'documentElementDeferred': True,
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    # Before the root exists only the boot `register` message goes out.
    assert outcome['askedBeforeReady'] == {'doc-1': ['register']}, outcome
    # The deferred pass plants the token and sends the replay request.
    assert outcome['minted']['doc-1'] is not None, outcome
    assert _delivered(outcome) == {'doc-1': ['fix1']}, outcome
    assert not _errors(outcome), outcome


def test_the_content_script_takes_its_token_back_out_when_the_worker_answers(
        tmp):
    # M4: the content script's callback removes the planted attribute; a worker
    # that never answered would leave it in the page.
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE],
        'current': 0,
        'asker': 0,
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    assert outcome['minted']['doc-1'] is not None, outcome
    assert outcome['afterAnswer']['doc-1'] is None, outcome
    # Chrome runs the callback either way; an unanswered channel shows as a
    # `lastError`, recorded separately.
    assert outcome['answered'] is True, outcome
    assert _delivered(outcome) == {'doc-1': ['fix1']}, outcome


def test_a_main_channel_answer_for_another_document_is_refused(tmp):
    # F2: Chrome reports which document it injected into, and a document
    # replaced between probe and injection comes back under another id.
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE, SITE],
        'current': 0,
        'asker': 0,
        'copiedToken': False,
        'answerDocumentId': 'doc-2',
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    # The code ran in the named document; the refusal is about the answer's id.
    assert outcome['injections'] == [
        {'documentId': 'doc-1', 'world': 'MAIN', 'probe': True},
        {'documentId': 'doc-1', 'world': 'MAIN', 'probe': False},
    ], outcome
    assert _delivered(outcome) == {'doc-1': ['fix1']}, outcome
    assert len(_errors(outcome)) == 1, outcome
    assert 'doc-2' in _errors(outcome)[0], outcome
    # Nothing went over CDP, so this is the MAIN channel's own id check.
    assert outcome['submitted'] == [], outcome
    assert outcome['attachCalls'] == [], outcome


def test_a_replay_request_with_no_token_takes_no_attachment(tmp):
    # D3: a request with no token binds to no document, so it fails closed
    # before attaching; attaching would show Chrome's debugger banner for a
    # request that never runs.
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE, SITE],
        'current': 1,
        'asker': 0,
        'copiedToken': [1],
        'docTokenOmitted': True,
        'probe': False,
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    # The live document holds a token; the request carried none.
    assert outcome['minted']['doc-2'] is not None, outcome
    # The stub records every `chrome.debugger.attach`, catching a worker that
    # attached before refusing.
    assert outcome['attachCalls'] == [], outcome
    assert outcome['submitted'] == [], outcome
    assert _delivered(outcome) == {}, outcome
    assert len(_errors(outcome)) == 1, outcome
    assert 'fix1' in _errors(outcome)[0], outcome
    assert 'no document token' in _errors(outcome)[0], outcome


def test_the_main_channel_still_binds_by_document_not_by_token(tmp):
    # D4: the MAIN channel binds by `executeScript` target and answer
    # `documentId`, token or not.
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE, SITE],
        'current': 1,
        'asker': 0,
        'copiedToken': False,
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    assert outcome['injections'] == [
        {'documentId': 'doc-1', 'world': 'MAIN', 'probe': True},
        {'documentId': 'doc-1', 'world': 'MAIN', 'probe': False},
    ], outcome
    assert outcome['submitted'] == [], outcome
    assert _delivered(outcome) == {'doc-1': ['fix1']}, outcome
    assert not _errors(outcome), outcome

    refused = run_hotfix_case({
        'documents': [SITE, SITE],
        'current': 1,
        'asker': 0,
        'copiedToken': [1],
        'probe': 'throw',
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    # A refused probe must not fall through to the CDP channel.
    assert refused['submitted'] == [], refused
    assert _delivered(refused) == {}, refused
    assert len(_errors(refused)) == 1, refused


def test_a_refused_attach_runs_nothing_and_is_not_detached_afterwards(tmp):
    # Unlike D3 the attach was asked for and refused. A claim whose attach
    # never landed owns nothing to release, and detaching an unheld tab is
    # itself a refusal that lands on the next operation.
    del tmp
    case = {
        'documents': [SITE, SITE],
        'current': 1,
        'asker': 1,
        'probe': False,
        'fixes': [{'id': 'fix1', 'code': FIX}],
    }
    outcome = run_hotfix_case(dict(case, attach='fail'))
    assert outcome['attachCalls'] == [7], outcome
    assert outcome['submitted'] == [], outcome
    assert _delivered(outcome) == {}, outcome
    assert len(_errors(outcome)) == 1, outcome
    assert 'cdp attach failed' in _errors(outcome)[0], outcome
    assert 'debugger refused' in _errors(outcome)[0], outcome
    assert outcome['detachCalls'] == [], outcome
    # Anti-vacuity: no refusal runs the fix, submits in the module's usual mode
    # and detaches.
    ran = run_hotfix_case(case)
    assert _delivered(ran) == {'doc-2': ['fix1']}, ran
    assert ran['submitted'] == [{'replMode': True, 'awaitPromise': False}], ran
    assert ran['detachCalls'] == [7], ran
    assert not _errors(ran), ran


def test_a_fix_may_return_early_on_either_channel(tmp):
    del tmp
    for code in ('if (location.pathname === "/") return;\n' + FIX + ' // end',
                 'await null; if (!location) return;\n' + FIX):
        case = {'documents': [SITE, SITE], 'current': 1, 'asker': 1,
                'fixes': [{'id': 'fix1', 'code': code}]}
        for probe in (True, False):
            outcome = run_hotfix_case(dict(case, probe=probe))
            assert _delivered(outcome) == {'doc-2': ['fix1']}, outcome
        # Another document than the one that asked still refuses the fix.
        outcome = run_hotfix_case(dict(case, probe=False, asker=0))
        assert _delivered(outcome) == {}, outcome


def test_a_return_inside_a_function_leaves_the_fix_its_page_globals(tmp):
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE], 'probe': False, 'globals': ['answer'],
        'fixes': [{'id': 'fix1', 'code':
                   'function one() { return 1; } var answer = one();'}],
    })
    assert outcome['globals'] == {'doc-1.answer': 1}, outcome
    assert not _errors(outcome), outcome


def test_a_cdp_command_the_debugger_refuses_is_reported_and_released(tmp):
    # The attach took, so a leaked attachment would leave the debugger held for
    # later CDP features in this tab. The message is the browser's own, not
    # worker-prefixed.
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE, SITE],
        'current': 1,
        'asker': 1,
        'probe': False,
        'cdpRefused': 'The debugger is not attached to this tab',
        'fixes': [{'id': 'fix1', 'code': FIX}],
    })
    assert outcome['attachCalls'] == [7], outcome
    # The command was issued; counting submissions alone would read it as a fix
    # that ran.
    assert outcome['submitted'] == [
        {'replMode': True, 'awaitPromise': False}], outcome
    assert _delivered(outcome) == {}, outcome
    assert len(_errors(outcome)) == 1, outcome
    message = 'The debugger is not attached to this tab'
    assert message in _errors(outcome)[0], outcome
    assert 'cdp attach failed' not in _errors(outcome)[0], outcome
    assert outcome['detachCalls'] == [7], outcome


def test_a_main_channel_frame_carrying_an_error_reports_that_value(tmp):
    # A frame carrying `error` is rendered: a string as is, an object by its
    # `message`, anything else stringified.
    del tmp
    case = {
        'documents': [SITE],
        'fixes': [{'id': 'fix1', 'code': FIX}],
    }
    for value, expected in (
            ('the fix was refused', 'the fix was refused'),
            ({'message': 'the fix was refused'}, 'the fix was refused'),
            ({'code': 7}, '[object Object]')):
        outcome = run_hotfix_case(dict(case, injectedError=value))
        # Not a binding failure or a missing probe: the injection reached the
        # named document.
        assert outcome['injections'] == [
            {'documentId': 'doc-1', 'world': 'MAIN', 'probe': True},
            {'documentId': 'doc-1', 'world': 'MAIN', 'probe': False}], outcome
        assert outcome['submitted'] == [], outcome
        assert _delivered(outcome) == {}, outcome
        assert len(_errors(outcome)) == 1, (value, outcome)
        assert 'fix1: ' + expected in _errors(outcome)[0], (value, outcome)
    # Anti-vacuity: the usual result frame runs the fix.
    ran = run_hotfix_case(case)
    assert _delivered(ran) == {'doc-1': ['fix1']}, ran
    assert not _errors(ran), ran


def test_a_replay_that_cannot_read_the_store_runs_nothing_and_answers(tmp):
    # The store is read once before the loop, so a refusal costs no probe,
    # injection or attachment and is reported as the store failing. The worker
    # still answers so the content script removes its token (D1, D3).
    del tmp
    case = {
        'documents': [SITE, SITE],
        'current': 1,
        'asker': 1,
        'fixes': [{'id': 'fix1', 'code': FIX}],
    }
    outcome = run_hotfix_case(
        dict(case, storageReadFails='daedalus-hotfixes'))
    assert outcome['injections'] == [], outcome
    assert outcome['submitted'] == [], outcome
    assert outcome['attachCalls'] == [], outcome
    assert _delivered(outcome) == {}, outcome
    assert len(_errors(outcome)) == 1, outcome
    assert 'could not read the store' in _errors(outcome)[0], outcome
    assert outcome['answered'] is True, outcome
    assert outcome['minted']['doc-2'] is not None, outcome
    assert outcome['afterAnswer']['doc-2'] is None, outcome
    # Anti-vacuity: a read that lands runs the fix.
    ran = run_hotfix_case(case)
    assert _delivered(ran) == {'doc-2': ['fix1']}, ran
    assert not _errors(ran), ran
    # What cannot be kept is the report of the run, not the run.
    unkept = run_hotfix_case(dict(case, sessionWriteFails='quota exceeded'))
    assert _delivered(unkept) == {'doc-2': ['fix1']}, unkept
    assert unkept['answered'] is True, unkept
    error, = _errors(unkept)
    assert 'could not be kept' in error, unkept
