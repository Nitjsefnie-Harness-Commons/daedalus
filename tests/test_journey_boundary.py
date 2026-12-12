#!/usr/bin/env python3
"""Contracts for the counted boundary: where a counted child's counters are
zeroed, and when it refuses."""
import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _journey_contract  # noqa: E402
from _journey_contract import (  # noqa: E402
    BOUNDARY_ENV,
    ROOT,
    boundary_loader, boundary_probe, counted_run,
    environment, journeys,
)


def test_the_counted_boundary_is_established_or_the_run_is_refused(tmp):
    """A counted child zeroes its counters after startup and import, or the run
    refuses naming why."""
    module, counters = journeys(), _journey_contract.counters()
    establish, absent = module._establish_counted_boundary, str(
        Path(tmp) / 'absent.so')
    idle = boundary_loader(daedalus_cg_zero_stats=True)
    # Each refusal is keyed on words the subject mints, not on words the
    # exception carries: the AttributeError names the missing symbol and the
    # stub's OSError says "would not issue", so either would satisfy the
    # sibling row. A row that refuses nothing expects nothing.
    for boundary, loader, code, minted, carried in (
            (None, idle, 0, '', ''), ('/cg.so', idle, 0, '', ''),
            (absent, module.CDLL, 3, 'the helper does not load', absent),
            ('/cg.so', boundary_loader(), 3,
             'the helper carries no daedalus_cg_zero_stats', 'no attribute'),
            ('/cg.so', boundary_loader(daedalus_cg_zero_stats=True,
                                       fails=True), 3,
             'daedalus_cg_zero_stats did not issue', 'would not issue')):
        got, said, spawned = boundary_probe(boundary, loader, establish)
        assert (got, spawned) == (code, []), (boundary, got, spawned)
        if code:
            assert said.startswith(
                f'counted boundary unavailable: {minted}: '), (minted, said)
            assert carried in said, (carried, said)
        else:
            assert not said, said
    assert (idle.served, idle.zeroed) == (['/cg.so'], ['/cg.so']), (
        idle.served, idle.zeroed)
    argv = ['--journey', 'command-round-trip', '--root', tmp]
    got, said, spawned = boundary_probe(
        absent, module.CDLL, establish, lambda: module.main(argv))
    assert (got, spawned) == (3, []) and absent in said, (
        'main must refuse before it spawns anything', got, said, spawned)
    value, why, argv = counted_run(counters, 'mcp-exec', ROOT, tmp, None)
    assert value is None and not argv and 'DAEDALUS_CALLGRIND_BOUNDARY' in (
        why or ''), (value, why, argv)
    value, why, argv = counted_run(counters, 'mcp-exec', ROOT, tmp)
    assert argv and argv[0][0] == '/usr/bin/valgrind', (value, why, argv)

    counters = _journey_contract.counters()
    (Path(tmp) / 'callgrind.mcp-exec.9999').mkdir()
    with environment(BOUNDARY_ENV, None):
        try:
            kept, why = counters._callgrind('mcp-exec', ROOT, tmp)
        except OSError as error:
            raise AssertionError(
                'the refused run reached stale-file cleanup') from error
    assert kept is None, kept
    assert isinstance(why, str) and BOUNDARY_ENV in why, (
        'a refusing counter must return its refusal sentence without ever '
        f'reaching the unlink loop: {why!r}')


def test_the_boundary_is_the_first_statement_of_main(tmp):
    """The boundary runs after the import closure and before anything is
    spawned."""
    del tmp
    module = journeys()
    tree = ast.parse(Path(module.__file__).read_text(encoding='utf-8'))
    main = next((node for node in tree.body
                 if isinstance(node, ast.FunctionDef)
                 and node.name == 'main'), None)
    assert main is not None, (
        f'no `main` in {module.__file__}: the boundary placement is asserted '
        'against it, and a bare StopIteration here reads as an error rather '
        'than as the rename this is')
    statements = [node for node in main.body
                  if not (isinstance(node, ast.Expr)
                          and isinstance(node.value, ast.Constant)
                          and isinstance(node.value.value, str))]
    first = statements[0]
    called = getattr(getattr(first, 'value', None), 'func', None)
    assert isinstance(first, ast.Expr) and isinstance(called, ast.Name) and (
        called.id == '_establish_counted_boundary'), ast.dump(first)


def test_a_boundary_variable_that_is_set_but_empty_still_refuses(tmp):
    """A set-but-empty variable names no helper: the parent refuses and the
    child loads nothing."""
    del tmp
    counters, module = _journey_contract.counters(), journeys()
    with environment(BOUNDARY_ENV, ''):
        assert counters.journey_child_env.boundary_refusal() is not None, (
            'a set-but-empty boundary variable names no compiled helper, so '
            'the parent must still refuse')
    loader = boundary_loader(daedalus_cg_zero_stats=True)
    establish = module._establish_counted_boundary
    got, said, spawned = boundary_probe('', loader, establish)
    assert (got, said, spawned) == (0, '', []), (got, said, spawned)
    assert loader.served == [], (
        'a set-but-empty boundary variable names no helper, so the child '
        f'must load nothing rather than load the empty path: {loader.served}')
    # The same probe with a real path reaches the loader, so the empty record
    # above is the child declining.
    boundary_probe('/cg.so', loader, establish)
    assert loader.served == ['/cg.so'], loader.served


def test_the_valgrind_argv_keeps_the_spawned_bridge_instrumented(tmp):
    """The argv has `--trace-children=yes` and no `--instr-atstart` toggle."""
    counters = _journey_contract.counters()
    _value, _why, argv = counted_run(counters, 'mcp-exec', ROOT, tmp)
    assert argv, 'the counter spawned nothing to pin'
    asked = argv[0]
    assert '--trace-children=yes' in asked, asked
    assert not [part for part in asked
                if part.startswith('--instr-atstart')], (
        'no toggle may be added or flipped: the bridge the harness spawns is '
        f'instrumented from birth only while the default stands: {asked}')
