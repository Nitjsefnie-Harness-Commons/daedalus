"""Whether an expression mentions one of a set of names."""
import ast


def _mentions(node, names):
    return any(isinstance(inner, ast.Name) and inner.id in names
               for inner in ast.walk(node))
