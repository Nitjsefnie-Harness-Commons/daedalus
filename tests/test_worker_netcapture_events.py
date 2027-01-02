#!/usr/bin/env python3
"""extension/worker/netcapture.js — the limit reader and the CDP event
handler."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _netcapture_harness import (  # noqa: E402
    ATTACH, BOUND, FROZEN, answers, apis, buffered, errors, event, finished,
    read, request, response, run_capture, start)


# Rows use the public command path, so a renamed private reader moves none.
def test_a_capture_reads_its_limit(tmp):
    # 20000 is inside the bound, 20001 is not; the string pins `Number(value)`.
    rows = ((None, 1000), ('', 1000), (1, 1), (19999, 19999), ('250', 250),
            (20000, 20000), (20001, 20000))
    outcome = run_capture([start(1), *(
        start(tab, maxRequests=given)
        for tab, (given, _kept) in enumerate(rows, 2))])
    assert outcome['state']['captures'] == [
        {'tabId': str(tab), 'maxRequests': kept, 'requestIds': []}
        for tab, (_given, kept) in enumerate(((None, 1000), *rows), 1)
    ], outcome


def test_a_limit_out_of_bounds_is_refused_before_the_attach(tmp):
    # -1 once evicted the only event on arrival, leaving an empty capture.
    outcome = run_capture([
        start(tab, maxRequests=given)
        for tab, given in enumerate(('many', 2.5, 0, -1, -1000000), 5)])
    assert errors(outcome) == [BOUND] * 5, outcome
    assert apis(outcome, ATTACH) == [], outcome
    assert outcome['state']['captures'] == [], outcome


def test_an_event_for_a_tab_with_no_capture_is_ignored(tmp):
    # An event that published anything would make the first start answer
    # `already` over a capture nobody asked for.
    outcome = run_capture([
        request(9, 'r1', 'https://a.example.com/one', 'DELETE',
                {'X-Probe': 'r1'}),
        start(9), start(9), read(9),
    ])
    assert answers(outcome) == [
        {'capturing': True, 'tabId': 9},
        {'already': True, 'tabId': 9, 'buffered': 0, 'maxRequests': 1000},
        {'tabId': 9, 'count': 0, 'dropped': 0, 'requests': []}], outcome


def test_a_request_event_builds_the_entry_from_the_event(tmp):
    entry = buffered([start(), request(
        5, 'r1', 'https://a.example.com/one', 'TRACE',
        {'X-Probe': 'r1', 'Accept': 'text/trace'}, frame='frame-7',
        type='Document')])[0]
    assert entry == {
        'requestId': 'r1',
        'url': 'https://a.example.com/one',
        'method': 'TRACE',
        'headers': {'X-Probe': 'r1', 'Accept': 'text/trace'},
        'postData': None,
        'type': 'Document',
        'frameId': 'frame-7',
        'ts': FROZEN,
        'initiator': '',
    }, entry


def test_a_request_event_fills_what_it_lacks(tmp):
    # The clock is frozen; the protocol's timestamp is in seconds.
    bare = {'postData': None, 'type': '', 'frameId': '', 'initiator': '',
            'ts': FROZEN}
    seed = 'https://a.example.com/seed'
    for given, filled in (
            ({}, {}), ({'post': 'q=1'}, {'postData': 'q=1'}),
            ({'initiator': {'url': seed, 'type': 'parser'}},
             {'initiator': seed}),
            ({'initiator': {'type': 'parser'}}, {'initiator': 'parser'}),
            ({'wallTime': 1700000000.5, 'timestamp': 1700000000.5},
             {'ts': 1700000000.5}),
            ({'timestamp': 1700000000.5}, {'ts': 1700000000500})):
        entry = buffered([start(), request(
            5, 'r1', 'https://a.example.com/a', 'PUT', {}, **given)])[0]
        assert entry == {
            'requestId': 'r1', 'url': 'https://a.example.com/a',
            'method': 'PUT', 'headers': {}, **bare, **filled}, (given, entry)


def test_a_response_event_attaches_the_response_fields(tmp):
    entry = buffered([
        start(), request(5, 'r1', 'https://a.example.com/a', 'HEAD',
                         {'X-Probe': 'r1'}),
        response(5, 'r1', status=204, statusText='No Content',
                 headers={'X-Trace': 'abc'}, mimeType='text/plain',
                 url='https://a.example.com/final'),
    ])[0]
    assert entry['status'] == 204, entry
    assert entry['statusText'] == 'No Content', entry
    assert entry['responseHeaders'] == {'X-Trace': 'abc'}, entry
    assert entry['mimeType'] == 'text/plain', entry
    assert entry['responseUrl'] == 'https://a.example.com/final', entry


def test_a_response_event_defaults_each_absent_field(tmp):
    entry = buffered([
        start(), request(5, 'r1', 'https://a.example.com/a', 'PUT',
                         {'X-Probe': 'r1'}),
        response(5, 'r1', status=200),
    ])[0]
    assert entry['statusText'] == '' and entry['mimeType'] == '', entry
    assert entry['responseHeaders'] == {} and entry['responseUrl'] == '', entry


def test_loading_finished_marks_the_entry_and_carries_its_length(tmp):
    entry = buffered([
        start(), request(5, 'r1', 'https://a.example.com/a', 'OPTIONS',
                         {'X-Probe': 'r1'}),
        finished(5, 'r1', encodedDataLength=4096),
    ])[0]
    assert entry['done'] is True and entry['encodedLength'] == 4096, entry


def test_loading_finished_defaults_a_missing_length_to_zero(tmp):
    entry = buffered([
        start(), request(5, 'r1', 'https://a.example.com/a', 'DELETE',
                         {'X-Probe': 'r1'}),
        finished(5, 'r1'),
    ])[0]
    assert entry['done'] is True and entry['encodedLength'] == 0, entry


def test_an_unknown_event_or_request_id_is_ignored(tmp):
    entry = buffered([
        start(), request(5, 'r1', 'https://a.example.com/a', 'GET',
                         {'X-Probe': 'r1'}),
        event(5, 'Network.requestWillBeSentExtraInfo', headers={'a': 'b'}),
        event(5, 'Page.loadEventFired', timestamp=1.0),
        response(5, 'absent', status=500),
        finished(5, 'absent', encodedDataLength=10),
    ])[0]
    assert entry == {
        'requestId': 'r1', 'url': 'https://a.example.com/a',
        'method': 'GET', 'headers': {'X-Probe': 'r1'},
        'postData': None, 'type': '',
        'frameId': '', 'ts': FROZEN, 'initiator': '',
    }, entry


def test_nothing_is_evicted_at_exactly_the_limit(tmp):
    entries_at_limit = buffered(
        [start(maxRequests=2),
         request(5, 'r1', 'https://a.example.com/one', 'POST',
                 {'X-Probe': 'r1'}),
         request(5, 'r2', 'https://a.example.com/two', 'HEAD',
                 {'X-Probe': 'r2'})])
    assert [entry['requestId'] for entry in entries_at_limit] == [
        'r1', 'r2'], entries_at_limit


def test_the_oldest_is_evicted_past_the_limit(tmp):
    over = buffered(
        [start(maxRequests=2),
         request(5, 'r1', 'https://a.example.com/one', 'PUT',
                 {'X-Probe': 'r1'}),
         request(5, 'r2', 'https://a.example.com/two', 'PATCH',
                 {'X-Probe': 'r2'}),
         request(5, 'r3', 'https://a.example.com/three', 'OPTIONS',
                 {'X-Probe': 'r3'})])
    # A count alone is satisfied by pop().
    assert [entry['requestId'] for entry in over] == ['r2', 'r3'], over
    assert [entry['url'] for entry in over] == [
        'https://a.example.com/two', 'https://a.example.com/three'], over
