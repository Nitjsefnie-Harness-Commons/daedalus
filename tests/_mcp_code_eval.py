"""Recognises the code-evaluating builtins (`eval`, `exec`, `compile`) for the
import-closure walk, and the scope model that tells a builtin from a
shadowing name."""
import ast
import symtable
from typing import TypeGuard


CODE_EVAL_BUILTINS = ('eval', 'exec', 'compile')

# Includes comprehensions: whether the interpreter gives one a scope is the
# resolver's answer, so one with no scope is not matched.
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_SCOPE_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef,
                ast.Lambda) + _COMPREHENSIONS
_COMP_NAMES = {ast.ListComp: 'listcomp', ast.SetComp: 'setcomp',
               ast.DictComp: 'dictcomp', ast.GeneratorExp: 'genexpr'}

# Bodies that run only sometimes: a `from builtins` inside one is not a binding
# at the next statement.
_GUARDED = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try,
            ast.With, ast.AsyncWith, ast.Match)


class _Scopes:
    # A scope the walk cannot line up with the resolver's is read in its
    # enclosing scope and every node inside it is marked uncertain;
    # `denotes_builtin` declines on the mark.

    def __init__(self, tree, source, filename):
        self._root = symtable.symtable(source, filename, 'exec')
        self._root_binds = {symbol.get_name() for symbol
                            in self._root.get_symbols()
                            if symbol.is_assigned() or symbol.is_imported()
                            or symbol.is_parameter() or symbol.is_namespace()}
        self._scope_of = {}
        self._from_builtins = set()
        self._module_bind_line = {}
        self._enclosing = {}
        self._local = {}
        self._alias = {}
        self._uncertain = {}
        self._scope_ast = {}
        self._rebound = self._rebindings()
        # Cursor into each table's children; it has to be able to go back (see
        # `_match`).
        self._cursor = {}
        self._walk(tree, self._root)

    def _rebindings(self):
        # `global b` in a nested scope is a module binding the root symbol does
        # not report. The compiler flags every binding form as assigned or
        # imported, so the set comes from its tables.
        # The root is not walked, and a `nonlocal` store is absent (it lands on
        # the nested symbol). A module-level use above a rebinding is refused
        # where the runtime reaches: the cheap direction.
        rebound = set()
        pending = list(self._root.get_children())
        while pending:
            table = pending.pop()
            pending.extend(table.get_children())
            rebound.update(symbol.get_name() for symbol in table.get_symbols()
                           if symbol.is_global()
                           and (symbol.is_assigned() or symbol.is_imported()))
        return rebound

    @staticmethod
    def _symbols(table):
        return {symbol.get_name(): symbol for symbol in table.get_symbols()}

    def _match(self, table, name, line):
        # Children and the nodes naming them are in source order, except `ast`
        # walks a function's body before its decorators, so the cursor rewinds
        # when its line has passed; a rewind only adds candidates, each still
        # matched on name and line.
        # Second result: a scope that exists and was not taken is a miss that
        # marks its nodes uncertain; no scope at all (an inlined comprehension)
        # is a real answer.
        children = table.get_children()
        index = self._cursor.get(id(table), 0)
        if index and children[index - 1].get_lineno() > line:
            index = 0
        while index < len(children) and children[index].get_lineno() < line:
            index += 1
        for later in range(index, len(children)):
            child = children[later]
            if child.get_lineno() > line:
                return None, False
            if child.get_name() == name:
                self._cursor[id(table)] = later + 1
                return child, False
        return None, (index < len(children)
                      and children[index].get_lineno() == line)

    def _note(self, name, lineno):
        prior = self._module_bind_line.get(name)
        if prior is None or lineno < prior:
            self._module_bind_line[name] = lineno

    def _record_module_binding(self, node):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            self._note(node.id, node.lineno)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef,
                               ast.ClassDef)):
            self._note(node.name, node.lineno)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                self._note(alias.asname or alias.name.partition('.')[0],
                           node.lineno)

    def _walk(self, node, table, guarded=False, uncertain=False):
        self._scope_of[id(node)] = table
        if uncertain:
            self._uncertain[id(node)] = True
        if table is self._root:
            self._record_module_binding(node)
        if isinstance(node, ast.ImportFrom) and node.module == 'builtins' \
                and not node.level:
            self._record_builtin_alias(node, table, guarded)
        enclosing = table
        if isinstance(node, _SCOPE_NODES):
            name = 'lambda' if isinstance(node, ast.Lambda) else (
                _COMP_NAMES[type(node)] if isinstance(node, _COMPREHENSIONS)
                else node.name)
            child, missed = self._match(table, name, node.lineno)
            if child is not None:
                self._scope_ast[id(child)] = node
                self._enclosing[id(child)] = table
                self._local[id(child)] = {symbol.get_name() for symbol
                                          in child.get_symbols()
                                          if symbol.is_local()}
                # A `def` under a conditional binds inside its scope whenever
                # the function is called.
                table, guarded = child, False
            else:
                uncertain = uncertain or missed
        inside = guarded or isinstance(node, _GUARDED)
        # A comprehension's first iterable and a `def`'s decorators run in the
        # enclosing scope.
        outside = {id(node.generators[0].iter)} \
            if isinstance(node, _COMPREHENSIONS) else set()
        outside.update(id(decorator)
                       for decorator in getattr(node, 'decorator_list', ()))
        for child in ast.iter_child_nodes(node):
            self._walk(child, enclosing if id(child) in outside else table,
                       inside, uncertain)

    def _record_builtin_alias(self, node, table, guarded):
        # `from builtins import X` binds the builtin itself, recorded per
        # scope. `guarded` marks a body that runs only sometimes: the binding
        # is possible at a use, not established.
        aliases = self._alias.setdefault(id(table), {})
        for alias in node.names:
            aliases[alias.asname or alias.name] = (alias.name, node.lineno,
                                                   guarded)
            if alias.name in CODE_EVAL_BUILTINS:
                self._from_builtins.add(alias.asname or alias.name)

    def is_code_evaluating(self, node):
        # Deliberately looser than `denotes_builtin`: any alias in the module
        # counts, since a false positive costs a refusal and a false negative a
        # closure entry.
        return node.id in self._from_builtins or (
            node.id in CODE_EVAL_BUILTINS and self.is_builtin(node))

    def _owner(self, table, name):
        while table is not None:
            bound = self._root_binds if table is self._root \
                else self._local.get(id(table), ())
            if name in bound:
                return table
            table = self._enclosing.get(id(table))
        return None

    def parameter_default(self, node, name):
        # Declined: an unmatched scope, a store in the owning scope or a nested
        # `nonlocal` store, and a default naming a parameter of its own
        # signature (a cycle).
        # The answer is the entry value; a call-site override can admit a leaf
        # the runtime does not import, the fail-safe direction.
        if self._uncertain.get(id(node)):
            return None
        table = self._owner(self._scope_of.get(id(node)), name)
        if table is None:
            return None
        definition = self._scope_ast.get(id(table))
        if definition is None:
            return None
        symbol = self._symbols(table).get(name)
        if symbol is None or not symbol.is_parameter() \
                or symbol.is_assigned():
            return None
        pending = list(table.get_children())
        while pending:
            child = pending.pop()
            pending.extend(child.get_children())
            nested = self._symbols(child).get(name)
            if nested is not None and nested.is_assigned() \
                    and nested.is_free():
                return None
        default = _default_of(definition.args, name)
        if default is None:
            return None
        parameters = {argument.arg for argument in
                      definition.args.posonlyargs + definition.args.args
                      + definition.args.kwonlyargs}
        if any(isinstance(child, ast.Name) and child.id in parameters
               for child in ast.walk(default)):
            return None
        return default

    def denotes_builtin(self, node, name) -> bool:
        # An alias is the builtin only where its own import has already run by
        # the time the name is read.
        if self._uncertain.get(id(node)):
            return False
        if node.id == name and self.is_builtin(node):
            return True
        table = self._scope_of.get(id(node))
        owner = self._owner(table, node.id)
        if owner is None or not self._is_the_import(owner, node.id):
            return False
        bound = self._alias.get(id(owner), {}).get(node.id)
        if bound is None or bound[0] != name:
            return False
        return not bound[2] and node.lineno >= bound[1]

    def _is_the_import(self, table, name):
        # `symtable` misses a binding a nested scope makes under `global`;
        # `_rebound` carries that.
        symbol = self._symbols(table).get(name)
        return (symbol is not None and symbol.is_imported()
                and not symbol.is_assigned() and not symbol.is_parameter()
                and not symbol.is_namespace() and name not in self._rebound)

    def _binds_itself(self, name):
        # `from builtins import bool` under its own name is no shadow whichever
        # way the statement goes; only a store over the same name takes it
        # back.
        bound = self._alias.get(id(self._root), {}).get(name)
        return (bound is not None and bound[0] == name
                and self._is_the_import(self._root, name))

    def is_builtin(self, node):
        # A module-level use is the builtin only while the name is unbound at
        # the use; inside a function any module binding shadows it, whatever
        # the order. A name bound to itself is no binding.
        table = self._scope_of.get(id(node))
        symbol = self._symbols(table).get(node.id) if table else None
        if symbol is None:
            return True
        if table is self._root:
            if node.id not in self._root_binds:
                return True
            if self._binds_itself(node.id):
                return True
            return node.lineno < self._module_bind_line.get(
                node.id, float('inf'))
        if symbol.is_local() or symbol.is_free():
            return False
        if node.id not in self._root_binds:
            return True
        return self._binds_itself(node.id)


