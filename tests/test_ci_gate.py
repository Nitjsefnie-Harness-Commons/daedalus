#!/usr/bin/env python3
"""The gating-workflow predicate `ci_wait.py` reads, on its own."""
import ast
import contextlib
import io
import symtable
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402
from _ci_wait_fixtures import (  # noqa: E402
    _ci_wait_run as _run,
    _ci_wait_clock as _Clock,
    _ci_wait_state as _state,
    _frozen_ci_wait_clock as _frozen_wait_clock)

SOURCE = (_util.ROOT / '.claude' / 'skills' / 'changing-daedalus'
          / 'ci_gate.py')


def _ci_gate():
    return _util.load(SOURCE, 'ci_gate_contract')


def _gate_run(name, conclusion='success'):
    return {'name': name, 'status': 'completed', 'conclusion': conclusion}


def _published_check(conclusion='success'):
    # Workflow-gate controls state this check green: a head with nothing
    # published is a separate state.
    return {'id': 7, 'name': 'gate freshness', 'status': 'completed',
            'conclusion': conclusion, 'completed_at': '2026-09-20T10:10:00Z',
            'html_url': 'https://github.com/o/r/runs/7'}


# Which call anchored each stamp, in parse order. `replace(tzinfo=utc)` anchors
# a zone-less
# stamp to UTC and `astimezone()` converts it to the runner's zone; on UTC
# runners (all
# GitHub-hosted ones) the verdict cannot tell them apart, hence this record.
_ANCHORS = []


class _AnchoredStamp(datetime):
    # A real datetime, so comparisons behave as without the fixture.

    def replace(self, *args, **kwargs):
        _ANCHORS.append('replace')
        return datetime.replace(self, *args, **kwargs)

    def astimezone(self, tz=None):
        _ANCHORS.append('astimezone')
        return datetime.astimezone(self, tz)


class _ParsingDatetime(datetime):
    @classmethod
    def fromisoformat(cls, date_string):
        parsed = datetime.fromisoformat(date_string)
        return _AnchoredStamp(parsed.year, parsed.month, parsed.day,
                              parsed.hour, parsed.minute, parsed.second,
                              parsed.microsecond, parsed.tzinfo)


@contextlib.contextmanager
def _recording_anchors(mod):
    del _ANCHORS[:]
    saved = mod.datetime
    mod.datetime = _ParsingDatetime
    try:
        yield _ANCHORS
    finally:
        mod.datetime = saved
        del _ANCHORS[:]


def test_a_gating_run_is_present(tmp):
    del tmp
    mod = _ci_gate()
    runs = [_gate_run('gate freshness'), _gate_run('tests')]
    assert mod.missing_required(runs) == []
    assert mod.missing_required([_gate_run('tests')]) == []


def test_the_name_matches_exactly(tmp):
    del tmp
    mod = _ci_gate()
    for name in ('Tests', 'test', 'TESTS', 'tests ', 'unit tests'):
        assert mod.missing_required([_gate_run(name)]) == ['tests'], name


def test_a_conclusion_is_irrelevant_to_the_predicate(tmp):
    # Callers judge conclusions themselves: a red gating run is present, not an
    # absence to wait on.
    del tmp
    mod = _ci_gate()
    for conclusion in ('success', 'failure', 'cancelled', 'skipped'):
        assert mod.missing_required([_gate_run('tests', conclusion)]) == [], (
            conclusion)


def test_a_superset_requirement_names_each_missing_workflow(tmp):
    del tmp
    mod = _ci_gate()
    wanted = frozenset({'tests', 'audit'})
    assert mod.missing_required(
        [_gate_run('tests')], required=wanted) == ['audit']
    assert mod.missing_required(
        [_gate_run('tests'), _gate_run('audit')], required=wanted) == []
    assert mod.missing_required([], required=wanted) == ['audit', 'tests']


