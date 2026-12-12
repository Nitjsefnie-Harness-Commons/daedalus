#!/usr/bin/env python3
"""Import-closure shapes the real `daedalus_mcp` tree cannot show."""
import sys
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _mcp_code_eval  # noqa: E402
import _mcp_import_closure  # noqa: E402
from _mcp_import_fixtures import _scan_verdict, _write_tree  # noqa: E402


def _composition_names(_tmp, tree):
    _write_tree(Path(_tmp), tree)
    scanned = _mcp_import_closure.composition_scan_set(
        Path(_tmp) / 'composition.py', _tmp)
    return {path.relative_to(Path(_tmp)).as_posix() for path in scanned}


def test_a_nullary_lambda_callee_of_the_operation_resolves_the_module(_tmp):
    # A lambda with a required parameter raises `TypeError` on the
    # zero-argument call, so it
    # resolves and refuses nothing. Without the call the row would hit the
    # call-result limit.
    for callee in ('(lambda: importlib.import_module)()',
                   '(lambda *a: importlib.import_module)()',
                   '(lambda a=0: importlib.import_module)()',
                   '(lambda **k: importlib.import_module)()'):
        assert 'pkg/leaf.py' in _composition_names(_tmp, {
            'composition.py': '\nimport importlib\n'
                              '\n\ndef load():\n'
                              f'    return {callee}("pkg.leaf")\n',
            'pkg/__init__.py': '',
            'pkg/leaf.py': 'leaf = True\n'}), callee
    assert _composition_names(_tmp, {
        'composition.py': '\nimport importlib\n'
                          '\n\ndef load():\n'
                          '    return (lambda a: importlib.import_module)()'
                          '("pkg.leaf")\n',
        'pkg/__init__.py': '',
        'pkg/leaf.py': 'leaf = True\n'}) == {'composition.py'}


def test_scan_set_walks_a_deep_subscript_chain_in_linear_cost(_tmp):
    # Re-asking a subtree's verdict twice per level would score x2 per depth
    # step, in any of the three arms.
    real_scan, real_element = (_mcp_code_eval._scan,
                               _mcp_code_eval._element_node)
    tally, counts, names = [0], {}, {}

    def surrogate(real):
        def counting(*args):
            tally[0] += 1
            return real(*args)
        return counting

    def subscript(depth):
        return ('\nimport importlib\n\n\ndef load():\n'
                '    return [[importlib.import_module]]'
                f'{"[0]" * (depth - 1)}("pkg.leaf")\n')

    def calls(depth):
        return ('\nimport importlib\n\n\ndef load():\n'
                f'    return {"f(" * depth}importlib.import_module'
                f'{")" * depth}("pkg.leaf")\n')

    def tuples(depth):
        return ('\n\n\ndef load():\n'
                f'    x = {"(" * depth}0{",)" * depth}\n')

    shapes = {'subscript': subscript, 'call': calls,
              'fall-through': tuples}
    with mock.patch.multiple(
            _mcp_code_eval, _scan=surrogate(real_scan),
            _element_node=surrogate(real_element)):
        for label, build in shapes.items():
            for depth in (10, 20):
                tally[0] = 0
                names[label, depth] = _composition_names(
                    _tmp, {'composition.py': build(depth)})
                counts[label, depth] = tally[0]
    for label in shapes:
        assert counts[label, 20] <= 3 * counts[label, 10], counts
        assert names[label, 10] == names[label, 20] == {'composition.py'}, \
            names


# Each of these is refused at base while the runtime imports the leaf.
_LEAF = {'pkg/__init__.py': '', 'pkg/leaf.py': 'leaf = True\n'}
SETTLED_CALLEES = (
    ('a conditional the default decides, truthy route',
     '\nimport importlib\n\n\ndef load(c=True):\n'
     '    return ([importlib.import_module][0] if c else print)'
     '("pkg.leaf")\n'),
    ('a conditional the default decides, falsy route',
     '\n\ndef load(c=False):\n    return (0 if c else __import__)'
     '("pkg.leaf")\n'),
    ('a boolean whose left operand is the operation',
     '\n\ndef load():\n    return ([__import__][0] or print)("pkg.leaf")\n'),
    ('a boolean that falls through to the operation',
     '\n\ndef load():\n    return (0 or __import__)("pkg.leaf")\n'),
    ('an `and` that falls through to the operation',
     '\n\ndef load():\n    return (1 and __import__)("pkg.leaf")\n'),
    ('a projection read through a defaulted position',
     '\n\ndef load(i=1):\n'
     '    return getattr([print, __import__][i], "__call__")("pkg.leaf")\n'),
    ('a display carrying a `**` merge',
     '\n\ndef load():\n    return ({**{0: 1}, "a": __import__}["a"])'
     '("pkg.leaf")\n'),
    ('a field-less f-string key',
     '\n\ndef load():\n    return ({f"a": __import__}[f"a"])("pkg.leaf")\n'),
)

