"""Derives which binaries the suites under `tests/` may skip on and which they
insist on."""
import ast
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _deadline_reach import _mentions  # noqa: E402
from _util import ROOT  # noqa: E402

_SUBPROCESS = ('run', 'Popen', 'check_call', 'check_output')
_SKIP_NAMES = ('skip', 'skipTest', 'SkipTest')
# Errors a missing command raises, so an `except` naming one is about a
# binary's absence.
_ABSENT_COMMAND_ERRORS = ('FileNotFoundError', 'NotADirectoryError', 'OSError')


def _shutil_modules(tree):
    return _module_aliases(tree, 'shutil')


def _module_aliases(tree, module):
    # `import shutil as sh` is the same nodes as the plain import; reading the
    # identifier literally misses it.
    names = {module}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.asname or alias.name for alias in node.names
                         if alias.name == module)
    return names


def _constants(scope):
    # Constants are bound at any depth, annotated or not; two rounds so `ALIAS
    # = TOOL` resolves.
    assignments = []
    for node in ast.walk(scope):
        if isinstance(node, ast.AnnAssign):
            target, value = node.target, node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        else:
            continue
        if isinstance(target, ast.Name):
            assignments.append((target.id, value))
    bound = {}
    for _round in (0, 1):
        for name, value in assignments:
            if (isinstance(value, ast.Constant)
                    and isinstance(value.value, str)):
                bound[name] = value.value
            elif isinstance(value, ast.Name) and value.id in bound:
                bound[name] = bound[value.id]
    return bound


def _tool_name(node, bound, modules):
    # A call with a keyword is scoped to a path the caller chose, so it says
    # nothing about the machine.
    if not (isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == 'which'
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id in modules):
        return None
    if node.keywords:
        return None
    argument = node.args[0] if node.args else None
    if isinstance(argument, ast.Name):
        return bound.get(argument.id)
    if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
        return argument.value
    return None


def _dotted_or_bare_name(node):
    if isinstance(node, ast.Call):
        node = node.func
    if isinstance(node, ast.Name):
        return node.id
    return node.attr if isinstance(node, ast.Attribute) else ''


def _skips(body):
    # The skip is the distinguishing property: most `shutil.which` uses are
    # asserts stating requirements the jobs already meet.
    for statement in body:
        for part in ast.walk(statement):
            if isinstance(part, ast.Call):
                if _dotted_or_bare_name(part) in _SKIP_NAMES:
                    return True
            elif isinstance(part, ast.Raise):
                name = _dotted_or_bare_name(part.exc)
                if name in _SKIP_NAMES or name.endswith('Skipped'):
                    return True
    return False


def _tolerates_absence(body):
    # A guard that returns carries on without the tool as much as one that
    # skips.
    return _skips(body) or any(isinstance(part, ast.Return)
                               for statement in body
                               for part in ast.walk(statement))


def _command_sites(tree, parent, bound_for, modules):
    # The command word is read through the scope's constants as well as
    # literals.
    sites = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        if _dotted_or_bare_name(node) not in _SUBPROCESS:
            continue
        if not _names_subprocess(node.func, modules):
            continue
        argv = node.args[0]
        if not isinstance(argv, (ast.List, ast.Tuple)) or not argv.elts:
            continue
        first = argv.elts[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            word = first.value
        elif isinstance(first, ast.Name):
            word = bound_for(node).get(first.id)
        else:
            continue
        if word:
            sites.append((word, _try_around(parent, node)))
    return sites


def _try_around(parent, node):
    current = node
    while current in parent:
        current = parent[current]
        if isinstance(current, ast.Try):
            return current
    return None


def _block_answers_a_missing_command(block):
    # A skip only, not a return: a helper that catches OSError to return a
    # failure string has not decided the suite may run without the binary.
    if block is None:
        return False
    return any(_catches_a_missing_command(handler.type)
               and _skips(handler.body)
               for handler in block.handlers)


def _catches_a_missing_command(handler):
    if handler is None:
        return False
    clauses = handler.elts if isinstance(handler, ast.Tuple) else [handler]
    return any(_dotted_or_bare_name(part) in _ABSENT_COMMAND_ERRORS
               for clause in clauses for part in ast.walk(clause))


def _names_subprocess(func, modules):
    if isinstance(func, ast.Attribute):
        return (isinstance(func.value, ast.Name)
                and func.value.id in modules)
    return isinstance(func, ast.Name) and func.id in modules


def _lookup_target_names(statement, lookup):
    # An AnnAssign has `.target`, not `.targets`; a chained assignment gives
    # one value to every target.
    # A tuple target binds elementwise against a tuple value and nothing
    # against any other value:
    # `(a, b) = c = which(t)` is a ValueError at runtime, so it binds nothing
    # on purpose.
    if isinstance(statement, ast.AnnAssign):
        target, value = statement.target, statement.value
    elif isinstance(statement, ast.Assign) and len(statement.targets) == 1:
        target, value = statement.targets[0], statement.value
    elif isinstance(statement, ast.Assign):
        # `a = b, c = which(t), None` gives `a` the whole tuple and unpacks it
        # into `b` and `c`:
        # resolve each target against the value, or the tool is filed under
        # `a`.
        return tuple(
            name for item in statement.targets
            for name in _one_target(item, statement.value, lookup))
    else:
        return ()
    return _one_target(target, value, lookup)


def _one_target(target, value, lookup):
    if isinstance(target, ast.Name):
        return (target.id,)
    if (isinstance(target, ast.Tuple) and isinstance(value, ast.Tuple)
            and len(target.elts) == len(value.elts)):
        # Node identity, not a name test: `lookup` is the call node.
        return tuple(name.id for name, item in zip(target.elts, value.elts)
                     if isinstance(name, ast.Name)
                     and lookup in ast.walk(item))
    return ()


def _role_of_lookup(parent, node, tool, skipped, present):
    current = node
    while current in parent:
        current = parent[current]
        if isinstance(current, ast.If) and node in ast.walk(current.test):
            (skipped if _tolerates_absence(current.body)
             else present).add(tool)
            return
        if isinstance(current, ast.Assert) and node in ast.walk(current.test):
            present.add(tool)
            return
        if isinstance(current, ast.stmt):
            scope = _scope(parent, current)
            for bound in _lookup_target_names(current, node):
                _role_of_binding(scope, bound, tool, skipped, present)
            return


def _scope(parent, node):
    # Function or module only: a guard in another function is that function's
    # lookup's guard.
    current = node
    while current in parent:
        current = parent[current]
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)):
            return current
        if isinstance(current, ast.Module):
            return current
    return None


