#!/usr/bin/env python3
"""Removing a fix's site scope through the boolean `clearScope` field, never
through the scope slot."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _hotfixharness import run_hotfix_case  # noqa: E402
from test_hotfix_scope import (  # noqa: E402
    ELSEWHERE, FILE_SCOPE, FIX, SCOPE, SITE, _delivered, _errors, _logs)


# An empty pattern in the scope slot would be swallowed by the
# unparseable-pattern refusal, so the clear is a boolean beside `match`, shaped
# like `permanent`.
CLEAR_FIELD = 'clearScope'


def test_a_clear_that_is_not_a_boolean_is_refused(tmp):
    # The clear is read as `=== true`; `1` or `'true'` must fail closed rather
    # than succeed and silently keep the scope. `handleSetPermanent` refuses a
    # non-boolean `permanent` the same way.
    del tmp
    seed = {'id': 'fix1', 'code': FIX, 'match': SCOPE, 'permanent': False}
    for value in ('true', 1):
        outcome = run_hotfix_case({
            'documents': [SITE], 'ask': False, 'fixes': [seed],
            'store': [{'id': 'store-truthy', 'fixId': 'fix1',
                       'code': 'clobbered', CLEAR_FIELD: value}],
        })
        assert outcome['record'] == [seed], (value, outcome)
        assert outcome['posted'][0]['error'], (value, outcome)
        assert outcome['posted'][0]['result'] is None, (value, outcome)
    # Anti-vacuity: real booleans are accepted, and `false` means "leave the
    # scope alone".
    accepted = run_hotfix_case({
        'documents': [SITE], 'ask': False, 'fixes': [seed],
        'store': [
            {'id': 'store-truthy', 'fixId': 'fix1', 'code': 'clobbered',
             CLEAR_FIELD: 'true'},
            {'id': 'store-true', 'fixId': 'fix1', 'code': '2',
             CLEAR_FIELD: True},
            {'id': 'store-false', 'fixId': 'fix1', 'code': '3',
             CLEAR_FIELD: False},
        ],
    })
    posted = {row['id']: row for row in accepted['posted']}
    errors = [row['error'] for row in accepted['posted']]
    assert errors[1:] == [None, None], accepted
    assert 'clearScope' in errors[0], accepted
    assert posted['store-true']['result']['match'] is None, accepted
    assert posted['store-false']['result']['match'] is None, accepted


def test_a_null_match_is_absent_rather_than_a_refusal_or_a_clear(tmp):
    # `match` folds `null` into "absent" (keeps the scope, no refusal) while
    # `clearScope` refuses any present non-boolean, `null` included; a null
    # `match` beside a true clear still clears. The architecture reference in
    # `AGENTS.md` states this asymmetry.
    del tmp
    seed = {'id': 'fix1', 'code': FIX, 'match': SCOPE, 'permanent': False}
    keeps = run_hotfix_case({
        'documents': [SITE], 'ask': False, 'fixes': [seed],
        'store': [{'id': 'store-null', 'fixId': 'fix1', 'code': '2',
                   'match': None}],
    })
    assert keeps['posted'][0]['error'] is None, keeps
    assert keeps['posted'][0]['result']['match'] == SCOPE, keeps
    assert keeps['stored'] == [{'id': 'fix1', 'match': SCOPE}], keeps
    clears = run_hotfix_case({
        'documents': [SITE], 'ask': False, 'fixes': [seed],
        'store': [{'id': 'store-null-clear', 'fixId': 'fix1', 'code': '2',
                   'match': None, CLEAR_FIELD: True}],
    })
    assert clears['posted'][0]['error'] is None, clears
    assert clears['posted'][0]['result']['match'] is None, clears
    assert clears['stored'] == [{'id': 'fix1', 'match': None}], clears
    # `null` is a refusal in the clear's own field.
    refused = run_hotfix_case({
        'documents': [SITE], 'ask': False, 'fixes': [seed],
        'store': [{'id': 'store-null-clear', 'fixId': 'fix1',
                   'code': 'clobbered', CLEAR_FIELD: None}],
    })
    assert refused['record'] == [seed], refused
    assert refused['posted'][0]['error'], refused


def test_a_cleared_scope_runs_the_fix_where_the_scope_had_excluded_it(tmp):
    # C12: read on a page the scope had excluded, since a page it allowed would
    # run the fix either way. Clear-then-restore would throw the operator's
    # code away with the scope.
    del tmp
    seeded = {
        'documents': [ELSEWHERE], 'current': 0, 'asker': 0,
        'fixes': [{'id': 'fix1', 'code': FIX, 'match': SCOPE}],
    }
    cleared = run_hotfix_case(dict(seeded, store=[
        {'id': 'store-clear', 'fixId': 'fix1', 'code': FIX,
         CLEAR_FIELD: True},
    ]))
    # Anti-vacuity: with no store the scope still keeps the fix off.
    scoped = run_hotfix_case(dict(seeded, store=[]))
    assert _delivered(scoped) == {}, scoped
    assert 'skipped 1 hotfix(es) by site scope' in ' '.join(_logs(scoped)), (
        scoped)

    posted = {row['id']: row for row in cleared['posted']}
    assert posted['store-clear']['error'] is None, cleared
    assert posted['store-clear']['result']['match'] is None, cleared
    # A store rebuilding the record from the command alone would demote this
    # permanent fix.
    assert posted['store-clear']['result']['permanent'] is True, cleared
    row = cleared['record'][0]
    assert (row['id'], row['code'], row['permanent']) == (
        'fix1', FIX, True), cleared
    # No clear spelling and no empty pattern is left in the scope position.
    assert 'match' not in row, cleared
    assert cleared['stored'] == [{'id': 'fix1', 'match': None}], cleared
    assert _delivered(cleared) == {'doc-1': ['fix1']}, cleared
    assert not [line for line in _logs(cleared)
                if 'by site scope' in line], cleared
    assert not _errors(cleared), cleared


def test_the_clear_spelling_is_refused_in_the_scope_slot(tmp):
    # C13: a boolean in the scope slot is not a match pattern and is refused;
    # otherwise the clear could double as a scope value.
    del tmp
    seed = {'id': 'fix1', 'code': FIX, 'match': SCOPE, 'permanent': False}
    as_scope = {'id': 'store-as-scope', 'fixId': 'fix1',
                'code': 'clobbered', 'match': True}
    refused = run_hotfix_case({
        'documents': [SITE], 'ask': False, 'fixes': [seed],
        'store': [as_scope],
    })
    assert refused['record'] == [seed], refused
    assert refused['posted'][0]['error'], refused
    assert refused['posted'][0]['result'] is None, refused
    # Anti-vacuity: a parseable pattern in the same slot is stored.
    accepted = run_hotfix_case({
        'documents': [SITE], 'ask': False, 'fixes': [seed],
        'store': [as_scope,
                  {'id': 'store-pattern', 'fixId': 'fix1', 'code': 'kept',
                   'match': FILE_SCOPE}],
    })
    row = accepted['record'][0]
    assert (row['code'], row['match']) == ('kept', FILE_SCOPE), accepted
    assert not isinstance(row['match'], bool), accepted


def test_an_absent_scope_is_kept_and_a_clear_is_not_swallowed_by_it(tmp):
    # C14: an empty-pattern clear would be refused as unparseable,
    # indistinguishable from "leave the scope alone". One fix id runs absent,
    # clear, absent-after-clear (must not resurrect the scope) and rescope; the
    # rescope keeps "keeps" from passing on a store that never updates scope.
    del tmp
    outcome = run_hotfix_case({
        'documents': [SITE],
        'ask': False,
        'fixes': [{'id': 'fix1', 'code': FIX, 'match': SCOPE,
                   'permanent': False}],
        'store': [
            {'id': 'store-absent', 'fixId': 'fix1', 'code': '2'},
            {'id': 'store-clear', 'fixId': 'fix1', 'code': '3',
             CLEAR_FIELD: True},
            {'id': 'store-absent-again', 'fixId': 'fix1', 'code': '4'},
            {'id': 'store-rescoped', 'fixId': 'fix1', 'code': '5',
             'match': FILE_SCOPE},
        ],
    })
    posted = {row['id']: row for row in outcome['posted']}
    assert [row['error'] for row in outcome['posted']] == [None] * 4, outcome
    assert posted['store-absent']['result']['match'] == SCOPE, outcome
    assert posted['store-clear']['result']['match'] is None, outcome
    assert posted['store-absent-again']['result']['match'] is None, outcome
    assert posted['store-rescoped']['result']['match'] == FILE_SCOPE, outcome
    # A clear removes the scope, never the fix.
    assert outcome['record'][0]['code'] == '5', outcome
    assert outcome['stored'] == [{'id': 'fix1', 'match': FILE_SCOPE}], outcome


def test_a_clear_alongside_a_pattern_is_refused(tmp):
    # Contradictory instructions are refused, not ranked: honouring either
    # leaves a scope the operator believes is set.
    del tmp
    seed = {'id': 'fix1', 'code': FIX, 'match': SCOPE, 'permanent': False}
    outcome = run_hotfix_case({
        'documents': [SITE], 'ask': False, 'fixes': [seed],
        'store': [{'id': 'store-both', 'fixId': 'fix1', 'code': 'clobbered',
                   'match': FILE_SCOPE, CLEAR_FIELD: True}],
    })
    assert outcome['record'] == [seed], outcome
    assert outcome['posted'][0]['error'], outcome
    assert outcome['posted'][0]['result'] is None, outcome


def test_an_unparseable_pattern_is_still_refused_with_the_record_intact(tmp):
    # C14 refusal half: the refusal lands before the record is read; the
    # accepted store keeps the control from passing on a store that writes
    # nothing.
    del tmp
    seed = {'id': 'fix1', 'code': FIX, 'match': SCOPE, 'permanent': False}
    bad = {'id': 'store-bad', 'fixId': 'fix1', 'code': 'clobbered',
           'match': 'ht!tp:/nonsense'}
    refused = run_hotfix_case({
        'documents': [SITE], 'ask': False, 'fixes': [seed], 'store': [bad],
    })
    assert refused['record'] == [seed], refused
    assert refused['posted'][0]['error'], refused
    assert refused['posted'][0]['result'] is None, refused
    accepted = run_hotfix_case({
        'documents': [SITE], 'ask': False, 'fixes': [seed],
        'store': [bad,
                  {'id': 'store-pattern', 'fixId': 'fix1', 'code': 'kept',
                   'match': FILE_SCOPE}],
    })
    row = accepted['record'][0]
    assert (row['code'], row['match']) == ('kept', FILE_SCOPE), accepted
