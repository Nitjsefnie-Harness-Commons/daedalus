"""Derives the refusal sites the `_mcp_*` analysers spell, by what they mean
rather than how they are spelled."""
import ast
from pathlib import Path

import _mcp_code_eval
import _mcp_import_closure
import _mcp_selection_fold

TESTS = Path(__file__).resolve().parent

# Spelled here, not read out of the analysers: one module defines the raiser
# and the other only calls it. This module raises nothing, so it is absent from
# the derived set.
REFUSAL_RAISERS = frozenset({'_refuse', 'refuse', 'AssertionError'})

# Named by the function it defines, not its path, so a rename carries the
# anchor.
WALK_ENTRY = 'composition_scan_set'


def arm_sites(source, name):
    # A `call` that is a raise's own exception is the same site, not a second
    # one.
    tree = ast.parse(source)
    bound = _bound_raisers(tree)
    parents = {child: node for node in ast.walk(tree)
               for child in ast.iter_child_nodes(node)}
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Raise, ast.Call)):
            continue
        if isinstance(node, ast.Call) and (
                isinstance(parents.get(node), ast.Raise)
                or not _reaches_raiser(node.func, bound)):
            continue
        found.append((_owning_scope(node, parents, name), node.lineno))
    return found


def analyser_modules():
    # Helpers like `_mcp_code_eval` are absent because they raise nothing, not
    # because they are named out; a module the walk reaches joins the component
    # and has to be declared.
    sources = {path.stem: path.read_text(encoding='utf-8')
               for path in sorted(TESTS.glob('_mcp_*.py')) if path.is_file()}
    entries = {name for name, source in sources.items()
               if _defines_function(source, WALK_ENTRY)}
    assert len(entries) == 1, f'{WALK_ENTRY} is defined by {sorted(entries)}'
    reached = component(sources, entries.pop())
    return sorted(TESTS / f'{name}.py' for name in reached
                  if arm_sites(sources[name], f'{name}.py'))


def component(sources, entry):
    # Edges are followed in both directions: the walk reaches an importer as
    # well as an importee.
    edges = {name: _edges(source, set(sources))
             for name, source in sources.items()}
    reached = {entry}
    frontier = {entry}
    while frontier:
        further = set()
        for name in frontier:
            further |= edges[name]
            further |= {other for other, into in edges.items()
                        if name in into}
        frontier = further - reached
        reached |= frontier
    return reached


def _edges(source, known):
    tree = ast.parse(source)
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found |= _reachable(alias.name, known)
        elif isinstance(node, ast.ImportFrom) and not node.level:
            found |= _reachable(node.module or '', known)
    return found | _dynamic_edges(source, tree, known)


def _dynamic_edges(source, tree, known):
    # Only a literal name is an edge: an unreadable name is a refusal at that
    # call, already one of this module's own sites.
    bound = _mcp_import_closure._dynamic_callees(tree)
    scopes = _mcp_code_eval.scopes_for(tree, source, '')
    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if not _mcp_selection_fold.is_dynamic_import(
                _mcp_selection_fold.callee_value(
                    node, bound, scopes), bound, scopes):
            continue
        folded = _mcp_import_closure._folded_string(
            node.args[0] if node.args else None)
        if folded is not None and not folded.startswith('.'):
            found |= _reachable(folded, known)
    return found


def _reachable(name, known):
    # The module itself plus the package initialisers the runtime executes to
    # reach it, as `_import_targets` collects them.
    parts = name.split('.')
    return {'.'.join(parts[:index + 1])
            for index in range(len(parts))
            if '.'.join(parts[:index + 1]) in known}


def _bound_raisers(tree):
    # The last store of a name decides what it holds; iterated to a fixed point
    # because a store may name an alias a later store makes.
    partials = _partial_factories(tree)
    stores = sorted((node for node in ast.walk(tree)
                     if isinstance(node, (ast.Assign, ast.AnnAssign,
                                          ast.NamedExpr))),
                    key=lambda node: (node.lineno, node.col_offset))
    bound = set(REFUSAL_RAISERS)
    for _ in range(len(stores) + 1):
        settled = set(bound)
        for store in stores:
            targets = store.targets if isinstance(store, ast.Assign) \
                else [store.target]
            for target in targets:
                name = _key(target)
                if name is None:
                    continue
                if _holds_raiser(store.value, settled, partials):
                    settled.add(name)
                else:
                    settled.discard(name)
        if settled == bound:
            break
        bound = settled
    return bound


def _holds_raiser(value, bound, partials):
    if isinstance(value, ast.Call) and _key(value.func) in partials:
        return bool(value.args) and _reaches_raiser(value.args[0], bound)
    return _reaches_raiser(value, bound)


def _reaches_raiser(node, bound):
    # A walrus is the value it binds, as the walk's own fold and the runtime
    # treat it.
    if isinstance(node, ast.Name):
        return node.id in bound
    if isinstance(node, ast.Attribute):
        return node.attr in bound or _key(node) in bound
    if isinstance(node, ast.NamedExpr):
        return _reaches_raiser(node.value, bound)
    return False


def _partial_factories(tree):
    # Read off this module's own imports: a `partial` it never imported is a
    # function of its own.
    keys = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            keys.update(f'{alias.asname or alias.name}.partial'
                        for alias in node.names if alias.name == 'functools')
        elif isinstance(node, ast.ImportFrom) and node.module == 'functools':
            keys.update(alias.asname or alias.name for alias in node.names
                        if alias.name == 'partial')
    return keys


def _key(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return f'{node.value.id}.{node.attr}'
    return None


def _owning_scope(node, parents, name):
    parent = parents.get(node)
    while parent is not None:
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef,
                               ast.ClassDef)):
            return parent.name
        parent = parents.get(parent)
    return name


def _defines_function(source, function):
    return any(isinstance(node, ast.FunctionDef) and node.name == function
               for node in ast.parse(source).body)
