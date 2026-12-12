"""Reads a call's callee as a value: what it produces and what it names."""
import ast
import operator
from typing import TypeGuard

# A call on a container raises before reaching anything, however much of the
# operation it carries.
CONTAINERS = (ast.List, ast.Tuple, ast.Set, ast.Dict,
              ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)

# Decided bases no subscript can reach. A dict comprehension is a mapping and a
# list comprehension's length is a runtime value, so neither is here.
UNSUBSCRIPTED = (ast.Set, ast.SetComp, ast.GeneratorExp)

# A sentinel rather than `None`, so a literal `None` dict key is not read as
# unreachable.
UNREACHABLE = object()

# Not UNREACHABLE: a free name and a slice are unknown, and conflating them
# would
# refuse what the walk cannot decide.
UNREAD = object()

# `REGISTRY_NAMES` are the tracked names that are NOT a mention of the
# operation.
DYNAMIC_ATTRIBUTES = ('import_module', '__import__')
REGISTRY_NAMES = ('sys', 'registry')

# Python's own operators settle the value; `/` is here and its float is not a
# position.
_ARITHMETIC = {ast.Add: operator.add, ast.Sub: operator.sub,
               ast.Mult: operator.mul, ast.FloorDiv: operator.floordiv,
               ast.Mod: operator.mod, ast.Pow: operator.pow,
               ast.Div: operator.truediv}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}

# Bounds the cost of a computation: an operand outside it is undetermined,
# never a wait.
_SETTLED = 1 << 16


def _computable(value):
    if isinstance(value, (int, float)):
        return -_SETTLED <= value <= _SETTLED
    if isinstance(value, (str, bytes, tuple)):
        return len(value) <= _SETTLED
    return True


def _operator_settled(operation, *operands):
    # A raise is `UNREACHABLE`, not `UNREAD`, because the walk knows it.
    if any(not _computable(operand) for operand in operands):
        return UNREAD
    try:
        return operation(*operands)
    except (ArithmeticError, TypeError, ValueError):
        return UNREACHABLE


def _runtime_settled(node, bound, scopes):
    # `UNREAD` when the walk will not compute the form, `UNREACHABLE` when the
    # runtime raises first. A parameter no store has taken back carries its
    # default.
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.UnaryOp):
        unary = _UNARY.get(type(node.op))
        return (UNREAD if unary is None
                else _operator_settled(
                    unary, _runtime_settled(node.operand, bound, scopes)))
    if isinstance(node, ast.BinOp):
        arithmetic = _ARITHMETIC.get(type(node.op))
        return (UNREAD if arithmetic is None
                else _operator_settled(
                    arithmetic, _runtime_settled(node.left, bound, scopes),
                    _runtime_settled(node.right, bound, scopes)))
    if isinstance(node, ast.NamedExpr):
        return _runtime_settled(node.value, bound, scopes)
    if isinstance(node, ast.IfExp):
        # The branch is a runtime value, so it settles only when both arms
        # agree.
        body = _runtime_settled(node.body, bound, scopes)
        other = _runtime_settled(node.orelse, bound, scopes)
        if not _computable(body) or not _computable(other) or body != other:
            return UNREAD
        return body
    if _is_the_bool_call(node, scopes):
        value = _runtime_settled(node.args[0], bound, scopes)
        return UNREAD if not _computable(value) else int(bool(value))
    if isinstance(node, ast.Name):
        default = scopes.parameter_default(node, node.id)
        if default is None:
            return UNREAD
        return _runtime_settled(default, bound, scopes)
    if isinstance(node, ast.JoinedStr):
        constants = [part.value for part in node.values
                     if isinstance(part, ast.Constant)
                     and isinstance(part.value, str)]
        if len(constants) == len(node.values):
            return ''.join(constants)
    return UNREAD


def _is_the_bool_call(node, scopes) -> bool:
    # `bound` is not asked: it tracks the import-by-name operation, no builtin.
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and len(node.args) == 1 and not node.keywords
            and scopes.denotes_builtin(node.func, 'bool'))


