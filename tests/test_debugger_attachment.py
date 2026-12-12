"""Concurrent `cdp` commands on one tab must share one debugger attachment."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _debugger_attachment_harness import (  # noqa: E402
    REFUSAL, _by_id, _cdp, _ran, run_attachment_case)


def test_two_commands_dispatched_together_share_one_attachment(tmp):
    # A refused second attach would fail one of two pipelined commands.
    del tmp
    outcome = run_attachment_case({'actions': [
        {'dispatch': _cdp('first', tabId=7, method='Runtime.enable')},
        {'dispatch': _cdp('second', tabId=7, method='Page.enable')},
        {'drain': True},
    ]})
    assert outcome['attachCalls'] == [7], outcome
    posted = _by_id(outcome)
    assert sorted(posted) == ['first', 'second'], outcome
    assert all(row['error'] is None for row in posted.values()), outcome
    assert [_ran(outcome, key) for key in sorted(posted)] == [
        'Runtime.enable', 'Page.enable'], outcome
    assert outcome['detachCalls'] == [7], outcome

    # A record that outlived the attachment would make the third command join
    # instead of attaching.
    later = run_attachment_case({'actions': [
        {'dispatch': _cdp('first', tabId=7)},
        {'dispatch': _cdp('second', tabId=7)},
        {'drain': True},
        {'dispatch': _cdp('third', tabId=7)},
        {'drain': True},
    ]})
    assert later['attachCalls'] == [7, 7], later
    assert later['detachCalls'] == [7, 7], later
    assert later['live'] == [], later
    assert _by_id(later)['third']['error'] is None, later


def test_a_failing_attach_fails_every_joiner_and_leaves_no_claim(tmp):
    # Joiners share the first caller's `ready`, so one refusal reaches all of
    # them; the record is dropped so the next command can retry.
    del tmp
    outcome = run_attachment_case({
        'attachFailures': 1,
        'actions': [
            {'dispatch': _cdp('first', tabId=7)},
            {'dispatch': _cdp('second', tabId=7)},
            {'drain': True},
        ]})
    assert outcome['attachCalls'] == [7], outcome
    posted = _by_id(outcome)
    assert len(posted) == 2, outcome
    assert all('debugger refused the attach' in (row['error'] or '')
               for row in posted.values()), outcome
    assert len({row['error'] for row in posted.values()}) == 1, outcome
    # Detaching an unattached tab is refused by Chrome and the refusal would
    # land on the next command.
    assert outcome['detachCalls'] == [], outcome

    # A record that kept the dead `ready` would refuse the later command too.
    later = run_attachment_case({
        'attachFailures': 1,
        'actions': [
            {'dispatch': _cdp('first', tabId=7)},
            {'dispatch': _cdp('second', tabId=7)},
            {'drain': True},
            {'dispatch': _cdp('third', tabId=7)},
            {'drain': True},
        ]})
    assert later['attachCalls'] == [7, 7], later
    assert later['detachCalls'] == [7], later
    assert later['live'] == [], later
    third = [row for key, row in _by_id(later).items()
             if key.startswith('third')]
    assert len(third) == 1 and third[0]['error'] is None, later


def test_a_kept_session_survives_a_transient_command_on_the_same_tab(tmp):
    # The transient command joins the kept attachment and gives back only its
    # share.
    del tmp
    outcome = run_attachment_case({'actions': [
        {'dispatch': _cdp('kept', tabId=7, keep_session=True)},
        {'drain': True},
        {'dispatch': _cdp('transient', tabId=7)},
        {'drain': True},
        {'dispatch': _cdp('next', tabId=7)},
        {'drain': True},
    ]})
    assert outcome['attachCalls'] == [7], outcome
    assert outcome['detachCalls'] == [], outcome
    assert outcome['live'] == [7], outcome
    posted = _by_id(outcome)
    assert all(row['error'] is None for row in posted.values()), outcome
    # The next command joins the standing attachment; without this check "no
    # detach" and "never attached" would read the same.
    assert sorted(posted) == ['kept', 'next', 'transient'], outcome
    assert _ran(outcome, 'next') == 'Runtime.enable', outcome
    assert outcome['attachCalls'] == [7], outcome


def test_a_running_capture_holds_the_attachment_against_a_cdp_command(tmp):
    # A capture is a long-lived observer: a cdp command must neither attach
    # over it nor detach it.
    del tmp
    outcome = run_attachment_case({'actions': [
        {'dispatch': {'id': 'capture', 'type': 'net-capture', 'tabId': 7}},
        {'drain': True},
        {'dispatch': _cdp('over-capture', tabId=7)},
        {'drain': True},
    ]})
    posted = _by_id(outcome)
    assert posted['capture']['error'] is None, outcome
    assert posted['over-capture']['error'] is None, outcome
    assert outcome['attachCalls'] == [7], outcome
    assert outcome['detachCalls'] == [], outcome
    assert outcome['live'] == [7], outcome


def test_a_capture_owns_the_attachment_its_stop_gives_back(tmp):
    # The stop returns the capture's claim; a capture holding none would make
    # the next command's attach be refused.
    del tmp
    outcome = run_attachment_case({'actions': [
        {'dispatch': {'id': 'capture', 'type': 'net-capture', 'tabId': 7}},
        {'drain': True},
        {'dispatch': {'id': 'stop', 'type': 'net-capture-stop', 'tabId': 7}},
        {'drain': True},
        {'dispatch': _cdp('after-stop', tabId=7)},
        {'drain': True},
    ]})
    posted = _by_id(outcome)
    assert posted['stop']['error'] is None, outcome
    assert posted['after-stop']['error'] is None, outcome
    assert outcome['order'] == [
        'attach:7', 'detach:7', 'attach:7', 'detach:7'], outcome
    assert outcome['attachCalls'] == [7, 7], outcome
    assert outcome['detachCalls'] == [7, 7], outcome
    assert outcome['live'] == [], outcome


def test_two_tabs_hold_two_independent_attachments(tmp):
    # A claim map not keyed by tab id would send tab 8's command to a tab with
    # no debugger.
    del tmp
    outcome = run_attachment_case({'actions': [
        {'dispatch': _cdp('kept', tabId=7, keep_session=True)},
        {'drain': True},
        {'dispatch': _cdp('other-tab', tabId=8)},
        {'drain': True},
    ]})
    assert outcome['attachCalls'] == [7, 8], outcome
    posted = _by_id(outcome)
    assert all(row['error'] is None for row in posted.values()), outcome
    assert _ran(outcome, 'other-tab') == 'Runtime.enable', outcome
    assert outcome['detachCalls'] == [8], outcome
    assert outcome['live'] == [7], outcome


def test_a_claim_arriving_mid_detach_waits_for_that_detach(tmp):
    # An attach issued while a detach is in flight is refused, so the claim
    # chains behind that detach.
    del tmp
    outcome = run_attachment_case({
        'dispatchInDetach': _cdp('racing', tabId=7),
        'actions': [
            {'dispatch': _cdp('leaving', tabId=7)},
            {'drain': True},
            {'dispatch': _cdp('after', tabId=7)},
            {'drain': True},
        ]})
    assert outcome['order'] == [
        'attach:7', 'detach:7', 'attach:7', 'detach:7', 'attach:7', 'detach:7',
    ], outcome
    assert outcome['attachCalls'] == [7, 7, 7], outcome
    assert outcome['detachCalls'] == [7, 7, 7], outcome
    posted = _by_id(outcome)
    assert len(posted) == 3, outcome
    assert all(row['error'] is None for row in posted.values()), outcome
    assert all(REFUSAL not in (row['error'] or '')
               for row in posted.values()), outcome
    assert outcome['attachCalls'] == [7, 7, 7], outcome
    assert outcome['detachCalls'] == [7, 7, 7], outcome
    assert outcome['live'] == [], outcome