def test_an_empty_requirement_is_satisfied_by_every_run_set(tmp):
    del tmp
    mod = _ci_gate()
    assert mod.missing_required([]) == ['tests']
    assert mod.missing_required([], required=frozenset()) == []
    assert mod.missing_required([_gate_run('gate freshness')],
                                required=frozenset()) == []


def _spells_a_required_name(node, wanted):
    literals = None
    if isinstance(node, ast.Set):
        literals = node
    elif (isinstance(node, ast.Call)
            and getattr(node.func, 'id', None) in ('set', 'frozenset')
            and node.args and isinstance(node.args[0], ast.Set)):
        literals = node.args[0]
    if literals is None:
        return False
    return bool({item.value for item in literals.elts
                 if isinstance(item, ast.Constant)
                 and isinstance(item.value, str)} & wanted)


def _is_an_alias(node):
    # `ci_wait.REQUIRED_WORKFLOWS = ci_gate.REQUIRED_WORKFLOWS` is one object
    # under two names, not a copy.
    if not isinstance(node, ast.Assign) or len(node.targets) != 1:
        return False
    value = node.value
    return (isinstance(value, ast.Attribute)
            and getattr(value.value, 'id', None) == 'ci_gate')


def test_the_expectation_has_exactly_one_definition(tmp):
    # Import identity cannot catch a value-identical copy, so definitions are
    # enumerated from
    # source with `symtable`: an import would collapse what is being counted.
    del tmp
    skill = _util.ROOT / '.claude' / 'skills' / 'changing-daedalus'
    watched = frozenset({'REQUIRED_WORKFLOWS', 'missing_required'})
    declared = _module_names(SOURCE)
    missing = [name for name in watched if name not in declared]
    assert not missing, (
        f'ci_gate.py defines none of {missing}, so this control would '
        f'enumerate every definition and match none of them - a green run '
        f'that measures nothing; declare the expectation under the name '
        f'this control watches, or teach it the new one')
    found = []
    for path in sorted(skill.iterdir()):
        if path.suffix != '.py':
            continue
        # `missing_required` gets no alias or import exemption;
        # `REQUIRED_WORKFLOWS` may be an alias.
        for file, name in _module_declarations(path, watched,
                                               always=('missing_required',)):
            found.append(f'{file} {name}')
    # By name, not line number: a line number goes stale on the next edit above
    # the definition.
    named = [entry.split(' ', 1)[1] for entry in found]
    assert named == ['REQUIRED_WORKFLOWS', 'missing_required'], found
    assert {entry.split(' ')[0] for entry in found} == {'ci_gate.py'}, found


def _module_names(path):
    # symtable, not a list of node types, so a binding form added to the
    # language is covered.
    return set(symtable.symtable(path.read_text(encoding='utf-8'),
                                 str(path), 'exec').get_identifiers())


def _module_declarations(path, watched, *, always=()):
    # Shared with the filter control below so two readings cannot disagree.
    # `always` names
    # bindings no exemption reaches; a binding form `_is_an_alias` misses is
    # not exempt.
    source = path.read_text(encoding='utf-8')
    table = symtable.symtable(source, str(path), 'exec')
    names = set(table.get_identifiers())
    aliases = dict(_module_assigns(
        ast.parse(source, filename=str(path)).body))
    found = []
    for name in sorted(watched & names):
        symbol = table.lookup(name)
        imported_only = (symbol.is_imported()
                         and not (symbol.is_assigned()
                                  or symbol.is_namespace()
                                  or symbol.is_declared_global()))
        node = aliases.get(name)
        if name not in always and (imported_only or _is_an_alias(node)):
            continue
        found.append((path.name, name))
    return found


def _module_assigns(statements):
    # Recursion stops at def and class: a class-body alias must not exempt a
    # module-scope
    # definition. `ast.Lambda` is absent because a walrus in a lambda is a
    # `NamedExpr`.
    scopes = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
    for node in statements:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    yield target.id, node
        elif not isinstance(node, scopes):
            yield from _module_assigns(ast.iter_child_nodes(node))