def _is_getattr(node) -> TypeGuard[ast.Call]:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == 'getattr' and len(node.args) >= 2)


def _projected(node: ast.expr):
    # `X.__call__` and `getattr(X, '__call__')` project X. A key this walk
    # cannot
    # read is declined to the mention property.
    if isinstance(node, ast.Attribute) and node.attr == '__call__':
        return node.value
    if not _is_getattr(node):
        return None
    key = node.args[1]
    if not isinstance(key, ast.Constant) or key.value != '__call__':
        return None
    return node.args[0]


def _carried_keys(node, bound, scopes):
    # Anything but a dict display is a runtime value: it supplies an unknown
    # set of
    # names, not none.
    if not isinstance(node, ast.Dict):
        return None
    keys = {}
    for key in node.keys:
        if key is None:
            return None
        value = _settled_position(key, bound, scopes)
        if not isinstance(value, str):
            return None
        # A dict keeps the last of two equal keys, so a name carried twice is
        # supplied once.
        keys[value] = None
    return list(keys)


def _supplied(call, bound, scopes):
    # One unreadable carrier leaves the whole call undecided, not half-bound.
    names = []
    for keyword in call.keywords:
        if keyword.arg is not None:
            names.append(keyword.arg)
            continue
        carried = _carried_keys(keyword.value, bound, scopes)
        if carried is None:
            return None
        names.extend(carried)
    return names


def _fills(func: ast.Lambda, call: ast.Call, bound, scopes):
    # True when the call supplies what the signature requires, False when
    # Python's
    # own binding would raise (a second value for one parameter, an unknown
    # name
    # with no `**kwargs`, a name for a positional-only one), `UNREAD`
    # otherwise.
    args = func.args
    params = args.posonlyargs + args.args
    at = {argument.arg: index for index, argument in enumerate(params)}
    only = {argument.arg for argument in args.posonlyargs}
    # A default means a parameter may go unfilled, not that naming it is an
    # error.
    keyword_only = {argument.arg for argument in args.kwonlyargs}
    wanted = {argument.arg for argument, default
              in zip(args.kwonlyargs, args.kw_defaults) if default is None}
    names = _supplied(call, bound, scopes)
    if names is None or any(isinstance(value, ast.Starred)
                            for value in call.args):
        return UNREAD
    filled = set()
    by_keyword = set()
    by_catch_all = set()
    for position in range(len(call.args)):
        if position >= len(params):
            if args.vararg is None:
                return False
            break
        filled.add(position)
    for name in names:
        if name in only:
            return False
        index = at.get(name)
        if index is not None:
            if index in filled:
                return False
            filled.add(index)
        elif name in keyword_only:
            if name in by_keyword:
                return False
            by_keyword.add(name)
            wanted.discard(name)
        elif args.kwarg is None:
            return False
        elif name in by_catch_all:
            # A second supply of a catch-all name is the same `TypeError` as a
            # second positional.
            return False
        else:
            by_catch_all.add(name)
    # Defaults are on the tail, so the required parameters are the head;
    # `*args`
    # does not excuse an unfilled required one, since it takes what comes
    # after.
    required = set(range(len(params) - len(args.defaults)))
    if not filled >= required:
        return False
    return not wanted


def _expanded_elts(base):
    # Recurses because a star nests: `(*(*[op],),)`. None when a star carries
    # an
    # unreadable value, which puts the other positions out of reach.
    elements = []
    for element in base.elts:
        if not isinstance(element, ast.Starred):
            elements.append(element)
            continue
        if not isinstance(element.value, (ast.List, ast.Tuple)):
            return None
        inner = _expanded_elts(element.value)
        if inner is None:
            return None
        elements.extend(inner)
    return elements


def _settled_position(node, bound, scopes):
    value, decided = static_value(node, bound, scopes)
    if not decided or isinstance(value, ast.AST):
        return UNREAD
    return value


