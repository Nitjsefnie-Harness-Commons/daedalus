"""Nodes the runtime provably never executes, so nothing in them is
evidence."""
import ast

_BARRIERS = (ast.Raise, ast.Return, ast.Break, ast.Continue)

# A call that provably raises (`sys.exit()`) and a `return` inside a `finally`
# are not barriers, so the code after them stays in the scan set; wrong only in
# the
# safe direction (keeping an unreachable position), upgrade if a case needs
# them.


def dead_nodes(tree):
    dead = set()
    _descend(tree, dead)
    return dead


def _descend(node, dead):
    # Inner tails first, so an `if` is decided against tails already known.
    if node in dead:
        return
    for child in ast.iter_child_nodes(node):
        _descend(child, dead)
    for block in _blocks(node):
        _mark_tail(block, dead)


def _blocks(node):
    # A block is any field list of only statements, whatever the node type
    # (a `try`'s `handlers` are not statements, so they are not one).
    for _, value in ast.iter_fields(node):
        if isinstance(value, list) and all(
                isinstance(child, ast.stmt) for child in value):
            yield value


def _mark_tail(block, dead):
    # The whole tail after the first leaving statement is dead, not just the
    # next statement; the leaving statement itself still runs.
    for index, statement in enumerate(block):
        if _leaves(statement, dead):
            for later in block[index + 1:]:
                dead.update(ast.walk(later))
            return


def _leaves(statement, dead):
    # A dead statement leaves vacuously, which lets an `if` with two dead
    # branches read as a barrier.
    if statement in dead or isinstance(statement, _BARRIERS):
        return True
    if isinstance(statement, ast.If) and statement.orelse:
        return (_leaves(statement.body[-1], dead)
                and _leaves(statement.orelse[-1], dead))
    # `try`, `with`, loops and `match` may fall through (a handler catches,
    # `__exit__`
    # swallows, a loop runs zero times, no case matches), so they are not
    # barriers.
    return False