def test_the_required_names_are_spelled_in_exactly_one_module(tmp):
    # A copy need not be named `missing_required`; every copy respells the
    # workflow names in a set literal.
    del tmp
    wanted = set(_ci_gate().REQUIRED_WORKFLOWS)
    skill = _util.ROOT / '.claude' / 'skills' / 'changing-daedalus'
    spelled = []
    for path in sorted(skill.iterdir()):
        if path.suffix != '.py':
            continue
        tree = ast.parse(path.read_text(encoding='utf-8'), filename=str(path))
        # One entry per file: `frozenset({'tests'})` is both a Call and the Set
        # it wraps.
        if any(_spells_a_required_name(node, wanted)
               for node in ast.walk(tree)):
            spelled.append(path.name)
    assert spelled == ['ci_gate.py'], spelled


def test_each_caller_reaches_the_predicate_through_ci_gate(tmp):
    # Source scans cannot see a deleted call; a recorder planted on `ci_gate`
    # can.
    del tmp
    skill = _util.ROOT / '.claude' / 'skills' / 'changing-daedalus'
    wait = _util.load(skill / 'ci_wait.py', 'ci_wait_reaches_gate')

    def _asked_and_answered(caller, call):
        seen = []

        def _recorder(runs, *args, **kwargs):
            seen.append(list(runs))
            return []

        real = caller.ci_gate.missing_required
        setattr(caller.ci_gate, 'missing_required', _recorder)
        try:
            answer = call(caller)
            asked = bool(seen)
        finally:
            setattr(caller.ci_gate, 'missing_required', real)
        return asked, answer

    # The recorder answers "nothing missing", so the verdict is the predicate's
    # own only if it was called.
    asked, answer = _asked_and_answered(
        wait, lambda m: m.verdict([_gate_run('tests')], [_published_check()]))
    assert asked, 'ci_wait never asked ci_gate'
    assert answer == ('acceptable', []), answer


def _refusing_wait(caller, runs):
    # CONFLICTING makes the wait refuse at once; the frozen clock keeps a
    # timeout a value, not a margin.
    setattr(caller, 'ci_on', lambda repo, sha: _state(runs))
    setattr(caller, 'prs_on', lambda repo, sha: [
        {'number': 1, 'state': 'OPEN', 'mergeable': 'CONFLICTING',
         'mergeStateStatus': 'DIRTY', 'headRefOid': sha}])
    out, err = io.StringIO(), io.StringIO()
    with _frozen_wait_clock(caller, _Clock()), contextlib.redirect_stderr(err):
        code = caller.wait('o/r', 'a' * 40, 60, 600, out, grace=300,
                           required_checks=frozenset())
    return code, out.getvalue()


def test_every_reader_answers_over_the_judged_set(tmp):
    # Two runs of one workflow, the older named `tests`, the newer named
    # otherwise: the rule is
    # that a superseded run's name must not satisfy the gate, so a green matrix
    # cannot hide an
    # absent gating workflow. The producer does not emit this shape today, so
    # this guard is
    # proven only by planting the defect in ci_gate.py.
    del tmp
    skill = _util.ROOT / '.claude' / 'skills' / 'changing-daedalus'
    mod = _util.load(skill / 'ci_gate.py', 'ci_gate_one_judged_set')
    wait = _util.load(skill / 'ci_wait.py', 'ci_wait_one_judged_set')
    runs = [
        _run(1, 'failure', '2026-09-20T10:00:00Z', name='tests'),
        _run(2, 'success', '2026-09-20T10:05:00Z', name='gate freshness'),
    ]
    assert mod.missing_required(runs) == ['tests']
    assert [run['id'] for run in mod.judged(runs)] == [2]
    assert mod.missing_required(mod.judged(runs)) == ['tests']
    assert wait.verdict(runs, [], required_checks=frozenset()) == (
        'incomplete', [])
    # A head missing both gates is covered in
    # `tests/test_ci_wait_published.py`.
    assert wait._missing(runs, [], required_checks=frozenset()) == [
        'no tests run']
    code, printed = _refusing_wait(wait, runs)
    assert code == 4, printed
    assert 'no tests run on' in printed, printed


