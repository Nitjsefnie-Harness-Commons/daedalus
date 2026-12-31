#!/usr/bin/env python3
"""GM storage: per-origin partition, per-origin and aggregate quotas, admission
order; harnesses in _gm_harness."""
import sys
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _gm_harness  # noqa: E402
import _gm_two_origin  # noqa: E402

# Distinct messages let a page, and this suite, tell which cap fired.
AGGREGATE_ERROR = 'gm storage total quota exceeded'
ORIGIN_ERROR = 'gm storage quota exceeded'


def _gm_key(key, origin):
    return 'gm:' + quote(origin, safe='') + ':' + key


def test_a_failed_storage_write_rejects_instead_of_resolving(tmp):
    # Chrome reports a storage failure only through lastError; the callbacks
    # fire as on success.
    del tmp
    outcomes = _gm_harness.run_failure()
    assert set(outcomes) == {
        'getValue', 'setValue', 'deleteValue', 'listValues'}, outcomes
    for name, outcome in sorted(outcomes.items()):
        assert outcome['settled'] == 'rejected', (name, outcome)
        assert 'QUOTA_BYTES quota exceeded' in outcome['error'], (
            name, outcome)


def test_a_gm_call_nobody_answered_is_rejected(tmp):
    # An unreachable worker hands the callback nothing and reports through
    # lastError; a reloaded extension's content script throws on every call;
    # one whose page replaced its document no longer hears any.
    del tmp
    for dead, error in (
            ('lastError', 'Could not establish connection.'),
            ('silent', 'no response from background (service worker dead?)'),
            ('reloaded',
             'the Daedalus extension was reloaded; reload the page'),
            ('gone', 'the Daedalus extension did not answer; '
                     'reload the page')):
        reported = _gm_harness.run_dead_worker(dead)
        assert reported == dict.fromkeys(
            ('getValue', 'setValue', 'deleteValue', 'listValues'),
            {'settled': 'rejected', 'error': error}), (dead, reported)


def test_page_storage_rejects_coercible_reserved_keys(tmp):
    del tmp
    result = _gm_harness.run_relay()
    cases = {case['label']: case for case in result['gmSetCases']}
    for key in ('daedalus-server', 'daedalus-hotfixes', 'daedalus-token'):
        assert cases[f'array:{key}'] == {
            'label': f'array:{key}',
            'status': 'rejected',
            'error': 'invalid key',
            'calls': [],
            'storedKeys': [],
        }, cases[f'array:{key}']
    assert cases['string:daedalus-server'] == {
        'label': 'string:daedalus-server',
        'status': 'rejected',
        'error': 'reserved key',
        'calls': [],
        'storedKeys': [],
    }, cases['string:daedalus-server']
    ordinary = _gm_key('ordinary', _gm_harness.SINGLE_ORIGIN)
    assert cases['string:ordinary'] == {
        'label': 'string:ordinary',
        'status': 'resolved',
        'error': None,
        'calls': ['get', 'set'],
        'storedKeys': [ordinary],
    }, cases['string:ordinary']


def test_page_storage_validates_every_keyed_handler(tmp):
    del tmp
    result = _gm_harness.run_relay()
    for handler in ('getValue', 'setValue', 'deleteValue'):
        case = result['invalidHandlers'][handler]
        assert case['error'] == 'invalid key', (handler, case)
        assert case['calls'] == [], (handler, case)
        assert case['storedKeys'] == ['daedalus-server'], (handler, case)
        assert case['protectedValue'] == 'protected', (handler, case)
    for label, case in result['coercible'].items():
        assert case['error'] == 'invalid key', (label, case)
        assert case['calls'] == [], (label, case)
        assert case['protectedValue'] == 'protected', (label, case)


