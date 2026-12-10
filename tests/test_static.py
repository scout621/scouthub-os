"""Static checks without third-party tools: undefined names and unused imports."""
import ast
import builtins
from pathlib import Path

PKG = Path(__file__).resolve().parents[1] / "system_files/usr/lib/scouthub/scouthub"
BUILTINS = set(dir(builtins)) | {"__file__", "__name__", "__doc__"}


def _targets(node):
    if isinstance(node, ast.Name):
        yield node.id
    elif isinstance(node, (ast.Tuple, ast.List)):
        for elt in node.elts:
            yield from _targets(elt)
    elif isinstance(node, ast.Starred):
        yield from _targets(node.value)


def _bound(scope_node):
    """Names bound directly in a module/function/class/lambda/comprehension scope."""
    names = set()
    if isinstance(scope_node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
        a = scope_node.args
        for arg in a.posonlyargs + a.args + a.kwonlyargs:
            names.add(arg.arg)
        if a.vararg:
            names.add(a.vararg.arg)
        if a.kwarg:
            names.add(a.kwarg.arg)
    if isinstance(scope_node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        for gen in scope_node.generators:
            names.update(_targets(gen.target))
        return names
    body = scope_node.body if isinstance(scope_node.body, list) else [scope_node.body]
    stack = list(body)
    while stack:
        n = stack.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(n.name)
            continue
        if isinstance(n, (ast.Lambda, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            continue
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            for al in n.names:
                names.add((al.asname or al.name).split(".")[0])
        elif isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            for t in (n.targets if isinstance(n, ast.Assign) else [n.target]):
                names.update(_targets(t))
        elif isinstance(n, (ast.For, ast.AsyncFor)):
            names.update(_targets(n.target))
        elif isinstance(n, (ast.With, ast.AsyncWith)):
            for item in n.items:
                if item.optional_vars is not None:
                    names.update(_targets(item.optional_vars))
        elif isinstance(n, ast.ExceptHandler) and n.name:
            names.add(n.name)
        elif isinstance(n, ast.NamedExpr):
            names.update(_targets(n.target))
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            names.update(n.names)
        stack.extend(ast.iter_child_nodes(n))
    return names


def _undefined(tree):
    problems = []

    def visit(node, scopes):
        is_scope = isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef,
                                     ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp))
        if is_scope:
            scopes = scopes + [_bound(node)]
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            if not any(node.id in s for s in scopes) and node.id not in BUILTINS:
                problems.append(f"line {node.lineno}: {node.id}")
        for child in ast.iter_child_nodes(node):
            visit(child, scopes)

    visit(tree, [_bound(tree)])
    return problems


def _unused_imports(tree, source):
    imported = {}
    for n in tree.body:
        if isinstance(n, (ast.Import, ast.ImportFrom)) and not (isinstance(n, ast.ImportFrom) and n.module == "__future__"):
            for al in n.names:
                imported[(al.asname or al.name).split(".")[0]] = n.lineno
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | \
           {n.value.id for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
    out = []
    for name, line in imported.items():
        if name not in used and "noqa" not in source.splitlines()[line - 1] and name != "gi":
            out.append(f"line {line}: {name}")
    return out


def test_no_undefined_names_or_unused_imports():
    report = []
    files = sorted(PKG.rglob("*.py")) + [PKG.parents[2] / "bin" / "scouthub"]
    for f in files:
        src = f.read_text()
        tree = ast.parse(src)
        for p in _undefined(tree):
            report.append(f"{f.name} undefined {p}")
        for p in _unused_imports(tree, src):
            report.append(f"{f.name} unused import {p}")
    assert not report, "\n".join(report)
