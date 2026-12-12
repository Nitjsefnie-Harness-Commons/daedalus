#!/usr/bin/env python3
"""Contracts for which thread a journey's count reads, and for refusing a
profile of the wrong shape."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _journey_contract  # noqa: E402

# No literal of the front end's init symbol: `front_end_symbol()` derives it
# from the
# installed extension, since a second copy would move with a rename and still
# agree.
FRONT_END_EXTENSION = 'pydantic_core._pydantic_core'
# What any importing thread carries; the front end's import must be told apart
# from it,
# or journeys that exclude the import would drop their own request threads.
GENERIC_IMPORT_SYMBOLS = ('_PyImport_RunModInitFunc', 'import_find_and_load')

# The harness child a counter launched and the bridge that child started; the
# classifier reads the process first.
HARNESS = 'python3 tests/_journeys.py --journey mcp-exec --root .'
BRIDGE = 'python3 server.py'


def row(thread, ir, cmd=BRIDGE, names=(), pid=1):
    return {'pid': pid, 'thread': thread, 'ir': ir, 'cmd': cmd,
            'names': frozenset(names)}


def front_end_symbol():
    # An extension that is not installed is a refusal naming it, with no
    # literal fallback.
    import importlib.util
    try:
        spec = importlib.util.find_spec(FRONT_END_EXTENSION)
    except (ImportError, AttributeError, ValueError) as error:
        raise AssertionError(
            f'{FRONT_END_EXTENSION} is not installed, so the front end\'s '
            f'signature cannot be checked against anything: '
            f'{error}') from None
    assert spec is not None and spec.origin, (
        f'{FRONT_END_EXTENSION} resolves to no file, so the front end\'s '
        f'signature cannot be checked against anything')
    leaf = spec.origin.replace('\\', '/').rsplit('/', 1)[-1]
    prefix = 'PyModExport_' if sys.version_info >= (3, 15) else 'PyInit_'
    return prefix + leaf.split('.')[0]


def test_the_reader_collects_the_names_a_thread_declared(tmp):
    # `fn=(id)` alone repeats a name declared earlier in the file; inventing
    # one would add a symbol no call named.
    classifier = _journey_contract.threads()
    directory = Path(tmp)
    (directory / 'cg.1-01').write_text(
        'version: 1\npid: 1\ncmd:  python3 server.py\nthread: 2\n'
        'events: Ir\nsummary: 90000000\n'
        'fn=(1) first_symbol\n'
        '1 12\n'
        'fn=(1)\n'
        '2 14\n'
        'fn=(2) second_symbol\n'
        '3 16\n'
        'cfn=(3)\n'
        '4 18\n', encoding='utf-8')
    rows, unread = classifier.read(directory, 'cg')
    assert unread is None, unread
    assert rows[0]['names'] == frozenset({'first_symbol', 'second_symbol'}), \
        rows[0]['names']


def test_the_reader_collects_a_symbol_callgrind_declared_as_a_callee(tmp):
    # Whether callgrind writes `fn=` or `cfn=` for a symbol is cost
    # attribution, not a property of the thread.
    classifier = _journey_contract.threads()
    directory = Path(tmp)
    expected = front_end_symbol()
    (directory / 'cg.1-01').write_text(
        'version: 1\npid: 1\ncmd:  python3 server.py\nthread: 2\n'
        'events: Ir\nsummary: 90000000\n'
        f'cfn=(7) {expected}\n'
        'calls=1 0\n'
        '* 12\n', encoding='utf-8')
    rows, unread = classifier.read(directory, 'cg')
    assert unread is None, unread
    assert expected in rows[0]['names'], rows[0]['names']
    assert classifier.role_of(rows[0]) == classifier.IMPORT


def test_a_clone_of_the_front_ends_init_symbol_still_matches(tmp):
    # Two threads running one C function make callgrind write one as
    # `PyInit__pydantic_core'2`;
    # the clone is spelled out so deleting the folding fails this test.
    classifier = _journey_contract.threads()
    directory = Path(tmp)
    expected = front_end_symbol()
    (directory / 'cg.1-01').write_text(
        'version: 1\npid: 1\ncmd:  python3 server.py\nthread: 2\n'
        'events: Ir\nsummary: 90000000\n'
        f"fn=(1) {expected}'2\n"
        '1 12\n', encoding='utf-8')
    rows, unread = classifier.read(directory, 'cg')
    assert unread is None, unread
    assert rows[0]['names'] == frozenset({f"{expected}'2"}), \
        rows[0]['names']
    assert classifier.role_of(rows[0]) == classifier.IMPORT, \
        'the clone is the symbol it is a clone of'


def test_a_thread_in_the_journeys_own_process_is_main_or_request_at_any_size(
        tmp):
    # A request thread measured 3,548,079 instructions, 2.82x under the
    # serve-thread floor
    # of a band read; a band-ordered classifier would call it background once
    # it grew past.
    # The role comes from the process, so no size moves it.
    del tmp
    classifier = _journey_contract.threads()
    for total in (999, 3_548_079, 1_311_350_558, 3_800_000_000):
        for names in (frozenset(),
                      frozenset(classifier.SIGNATURES[classifier.IMPORT]),
                      frozenset(GENERIC_IMPORT_SYMBOLS)):
            assert classifier.role_of(row(1, total, HARNESS, names)) \
                == classifier.MAIN, (total, names)
        for names in (frozenset(),
                      frozenset(classifier.SIGNATURES[classifier.IMPORT]),
                      frozenset(GENERIC_IMPORT_SYMBOLS)):
            assert classifier.role_of(row(7, total, HARNESS, names)) \
                == classifier.REQUEST, (total, names)


def test_a_thread_outside_the_journeys_process_is_background(tmp):
    del tmp
    classifier = _journey_contract.threads()
    expected = front_end_symbol()
    for total in (classifier.REQUEST_FROM, 3_548_079, 10_000_000,
                  3_548_079_000, 1_000_000_000, 90_000_000_000):
        assert classifier.role_of(row(1, total)) == classifier.SERVE, total
    assert classifier.role_of(
        row(4, 3_800_000_000, BRIDGE, (expected,))) == classifier.IMPORT
    assert classifier.role_of(
        row(4, 3_800_000_000, BRIDGE, GENERIC_IMPORT_SYMBOLS)) \
        == classifier.SERVE, 'import machinery is not the front end'


def test_a_request_thread_that_imports_one_module_is_still_a_request_thread(
        tmp):
    # The signature names the front end, not imports: otherwise a request
    # thread that imported
    # anything would be silently dropped. The process is read before the
    # signature.
    del tmp
    classifier = _journey_contract.threads()
    rows = [row(1, 400_000_000, HARNESS),
            row(3, 3_800_000_000, HARNESS, (front_end_symbol(),)),
            row(2, 5_000, HARNESS, GENERIC_IMPORT_SYMBOLS),
            row(4, 3_800_000_000, BRIDGE, (front_end_symbol(),))]
    kept, excluded, failure = classifier.total_for(rows, 'mcp-exec')
    assert failure is None, failure
    assert excluded == (classifier.IMPORT,), excluded
    assert kept == 400_000_000 + 3_800_000_000 + 5_000, kept


def test_an_extension_that_is_not_installed_is_a_refusal_naming_it(tmp):
    del tmp
    import importlib.util

    def unimportable(_name):
        raise ImportError(f'No module named {_name!r}')

    def fileless(_name):
        # What `find_spec` really answers for a namespace portion; a stand-in
        # with only a
        # falsy `.origin` would leave the `is not None` half of the guard
        # undriven.
        return None

    for planted, why in ((unimportable, 'cannot be imported'),
                         (fileless, 'resolves to no file')):
        with _journey_contract.planting(
                importlib.util, find_spec=planted):
            try:
                found = front_end_symbol()
            except AssertionError as refusal:
                assert FRONT_END_EXTENSION in str(refusal), (why, refusal)
                continue
        raise AssertionError(
            f'an extension that {why} produced {found!r} instead of a '
            f'refusal naming {FRONT_END_EXTENSION}')


def test_the_installed_extensions_init_symbol_is_the_one_that_was_measured(
        tmp):
    # The oracle checks the spelling against the installed file; this checks it
    # against what a
    # callgrind profile recorded, which the oracle cannot.
    del tmp
    classifier = _journey_contract.threads()
    measured = (front_end_symbol(),)
    assert classifier.SIGNATURES[classifier.IMPORT] == list(measured), (
        classifier.SIGNATURES[classifier.IMPORT])
    assert front_end_symbol() in measured, (
        'the symbol measured on the front end\'s import thread is not the '
        f'one {FRONT_END_EXTENSION} exports: {front_end_symbol()}')


def test_a_refusal_names_a_role_that_has_no_symbol_of_its_own(tmp):
    # `main` and `request` have no symbol, and the artefact's validator refuses
    # both in an
    # exclusion list, so the refusal wording is reached by planting the table
    # entry directly.
    del tmp
    threads = _journey_contract.threads()
    planted = {**threads.EXCLUDED, 'planted-journey': (threads.MAIN,)}
    rows = [row(2, 3_000_000)]
    with _journey_contract.planting(threads, EXCLUDED=planted):
        kept, _excluded, failure = threads.total_for(rows, 'planted-journey')
    assert kept is None, kept
    assert threads.MAIN in failure, failure
    assert 'never from a symbol' in failure, failure


def test_a_thread_below_the_floor_is_a_refusal_naming_it(tmp):
    # `REQUEST_FROM` decides no role: a thread this small never entered the
    # interpreter.
    del tmp
    classifier = _journey_contract.threads()
    rows = [row(1, 430_000_000, HARNESS), row(4, 400)]
    kept, _excluded, failure = classifier.total_for(rows, 'mcp-exec')
    assert failure is not None and kept is None, (kept, failure)
    assert '400' in failure and 'thread 4' in failure, failure


def test_a_thread_the_profile_does_not_have_is_a_refusal(tmp):
    # A missing role is a missing process; widening the count to cover it would
    # sum a whole tree.
    del tmp
    threads = _journey_contract.threads()
    # Harness alone: no bridge, so neither background role is present.
    rows = [row(1, 430_000_000, HARNESS)]
    kept, excluded, failure = threads.total_for(rows, 'dashboard-fanout')
    assert failure is not None and 'excludes' in failure, failure
    assert kept is None, kept
    assert excluded == (threads.IMPORT, threads.SERVE), excluded
    assert front_end_symbol() in failure, failure
    assert threads.SERVE in failure, failure
    # The front end alone satisfies neither: the rest of the bridge is
    # `uvicorn-serve`.
    rows = [row(1, 430_000_000, HARNESS),
            row(4, 3_800_000_000, BRIDGE,
                (front_end_symbol(),))]
    kept, excluded, failure = threads.total_for(rows, 'dashboard-fanout')
    assert kept is None and threads.SERVE in failure, failure
    rows.append(row(5, 90_000_000))
    kept, excluded, failure = threads.total_for(rows, 'dashboard-fanout')
    assert failure is None, failure
    assert kept == 430_000_000, kept


def test_several_threads_of_one_excluded_role_are_all_dropped(tmp):
    del tmp
    threads = _journey_contract.threads()
    rows = [row(1, 430_000_000, HARNESS),
            row(4, 3_800_000_000, BRIDGE, (front_end_symbol(),)),
            row(5, 87_000_000), row(6, 3_500_000),
            row(7, 2_100_000_000, HARNESS)]
    kept, excluded, failure = threads.total_for(rows, 'command-round-trip')
    assert failure is None, failure
    assert kept == 430_000_000 + 2_100_000_000, kept
    # `mcp-exec` does not exclude the serve loop, so both serve threads count.
    kept, excluded, failure = threads.total_for(rows, 'mcp-exec')
    assert failure is None, failure
    assert kept == 430_000_000 + 87_000_000 + 3_500_000 + 2_100_000_000, kept
    assert excluded == (threads.IMPORT,), excluded


def test_one_thread_in_a_role_nobody_excludes_just_counts(tmp):
    del tmp
    threads = _journey_contract.threads()
    rows = [row(1, 430_000_000, HARNESS),
            row(4, 3_800_000_000, BRIDGE, (front_end_symbol(),)),
            row(5, 90_000_000)]
    planted = {**threads.EXCLUDED, 'planted-journey': (threads.IMPORT,)}
    with _journey_contract.planting(threads, EXCLUDED=planted):
        kept, _excluded, failure = threads.total_for(rows, 'planted-journey')
    assert failure is None, failure
    assert kept == 430_000_000 + 90_000_000, kept


def test_a_profiles_threads_are_read_from_files_callgrind_writes(tmp):
    # A slot is not a thread: callgrind reuses one when a thread exits. The
    # empty file is
    # what a process that cost nothing writes, with no summary.
    thread_classifier = _journey_contract.threads()
    directory = Path(tmp)
    (directory / 'cg.1').write_text('', encoding='utf-8')
    (directory / 'cg.header-only').write_text(
        'version: 1\npid: 3\ncmd:  python3 server.py\nthread: 2\n'
        'events: Ir\n', encoding='utf-8')
    (directory / 'cg.1-01').write_text(
        f'version: 1\npid: 1\ncmd:  {HARNESS}\nthread: 1\n'
        'events: Ir\nsummary: 430000000\n'
        'fn=(1) a_symbol\n1 12\n', encoding='utf-8')
    (directory / 'cg.2-04').write_text(
        f'version: 1\npid: 2\ncmd:  {BRIDGE}\nthread: 4\n'
        'events: Ir\nsummary: 3800000000\n'
        + ''.join(
            f'fn=({index}) {symbol}\n1 12\n'
            for index, symbol in enumerate(
                thread_classifier.SIGNATURES[thread_classifier.IMPORT],
                start=1)),
        encoding='utf-8')
    rows, unread = thread_classifier.read(directory, 'cg')
    assert unread is None, unread
    assert [row['ir'] for row in rows] == [430000000, 3800000000], rows
    assert [row['cmd'] for row in rows] == [HARNESS, BRIDGE], rows
    assert rows[0]['names'] == frozenset({'a_symbol'}), rows[0]['names']
    kept, excluded, failure = thread_classifier.total_for(rows, 'mcp-exec')
    assert failure is None, failure
    assert kept == 430000000, kept
    assert excluded == ('front-end-import',), excluded
    kept, excluded, failure = thread_classifier.total_for(
        rows, 'dashboard-fanout')
    assert kept is None and 'uvicorn-serve' in failure, failure
    assert excluded == ('front-end-import', 'uvicorn-serve'), excluded


def test_a_profile_missing_any_of_its_header_lines_is_named(tmp):
    # `thread:` must not default: 1 is MAIN, which is never excluded, so a
    # default would be kept unannounced.
    thread_classifier = _journey_contract.threads()
    directory = Path(tmp)
    header = 'pid: 1\ncmd:  python3 server.py\nthread: 2\n'
    for omitted, fragment in (('pid: 1\n', 'no pid: line'),
                              ('cmd:  python3 server.py\n', 'no cmd: line'),
                              ('thread: 2\n', 'no thread: line')):
        for stale in directory.glob('cg.*'):
            stale.unlink()
        (directory / 'cg.1-01').write_text(
            'version: 1\n' + header.replace(omitted, '')
            + 'events: Ir\nsummary: 90000000\n', encoding='utf-8')
        rows, unread = thread_classifier.read(directory, 'cg')
        assert unread is not None, (omitted, rows)
        assert fragment in unread, (omitted, unread)
        assert 'cg.1-01' in unread, (omitted, unread)
        kept, _excluded, failure = thread_classifier.total_for(
            [], 'mcp-exec', unread)
        assert kept is None and failure is unread, (kept, failure)


def test_a_profile_with_cost_lines_but_no_summary_is_named(tmp):
    classifier = _journey_contract.threads()
    directory = Path(tmp)
    (directory / 'cg.1-01').write_text(
        'version: 1\npid: 1\ncmd:  python3 server.py\nthread: 2\n'
        'events: Ir\nfn=(1) torn_symbol\n12 34000\n', encoding='utf-8')
    rows, unread = classifier.read(directory, 'cg')
    assert unread is not None and not rows, (rows, unread)
    assert 'cg.1-01' in unread and 'no summary' in unread, unread


def test_every_journey_says_which_roles_it_stops_counting(tmp):
    # Nothing else asserts coverage: a journey added to `_journeys.NAMES` and
    # forgotten here
    # would otherwise surface only in CI. `main` and `request` are the
    # journey's own process.
    del tmp
    threads = _journey_contract.threads()
    for name in _journey_contract.journeys().NAMES:
        assert name in threads.EXCLUDED, name
        roles = threads.excluded_for(name)
        assert roles, name
        assert set(roles) <= set(threads.ROLES), (name, roles)
        assert threads.REQUEST not in roles, name
        assert threads.MAIN not in roles, name
    own_process = {threads.MAIN, threads.REQUEST}
    assert own_process.isdisjoint(
        {role for roles in threads.EXCLUDED.values() for role in roles}), \
        threads.EXCLUDED
    keeps_serve = [roles for roles in threads.EXCLUDED.values()
                   if threads.SERVE not in roles]
    assert keeps_serve, threads.EXCLUDED
    assert len(keeps_serve) < len(threads.EXCLUDED), threads.EXCLUDED


def test_every_journey_drops_the_front_ends_bootstrap_import(tmp):
    # Derived from `NAMES`, not hand-listed. An absence assertion is green over
    # an empty set,
    # so the comprehension is also driven against a planted table that keeps
    # the import.
    del tmp
    threads = _journey_contract.threads()
    names = _journey_contract.journeys().NAMES
    assert names, 'no journey names, so this control reads nothing'
    keeps = [name for name in names
             if threads.IMPORT not in threads.excluded_for(name)]
    assert not keeps, keeps
    planted = {**threads.EXCLUDED, names[0]: (threads.SERVE,)}
    with _journey_contract.planting(threads, EXCLUDED=planted):
        seen = [name for name in names
                if threads.IMPORT not in threads.excluded_for(name)]
    assert seen == [names[0]], seen


def test_the_artefact_records_the_signatures_that_decide_a_role(tmp):
    # Derived for the recorded python, not the running one: on another matrix
    # leg the
    # spellings differ and that is the check's toolchain-moved path.
    del tmp
    threads = _journey_contract.threads()
    assert set(threads.SIGNATURES) == {threads.IMPORT}, threads.SIGNATURES
    assert threads.SIGNATURES == threads.signatures_for(), (
        'the live table is not this interpreter\'s own derivation')
    document = _journey_contract.artifact().load()
    recorded = document['thread_signatures']
    expected = threads.signatures_for(document['toolchain']['python'])
    assert recorded == expected, (recorded, expected)


def test_the_artefact_is_the_table_it_was_recorded_under(tmp):
    # Other recorded-vs-measured comparisons build both arms from
    # `excluded_for`, so none sets
    # the committed map against the table by name.
    del tmp
    threads = _journey_contract.threads()
    artifact = _journey_contract.artifact()
    document = artifact.load()
    names = _journey_contract.journeys().NAMES
    assert names, 'no journey names, so this control reads nothing'
    recorded = document['excluded_threads']
    for name in names:
        applied = list(threads.excluded_for(name))
        assert recorded.get(name) == applied, (
            f'{name} is recorded as {recorded.get(name)} and the table '
            f'excludes {applied}, so this artefact counts a different '
            'quantity from the table a run classified the profile under')
    # A per-journey tolerance exists only where the pooled spread exceeds
    # tolerance_pct, a floor.
    own = document.get('tolerances') or {}
    assert all(value > document['tolerance_pct']
               for value in own.values()), (
        'an entry at or below tolerance_pct means the artefact was '
        'recorded under the pre-floor convention and must be re-derived: '
        f'{own}')