def _default_of(args, name):
    positional = args.posonlyargs + args.args
    for parameter, default in zip(
            positional[len(positional) - len(args.defaults):], args.defaults):
        if parameter.arg == name:
            return default
    return next((default for parameter, default
                 in zip(args.kwonlyargs, args.kw_defaults)
                 if parameter.arg == name and default is not None), None)


def scopes_for(tree, source, filename):
    return _Scopes(tree, source, filename)


def _names_builtins(node, bound):
    return isinstance(node, ast.Name) and bound.get(node.id) == 'builtins'


def _is_builtins_namespace(node, bound):
    if isinstance(node, ast.Name):
        return node.id == '__builtins__'
    return isinstance(node, ast.Attribute) and node.attr == '__dict__' \
        and _names_builtins(node.value, bound)


def denotes_code_eval(node, bound, scopes):
    if isinstance(node, ast.Name):
        return scopes.is_code_evaluating(node)
    if isinstance(node, ast.Attribute):
        return node.attr in CODE_EVAL_BUILTINS and _names_builtins(
            node.value, bound)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
            and node.func.id == 'getattr' and len(node.args) >= 2:
        attribute = node.args[1]
        if isinstance(attribute, ast.Constant):
            return attribute.value in CODE_EVAL_BUILTINS and _names_builtins(
                node.args[0], bound)
        return _names_builtins(node.args[0], bound)
    return False