def _display_entries(base, bound, scopes):
    # Returns (entries or None when unreadable, whether the display raises
    # while building).
    entries = []
    for key, value in zip(base.keys, base.values):
        if key is None:
            produced, decided = static_value(value, bound, scopes)
            if not decided or not isinstance(produced, ast.Dict):
                return None, False
            inner, raised = _display_entries(produced, bound, scopes)
            if inner is None or raised:
                return None, raised
            entries.extend(inner)
            continue
        if isinstance(key, (ast.List, ast.Set, ast.Dict,
                            ast.DictComp, ast.SetComp)):
            return None, True
        settled = _settled_position(key, bound, scopes)
        if settled is UNREACHABLE:
            return None, True
        if settled is UNREAD:
            return None, False
        entries.append((settled, value))
    return entries, False


def _keyed(node, base, bound, scopes):
    # Last of two equal keys wins, with Python's equality (`1`, `1.0` and
    # `True` are
    # one entry). A `**` display the walk cannot read puts the keys out of
    # reach.
    entries, raised = _display_entries(base, bound, scopes)
    if raised:
        return UNREACHABLE, True
    if entries is None:
        return node, False
    wanted = _settled_position(node.slice, bound, scopes)
    if wanted is UNREAD:
        return node, False
    selected = None
    for key, value in entries:
        if key == wanted:
            selected = value
    return ((UNREACHABLE, True) if selected is None
            else static_value(selected, bound, scopes))


def _is_the_operation(node, bound, scopes):
    # A function has no `__getitem__`, so `op[0]` raises like a set's.
    if isinstance(node, ast.Name):
        return bound.get(node.id) == 'by name'
    return isinstance(node, ast.Attribute) and is_dynamic_import(
        node, bound, scopes)


def _called(func, call, bound, scopes):
    # An undecidable call carries the body, which a refusal reads for mentions.
    filled = _fills(func, call, bound, scopes)
    if filled is UNREAD:
        return func.body, False
    if not filled:
        return UNREACHABLE, True
    return static_value(func.body, bound, scopes)


def _boolop_value(node, bound, scopes):
    # `wanted` is the truth that short-circuits: truthy for an `or`, falsy for
    # an `and`.
    wanted = isinstance(node.op, ast.Or)
    for value in node.values[:-1]:
        produced, decided = static_value(value, bound, scopes)
        if produced is UNREACHABLE:
            return UNREACHABLE, True
        truth = None
        if decided and not isinstance(produced, ast.AST):
            truth = bool(produced)
        elif decided and (_is_the_operation(produced, bound, scopes)
                          or isinstance(produced, ast.Lambda)):
            truth = True
        if truth is None:
            return node, False
        if truth == wanted:
            return produced, True
    return static_value(node.values[-1], bound, scopes)


def _decided_if_value(node, bound, scopes):
    test = _runtime_settled(node.test, bound, scopes)
    if test is UNREACHABLE:
        return UNREACHABLE, True
    if test is UNREAD or not _computable(test):
        return node, False
    return static_value(node.body if test else node.orelse, bound, scopes)


