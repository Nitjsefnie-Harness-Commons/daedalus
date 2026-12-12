#!/usr/bin/env python3
"""The thread classifier against real callgrind profiles."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _journey_contract  # noqa: E402
import _journey_profile_fixture  # noqa: E402

# `test_journey_threads.py` pins this spelling against the extension; a copy
# here is only compared with what a real run declared.
FRONT_END = 'PyInit__pydantic_core'

# A journey no exclusion list names, so its count is the whole tree.
UNEXCLUDED = 'no-journey-excludes-this'


def _read(journey):
    classifier = _journey_contract.threads()
    # 3.13 records: their own signature.
    setattr(classifier, 'MODULE_INIT_SIGNATURE', (FRONT_END,))
    rows, unread = classifier.read(
        _journey_profile_fixture.profiles_for(journey),
        _journey_profile_fixture.PREFIX)
    assert unread is None, (journey, unread)
    return classifier, rows


def _declared_as(journey):
    found = set()
    for path in sorted(_journey_profile_fixture.profiles_for(journey)
                       .iterdir()):
        for line in path.read_text(encoding='utf-8',
                                   errors='replace').splitlines():
            if FRONT_END in line and line.startswith(('fn=', 'cfn=')):
                found.add(line.split('=')[0])
    return found


def test_every_journey_is_counted_on_every_preserved_run(tmp):
    # A journey whose exclusion names a role no thread carries is refused, so a
    # classifier that finds nothing refuses every journey.
    for journey in sorted(_journey_profile_fixture.runs()):
        classifier, rows = _read(journey)
        for name in _journey_contract.journeys().NAMES:
            kept, excluded, failure = classifier.total_for(rows, name)
            assert failure is None, (journey, name, failure)
            assert kept is not None and kept > 0, (journey, name, kept)
            assert excluded == classifier.excluded_for(name), \
                (journey, name, excluded)


def test_the_front_ends_import_is_one_thread_of_the_bridge_in_every_run(tmp):
    # `PyInit__pydantic_core` is `fn=` on the bridge's front-end thread in
    # `bridge-only` and `cfn=` on that thread in `command-round-trip`, so a
    # reader collecting only `fn=` misses it in one run. The thread is always
    # another process's, which a symbol alone cannot show.
    for journey in sorted(_journey_profile_fixture.runs()):
        classifier, rows = _read(journey)
        found = [row for row in rows
                 if classifier.role_of(row) == classifier.IMPORT]
        assert len(found) == 1, (journey, [row['thread'] for row in found])
        assert FRONT_END in found[0]['names'], (journey, found[0]['names'])
        assert not classifier.is_own_process(found[0]['cmd']), (
            journey, found[0]['cmd'])
        # The thread carries the front end's whole bootstrap: over three
        # billion instructions, never the same figure twice. It is another
        # process's work and a total that moves between runs of an unchanged
        # tree cannot be counted on, so every journey's list drops it.
        assert found[0]['ir'] > 3_000_000_000, (journey, found[0]['ir'])


def test_the_journeys_own_mcp_client_thread_is_its_work_and_is_counted(tmp):
    del tmp
    # `mcp-exec`'s harness runs its own MCP client beside the bridge, and that
    # thread declares every symbol the front end's import could be named from,
    # so a signature-only classifier would drop the journey's own work with no
    # refusal. The difference between an unexcluded journey's count and
    # `mcp-exec`'s must be exactly the one front-end thread.
    classifier, rows = _read('mcp-exec')
    carried = [row for row in rows
               if classifier.is_own_process(row['cmd'])
               and FRONT_END in row['names']]
    assert carried, 'the fixture no longer carries the journey\'s own client'
    for row in carried:
        assert row['thread'] != 1, row
        assert classifier.role_of(row) == classifier.REQUEST, row
    whole, _excluded, failure = classifier.total_for(rows, UNEXCLUDED)
    assert failure is None, failure
    kept, excluded, failure = classifier.total_for(rows, 'mcp-exec')
    assert failure is None, failure
    assert excluded == (classifier.IMPORT,), excluded
    dropped = [row for row in rows
               if classifier.role_of(row) == classifier.IMPORT]
    assert whole - kept == sum(row['ir'] for row in dropped), \
        (whole, kept, dropped)
    assert all(row['pid'] != carried[0]['pid'] for row in dropped), dropped


def test_the_front_ends_symbol_is_declared_two_ways_on_one_kind_of_thread(
        tmp):
    # callgrind writes the same symbol `fn=` in one run and `cfn=` in another,
    # a cost-attribution detail; the reader takes both.
    for journey in ('bridge-only', 'command-round-trip', 'mcp-exec'):
        assert _declared_as(journey), journey
    assert _declared_as('bridge-only') == {'fn'}, _declared_as('bridge-only')
    assert _declared_as('command-round-trip') == {'cfn'}, \
        _declared_as('command-round-trip')
    assert _declared_as('mcp-exec') == {'fn', 'cfn'}, _declared_as('mcp-exec')