def test_page_storage_allows_string_keys_and_filters_list_values(tmp):
    del tmp
    result = _gm_harness.run_relay()
    handlers = result['ordinaryHandlers']
    ordinary = _gm_key('ordinary', _gm_harness.SINGLE_ORIGIN)
    assert handlers['getValue']['value'] == 'kept', handlers['getValue']
    assert handlers['getValue']['calls'] == ['get'], handlers['getValue']
    assert handlers['setValue']['storedKeys'] == [ordinary], (
        handlers['setValue'])
    assert handlers['setValue']['calls'] == ['get', 'set'], (
        handlers['setValue'])
    assert handlers['deleteValue']['storedKeys'] == [], handlers['deleteValue']
    assert handlers['deleteValue']['calls'] == ['remove'], (
        handlers['deleteValue'])
    assert result['listValues'] == {
        'keys': ['ordinary'],
        'calls': ['get'],
    }, result['listValues']


def test_origin_cannot_read_another_origins_value(tmp):
    del tmp
    case = _gm_two_origin.run_two_origin()['readIsolation']
    assert case['bValue'] == 'DEFAULT', case
    assert case['aValue'] == 'A-value', case


def test_origin_cannot_overwrite_another_origins_value(tmp):
    del tmp
    case = _gm_two_origin.run_two_origin()['overwriteIsolation']
    assert case['aValue'] == 'A-value', case
    assert case['bValue'] == 'B-value', case
    assert len(case['storeKeys']) == 2, case


def test_list_values_shows_only_the_calling_origins_keys(tmp):
    del tmp
    case = _gm_two_origin.run_two_origin()['listIsolation']
    assert case['bKeys'] == [], case
    assert case['aKeys'] == ['a-only'], case


def test_origin_cannot_delete_another_origins_key(tmp):
    del tmp
    case = _gm_two_origin.run_two_origin()['deleteIsolation']
    assert case['aValue'] == 'A-value', case
    assert len(case['storeKeys']) == 1, case


def test_quota_is_per_origin_and_excludes_extension_keys(tmp):
    # The sum covers the origin's own partition only, never daedalus-token.
    del tmp
    case = _gm_two_origin.run_two_origin()['quota']
    assert case['fitsError'] is None, case
    assert case['fitsCalls'] == ['get', 'set'], case
    assert case['crossError'] == 'gm storage quota exceeded', case
    assert case['crossCalls'] == ['get'], case
    assert 'daedalus-token' in case['crossStoreKeys'], case


def test_origin_is_taken_from_location_not_the_message(tmp):
    del tmp
    case = _gm_two_origin.run_two_origin()['spoof']
    assert case['value'] == 'DEFAULT', case
    assert case['aKeys'] == ['secret'], case
    assert case['bKeys'] == ['spoofed'], case


def test_concurrent_setvalue_calls_never_exceed_the_cap(tmp):
    # chrome.storage get -> sum -> set is a read-modify-write, so one origin's
    # writes are serialized.
    del tmp
    case = _gm_two_origin.run_two_origin()['concurrent']
    assert case['total'] <= case['cap'], case
    assert case['refusals'] >= 1, case


def test_cross_tab_same_origin_burst_cannot_exceed_the_cap(tmp):
    # A queue kept per content-script instance would let every tab read the
    # store before any write committed.
    del tmp
    case = _gm_two_origin.run_two_origin()['crossTab']
    assert case['total'] <= case['cap'], case
    assert case['refusals'] >= 1, case


def test_key_length_is_charged_against_the_cap(tmp):
    # Chrome charges QUOTA_BYTES as the JSON of every value plus every key's
    # length.
    del tmp
    case = _gm_two_origin.run_two_origin()['keyLength']
    assert case['total'] <= case['cap'], case
    assert case['refusals'] >= 1, case


def test_cap_near_miss_on_the_value_side(tmp):
    del tmp
    case = _gm_two_origin.run_two_origin()['nearMiss']
    assert case['underError'] is None, case
    assert case['underCalls'] == ['get', 'set'], case
    assert case['overError'] == 'gm storage quota exceeded', case
    assert case['overCalls'] == ['get'], case


def test_map_and_set_are_charged_by_json_form(tmp):
    # Chrome measures the JSON stringification, so a 100k-entry Map is charged
    # as {} (2 bytes).
    del tmp
    case = _gm_two_origin.run_two_origin()['mapSet']
    assert case['mapError'] is None, case
    assert case['mapCalls'] == ['get', 'set'], case
    assert case['setError'] is None, case
    assert case['setCalls'] == ['get', 'set'], case
    assert case['fillError'] is None, case
    assert case['fillCalls'] == ['get', 'set'], case