def static_value(node, bound, scopes):
    # Returns (value, decided). Three answers: an expression this walk carries
    # or
    # computed; `UNREACHABLE`, a value the runtime cannot reach through (the
    # call
    # raises on the expression, so a mention it carries is not a finding); and
    # undetermined (decided False), where the caller reads the mention property
    # over
    # the whole expression. A new form is a new arm here and nowhere else.
    # A wrapper produces the value it wraps; a projection of something that
    # cannot
    # be called raises on the expression itself.
    wrapped = _projected(node)
    if wrapped is not None:
        value, decided = static_value(wrapped, bound, scopes)
        return ((UNREACHABLE, True) if decided and not _is_callable(value)
                else (value, decided))
    # A settlement that raises is a value nothing can be.
    settled = _runtime_settled(node, bound, scopes)
    if settled is not UNREAD:
        return ((UNREACHABLE, True) if settled is UNREACHABLE
                else (settled, True))
    if isinstance(node, ast.BoolOp):
        return _boolop_value(node, bound, scopes)
    if isinstance(node, ast.IfExp):
        return _decided_if_value(node, bound, scopes)
    if isinstance(node, ast.Call):
        # A call's value is what its callee returns (the call-result limit),
        # except
        # a folded lambda the signature accepts, which produces its body.
        callee, decided = static_value(node.func, bound, scopes)
        if decided and isinstance(callee, ast.Lambda):
            return _called(callee, node, bound, scopes)
        return node, True
    if not isinstance(node, ast.Subscript):
        return node, True
    base, decided = static_value(node.value, bound, scopes)
    if not decided:
        return node, False
    if not isinstance(base, ast.AST) or isinstance(base, UNSUBSCRIPTED) \
            or _is_the_operation(base, bound, scopes):
        return UNREACHABLE, True
    if isinstance(node.slice, ast.Slice):
        # A slice makes a new container or raises; neither is callable.
        return UNREACHABLE, True
    if isinstance(base, ast.Dict):
        return _keyed(node, base, bound, scopes)
    if not isinstance(base, (ast.Tuple, ast.List)):
        return node, False
    elements = _expanded_elts(base)
    if elements is None:
        return node, False
    position = _settled_position(node.slice, bound, scopes)
    if position is UNREAD:
        return node, False
    if not isinstance(position, int) \
            or not -len(elements) <= position < len(elements):
        return UNREACHABLE, True
    return static_value(elements[position], bound, scopes)


def _is_callable(value):
    # Constants, containers and unreachable values all raise on the expression
    # before a call.
    return isinstance(value, ast.AST) and not isinstance(value, CONTAINERS)


def callee_value(call, bound, scopes):
    value, decided = static_value(call.func, bound, scopes)
    return call.func if not _is_callable(value) or not decided else value


def unresolvable_callee(call, bound, scopes):
    # None for a container or unreachable value: the call raises before
    # reaching anything.
    value, decided = static_value(call.func, bound, scopes)
    if not _is_callable(value):
        return None
    return value if decided else call.func


def is_dynamic_import(func, bound, scopes):
    # Loading a module by path (`spec_from_file_location`, `SourceFileLoader`)
    # is a
    # different operation.
    if isinstance(func, ast.Name):
        return bound.get(func.id) == 'by name'
    if isinstance(func, ast.Attribute):
        if func.attr not in DYNAMIC_ATTRIBUTES:
            return False
        return yields_the_operation(func.value, bound, scopes)
    return False


def yields_the_operation(value, bound, scopes, delivered=False):
    # A tracked name anywhere in the subtree is a mention; every unlisted node
    # type
    # is read by its children. An attribute is the operation only when its own
    # name
    # is and its base mentions it; a call is the declared call-result limit.
    # A lambda read in place is a function, not its body; delivered to a name,
    # the
    # body is read. A value the fold read is asked about instead of its
    # spelling.
    wrapped = _projected(value)
    if wrapped is not None:
        return yields_the_operation(wrapped, bound, scopes, delivered)
    produced, _decided = static_value(value, bound, scopes)
    if isinstance(produced, ast.AST) and produced is not value:
        return yields_the_operation(produced, bound, scopes, delivered)
    if isinstance(value, ast.Name):
        tracked = bound.get(value.id)
        return tracked is not None and tracked not in REGISTRY_NAMES
    if isinstance(value, ast.Attribute):
        return is_dynamic_import(value, bound, scopes)
    if isinstance(value, ast.Call):
        # A `getattr` with an unreadable key may be reading `__call__`, so it
        # is
        # asked about the value it reads off; a readable key is an ordinary
        # attribute.
        if _is_getattr(value) and not isinstance(value.args[1], ast.Constant):
            return yields_the_operation(value.args[0], bound, scopes,
                                        delivered)
        return False
    if isinstance(value, ast.Lambda) and not delivered:
        return False
    return any(yields_the_operation(child, bound, scopes, delivered)
               for child in ast.iter_child_nodes(value))
