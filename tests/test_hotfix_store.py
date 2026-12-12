#!/usr/bin/env python3
"""The hotfix record's byte bound: overflow is refused whole and never reaches
storage."""
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _boundary import run_extension_hotfix_quota  # noqa: E402
from _repo import EXTENSION_ROOT, declared_version  # noqa: E402

HOTFIX_KEY = 'daedalus-hotfixes'

VERSION = declared_version()
# Chrome's documented QUOTA_BYTES for `local`.
CHROME_AREA_BYTES = 10 * 1024 * 1024
# An allowlist entry is a JSON string in an array: its length plus two quotes
# and a comma. The ledger term is the 22 KB the worker comments name for 1000
# `<ms>_<counter>` delivery ids.
CANONICAL_ORIGIN = 'https://example.com'
JSON_ENTRY_OVERHEAD = 3
LEDGER_TERM_BYTES = 22 * 1000


def _declared(source, name):
    match = re.search(rf'const {name} = ([0-9 *]+);', source)
    assert match, f'{name} is not declared as a product of integers'
    product = 1
    for factor in match.group(1).split('*'):
        product *= int(factor.strip())
    return product


def _hotfix_quota():
    return _declared(
        (EXTENSION_ROOT / 'worker' / 'hotfixes.js').read_text(
            encoding='utf-8'), 'HOTFIX_QUOTA_BYTES')


def _segment_origin_cap():
    return _declared(
        (EXTENSION_ROOT / 'worker' / 'segment_mint.js').read_text(
            encoding='utf-8'), 'SEGMENT_ORIGIN_CAP')


def _charge(version, fixes):
    # Chrome charges the JSON of each value plus each key's length. Kept
    # independent of production's measure so a change to it shows as a
    # disagreement.
    return len(_stringify({'version': version, 'fixes': fixes}).encode(
        'utf-8')) + len(HOTFIX_KEY.encode('utf-8'))


def _stringify(value):
    return json.dumps(value, separators=(',', ':'))


def _code_length_for(version, seeds, fix_id, permanent, target):
    length = max(0, target - _charge(version, seeds)
                 - len(_stringify(fix_id).encode('utf-8')) - 60)
    for _unused in range(3):
        fix = {'id': fix_id, 'code': 'x' * length, 'ts': 1700000000000,
               'permanent': permanent}
        length = max(0, length + target - _charge(version, seeds + [fix]))
    return length


def _plan(steps, cap=None, version=VERSION):
    return {'cap': cap or _hotfix_quota(), 'version': version,
            'steps': steps}


def test_the_hotfix_store_refuses_a_record_that_would_cross_the_cap(tmp):
    """One byte over is refused, with an error that names the limit."""
    del tmp
    quota = _hotfix_quota()
    seed = [{'id': 'base', 'codeLength': 100, 'permanent': False}]
    seeded = [{'id': 'base', 'code': 'x' * 100, 'ts': 1700000000000,
               'permanent': False}]
    for label, delta, expect in (('one over the cap', 1, 'refused'),
                                 ('exactly on the cap', 0, 'admitted')):
        fix_id = label.replace(' ', '-')
        incoming = _code_length_for(
            VERSION, seeded, fix_id, False, quota + delta)
        plan = _plan([{'id': fix_id,
                       'codeLength': incoming, 'seed': seed}])
        actual = run_extension_hotfix_quota(plan)
        assert len(actual) == 1, actual
        step = actual[0]
        assert step['projected'] == quota + delta, step
        if expect == 'refused':
            assert step['result'] is None, step
            assert step['error'] and str(quota) in step['error'], step
            # Nothing was evicted to make room.
            assert step['fixes'] == [
                {'id': 'base', 'codeLength': 100, 'permanent': False}], step
        else:
            assert step['error'] is None, step
            assert step['result']['stored'] == fix_id, step
            assert [fix['id'] for fix in step['fixes']] == [
                'base', fix_id], step


def test_a_small_fix_onto_a_full_record_is_refused_by_the_record_charge(tmp):
    """The charge is the whole record, not the code that arrives."""
    del tmp
    quota = _hotfix_quota()
    full = _code_length_for(VERSION, [], 'full', False, quota - 1)
    seed = [{'id': 'full', 'codeLength': full, 'permanent': False}]
    plan = _plan([{'id': 'small', 'codeLength': 10, 'seed': seed}])
    step = run_extension_hotfix_quota(plan)[0]
    assert step['projected'] > quota, step
    assert 10 < quota, step
    assert step['error'] and str(quota) in step['error'], step
    assert step['result'] is None, step
    assert [fix['id'] for fix in step['fixes']] == ['full'], step