def test_an_opaque_origin_refuses_gm_storage(tmp):
    del tmp
    case = _gm_two_origin.run_two_origin()['opaque']
    assert case == {
        'get': 'opaque origin', 'set': 'opaque origin',
        'list': 'opaque origin', 'del': 'opaque origin',
    }, case


def test_a_write_that_fits_reaches_set_and_replies_without_error(tmp):
    del tmp
    case = _gm_two_origin.run_two_origin()['fits']
    assert case['error'] is None, case
    assert case['calls'] == ['get', 'set'], case


def test_a_write_past_the_quota_is_refused_and_set_is_not_called(tmp):
    del tmp
    case = _gm_two_origin.run_two_origin()['cross']
    assert case['error'] == 'gm storage quota exceeded', case
    assert case['error'] != 'QUOTA_BYTES quota exceeded', case
    assert case['calls'] == ['get'], case
    assert case['storeKeys'] == [], case


def test_replacing_a_key_is_accounted_old_out_new_in(tmp):
    del tmp
    case = _gm_two_origin.run_two_origin()['replace']
    assert case['error'] is None, case
    assert case['calls'] == ['get', 'set'], case


def test_delete_value_frees_budget_by_recompute(tmp):
    del tmp
    case = _gm_two_origin.run_two_origin()['deleteFrees']
    assert case['refusedError'] == 'gm storage quota exceeded', case
    assert case['refusedCalls'] == ['get'], case
    assert case['acceptedError'] is None, case
    assert case['acceptedCalls'] == ['get', 'set'], case


def test_a_partition_already_over_quota_refuses_every_page_write(tmp):
    del tmp
    case = _gm_two_origin.run_two_origin()['alreadyOver']
    assert case['error'] == 'gm storage quota exceeded', case
    assert case['calls'] == ['get'], case


def test_an_unserialisable_value_is_refused_and_never_reaches_set(tmp):
    del tmp
    case = _gm_two_origin.run_two_origin()['unserialisable']
    assert case['error'] == 'value could not be measured', case
    assert case['calls'] == [], case
    assert case['storeKeys'] == [], case


def test_the_aggregate_cap_bounds_the_sum_over_every_origin(tmp):
    # The threshold is the production constant read from the module.
    del tmp
    case = _gm_two_origin.run_two_origin()['aggregate']
    assert case['declared'] is True, case
    assert case['boundary']['under'] == {
        'error': None, 'calls': ['get', 'set'], 'total': case['cap'] - 1,
    }, case
    assert case['boundary']['on'] == {
        'error': None, 'calls': ['get', 'set'], 'total': case['cap'],
    }, case
    over = case['boundary']['over']
    assert over['error'] == AGGREGATE_ERROR, case
    assert over['calls'] == ['get'], case
    assert over['total'] <= case['cap'], case


def test_concurrent_writes_from_distinct_origins_hold_the_aggregate_cap(tmp):
    # A queue kept per origin would let each origin read the pre-write store
    # and overshoot the aggregate.
    del tmp
    case = _gm_two_origin.run_two_origin()['aggregate']
    assert case['declared'] is True, case
    burst = case['concurrency']
    assert burst['total'] <= case['cap'], case
    assert burst['stored'] == 5, case
    assert burst['refusals'] == 1, case
    # Index 5 is incidental (FIFO order).
    assert burst['errors'][:5] == [None] * 5, case
    assert burst['errors'][5] == AGGREGATE_ERROR, case


def test_the_aggregate_cap_ignores_the_extensions_own_keys(tmp):
    # The sum covers gm: keys alone; the token plus the write exceed the cap
    # here.
    del tmp
    case = _gm_two_origin.run_two_origin()['aggregate']
    assert case['declared'] is True, case
    beside = case['extensionKeys']
    assert beside['error'] is None, case
    assert beside['calls'] == ['get', 'set'], case
    assert beside['total'] <= case['cap'], case
    assert beside['token'] + beside['total'] > case['cap'], case