FILTER_NAMES = frozenset(
    {'judged', 'superseded', '_workflow_of', '_started_key'})


def test_no_caller_declares_a_filter_of_its_own(tmp):
    # Limits: scans only `*.py` beside `ci_gate.py`
    # (`scripts/ci/aggregate_gate.py` is outside
    # it); does not check that a caller reaches the filter (a deleted import
    # with dangling call
    # sites is green here, since `getattr`'s default hides an unbound name); a
    # copy under
    # another name is missed. A walrus alias is refused; an import-form alias
    # is caught only in
    # `ci_wait.py`, by the second half.
    del tmp
    skill = _util.ROOT / '.claude' / 'skills' / 'changing-daedalus'
    wait = _util.load(skill / 'ci_wait.py', 'ci_wait_one_filter')
    owners = {}
    for path in sorted(skill.iterdir()):
        if path.suffix != '.py':
            continue
        for file, name in _module_declarations(path, FILTER_NAMES):
            owners.setdefault(file, []).append(name)
    assert sorted(owners) == ['ci_gate.py'], (
        f'only ci_gate.py may declare a filter name; searched every *.py in '
        f'{skill.name} and found them declared in {sorted(owners)}')
    assert sorted(owners['ci_gate.py']) == sorted(FILTER_NAMES), owners
    for name in sorted(FILTER_NAMES):
        owned = getattr(wait.ci_gate, name)
        assert getattr(wait, name, owned) is owned, (
            f'ci_wait binds its own {name}; the filter must be ci_gate\'s')


def test_an_unreadable_timestamp_ranks_as_the_absent_one(tmp):
    # A garbled stamp must read as the same instant as an absent one, so the id
    # alone decides.
    # Asked of `superseded`, since the judged set keeps the higher id either
    # way.
    del tmp
    mod = _ci_gate()
    garbled = _run(10, 'cancelled', 'not a timestamp')
    absent = _run(9, 'success', None, name='tests')
    assert mod.superseded(garbled, [garbled, absent]) is False, garbled['id']
    assert mod.superseded(absent, [garbled, absent]) is True, absent['id']
    garbled = _run(9, 'cancelled', 'not a timestamp')
    absent = _run(10, 'success', None, name='tests')
    assert mod.superseded(garbled, [garbled, absent]) is True, garbled['id']
    assert mod.superseded(absent, [garbled, absent]) is False, absent['id']


def test_a_naive_timestamp_is_read_as_utc(tmp):
    # A zone-less stamp equals the same stamp with `Z`; comparing naive with
    # aware is a
    # `TypeError`. The second pair needs a UTC read, not the runner's zone, but
    # on a UTC runner
    # it cannot tell them apart, so the recorded anchors are asserted too.
    del tmp
    mod = _ci_gate()
    naive = _run(9, 'cancelled', '2026-09-20T10:00:00')
    utc = _run(10, 'success', '2026-09-20T10:00:00Z', name='tests')
    with _recording_anchors(mod) as anchors:
        earlier = _run(11, 'success', '2026-09-20T09:00:00Z')
        assert mod.superseded(naive, [naive, utc]) is True, naive['id']
        assert mod.superseded(utc, [naive, utc]) is False, utc['id']
        assert mod.superseded(naive, [naive, earlier]) is False, naive['id']
        assert mod.superseded(earlier, [naive, earlier]) is True, earlier['id']
        # Anchored, not converted: on a UTC runner the ordering above is green
        # either way.
        assert set(anchors) == {'replace'}, sorted(set(anchors))