# Negative space: short-circuits away from the operation, and raise positions,
# which name nothing.
BOUNDS = (
    ('a boolean that short-circuits away from the operation',
     '\n\ndef load():\n    return ([__import__][0] and print)("pkg.leaf")\n',
     'clean'),
    ('a merge whose repeated key the last entry replaces',
     '\n\ndef load():\n'
     '    return ({"a": __import__, **{"a": print}}["a"])("pkg.leaf")\n',
     'clean'),
    ('an f-string key the display does not carry',
     '\n\ndef load():\n    return ({0: 1, "a": __import__}[f"b"])'
     '("pkg.leaf")\n', 'clean'),
    ('a merge display that does not carry the key',
     '\n\ndef load():\n    return ({**{0: 1}, "a": __import__}["b"])'
     '("pkg.leaf")\n', 'clean'),
    ('a merge whose carried display raises on its own key',
     '\n\ndef load():\n'
     '    return ({**{1 // 0: 2}, "a": __import__}["a"])("pkg.leaf")\n',
     'clean'),
    ('a store that takes the defaulted parameter back',
     '\n\ndef load(c=True):\n    c = False\n'
     '    return ([__import__][0] if c else print)("pkg.leaf")\n',
     'refused'),
)

UNDECIDED_CALLEES = (
    ('a conditional whose condition does not settle',
     '\n\ndef load(c):\n'
     '    return ([__import__][0] if c else print)("pkg.leaf")\n'),
    ('a boolean whose left operand declines',
     '\n\ndef load(i):\n    return ([__import__][i] or print)("pkg.leaf")\n'),
    ('an index whose key the display cannot be asked',
     '\n\ndef load(k):\n    return ({"a": __import__}[k])("pkg.leaf")\n'),
    ('a projection whose key does not fold to `__call__`',
     '\n\ndef load(k):\n'
     '    return getattr([__import__][0], k)("pkg.leaf")\n'),
    ('a default that names its own parameter',
     '\n\ndef load(c=c):\n'
     '    return ([__import__][0] if c else print)("pkg.leaf")\n'),
)


def test_the_settled_callee_families_resolve_their_module(_tmp):
    # Failures are collected: the families are arms of one fold, and a plant
    # silencing two must name both.
    wrong = []
    for label, source in SETTLED_CALLEES:
        if 'pkg/leaf.py' not in _composition_names(
                _tmp, {'composition.py': source, **_LEAF}):
            wrong.append(label)
    assert not wrong, f'still refused: {"; ".join(wrong)}'


def test_the_short_circuit_and_raise_positions_keep_the_leaf_out(_tmp):
    # Raise positions are clean, so a mutant restoring the base's decline flips
    # them to a
    # refusal; the store row stays refused because the store leaves the
    # condition undecidable.
    wrong = []
    for label, source, spoken in BOUNDS:
        verdict, detail = _scan_verdict(
            _tmp, {'composition.py': source, **_LEAF})
        if verdict != spoken or 'pkg/leaf.py' in detail:
            wrong.append(f'{label}: {verdict}')
    assert not wrong, f'leaf reached: {"; ".join(wrong)}'


def test_the_undecided_callees_stay_refused(_tmp):
    # Refusal is the fail-closed default for a callee the fold cannot decide.
    wrong = []
    for label, source in UNDECIDED_CALLEES:
        verdict, detail = _scan_verdict(
            _tmp, {'composition.py': source, **_LEAF})
        if verdict != 'refused' \
                or 'reaches the import-by-name operation' not in detail:
            wrong.append(f'{label}: {verdict}: {detail}')
    assert not wrong, '; '.join(wrong)
