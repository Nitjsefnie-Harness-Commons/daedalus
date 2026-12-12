#!/usr/bin/env python3
"""Behavioural controls for the worker's hotfix command handlers, driven
through `dispatchCommand`."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _hotfixharness import run_hotfix_case  # noqa: E402
from _repo import EXTENSION_ROOT  # noqa: E402

SITE = 'https://shop.example.com/cart'
CODE = "daedalusHits.push('fix1')"
# No shipped `VERSION` can equal this, so `list-hotfixes` tells "key gone" from
# "record left".
FIXTURE_VERSION = '0.00.0-fixture'
# Anchor on the error name, not the message prose: node prints `name: message`
# and a reword keeps the name.
CASE_SHAPE_REFUSED = 'CaseShapeRefused'


def _declared(source_path, name):
    source = source_path.read_text(encoding='utf-8')
    match = re.search(rf"const {name} = '([^']+)';", source)
    assert match, f'{source_path.name} declares no {name}'
    return match.group(1)


def _version():
    # Read from the source so a stale build-time version fails instead of
    # agreeing with a test constant.
    return _declared(EXTENSION_ROOT / 'background.js', 'VERSION')


def _record_key():
    # Read from the worker so the planted storage fault hits the worker's own
    # key, not a test literal.
    return _declared(EXTENSION_ROOT / 'worker' / 'hotfixes.js', 'HOTFIX_KEY')


def _run_commands(commands, fixes=(), **case):
    return run_hotfix_case(dict(
        {'documents': [SITE], 'ask': False, 'fixes': list(fixes)},
        commands=commands, **case))


def _rows(outcome):
    return {row['id']: row for row in outcome['posted']}


def _flags(outcome):
    return [(fix['id'], fix.get('permanent')) for fix in outcome['record']]


# `permanent` is explicit on both: the harness default equals "permanent" here.
MIXED = [{'id': 'kept', 'code': CODE, 'permanent': True},
         {'id': 'dropped', 'code': CODE, 'permanent': False}]
# Reaches "record absent" through the worker; the harness copies each command,
# so this is never mutated.
DROP_RECORD = {'id': 'remove', 'type': 'clear-all-hotfixes',
               'includePermanent': True}
# The `fixId`s tell the two apart if a case ever got past the both-keys
# refusal.
COMMAND_FIX = {'id': 'via-commands', 'fixId': 'first', 'code': CODE}
STORE_FIX = {'id': 'via-store', 'fixId': 'second', 'code': CODE}


def test_a_store_naming_no_fix_id_or_no_code_is_refused(tmp):
    # The refusal lands before the record is read; the final accepted store
    # shows the refusals read the command, not the record.
    del tmp
    seed = [{'id': 'resident', 'code': CODE, 'permanent': False}]
    refusals = [
        {'id': 'no-fix-id', 'code': CODE},
        {'id': 'no-code', 'fixId': 'resident'},
        {'id': 'empty-code', 'fixId': 'resident', 'code': ''},
    ]
    refused = _run_commands(refusals, seed)
    assert [row['id'] for row in refused['posted']] == [
        'no-fix-id', 'no-code', 'empty-code'], refused
    for row in refused['posted']:
        assert row['error'] == 'Missing fixId or code', refused
        assert row['result'] is None, refused
    assert _flags(refused) == [('resident', False)], refused
    # Anti-vacuity: a store that refused everything would also leave the record
    # untouched.
    accepted = _run_commands(refusals + [
        {'id': 'complete', 'fixId': 'resident', 'code': '2'}], seed)
    row = _rows(accepted)['complete']
    assert row['error'] is None, accepted
    assert row['result']['stored'] == 'resident', accepted
    assert accepted['record'][0]['code'] == '2', accepted


def test_a_clear_naming_no_fix_id_is_refused(tmp):
    # `found: false` is a real answer for an unheld id; a command with no id at
    # all is refused.
    del tmp
    seed = [{'id': 'resident', 'code': CODE, 'permanent': False}]
    refused = _run_commands([{'id': 'no-fix-id', 'type': 'clear-hotfix'}],
                            seed)
    assert refused['posted'][0]['error'] == 'Missing fixId', refused
    assert refused['posted'][0]['result'] is None, refused
    assert _flags(refused) == [('resident', False)], refused
    # An unheld id is answered, not refused, so the refusal above reads the
    # absent field and not the absent fix.
    absent = _run_commands([{'id': 'unknown', 'type': 'clear-hotfix',
                             'fixId': 'never-stored'}], seed)
    assert absent['posted'][0]['error'] is None, absent
    assert _flags(absent) == [('resident', False)], absent


def test_a_clear_of_an_id_the_record_does_not_hold_says_so(tmp):
    # `remaining` is what an operator reads to see whether anything went. The
    # no-record half hits the clear's early return, a different line from the
    # filter; its state is made by the worker's own `includePermanent` clear.
    del tmp
    outcome = _run_commands([{'id': 'clear-misspelled', 'type': 'clear-hotfix',
                              'fixId': 'keptt'}], MIXED)
    row = _rows(outcome)['clear-misspelled']
    assert row['error'] is None, outcome
    assert _flags(outcome) == [('kept', True), ('dropped', False)], outcome
    assert row['result'] == {'cleared': 'keptt', 'found': False,
                             'remaining': 2}, outcome
    no_record = _run_commands([DROP_RECORD,
                               {'id': 'clear-no-record',
                                'type': 'clear-hotfix',
                                'fixId': 'kept'}], MIXED)
    row = _rows(no_record)['clear-no-record']
    assert row['error'] is None, no_record
    assert row['result'] == {'cleared': 'kept', 'found': False}, no_record
    assert no_record['record'] == [], no_record
    # Anti-vacuity: a handler answering `found: false` for everything fails
    # here.
    with_record = _run_commands([{'id': 'clear-present',
                                  'type': 'clear-hotfix',
                                  'fixId': 'kept'}], MIXED)
    assert _rows(with_record)['clear-present']['result'] == {
        'cleared': 'kept', 'found': True, 'remaining': 1}, with_record


def test_a_clear_removes_the_fix_it_names_and_leaves_the_others(tmp):
    # A filter comparing anything but the id would empty the record, so assert
    # both the removal and the survivor.
    del tmp
    outcome = _run_commands([{'id': 'clear-one', 'type': 'clear-hotfix',
                              'fixId': 'dropped'}], MIXED)
    row = _rows(outcome)['clear-one']
    assert row['error'] is None, outcome
    assert row['result'] == {'cleared': 'dropped', 'found': True,
                             'remaining': 1}, outcome
    assert _flags(outcome) == [('kept', True)], outcome


def test_a_read_the_store_refuses_answers_with_the_reason(tmp):
    # The lock is held across the read, so a refused read takes the failure
    # path with nothing half-applied.
    del tmp
    refused = _run_commands([{'id': 'clear', 'type': 'clear-hotfix',
                              'fixId': 'dropped'}], MIXED,
                            storageReadFails=_record_key())
    assert refused['posted'][0]['error'] == (
        'storage read refused for ' + _record_key()), refused
    assert refused['posted'][0]['result'] is None, refused
    assert _flags(refused) == [('kept', True), ('dropped', False)], refused
    # Anti-vacuity: the same clear with no fault.
    clear = _run_commands([{'id': 'clear', 'type': 'clear-hotfix',
                            'fixId': 'dropped'}], MIXED)
    assert clear['posted'][0]['error'] is None, clear
    assert _flags(clear) == [('kept', True)], clear


def test_clear_all_keeps_the_permanent_fixes_and_drops_the_rest(tmp):
    # `permanent` makes a fix outlive an extension upgrade; the seeded pair
    # fails a handler that drops everything or keeps everything.
    del tmp
    outcome = _run_commands([{'id': 'clear-all',
                              'type': 'clear-all-hotfixes'}], MIXED)
    row = _rows(outcome)['clear-all']
    assert row['error'] is None, outcome
    assert row['result'] == {'cleared': True, 'removed': 1, 'kept': 1}, outcome
    assert _flags(outcome) == [('kept', True)], outcome


def test_clear_all_with_include_permanent_removes_the_whole_record(tmp):
    # The two rows differ in one boolean and leave opposite records, which pins
    # the flag's meaning.
    del tmp
    kept = _run_commands([{'id': 'without',
                           'type': 'clear-all-hotfixes'}], MIXED)
    assert _flags(kept) == [('kept', True)], kept
    cleared = _run_commands([{'id': 'with', 'type': 'clear-all-hotfixes',
                              'includePermanent': True}], MIXED)
    row = _rows(cleared)['with']
    assert row['error'] is None, cleared
    assert row['result'] == {
        'cleared': True, 'includePermanent': True}, cleared
    assert cleared['record'] == [], cleared
    # The flag is read as `=== true`: a string is an ordinary clear, not a
    # silent clear of permanent fixes.
    truthy = _run_commands([{'id': 'truthy', 'type': 'clear-all-hotfixes',
                             'includePermanent': 'true'}], MIXED)
    assert truthy['posted'][0]['error'] is None, truthy
    assert truthy['record'] == [{'id': 'kept', 'code': CODE,
                                 'permanent': True}], truthy


def test_clear_all_of_a_record_with_nothing_to_keep_removes_the_key(tmp):
    # An empty record and an absent one look alike through the stored fixes, so
    # `list-hotfixes` tells them apart: absent answers the worker's version, a
    # leftover record the version that wrote it. `_eligibleHotfixes` compares
    # that version, so a leftover empty record would gate replay needlessly.
    del tmp
    assert FIXTURE_VERSION != _version(), (
        'the seeded version must differ from the worker\'s, or this control '
        'reads a record left behind as a key that is gone')
    ordinary = _run_commands(
        [{'id': 'clear-all', 'type': 'clear-all-hotfixes'},
         {'id': 'list', 'type': 'list-hotfixes'}],
        [MIXED[1], dict(MIXED[1], id='also-ordinary')],
        recordVersion=FIXTURE_VERSION)
    row = _rows(ordinary)['clear-all']
    assert row['error'] is None, ordinary
    assert row['result'] == {
        'cleared': True, 'removed': 2, 'kept': 0}, ordinary
    assert ordinary['record'] == [], ordinary
    assert _rows(ordinary)['list']['result'] == {
        'version': _version(), 'fixes': []}, ordinary
    absent = _run_commands([DROP_RECORD,
                            {'id': 'clear-all',
                             'type': 'clear-all-hotfixes'}], MIXED)
    row = _rows(absent)['clear-all']
    assert row['error'] is None, absent
    assert row['result'] == {'cleared': True, 'kept': 0}, absent


def test_clear_all_whose_record_read_is_refused_answers_with_the_reason(tmp):
    # A throwing read takes the catch arm, and the filter never runs.
    del tmp
    refused = _run_commands([{'id': 'clear-all',
                              'type': 'clear-all-hotfixes'}],
                            MIXED, storageReadFails=_record_key())
    assert refused['posted'][0]['error'] == (
        'storage read refused for ' + _record_key()), refused
    assert refused['posted'][0]['result'] is None, refused
    assert _flags(refused) == [('kept', True), ('dropped', False)], refused


def test_set_permanent_requires_a_fix_id_and_a_boolean(tmp):
    # The flag is type-tested, so a string is refused while boolean `false`
    # must be acted on.
    del tmp
    seed = [{'id': 'resident', 'code': CODE, 'permanent': True}]
    refusals = [
        {'id': 'no-fix-id', 'type': 'set-permanent', 'permanent': False},
        {'id': 'no-flag', 'type': 'set-permanent', 'fixId': 'resident'},
        {'id': 'string-flag', 'type': 'set-permanent', 'fixId': 'resident',
         'permanent': 'true'},
    ]
    refused = _run_commands(refusals, seed)
    for row in refused['posted']:
        assert row['error'] == 'Missing fixId or permanent (bool)', refused
        assert row['result'] is None, refused
    assert _flags(refused) == [('resident', True)], refused
    demoted = _run_commands(refusals + [
        {'id': 'demote', 'type': 'set-permanent', 'fixId': 'resident',
         'permanent': False}], seed)
    row = _rows(demoted)['demote']
    assert row['error'] is None, demoted
    assert row['result'] == {'id': 'resident', 'permanent': False,
                             'found': True}, demoted
    assert _flags(demoted) == [('resident', False)], demoted


def test_set_permanent_flips_the_flag_and_never_removes_the_fix(tmp):
    # Demoting turns off upgrade survival only; a handler rebuilding the entry
    # from the command would drop the scope and widen the fix to every site.
    del tmp
    scoped = [dict(MIXED[0], match='*://shop.example.com/*'),
              MIXED[1]]
    outcome = _run_commands([{'id': 'demote', 'type': 'set-permanent',
                              'fixId': 'kept', 'permanent': False}], scoped)
    row = _rows(outcome)['demote']
    assert row['error'] is None, outcome
    assert row['result'] == {'id': 'kept', 'permanent': False,
                             'found': True}, outcome
    assert _flags(outcome) == [('kept', False), ('dropped', False)], outcome
    assert outcome['record'][0]['code'] == CODE, outcome
    assert outcome['record'][0]['match'] == '*://shop.example.com/*', outcome
    assert outcome['stored'] == [
        {'id': 'kept', 'match': '*://shop.example.com/*'},
        {'id': 'dropped', 'match': None}], outcome


def test_set_permanent_reports_an_id_the_record_does_not_hold(tmp):
    # The no-record state is made by the `includePermanent` clear, not built by
    # the case.
    del tmp
    unknown = _run_commands([{'id': 'unknown', 'type': 'set-permanent',
                              'fixId': 'never-stored',
                              'permanent': True}], MIXED)
    row = _rows(unknown)['unknown']
    assert row['error'] is None, unknown
    assert row['result'] == {'id': 'never-stored', 'permanent': True,
                             'found': False}, unknown
    assert _flags(unknown) == [('kept', True), ('dropped', False)], unknown
    absent = _run_commands([DROP_RECORD,
                            {'id': 'no-record', 'type': 'set-permanent',
                             'fixId': 'kept', 'permanent': True}], MIXED)
    row = _rows(absent)['no-record']
    assert row['error'] is None, absent
    assert row['result'] == {'id': 'kept', 'permanent': True,
                             'found': False}, absent


def test_set_permanent_whose_record_read_is_refused_answers_the_reason(tmp):
    del tmp
    refused = _run_commands([{'id': 'promote', 'type': 'set-permanent',
                              'fixId': 'dropped', 'permanent': True}], MIXED,
                            storageReadFails=_record_key())
    assert refused['posted'][0]['error'] == (
        'storage read refused for ' + _record_key()), refused
    assert refused['posted'][0]['result'] is None, refused
    assert _flags(refused) == [('kept', True), ('dropped', False)], refused


def test_list_hotfixes_answers_the_record_the_store_wrote(tmp):
    # The record comes from two real `store-hotfix` commands; the version is
    # the shipped worker's, read from source.
    del tmp
    outcome = _run_commands([
        {'id': 'store-one', 'fixId': 'first', 'code': CODE,
         'match': '*://shop.example.com/*'},
        {'id': 'store-two', 'fixId': 'second', 'code': CODE},
        {'id': 'list', 'type': 'list-hotfixes'},
    ])
    row = _rows(outcome)['list']
    assert row['error'] is None, outcome
    assert [fix['id'] for fix in row['result']['fixes']] == [
        'first', 'second'], outcome
    assert [fix['code'] for fix in row['result']['fixes']] == [
        CODE, CODE], outcome
    assert row['result']['version'] == _version(), outcome
    assert row['result']['fixes'][0]['match'] == '*://shop.example.com/*', (
        outcome)


def test_list_hotfixes_answers_an_empty_record_when_there_is_none(tmp):
    # The leftover-record half proves the handler reads the record: always
    # answering `_version()` would pass the first half alone.
    del tmp
    outcome = _run_commands([DROP_RECORD,
                             {'id': 'list', 'type': 'list-hotfixes'}], MIXED)
    row = _rows(outcome)['list']
    assert row['error'] is None, outcome
    assert row['result'] == {'version': _version(), 'fixes': []}, outcome
    leftover = _run_commands([{'id': 'list', 'type': 'list-hotfixes'}], MIXED,
                             recordVersion=FIXTURE_VERSION)
    row = _rows(leftover)['list']
    assert row['error'] is None, leftover
    assert row['result']['version'] == FIXTURE_VERSION, leftover
    assert row['result']['version'] != _version(), leftover
    assert [fix['id'] for fix in row['result']['fixes']] == [
        'kept', 'dropped'], leftover


def test_list_hotfixes_whose_record_read_is_refused_answers_the_reason(tmp):
    # An empty record is a real answer; giving it on a failed read would tell
    # the operator their permanent fixes are gone.
    del tmp
    refused = _run_commands([{'id': 'list', 'type': 'list-hotfixes'}], MIXED,
                            storageReadFails=_record_key())
    assert refused['posted'][0]['error'] == (
        'storage read refused for ' + _record_key()), refused
    assert refused['posted'][0]['result'] is None, refused


def test_the_seeded_record_version_is_one_the_worker_cannot_stamp(tmp):
    # The double's default seed version must stay equal to this file's copy.
    # Read the double's value from here, not the harness, or a mutation would
    # move the expectation with it.
    del tmp
    outcome = _run_commands([{'id': 'list', 'type': 'list-hotfixes'}], MIXED)
    row = _rows(outcome)['list']
    assert row['error'] is None, outcome
    assert row['result']['version'] == FIXTURE_VERSION, (
        'the double seeded the record with a version other than the one '
        'this file asserts; the two copies have drifted')
    assert row['result']['version'] != _version(), outcome


def test_a_case_naming_both_command_spellings_is_refused(tmp):
    # `commands` and `store` drive one loop and an empty list is truthy in JS,
    # so picking the first present key would drop a populated other one
    # silently.
    # Identify the refusal by the double's stdout error name, not by a nonzero
    # exit (`run_hotfix_case` raises a bare AssertionError for any child
    # failure) and not by message prose. Both keys are tried populated and
    # empty, since a guard narrowed to "second is not empty" passes the empty
    # case silently.
    del tmp
    for label, store in (('a populated store', [STORE_FIX]),
                         ('an empty store', [])):
        try:
            _run_commands([COMMAND_FIX], store=store)
        except AssertionError as failure:
            # The helper puts `(returncode, stdout, stderr)` in the message.
            assert len(failure.args) == 1 and len(failure.args[0]) == 3, (
                failure)
            _returncode, reported, stderr = failure.args[0]
            reported = reported.strip()
            assert reported == CASE_SHAPE_REFUSED, (
                f'the case was refused over {label}, but the double reported '
                f'{reported!r} rather than a {CASE_SHAPE_REFUSED}, so this '
                f'control cannot tell that refusal from a double broken for '
                f'some other reason. The double said: {stderr!r}')
            # `startswith`: a diagnostic written ahead of the error would
            # satisfy `in`.
            assert stderr.startswith(CASE_SHAPE_REFUSED + ':'), (
                f'the case was refused over {label} and the double reported '
                f'the right name, but the stack does not open with it: '
                f'{stderr!r}')
            continue
        raise AssertionError(
            f'a case naming both `commands` and `store` with {label} was '
            f'accepted; the double has to refuse the shape rather than pick '
            f'one of the two lists')
    # Anti-vacuity: one empty key runs nothing and must not be refused; a guard
    # refusing on either key would pass the halves above.
    for named in ({'commands': []}, {'store': []}):
        try:
            outcome = run_hotfix_case(dict(
                {'documents': [SITE], 'ask': False, 'fixes': []}, **named))
        except AssertionError as failure:
            assert len(failure.args) == 1 and len(failure.args[0]) == 3, (
                failure)
            _returncode, reported, stderr = failure.args[0]
            reported = reported.strip()
            # A crash and an over-refusal both exit nonzero; the double's
            # output tells them apart.
            kind = ('refused it anyway' if reported == CASE_SHAPE_REFUSED
                    else f'crashed on it instead, reporting {reported!r}')
            raise AssertionError(
                f'this half exists to catch an OVER-refusal, and {named} is a '
                f'legitimate case that runs nothing — the double {kind}. '
                f'The double said: {stderr!r}') from failure
        assert outcome['posted'] == [], (named, outcome)
        assert outcome['record'] == [], (named, outcome)
