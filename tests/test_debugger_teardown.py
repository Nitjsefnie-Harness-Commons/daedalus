"""Debugger attachment teardown: release, tab close, refused detach."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _debugger_attachment_harness import (  # noqa: E402
    REFUSAL, _by_id, _cdp, run_attachment_case)


def test_a_kept_session_is_forgotten_when_chrome_detaches_us(tmp):
    # Chrome already detached when it says so; detaching again would be refused
    # and the refusal would land on the next command.
    del tmp
    outcome = run_attachment_case({'actions': [
        {'dispatch': _cdp('kept', tabId=7, keep_session=True)},
        {'drain': True},
        {'detach': 7},
        {'drain': True},
    ]})
    assert outcome['attachCalls'] == [7], outcome
    # Chrome detached us; we did not ask it to.
    assert outcome['detachCalls'] == [], outcome
    assert outcome['live'] == [], outcome
    # A surviving record would make the next command join a dead attachment.
    later = run_attachment_case({'actions': [
        {'dispatch': _cdp('kept', tabId=7, keep_session=True)},
        {'drain': True},
        {'detach': 7},
        {'drain': True},
        {'dispatch': _cdp('after', tabId=7)},
        {'drain': True},
    ]})
    assert later['attachCalls'] == [7, 7], later
    assert _by_id(later)['after']['error'] is None, later


def test_a_closed_tab_is_detached_once_and_forgotten(tmp):
    del tmp
    outcome = run_attachment_case({'actions': [
        {'dispatch': _cdp('kept', tabId=7, keep_session=True)},
        {'drain': True},
        {'tabRemoved': 7},
        {'drain': True},
    ]})
    assert outcome['attachCalls'] == [7], outcome
    assert outcome['detachCalls'] == [7], outcome
    # A record that outlived the tab would make this command join instead of
    # attach.
    again = run_attachment_case({'actions': [
        {'dispatch': _cdp('kept', tabId=7, keep_session=True)},
        {'drain': True},
        {'tabRemoved': 7},
        {'drain': True},
        {'dispatch': _cdp('after', tabId=7)},
        {'drain': True},
    ]})
    assert again['attachCalls'] == [7, 7], again
    assert again['detachCalls'] == [7, 7], again
    assert _by_id(again)['after']['error'] is None, again

    # Chrome refuses to detach an unattached tab, and the refusal would land on
    # the next command.
    quiet = run_attachment_case({'actions': [
        {'dispatch': _cdp('transient', tabId=7)},
        {'drain': True},
        {'tabRemoved': 9},
        {'drain': True},
    ]})
    assert quiet['detachCalls'] == [7], quiet


def test_a_forgotten_claim_does_not_stop_a_newer_one_from_attaching(tmp):
    # A stale release must not detach a newer claim's live attachment.
    del tmp
    outcome = run_attachment_case({'actions': [
        {'claim': {'tabId': 7}},
        {'settle': 2},
        # The stale release must be pending when the forget happens.
        {'releaseOnEvent': 0},
        {'detach': 7},
        {'claim': {'tabId': 7}},
        {'settle': 4},
    ]})
    assert outcome['detachCalls'] == [], outcome
    assert outcome['live'] == [7], outcome
    assert outcome['attachCalls'] == [7, 7], outcome
    # The newer claim still owns its attachment, so its own release detaches
    # it.
    released = run_attachment_case({'actions': [
        {'claim': {'tabId': 7}},
        {'settle': 2},
        {'releaseOnEvent': 0},
        {'detach': 7},
        {'claim': {'tabId': 7}},
        {'settle': 4},
        {'release': 1},
        {'settle': 4},
    ]})
    assert released['detachCalls'] == [7], released
    assert released['live'] == [], released


def test_a_second_release_on_one_handle_detaches_once(tmp):
    # Pins the entry guard in `_cdpRelease`; removing only the handle guard in
    # `worker/cdp_attach.js` `_cdpClaimHandle` leaves it green.
    del tmp
    outcome = run_attachment_case({'actions': [
        {'claim': {'tabId': 7}},
        {'settle': 2},
        {'release': 0},
        {'settle': 2},
        {'claim': {'tabId': 7}},
        {'settle': 2},
        # The same handle released again; the later claim is never released, so
        # only this repeat release could take its attachment down.
        {'release': 0},
        {'settle': 4},
    ]})
    assert outcome['attachCalls'] == [7, 7], outcome
    assert outcome['detachCalls'] == [7], outcome
    assert outcome['live'] == [7], outcome


def test_a_refused_detach_on_a_closed_capturing_tab_is_survived_and_traced(
        tmp):
    # Node ends a process on an unhandled rejection, so an escaped refusal
    # would take the extension's worker down. One of two controls, one per
    # detach site: this one drives `cdpForgetAttachment`; do not merge them.
    del tmp
    outcome = run_attachment_case({
        'detachFails': True,
        'actions': [
            {'dispatch': {'id': 'capture', 'type': 'net-capture', 'tabId': 7}},
            {'drain': True},
            {'tabRemoved': 7},
            {'settle': 8},
        ]})
    assert outcome['attachCalls'] == [7], outcome
    assert outcome['detachCalls'] == [7], outcome
    assert outcome['unhandled'] == [], outcome
    # No follow-up command here: the refused detach leaves Chrome holding the
    # tab, so an attach would be refused whatever the record says.
    # `test_a_claim_arriving_after_a_refused_detach_still_works` observes the
    # release.
    assert outcome['refused'], outcome
    assert any('detach refused' in line for line in outcome['refused']), \
        outcome
    assert any('tab 7' in line for line in outcome['refused']), outcome


def test_a_refused_detach_on_a_transient_release_is_survived_and_traced(tmp):
    # One of two controls, one per detach site: this one drives `_cdpRelease`.
    # The release must settle unconditionally, or a claim chained onto it waits
    # forever.
    del tmp
    outcome = run_attachment_case({
        'detachFails': True,
        'actions': [
            {'claim': {'tabId': 7}},
            {'settle': 2},
            {'release': 0},
            {'claim': {'tabId': 7}},
            {'settle': 8},
        ]})
    assert outcome['detachCalls'] == [7, 7], outcome
    assert outcome['unhandled'] == [], outcome
    # The later claim ran, so the release settled; its refused attach tried the
    # detach again. `live == [7]` is Chrome's holding, not a claim's.
    assert outcome['attachCalls'] == [7, 7], outcome
    assert outcome['live'] == [7], outcome
    assert any('detach refused' in line for line in outcome['refused']), \
        outcome


def test_a_detach_that_throws_is_survived_and_traced(tmp):
    # Every other `detach` double is `async`, which turns a throw into a
    # rejection; this one throws synchronously, so deleting the `try`/`catch`
    # fails only here.
    del tmp
    outcome = run_attachment_case({
        'detachThrows': True,
        'actions': [
            {'claim': {'tabId': 7}},
            {'settle': 2},
            {'release': 0},
            {'claim': {'tabId': 7}},
            {'settle': 8},
        ]})
    assert outcome['detachCalls'] == [7, 7], outcome
    assert outcome['unhandled'] == [], outcome
    assert any('detach threw' in line for line in outcome['refused']), outcome
    assert outcome['attachCalls'] == [7, 7], outcome
    assert outcome['live'] == [7], outcome


def test_a_detach_that_throws_at_the_forget_site_is_traced(tmp):
    # Same synchronous throw at the forget site, which has its own
    # `try`/`catch`. Nothing may escape the tab-close listener, or the service
    # worker ends.
    del tmp
    outcome = run_attachment_case({
        'detachThrows': True,
        'actions': [
            {'claim': {'tabId': 7}},
            {'settle': 2},
            {'tabRemoved': 7},
            {'claim': {'tabId': 7}},
            {'settle': 8},
        ]})
    assert outcome['detachCalls'] == [7, 7], outcome
    assert outcome['unhandled'] == [], outcome
    assert any('detach refused' in line
               for line in outcome['refused']), outcome
    assert any('tab 7' in line for line in outcome['refused']), outcome
    # The later claim attached for itself, so the record went. `live == [7]` is
    # Chrome's holding, not a claim's.
    assert outcome['attachCalls'] == [7, 7], outcome
    assert outcome['live'] == [7], outcome


def test_a_claim_arriving_after_a_refused_detach_still_works(tmp):
    # A refusal must settle the release's promise, or the tab is unreachable
    # for the life of the worker.
    del tmp
    outcome = run_attachment_case({
        'detachFails': True,
        'actions': [
            {'claim': {'tabId': 7}},
            {'settle': 2},
            {'release': 0},
            {'claim': {'tabId': 7}},
            {'settle': 8},
        ]})
    assert outcome['attachCalls'] == [7, 7], outcome
    assert outcome['unhandled'] == [], outcome
    assert outcome['live'] == [7], outcome


def test_an_attachment_an_earlier_worker_left_is_taken_over(tmp):
    del tmp
    actions = [{'dispatch': _cdp('after', tabId=7)}, {'drain': True}]
    orphaned = run_attachment_case({'orphans': [7], 'actions': actions})
    assert _by_id(orphaned)['after']['error'] is None, orphaned
    assert orphaned['order'] == [
        'attach:7', 'detach:7', 'attach:7', 'detach:7'], orphaned
    # Another program's debugger is not ours to detach.
    foreign = run_attachment_case({'foreign': [7], 'actions': actions})
    assert _by_id(foreign)['after']['error'] == REFUSAL, foreign


def test_a_kept_session_ends_with_the_call_that_releases_it(tmp):
    del tmp
    release = _cdp('release', tabId=7, release_session=True)
    outcome = run_attachment_case({'actions': [
        {'dispatch': _cdp('kept', tabId=7, keep_session=True)},
        {'dispatch': _cdp('both', tabId=7, keep_session=True,
                          release_session=True)},
        {'drain': True}, {'dispatch': release}, {'drain': True},
    ]})
    assert outcome['order'] == ['attach:7', 'detach:7'], outcome
    assert _by_id(outcome)['release']['error'] is None, outcome
    assert 'exclude' in _by_id(outcome)['both']['error'], outcome
    # A running capture keeps the attachment the session shared with it.
    shared = run_attachment_case({'actions': [
        {'dispatch': {'id': 'cap', 'type': 'net-capture', 'tabId': 7}},
        {'drain': True},
        {'dispatch': _cdp('kept', tabId=7, keep_session=True)},
        {'drain': True}, {'dispatch': release}, {'drain': True},
    ]})
    assert shared['live'] == [7], shared