def test_replacing_a_key_is_charged_once_against_the_aggregate_cap(tmp):
    # The store is close enough to the cap that charging old and new both would
    # refuse.
    del tmp
    case = _gm_two_origin.run_two_origin()['aggregate']
    assert case['declared'] is True, case
    replaced = case['replacement']
    assert replaced['error'] is None, case
    assert replaced['calls'] == ['get', 'set'], case
    assert replaced['after'] == replaced['before'], case
    assert replaced['before'] + replaced['charge'] > case['cap'], case


def test_the_aggregate_cap_charges_the_key_and_the_value_terms(tmp):
    del tmp
    case = _gm_two_origin.run_two_origin()['aggregate']
    assert case['declared'] is True, case
    terms = case['terms']
    assert terms['before'] + terms['incoming'] > case['cap'], case
    assert terms['before'] - terms['keyTerm'] + terms['incoming'] \
        <= case['cap'], case
    assert terms['error'] == AGGREGATE_ERROR, case
    assert terms['calls'] == ['get'], case
    assert terms['after'] == terms['before'], case


def test_each_cap_refuses_with_its_own_distinguishable_message(tmp):
    del tmp
    result = _gm_two_origin.run_two_origin()
    aggregate = result['aggregate']
    assert aggregate['declared'] is True, aggregate
    assert aggregate['boundary']['over']['error'] == AGGREGATE_ERROR, aggregate
    assert result['cross']['error'] == ORIGIN_ERROR, result['cross']
    assert AGGREGATE_ERROR != ORIGIN_ERROR, (AGGREGATE_ERROR, ORIGIN_ERROR)
    assert AGGREGATE_ERROR != 'QUOTA_BYTES quota exceeded', AGGREGATE_ERROR


def test_one_origins_burst_cannot_starve_another_origins_write(tmp):
    # An origin's turn ends when its write commits, so the bystander lands in
    # the flood's first round.
    del tmp
    case = _gm_two_origin.run_two_origin()['admission']['rotation']
    order = case['order']
    assert case['answered'] == case['submitted'] == 6, case
    assert order == ['f0', 'b', 'f1', 'f2', 'f3', 'f4'], case
    assert order.count('b') == 1, case
    assert order.index('b') == 1, case
    assert order[-1] != 'b', case


def test_writes_from_one_origin_commit_in_submission_order(tmp):
    # The rotation is consulted only when another origin is waiting.
    del tmp
    case = _gm_two_origin.run_two_origin()['admission']['singleOrigin']
    assert case['order'] == ['s0', 's1', 's2', 's3'], case
    assert case['answered'] == case['submitted'] == 4, case


def test_an_origin_that_drained_rejoins_the_rotation_at_the_back(tmp):
    # A drained origin leaves the rotation, so a page cannot keep its place by
    # going quiet and returning.
    del tmp
    case = _gm_two_origin.run_two_origin()['admission']['rejoin']
    assert case['answered'] == case['submitted'] == 8, case
    assert case['order'] == [
        'a0', 'b0', 'a1', 'a2', 'a3', 'b1', 'c0', 'a4'], case
    assert case['order'].index('a3') < case['order'].index('a4'), case


def test_a_lone_write_runs_at_once_on_an_empty_queue(tmp):
    del tmp
    case = _gm_two_origin.run_two_origin()['admission']['idle']
    assert case['order'] == ['i0', 'i1'], case
    assert case['answered'] == case['submitted'] == 2, case


def test_a_storage_callback_entered_twice_still_serialises_writes(tmp):
    # Three writes are charged so they do not all fit: a second release would
    # admit all three. Which one is refused is the rotation's business; that
    # exactly one is, is the property.
    del tmp
    case = _gm_two_origin.run_two_origin()['admission']['doubleCallback']
    assert case['errors'].count(None) == 2, case
    assert case['errors'].count(AGGREGATE_ERROR) == 1, case
    assert case['seeded'] + 3 * case['charge'] > case['cap'], case
    assert case['total'] == case['seeded'] + 2 * case['charge'], case