def _role_of_binding(scope, name, tool, skipped, present):
    # Any spelling of "is it missing" counts; a bare truthiness test whose body
    # skips counts too, and that errs toward a red build.
    # The mention test runs first: a module holds hundreds of `if`s and few
    # guard a lookup.
    if scope is None:
        return
    if any(_mentions(part.test, frozenset((name,)))
           and _tolerates_absence(part.body)
           for part in ast.walk(scope) if isinstance(part, ast.If)):
        skipped.add(tool)
    if any(_mentions(part.test, frozenset((name,))) for part in ast.walk(scope)
           if isinstance(part, ast.Assert)):
        present.add(tool)


def _skip_texts(tree):
    # Corroboration only: a skip naming the tool is a skip on it, whatever
    # plumbing carried the lookup.
    texts = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = _dotted_or_bare_name(node)
        elif isinstance(node, ast.Raise):
            name = _dotted_or_bare_name(node.exc)
        else:
            continue
        if name in _SKIP_NAMES or name.endswith('Skipped'):
            texts.extend(part.value for part in ast.walk(node)
                         if isinstance(part, ast.Constant)
                         and isinstance(part.value, str))
    return texts


_ROLES = []


def _tool_roles():
    # Cached per process: deriving parses every module under tests/.
    if not _ROLES:
        _ROLES.append(_derive_tool_roles())
    return _ROLES[0]


def _derive_tool_roles(sources=None):
    # `present` is no exemption from the required set: this cannot tell an
    # assert the tree always reaches from one it never does.
    # What needs no install is named in the control's SHIPPED_BY_THE_IMAGE.
    # `sources` is a seam for driving the derivation over a synthetic module.
    # Two passes, re-parsing in the second, so every tree is not held at once
    # under a 4 GB cap.
    if sources is None:
        sources = sorted((ROOT / 'tests').rglob('*.py'))
    candidates = set()
    for source in sources:
        tree = _read_tree(source)
        modules = _shutil_modules(tree)
        bound = _constants(tree)
        candidates |= {name for name in
                       (_tool_name(node, bound, modules)
                        for node in ast.walk(tree)) if name}
    skipped, present = set(), set()
    for source in sources:
        tree = _read_tree(source)
        parent = _parents_of(tree)
        modules = _shutil_modules(tree)
        launchers = _module_aliases(tree, 'subprocess')
        # One walk for every scope, not one per lookup: re-walking a module per
        # call is too slow over 340 modules.
        scopes = {id(node): _constants(node) for node in ast.walk(tree)
                  if isinstance(node, (ast.Module, ast.FunctionDef,
                                       ast.AsyncFunctionDef))}
        # A function sees the module's bindings and its own shadow them.
        module_level = scopes.get(id(tree), {})
        scopes = {key: {**module_level, **value}
                  for key, value in scopes.items()}

        def bound_for(node, _parent=parent, _scopes=scopes, _tree=tree):
            return _scopes.get(id(_scope(_parent, node) or _tree), {})

        commands = _command_sites(tree, parent, bound_for, launchers)
        present |= {word for word, _block in commands}
        skipped |= {word for word, block in commands
                    if _block_answers_a_missing_command(block)}
        for text in _skip_texts(tree):
            skipped |= {tool for tool in candidates
                        if re.search(rf'\b{re.escape(tool)}\b', text)}
        for node in ast.walk(tree):
            tool = _tool_name(node, bound_for(node), modules)
            if tool is not None:
                _role_of_lookup(parent, node, tool, skipped, present)
    return skipped, present


