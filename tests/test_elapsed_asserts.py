#!/usr/bin/env python3
"""No test verdict compares a measured real elapsed time."""
import ast
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _util  # noqa: E402

ROOT = _util.ROOT
CLOCKS = frozenset({'time', 'monotonic', 'perf_counter', 'time_ns',
                    'monotonic_ns', 'perf_counter_ns'})
SCOPES = (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _tracked_tests():
    listed = subprocess.run(
        ['git', '-C', str(ROOT), 'ls-files', '-z', '--', 'tests/*.py'],
        capture_output=True, check=True)
    paths = [path for path in listed.stdout.decode(
        'utf-8', 'surrogateescape').split('\0') if path]
    assert paths, 'Git returned no tracked test modules'
    return paths


def _scope_nodes(scope):
    # A nested function or class is its own scope, walked on its own.
    pending = list(ast.iter_child_nodes(scope))
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, SCOPES):
            pending.extend(ast.iter_child_nodes(node))


def _is_clock_read(node, bare):
    # Only the real module: a read through any other receiver is a fake.
    if not isinstance(node, ast.Call):
        return False
    func = node.func
    if isinstance(func, ast.Attribute):
        return (isinstance(func.value, ast.Name) and func.value.id == 'time'
                and func.attr in CLOCKS)
    return isinstance(func, ast.Name) and func.id in bare


def _scope_asserts(scope, bare):
    nodes = list(_scope_nodes(scope))
    bindings = [(target.id, node.value) for node in nodes
                if isinstance(node, ast.Assign) for target in node.targets
                if isinstance(target, ast.Name)]
    clocks = {name for name, value in bindings
              if _is_clock_read(value, bare)}

    def is_elapsed(node, names):
        if (isinstance(node, ast.BinOp) and isinstance(node.op, ast.Sub)
                and any(_is_clock_read(side, bare) or (
                    isinstance(side, ast.Name) and side.id in clocks)
                    for side in (node.left, node.right))):
            return True
        # Arithmetic on an elapsed value (a scale, a sign, an offset) still is.
        if isinstance(node, ast.BinOp):
            return any(is_elapsed(side, names)
                       for side in (node.left, node.right))
        if isinstance(node, ast.UnaryOp):
            return is_elapsed(node.operand, names)
        if isinstance(node, ast.Name):
            return node.id in names
        return isinstance(node, ast.Call) and any(
            is_elapsed(arg, names) for arg in node.args)

    elapsed, grown = set(), True
    while grown:
        found = {name for name, value in bindings
                 if is_elapsed(value, elapsed)}
        grown = not found <= elapsed
        elapsed |= found
    # Only the test: the message may report a duration it does not judge.
    return [node.lineno for node in nodes if isinstance(node, ast.Assert)
            and any(isinstance(compare, ast.Compare) and any(
                is_elapsed(side, elapsed)
                for side in (compare.left, *compare.comparators))
                for compare in ast.walk(node.test))]


def _elapsed_asserts(source):
    tree = ast.parse(source)
    bare = {alias.asname or alias.name for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module == 'time'
            for alias in node.names if alias.name in CLOCKS}
    return sorted(line for scope in ast.walk(tree)
                  if isinstance(scope, SCOPES)
                  for line in _scope_asserts(scope, bare))


def test_the_detector_refuses_only_a_compared_elapsed_time(tmp):
    del tmp
    for source, expected in (
            ('import time\ns = time.monotonic()\n'
             'assert time.monotonic() - s < 1\n', [3]),
            ('from time import perf_counter as now\ns = now()\n'
             'took = now() - s\nassert took < 1\n', [4]),
            ('import time\ns = time.time()\n'
             'assert round(time.time() - s, 1) <= 1\n', [3]),
            ('import time\ns = time.time()\n'
             'assert -(time.time() - s) * 1000 > -5\n', [3]),
            ('import time\nd = time.monotonic() + 5\n'
             'assert time.monotonic() < d\n', []),
            ('s = clock.monotonic()\n'
             'assert clock.monotonic() - s < 1\n', []),
            ('import time\ns = time.time()\nt = time.time() - s\n'
             'assert ok, f"{t}s" if t > 1 else ""\n', []),
            ('import os, time\nos.utime(p, (time.time() - 100,) * 2)\n'
             'assert os.path.getmtime(p) < 1\n', [])):
        assert _elapsed_asserts(source) == expected, source


def test_no_test_asserts_a_measured_elapsed_time(tmp):
    del tmp
    offenders = [
        f'{path}:{line}' for path in _tracked_tests()
        for line in _elapsed_asserts(
            (ROOT / path).read_text(encoding='utf-8'))]
    assert not offenders, (
        f'these asserts compare a measured real elapsed time: {offenders}; '
        'assert what the code did instead, as the changing-daedalus '
        'skill\'s "Never assert a wall-clock margin" section says')