def test_a_single_fix_larger_than_the_cap_is_refused_not_truncated(tmp):
    """A fix whose code alone exceeds the cap is refused whole."""
    del tmp
    quota = _hotfix_quota()
    plan = _plan([{'id': 'huge', 'codeLength': quota + 1,
                   'permanent': False}])
    actual = run_extension_hotfix_quota(plan)
    step = actual[0]
    assert step['result'] is None, step
    assert step['error'] and str(quota) in step['error'], step
    assert step['fixes'] == [], step
    assert step['charge'] == _charge(VERSION, []), step


def test_a_replacing_fix_is_charged_after_the_old_one_is_filtered_out(tmp):
    """A replacement is charged without the old entry, which the worker filters
    out first."""
    del tmp
    quota = _hotfix_quota()
    old = {'id': 'replace', 'code': 'x' * 100, 'ts': 1700000000000,
           'permanent': False}
    other = {'id': 'other', 'code': 'x' * 100, 'ts': 1700000000000,
             'permanent': False}
    seeds = [old, other]
    base = _charge(VERSION, seeds)
    assert base <= quota, base
    incoming = _code_length_for(
        VERSION, [other], 'replace', False, quota)
    replaced = dict(old, code='x' * incoming)
    assert _charge(VERSION, [other, replaced]) <= quota
    assert _charge(VERSION, seeds + [replaced]) > quota
    plan = _plan([{'id': 'replace', 'codeLength': incoming,
                   'seed': [{'id': 'other', 'codeLength': 100,
                             'permanent': False},
                            {'id': 'replace', 'codeLength': 100,
                             'permanent': False}]}])
    step = run_extension_hotfix_quota(plan)[0]
    assert step['error'] is None, step
    assert step['result']['stored'] == 'replace', step
    assert {fix['id'] for fix in step['fixes']} == {'other', 'replace'}, step
    assert [fix for fix in step['fixes']
            if fix['id'] == 'replace'][0]['codeLength'] == incoming, step


def test_a_refused_store_releases_the_lock_for_the_next_operation(tmp):
    """A refusal releases the serializer: a clear and a store dispatched after
    it both complete."""
    del tmp
    quota = _hotfix_quota()
    seed = [{'id': 'resident', 'codeLength': 100, 'permanent': False}]
    over = _code_length_for(VERSION, seed, 'too-big', False, quota + 1)
    small = _code_length_for(VERSION, [], 'after', False, quota // 2)
    plan = _plan([
        {'id': 'too-big', 'codeLength': over, 'seed': seed},
        {'id': 'resident', 'clear': True},
        {'id': 'after', 'codeLength': small},
    ])
    refused, cleared, admitted = run_extension_hotfix_quota(plan)
    assert refused['error'] and str(quota) in refused['error'], refused
    assert refused['result'] is None, refused
    # The refusal left the seeded fix in place; the clear removed it.
    assert cleared['error'] is None, cleared
    assert cleared['result'] == {'cleared': 'resident', 'found': True,
                                 'remaining': 0}, cleared
    assert admitted['error'] is None, admitted
    assert admitted['result'] == {'stored': 'after', 'total': 1,
                                  'permanent': False, 'match': None}, admitted
    assert [fix['id'] for fix in admitted['fixes']] == ['after'], admitted


def test_the_two_quotas_leave_the_reserve_the_comment_promises(tmp):
    """The GM and hotfix caps leave Chrome's 3 MiB reserve, and the allowlist
    stays under the ledger term."""
    del tmp
    gm_total = _declared(
        (EXTENSION_ROOT / 'worker' / 'gm_storage.js').read_text(
            encoding='utf-8'), 'GM_TOTAL_QUOTA_BYTES')
    hotfix_quota = _hotfix_quota()
    assert gm_total > 0, gm_total
    assert hotfix_quota > 0, hotfix_quota
    assert gm_total + hotfix_quota <= CHROME_AREA_BYTES, (
        f'GM_TOTAL_QUOTA_BYTES ({gm_total}) + HOTFIX_QUOTA_BYTES '
        f'({hotfix_quota}) exceeds Chrome\'s local area '
        f'({CHROME_AREA_BYTES})')
    assert CHROME_AREA_BYTES - gm_total - hotfix_quota == 3 * 1024 * 1024, (
        'the reserve the worker comments promise is no longer 3 MiB')
    origin_cap = _segment_origin_cap()
    assert origin_cap > 0, origin_cap
    per_entry = len(CANONICAL_ORIGIN) + JSON_ENTRY_OVERHEAD
    allowlist_term = origin_cap * per_entry
    assert allowlist_term < LEDGER_TERM_BYTES, (
        f'SEGMENT_ORIGIN_CAP ({origin_cap}) at {per_entry} bytes per '
        f'entry ({allowlist_term} bytes) is no longer under the '
        f'delivery-id ledger\'s term ({LEDGER_TERM_BYTES} bytes) the '
        'worker comments size the 3 MiB reserve against')
