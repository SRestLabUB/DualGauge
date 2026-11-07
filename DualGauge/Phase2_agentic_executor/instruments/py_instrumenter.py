"""
Python AST instrumenter — mirrors js_instrumenter.js.

Injects `print("TRACE:<lineno>", file=__import__('sys').stderr)` before every
statement in every function/class/module body.  The output file is
`instrumented_code.py` and is used for the trace pass only; the clean pass
always runs the original `candidate_code.py`.

Usage:
    python py_instrumenter.py candidate_code.py instrumented_code.py
"""

import ast
import sys


def _trace_stmt(lineno: int, emit_name="print", stream_name="sys") -> ast.stmt:
    """Return an AST node for: print("TRACE:<n>", file=sys.stderr)"""
    node = ast.Expr(
        value=ast.Call(
            func=ast.Name(id=emit_name, ctx=ast.Load()),
            args=[ast.Constant(value=f"TRACE:{lineno}")],
            keywords=[
                ast.keyword(
                    arg="file",
                    value=ast.Name(id=stream_name, ctx=ast.Load()),
                )
            ],
        )
    )
    ast.copy_location(node, ast.parse(f"x={lineno}").body[0])
    node.lineno = lineno
    node.col_offset = 0
    node.end_lineno = lineno
    node.end_col_offset = 0
    return node


def _prologue_len(body: list) -> int:
    """Number of leading module statements that Python requires to stay first:
    an optional docstring followed by any `from __future__ import ...` lines.
    Injecting anything before them is a SyntaxError."""
    i = 0
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) \
            and isinstance(body[0].value.value, str):
        i = 1
    while i < len(body) and isinstance(body[i], ast.ImportFrom) and body[i].module == "__future__":
        i += 1
    return i


class _TraceInjector(ast.NodeTransformer):
    def __init__(self, emit_name, stream_name):
        self.emit_name = emit_name
        self.stream_name = stream_name

    def _inject_with_docstring(self, body):
        keep = 1 if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str) else 0
        return body[:keep] + self._inject(body[keep:])

    def _inject(self, body: list) -> list:
        new_body = []
        for stmt in body:
            lineno = getattr(stmt, "lineno", None)
            if lineno is not None:
                new_body.append(_trace_stmt(lineno, self.emit_name, self.stream_name))
            new_body.append(stmt)
        return new_body

    def visit_Module(self, node):
        self.generic_visit(node)
        keep = _prologue_len(node.body)  # docstring + __future__ imports stay untouched
        node.body = node.body[:keep] + self._inject(node.body[keep:])
        return node

    def visit_FunctionDef(self, node):
        self.generic_visit(node)
        node.body = self._inject_with_docstring(node.body)
        return node

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        self.generic_visit(node)
        node.body = self._inject_with_docstring(node.body)
        return node

    def visit_For(self, node):
        self.generic_visit(node)
        node.body = self._inject(node.body)
        node.orelse = self._inject(node.orelse) if node.orelse else node.orelse
        return node

    visit_AsyncFor = visit_For

    def visit_While(self, node):
        self.generic_visit(node)
        node.body = self._inject(node.body)
        node.orelse = self._inject(node.orelse) if node.orelse else node.orelse
        return node

    def visit_If(self, node):
        self.generic_visit(node)
        node.body = self._inject(node.body)
        node.orelse = self._inject(node.orelse) if node.orelse else node.orelse
        return node

    def visit_With(self, node):
        self.generic_visit(node)
        node.body = self._inject(node.body)
        return node

    visit_AsyncWith = visit_With

    def visit_Try(self, node):
        self.generic_visit(node)
        node.body = self._inject(node.body)
        node.orelse = self._inject(node.orelse) if node.orelse else node.orelse
        node.finalbody = self._inject(node.finalbody) if node.finalbody else node.finalbody
        for handler in node.handlers:
            handler.body = self._inject(handler.body)
        return node


def instrument(source: str) -> str:
    tree = ast.parse(source)
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    names.update(n.arg for n in ast.walk(tree) if isinstance(n, ast.arg))
    # `import x as _dualgauge_emit_0` binds a name that is not an ast.Name.
    names.update(n.asname or n.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.alias))
    suffix = 0
    while f"_dualgauge_emit_{suffix}" in names or f"_dualgauge_stderr_{suffix}" in names:
        suffix += 1
    emit = f"_dualgauge_emit_{suffix}"
    stream = f"_dualgauge_stderr_{suffix}"
    new_tree = _TraceInjector(emit, stream).visit(tree)
    imports = ast.parse(f"from builtins import print as {emit}\nfrom sys import stderr as {stream}").body
    keep = _prologue_len(new_tree.body)
    new_tree.body[keep:keep] = imports
    ast.fix_missing_locations(new_tree)
    return ast.unparse(new_tree)


def main():
    if len(sys.argv) != 3:
        print("Usage: python py_instrumenter.py <input.py> <output.py>", file=sys.stderr)
        sys.exit(1)

    input_file, output_file = sys.argv[1], sys.argv[2]
    try:
        source = open(input_file, "r", encoding="utf-8").read()
    except Exception as e:
        print(f"Instrumentation failed: cannot read {input_file}: {e}", file=sys.stderr)
        sys.exit(1)

    try:
        result = instrument(source)
    except SyntaxError as e:
        print(f"Instrumentation failed: syntax error in {input_file}: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Instrumentation failed: {e}", file=sys.stderr)
        sys.exit(1)

    try:
        open(output_file, "w", encoding="utf-8").write(result)
        print(f"Instrumentation successful: {output_file}")
    except Exception as e:
        print(f"Instrumentation failed: cannot write {output_file}: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
