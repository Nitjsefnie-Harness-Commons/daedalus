"""The MCP composition's static import closure: resolves every import or
refuses by name and line."""
import ast
from pathlib import Path
from typing import cast

import _mcp_code_eval
import _mcp_dead_code
import _mcp_selection_fold


DYNAMIC_ATTRIBUTES = _mcp_selection_fold.DYNAMIC_ATTRIBUTES
REGISTRY_NAMES = _mcp_selection_fold.REGISTRY_NAMES

REGISTRY_ATTRIBUTE = 'modules'

_HIDDEN_NOUN = {
    'operation': 'the import-by-name operation',
    'registry': 'the module registry',
    'code eval': 'a code-evaluating builtin',
}

CLOSURE_TAIL = ('; import it normally or pass an absolute constant, because '
                'an import closure that silently skips a module it cannot '
                'resolve is not closed')


def dotted_module(path, root):
    # Dotted from the root, since two modules can share a stem.
    return '.'.join(
        path.resolve().relative_to(Path(root).resolve()).with_suffix('')
        .parts)


def _refuse(path, root, node, detail):
    raise AssertionError(
        f'{dotted_module(path, root)}:{node.lineno}: {detail}{CLOSURE_TAIL}')


def composition_scan_set(composition, root):
    # A static walk to a fixed point: an import is collected wherever written,
    # dead
    # code included, while a call the runtime never makes draws no refusal
    # (`_mcp_dead_code`). A target it cannot determine fails loudly.
    root = Path(root).resolve()
    composition = Path(composition).resolve()
    seen = {composition}
    pending = [composition]
    while pending:
        path = pending.pop()
        try:
            targets = _import_targets(path, root)
        except RecursionError:
            # The handler runs with the frame popped, so it has the headroom
            # the walk
            # did not. No line to name: the tree never parsed far enough.
            raise AssertionError(
                f'{dotted_module(path, root)} is too deeply nested to '
                f'follow{CLOSURE_TAIL}') from None
        for target in targets:
            if target not in seen:
                seen.add(target)
                pending.append(target)
    return sorted(path for path in seen
                  if 'tests' not in path.relative_to(root).parts)


def _dynamic_callees(tree):
    # An import binds its FIRST dotted component. The builtin `__import__` is
    # bound
    # before anything runs. `sys` binds the name whose `modules` attribute is
    # the
    # registry; `from sys import modules` and `import sys.modules` bind the
    # registry.
    bound = {'__import__': 'by name'}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                head = alias.name.partition('.')[0]
                if alias.name == 'sys.modules' and alias.asname:
                    bound[alias.asname] = 'registry'
                elif head in ('importlib', 'builtins', 'sys'):
                    bound[alias.asname or head] = head
        elif isinstance(node, ast.ImportFrom):
            if not node.level:
                names = {
                    'importlib': DYNAMIC_ATTRIBUTES,
                    'builtins': ('__import__',)}.get(
                        cast(str, node.module), ())
                for alias in node.names:
                    if alias.name in names:
                        bound[alias.asname or alias.name] = 'by name'
                    elif node.module == 'sys' and alias.name == 'modules':
                        bound[alias.asname or 'modules'] = 'registry'
    return bound


def _unresolved_callee_mentions(call, bound, scopes):
    # The fold is asked first: a container is not callable, so a mention it
    # carries is about the wrong value.
    value = _mcp_selection_fold.unresolvable_callee(call, bound, scopes)
    return value is not None and _mcp_selection_fold.yields_the_operation(
        value, bound, scopes)


def _store_leaves(target):
    if isinstance(target, (ast.Tuple, ast.List)):
        for element in target.elts:
            yield from _store_leaves(element)
    elif isinstance(target, ast.Starred):
        yield from _store_leaves(target.value)
    else:
        yield target


