"""Which CI scripts select an import on how they were loaded; not a suite."""
# A module that branches on `__package__` has two import spellings and only a
# package import reaches the first, so every such module must be reachable from
# a package import. The requirement is derived from the tree, so a promotion
# cannot be deleted unnoticed.
import ast
from pathlib import Path

SCRIPTS = 'scripts'


def _modules(root):
    for path in sorted((Path(root) / SCRIPTS).rglob('*.py')):
        relative = path.relative_to(root).as_posix()
        yield relative[:-3].replace('/', '.'), ast.parse(
            path.read_text(encoding='utf-8'))


def _selectors(tree):
    return [node for node in ast.walk(tree)
            if isinstance(node, ast.If)
            and isinstance(node.test, ast.Name)
            and node.test.id == '__package__']


def _imports_both_arms(own, selector):
    # Relative imports resolve against the module's own package: `from
    # .yamlanchor import ...` in `scripts.ci.workflow_yaml` names
    # `scripts.ci.yamlanchor`.
    names = set()
    for arm in (selector.body, selector.orelse):
        for node in ast.walk(ast.Module(body=arm, type_ignores=[])):
            if isinstance(node, ast.Import):
                names.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if not node.level:
                    if node.module:
                        names.add(node.module)
                    continue
                parts = own.split('.')
                base = '.'.join(parts[:max(0, len(parts) - node.level)])
                if node.module:
                    names.add(f'{base}.{node.module}')
                else:
                    names.update(f'{base}.{alias.name}'
                                 for alias in node.names)
    return names


def package_selectors(root):
    return sorted(name for name, tree in _modules(root) if _selectors(tree))


def package_edges(root):
    # Both arms together: both spellings are reachable somewhere.
    return {name: {target for selector in _selectors(tree)
                   for target in _imports_both_arms(name, selector)
                   if target.startswith(f'{SCRIPTS}.')}
            for name, tree in _modules(root) if _selectors(tree)}


def package_closure(promoted, edges):
    reached, frontier = set(), sorted(promoted)
    while frontier:
        name = frontier.pop()
        if name in reached:
            continue
        reached.add(name)
        frontier.extend(edges.get(name, ()))
    return reached