def _is_plain_lambda(func: ast.expr) -> TypeGuard[ast.Lambda]:
    # `(lambda *a: eval)()` reaches the operation; `(lambda a: eval)()` raises.
    # Only a required parameter blocks a zero-argument call.
    if not isinstance(func, ast.Lambda):
        return False
    args = func.args
    positional = args.posonlyargs + args.args
    if len(positional) > len(args.defaults):
        return False
    return not any(default is None for default in args.kw_defaults)


def _arguments(call):
    return list(call.args) + [keyword.value for keyword in call.keywords]


def _builtin_projection(node, bound, scopes):
    # A lambda is not modelled as transparent: the walk cannot follow it, so a
    # builtin passed to one is delivered.
    if isinstance(node, ast.Attribute) and node.attr == '__call__':
        return may_be_code_eval(node.value, bound, scopes)
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == 'getattr' and len(node.args) >= 2):
        attribute = node.args[1]
        if isinstance(attribute, ast.Constant) \
                and attribute.value != '__call__':
            return False
        return may_be_code_eval(node.args[0], bound, scopes)
    return False


def _element_node(subscript, bound, scopes, elements):
    # Resolved once per node and folded into `elements`.
    if subscript not in elements:
        elements[subscript] = _select_element(
            subscript, bound, scopes, elements)
    return elements[subscript]