class _BindingWalk(ast.NodeVisitor):
    # Reads stores, not statement kinds. An `except ... as` name binds the
    # caught
    # exception, so only the operation axis and the rebind apply to it. A
    # tracked
    # name is never allowed to be rebound, so the map stays a fixed point.

    def __init__(self, bound, scopes, refuse):
        self.bound = bound
        self.scopes = scopes
        self.refuse = refuse

    def _alias(self, node):
        self.refuse(
            node, f'{ast.unparse(node)} binds the import-by-name operation to '
            'a name this scan cannot follow')

    def _registry_alias(self, node):
        self.refuse(
            node, f'{ast.unparse(node)} binds the module registry to a name '
            'this scan cannot follow')

    def _code_eval_alias(self, node):
        self.refuse(
            node, f'{ast.unparse(node)} binds a code-evaluating builtin to a '
            'name this scan cannot follow')

    def _rebind(self, node, name):
        self.refuse(
            node, f'{ast.unparse(node)} rebinds {name!r}, which this scan '
            'maps to the import-by-name operation, to a value it cannot '
            'follow')

    def _hidden(self, values):
        # Shared by `_leaf` and `_defaults` so no axis is weaker on a store
        # form.
        if any(value is not None
               and _mcp_selection_fold.yields_the_operation(
                   value, self.bound, self.scopes, delivered=True)
               for value in values):
            return 'operation'
        if any(value is not None and _yields_the_registry(value, self.bound)
               for value in values):
            return 'registry'
        if any(value is not None
               and _mcp_code_eval.yields_code_eval(
                   value, self.bound, self.scopes) for value in values):
            return 'code eval'
        return None

    def _leaf(self, node, target, values):
        # A target the pairing could not read is offered every value, since any
        # may
        # land in any leaf.
        hidden = self._hidden(values)
        if hidden == 'operation':
            self._alias(node)
        elif hidden == 'registry':
            self._registry_alias(node)
        elif isinstance(target, ast.Name) and target.id in self.bound:
            self._rebind(node, target.id)
        elif hidden == 'code eval':
            self._code_eval_alias(node)

    def _pooled(self, node, target, values):
        for leaf in _store_leaves(target):
            self._leaf(node, leaf, values)

    def _paired(self, node, target, value):
        if isinstance(target, (ast.Tuple, ast.List)) \
                and isinstance(value, (ast.Tuple, ast.List)):
            if len(target.elts) == len(value.elts):
                for element, item in zip(target.elts, value.elts):
                    self._paired(node, element, item)
                return
            self._pooled(node, target, list(value.elts))
            return
        if isinstance(target, (ast.Tuple, ast.List, ast.Starred)):
            self._pooled(node, target, [value])
            return
        self._leaf(node, target, [value])

    def _each(self, node, target, expression):
        if isinstance(expression, (ast.Tuple, ast.List)):
            for item in expression.elts:
                self._paired(node, target, item)
        else:
            self._paired(node, target, expression)

    def _refuse_default(self, node, name, default, hidden):
        self.refuse(
            node, f'parameter {name}={ast.unparse(default)} binds '
            f'{_HIDDEN_NOUN[hidden]} to a name this scan cannot follow')

    def _defaults(self, node, names, defaults):
        # A parameter with no default shadowing a tracked name leaves the map
        # on the
        # conservative side.
        for name, default in zip(names, defaults):
            hidden = self._hidden([default])
            if hidden is not None:
                self._refuse_default(node, name, default, hidden)

    def _positional_defaults(self, node):
        args = node.args
        positional = [arg.arg for arg in args.posonlyargs + args.args]
        self._defaults(
            node, positional[len(positional) - len(args.defaults):],
            args.defaults)

    def _keyword_defaults(self, node):
        args = node.args
        self._defaults(
            node, [arg.arg for arg in args.kwonlyargs], args.kw_defaults)

    def visit_Assign(self, node):
        self.generic_visit(node)
        for target in node.targets:
            self._paired(node, target, node.value)

    def visit_AugAssign(self, node):
        self.generic_visit(node)
        self._paired(node, node.target, node.value)

    def visit_AnnAssign(self, node):
        self.generic_visit(node)
        if node.value is not None:
            self._paired(node, node.target, node.value)

    def visit_NamedExpr(self, node):
        self.generic_visit(node)
        self._paired(node, node.target, node.value)

    def visit_For(self, node):
        self.generic_visit(node)
        self._each(node, node.target, node.iter)

    visit_AsyncFor = visit_For  # pyright: ignore[reportAssignmentType]

    def _comprehension(self, node):
        self.generic_visit(node)
        # A generator node has no line, so a refusal names the enclosing
        # expression.
        for generator in node.generators:
            self._each(node, generator.target, generator.iter)

    visit_ListComp = _comprehension
    visit_SetComp = _comprehension
    visit_DictComp = _comprehension
    visit_GeneratorExp = _comprehension

    def visit_With(self, node):
        self.generic_visit(node)
        for item in node.items:
            if item.optional_vars is not None:
                self._paired(node, item.optional_vars, item.context_expr)

    visit_AsyncWith = visit_With  # pyright: ignore[reportAssignmentType]

    def visit_ExceptHandler(self, node):
        self.generic_visit(node)
        if not node.name:
            return
        if node.type is not None \
                and _mcp_selection_fold.yields_the_operation(
                    node.type, self.bound, self.scopes, delivered=True):
            self._alias(node)
        elif node.name in self.bound:
            self._rebind(node, node.name)

    def visit_FunctionDef(self, node):
        self.generic_visit(node)
        self._positional_defaults(node)
        self._keyword_defaults(node)

    visit_AsyncFunctionDef = (  # pyright: ignore[reportAssignmentType]
        visit_FunctionDef)

    def visit_Lambda(self, node):
        self.generic_visit(node)
        self._positional_defaults(node)
        self._keyword_defaults(node)