def _read_tree(source):
    if isinstance(source, str):
        return ast.parse(source)
    return ast.parse(source.read_text(encoding='utf-8'))


def _parents_of(tree):
    return {child: node for node in ast.walk(tree)
            for child in ast.iter_child_nodes(node)}


# One witness per way the recogniser's structure can fail, not an enumeration
# of spellings: a change that drops an arm turns it red.
# Shapes still unread: a `which` over a loop variable (the tool is never a
# candidate), `os.popen`,
# a string argv under `shell=True`, a skip helper named neither `skip*` nor
# `*Skipped`.
# `(a, b) = c = which(t)` is a ValueError at runtime, so it is not handled.
GUARDED_ON = {
    'inline identity':
        'if shutil.which(TOOL) is None:\n    _util.skip("no parser")',
    'inline truthiness':
        'if not shutil.which(TOOL):\n    _util.skip("no parser")',
    'inline not-identity':
        'if shutil.which(TOOL) is not None:\n    return',
    'bound identity':
        'found = shutil.which(TOOL)\nif found is None:\n'
        '    _util.skip("no parser")',
    'bound truthiness':
        'found = shutil.which(TOOL)\nif not found:\n'
        '    _util.skip("no parser")',
    'bound equality':
        'found = shutil.which(TOOL)\nif found == None:\n'
        '    _util.skip("no parser")',
    'bound inequality':
        'found = shutil.which(TOOL)\nif found != None:\n'
        '    _util.skip("no parser")',
    'bound membership':
        'found = shutil.which(TOOL)\nif found in (None,):\n'
        '    _util.skip("no parser")',
    'bound conjunction':
        'found = shutil.which(TOOL)\nif found is None or not extra:\n'
        '    _util.skip("no parser")',
    'aliased import':
        'found = sh.which(TOOL)\nif not found:\n'
        '    _util.skip("no parser")',
    'annotated constant':
        'found = shutil.which(NAMED)\nif not found:\n'
        '    _util.skip("no parser")',
    'constant bound in a function':
        'def probe():\n    local = TOOL\n    found = shutil.which(local)\n'
        '    if not found:\n        _util.skip("no parser")\n',
    'annotated binding of the result':
        'found: str = shutil.which(TOOL)\nif not found:\n'
        '    _util.skip("no parser")',
    'tuple-unpacked binding of the result':
        'found, _rest = shutil.which(TOOL), None\nif not found:\n'
        '    _util.skip("no parser")',
    'second slot of a tuple-unpacked binding':
        'def probe():\n    _first, found = None, shutil.which(TOOL)\n'
        '    if not found:\n        _util.skip("no parser")\n',
    'second name of a chained assignment':
        'first = found = shutil.which(TOOL)\nif not found:\n'
        '    _util.skip("no parser")',
    'first name of a chained assignment':
        'first = found = shutil.which(TOOL)\nif not first:\n'
        '    _util.skip("no parser")',
    'tuple target in a comma-separated target list':
        'whole = first, rest = shutil.which(TOOL), None\n'
        'if not first:\n    _util.skip("no parser")',
    'name target in a comma-separated target list':
        'whole = first, rest = shutil.which(TOOL), None\n'
        'if not whole:\n    _util.skip("no parser")',
    'command that cannot be started':
        'try:\n    subprocess.run([TOOL, "--version"], check=True)\n'
        'except FileNotFoundError:\n    _util.skip("no parser")',
    'aliased command that cannot be started':
        'try:\n    sp.run([TOOL, "--version"], check=True)\n'
        'except OSError:\n    _util.skip("no parser")',
}
_PREAMBLE = ('import shutil\nimport subprocess\nimport shutil as sh\n'
             'import subprocess as sp\nTOOL = "gojq"\nNAMED: str = "gojq"\n')


REQUIRED_ON = {
    'inline assert':
        'assert shutil.which(TOOL), "the parser runs the fixture"',
    'bound assert':
        'found = shutil.which(TOOL)\n'
        'assert found, "the parser runs the fixture"',
    'a command run without asking':
        'subprocess.run([TOOL, "--version"], check=True)',
}
# Nothing in the tree is written this way today; without these cases a planted
# one reads green.
BOTH_ON = {
    'asserted elsewhere, skipped here':
        'def required():\n    assert shutil.which(TOOL), "the parser is '
        'the fixture"\n\n\n'
        'def optional():\n    found = shutil.which(TOOL)\n'
        '    if not found:\n        _util.skip("no parser")\n',
    'run unguarded, skipped when it cannot start':
        'def unguarded():\n    subprocess.run([TOOL, "--version"], '
        'check=True)\n\n\n'
        'def optional():\n    try:\n'
        '        subprocess.run([TOOL, "--format", "json"], check=True)\n'
        '    except FileNotFoundError:\n        _util.skip("no parser")\n',
}
