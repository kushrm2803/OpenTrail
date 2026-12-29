import ast


def reference(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{reference(node.value)}.{node.attr}"
    if isinstance(node, ast.Subscript):
        return reference(node.value)
    if isinstance(node, ast.Call):
        return reference(node.func) + "()"
    return "<expression>"


class PythonVisitor(ast.NodeVisitor):
    def __init__(self, tree: ast.Module):
        self.symbols = []
        self.scope = self.symbol(tree, "module", "")

    def symbol(self, node, kind: str, name: str) -> dict:
        doc = ast.get_docstring(node)
        symbol = {
            "kind": kind,
            "name": name,
            "start_line": getattr(node, "lineno", 1),
            "end_line": getattr(node, "end_lineno", 1),
            "docstring": doc[:1000] if doc else None,
            "bases": [],
            "imports": [],
            "calls": [],
        }
        self.symbols.append(symbol)
        return symbol

    def visit_definition(self, node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
        parent = self.scope
        name = ".".join(filter(None, [parent["name"], node.name]))
        if isinstance(node, ast.ClassDef):
            kind = "class"
        else:
            kind = "method" if parent["kind"] == "class" else "function"

        # Decorators, bases and argument defaults belong to the enclosing scope.
        for field, value in ast.iter_fields(node):
            if field == "body":
                continue
            if isinstance(value, ast.AST):
                self.visit(value)
            elif isinstance(value, list):
                for child in value:
                    self.visit(child)
        self.scope = self.symbol(node, kind, name)
        if node.decorator_list:
            self.scope["decorator_line"] = node.decorator_list[0].lineno
        if isinstance(node, ast.ClassDef):
            self.scope["bases"] = [reference(base) for base in node.bases]
        else:
            self.scope["async"] = isinstance(node, ast.AsyncFunctionDef)
        for child in node.body:
            self.visit(child)
        self.scope = parent

    visit_ClassDef = visit_FunctionDef = visit_AsyncFunctionDef = visit_definition

    def visit_Import(self, node: ast.Import | ast.ImportFrom):
        self.scope["imports"].append({
            "statement": ast.unparse(node), "start_line": node.lineno, "end_line": node.end_lineno,
        })

    visit_ImportFrom = visit_Import

    def visit_Call(self, node: ast.Call):
        self.scope["calls"].append({
            "name": reference(node.func), "start_line": node.lineno, "end_line": node.end_lineno,
        })
        self.generic_visit(node)


def parse_python(source: str) -> dict:
    try:
        tree = ast.parse(source)
        visitor = PythonVisitor(tree)
        visitor.scope["end_line"] = max(1, len(source.splitlines()))
        visitor.visit(tree)
        for symbol in visitor.symbols:
            symbol["calls"].sort(key=lambda call: call["start_line"])
    except SyntaxError as error:
        return {"error": f"Syntax error at line {error.lineno}", "symbols": []}
    except (ValueError, RecursionError, OverflowError):
        return {"error": "Python parser limit reached", "symbols": []}
    return {"error": None, "symbols": visitor.symbols}