def _refused_bindings(tree, bound, scopes, refuse, dead):
    # Every refusal passes through one callable, so a node the runtime never
    # executes is dropped there.
    _BindingWalk(bound, scopes, lambda node, detail: None
                 if node in dead else refuse(node, detail)).visit(tree)


def _looks_the_operation_up(node, bound):
    # A constant spelling of the operation's attribute, or an unknown attribute
    # read off a tracked name; anything else is an ordinary lookup.
    if not (isinstance(node.func, ast.Name) and node.func.id == 'getattr'):
        return False
    if len(node.args) < 2:
        return False
    obj, attribute = node.args[0], node.args[1]
    if isinstance(attribute, ast.Constant):
        return attribute.value in DYNAMIC_ATTRIBUTES
    return isinstance(obj, ast.Name) and obj.id in bound


def _registry_mention(value, bound, stop_at_call=False):
    # Only a name bound to `sys` or the registry counts, so `importlib.modules`
    # is
    # not a mention. `stop_at_call` skips a call's result, for the base test.
    if stop_at_call and isinstance(value, ast.Call):
        return False
    if isinstance(value, ast.Name):
        return bound.get(value.id) in REGISTRY_NAMES
    return any(_registry_mention(child, bound, stop_at_call)
               for child in ast.iter_child_nodes(value))


def _is_namespace(value, bound):
    # The base must BE a namespace, not merely mention a registry-carrying
    # name:
    # `sys.argv` and `sys.path` are ordinary attributes. A call is not crossed.
    return isinstance(value, ast.Attribute) and value.attr == '__dict__' \
        and _registry_mention(value.value, bound, stop_at_call=True)


def _is_registry(node, bound):
    # A subscript's key is folded: the registry's name is the registry, another
    # constant resolves that attribute, an unreadable key is refused only on a
    # NAMESPACE base (the call-result limit covers a call's result).
    if isinstance(node, ast.Name):
        return bound.get(node.id) == 'registry'
    if isinstance(node, ast.Attribute) and node.attr == REGISTRY_ATTRIBUTE:
        return _registry_mention(node.value, bound)
    if isinstance(node, ast.Subscript):
        key = _folded_string(node.slice)
        if key is not None and key != REGISTRY_ATTRIBUTE:
            return False
        if key == REGISTRY_ATTRIBUTE:
            return _registry_mention(node.value, bound)
        return _is_namespace(node.value, bound)
    return False


def _yields_the_registry(value, bound):
    # Store-side counterpart of `_is_registry`; a call is the declared
    # call-result limit.
    if isinstance(value, ast.Name):
        return bound.get(value.id) in REGISTRY_NAMES
    if isinstance(value, ast.Attribute):
        return _is_registry(value, bound)
    if isinstance(value, ast.Call):
        return False
    return any(_yields_the_registry(child, bound)
               for child in ast.iter_child_nodes(value))


def _program_argument(call):
    # For `eval`/`exec`/`compile` the keyword spelling is `source`.
    if call.args:
        return call.args[0]
    for keyword in call.keywords:
        if keyword.arg == 'source':
            return keyword.value
    return None


def _may_be_a_name(node):
    # No argument, or a non-string constant, raises before importing anything.
    return node is not None and not (
        isinstance(node, ast.Constant) and not isinstance(node.value, str))