def _select_element(subscript, bound, scopes, elements):
    # An int key reads a sequence element, a str key a mapping value.
    key = subscript.slice
    container = subscript.value
    if isinstance(container, ast.Subscript):
        container = _element_node(container, bound, scopes, elements)
        if container is None:
            return None
    if isinstance(key, ast.Constant) and isinstance(key.value, int) \
            and not isinstance(key.value, bool):
        if isinstance(container, (ast.Tuple, ast.List)) and \
                -len(container.elts) <= key.value < len(container.elts):
            element = container.elts[key.value]
        elif key.value == 0 and isinstance(
                container, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
            element = container.elt
        else:
            return None
    elif isinstance(key, ast.Constant) and isinstance(key.value, str) \
            and isinstance(container, ast.Dict):
        element = None
        for dict_key, dict_value in zip(container.keys, container.values):
            if isinstance(dict_key, ast.Constant) \
                    and dict_key.value == key.value:
                element = dict_value
                break
        if element is None:
            return None
    else:
        return None
    if isinstance(element, ast.Starred):
        # `[*expr]` selects expr's value, not the star wrapper
        return element.value
    return element


def _holds_code_eval(node, bound, scopes):
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return any(may_be_code_eval(element, bound, scopes)
                   or _holds_code_eval(element, bound, scopes)
                   for element in node.elts)
    if isinstance(node, ast.Dict):
        return any(may_be_code_eval(value, bound, scopes)
                   or _holds_code_eval(value, bound, scopes)
                   for value in node.values)
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp)):
        return may_be_code_eval(node.elt, bound, scopes) \
            or _holds_code_eval(node.elt, bound, scopes)
    return False


def _scan(node, bound, scopes, elements):
    # Returns `(is_builtin, holds)`: the value is or may be a code-evaluating
    # builtin; the expression hands one to something the walk cannot follow.
    # Read from the value, not a list of node types. Each verdict is asked
    # once, and `elements` folds a selection per node.
    if denotes_code_eval(node, bound, scopes) or _builtin_projection(
            node, bound, scopes):
        return True, False
    if isinstance(node, ast.Lambda):
        return False, False
    if isinstance(node, ast.IfExp):
        body = _scan(node.body, bound, scopes, elements)
        orelse = _scan(node.orelse, bound, scopes, elements)
        return body[0] or orelse[0], body[1] or orelse[1]
    if isinstance(node, ast.BoolOp):
        results = [_scan(value, bound, scopes, elements)
                   for value in node.values]
        return any(r[0] for r in results), any(r[1] for r in results)
    if isinstance(node, ast.Subscript):
        if _is_builtins_namespace(node.value, bound) \
                and isinstance(node.slice, ast.Constant) \
                and node.slice.value in CODE_EVAL_BUILTINS:
            return True, False
        key_is, key_holds = _scan(node.slice, bound, scopes, elements)
        element = _element_node(node, bound, scopes, elements)
        if element is not None:
            value_is, value_holds = _scan(element, bound, scopes, elements)
        else:
            # An unreadable key selects a value the walk cannot name: fail
            # closed on the container's own value.
            container = _scan(node.value, bound, scopes, elements)
            value_is = _holds_code_eval(node.value, bound, scopes) \
                or container[0] or container[1]
            value_holds = False
        return value_is, value_holds or key_is or key_holds
    if isinstance(node, ast.Call):
        result = _is_plain_lambda(node.func) and not _arguments(node) \
            and _scan(node.func.body, bound, scopes, elements)[0]
        handed = any((pair := _scan(argument, bound, scopes, elements))[0]
                     or pair[1]
                     for argument in _arguments(node))
        return result, handed or _scan(node.func, bound, scopes, elements)[1]
    return False, any((pair := _scan(child, bound, scopes, elements))[0]
                      or pair[1]
                      for child in ast.iter_child_nodes(node))


def may_be_code_eval(node, bound, scopes):
    return _scan(node, bound, scopes, {})[0]


def yields_code_eval(value, bound, scopes):
    # A store binding a call's result binds no builtin: a builtin that is the
    # effective callee is a use the declared call-result limit covers.
    is_builtin, holds = _scan(value, bound, scopes, {})
    return is_builtin or holds