def _folded_string(node):
    # Folds literal concatenation and field-less f-strings; an interpolating
    # one
    # is unreadable.
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr) and all(
            isinstance(part, ast.Constant) and isinstance(part.value, str)
            for part in node.values):
        return ''.join(
            part.value for part in node.values
            if isinstance(part, ast.Constant) and isinstance(part.value, str))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _folded_string(node.left)
        right = _folded_string(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _refused_string_reads(tree, bound, refuse, dead):
    # Both cases go through `_folded_string`, the single authority for a
    # readable string.
    for node in ast.walk(tree):
        if node in dead:
            continue
        folded = _folded_string(node)
        if folded is not None and folded in DYNAMIC_ATTRIBUTES:
            refuse(node, f'the string {folded!r} names the import-by-name'
                   ' operation, which this scan cannot follow')
        elif _is_registry(node, bound):
            refuse(node, f'a module is read out of the registry by'
                   f' {ast.unparse(node)}, which this scan cannot resolve')


def _import_targets(path, root):
    # A callee is read by its folded value
    # (`_mcp_selection_fold.static_value`): a
    # callee the fold cannot decide is refused when it mentions the operation.
    # A
    # lambda or a container the fold decides cannot be called, so both are
    # clean.
    # Declared limits, deliberately accepted and unpinned (pinning one would
    # forbid
    # closing it), so the closure can be quietly short:
    # - a call's result (`__import__('sys').modules[k]`; refusing every store
    # of
    #     a call would refuse `mod = importlib.import_module('fcntl')`);
    # - a tracked module or the operation handed as a call argument
    # (`use(sys)`);
    #   - a string assembled at runtime (interpolated f-string, `''.join`,
    #     `.format()`, `%`, a concatenation with a name).
    # `test_mcp_import_refusals.py` enumerates this module's refusal sites from
    # the
    # source; `_refuse_default` alone spells three at one site.
    targets = set()
    source = path.read_text(encoding='utf-8')
    tree = ast.parse(source)
    bound = _dynamic_callees(tree)
    dead = _mcp_dead_code.dead_nodes(tree)
    scopes = _mcp_code_eval.scopes_for(tree, source, str(path))
    package = path.resolve().relative_to(Path(root).resolve()).parent.parts
    _refused_bindings(
        tree, bound, scopes,
        lambda node, detail: _refuse(path, root, node, detail), dead)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                targets |= _resolve_name(alias.name, (), root)
        elif isinstance(node, ast.ImportFrom):
            base = package[:max(len(package) + 1 - node.level, 0)] \
                if node.level else ()
            if any(alias.name == '*' for alias in node.names):
                _refuse(path, root, node,
                        'a star import binds names this scan cannot follow')
            if node.module:
                targets |= _resolve_name(node.module, base, root)
            for alias in node.names:
                if alias.name != '*':
                    name = f'{node.module}.{alias.name}' if node.module \
                        else alias.name
                    targets |= _resolve_name(name, base, root)
        elif node in dead:
            # The gate is here; the two branches above are deliberately
            # ungated, since a
            # static import is a declaration collected wherever it is written.
            pass
        elif isinstance(node, ast.Call) \
                and _mcp_selection_fold.is_dynamic_import(
                    _mcp_selection_fold.callee_value(
                        node, bound, scopes), bound, scopes):
            argument = node.args[0] if node.args else None
            folded = _folded_string(argument)
            if folded is not None and not folded.startswith('.'):
                targets |= _resolve_name(folded, (), root)
            elif not _may_be_a_name(argument):
                # An argument that is visibly not a name raises before
                # importing: clean.
                pass
            else:
                _refuse(path, root, node,
                        'import_module/__import__ is called with a name '
                        'this scan cannot read statically')
        elif isinstance(node, ast.Call) and _unresolved_callee_mentions(
                node, bound, scopes):
            _refuse(path, root, node,
                    f'{ast.unparse(node.func)} reaches the import-by-name '
                    'operation through a value this scan cannot resolve')
        elif isinstance(node, ast.Call) and _looks_the_operation_up(
                node, bound):
            _refuse(path, root, node,
                    f'{ast.unparse(node)} can hand out the import-by-name '
                    'operation through a lookup this scan cannot follow')
        elif isinstance(node, ast.Call) and _mcp_code_eval.may_be_code_eval(
                node.func, bound, scopes):
            program = _program_argument(node)
            if program is not None:
                program = _folded_string(program)
            if program is not None:
                _refuse(path, root, node,
                        f'the program {program!r} is handed to a '
                        'code-evaluating builtin, which this scan cannot '
                        'resolve')
            # A program the folder cannot read as a constant is a declared
            # limit.
    _refused_string_reads(
        tree, bound,
        lambda node, detail: _refuse(path, root, node, detail), dead)
    return targets


def _resolve_name(name, base, root):
    # Relative imports arrive resolved against the importing package in `base`.
    # Empty when no prefix matches the repository (stdlib, site packages).
    parts = (*base, *name.split('.'))
    found = set()
    probe = Path(root).resolve()
    for index, part in enumerate(parts):
        package = probe / part
        if package.is_dir():
            probe = package
            init = package / '__init__.py'
            if init.is_file():
                found.add(init.resolve())
            continue
        module = probe / f'{part}.py'
        if index == len(parts) - 1 and module.is_file():
            found.add(module.resolve())
        break
    return found
