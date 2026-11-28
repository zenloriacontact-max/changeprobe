"""Python extraction with the standard-library `ast` module (regex fallback on syntax errors)."""
from __future__ import annotations

import ast
import re

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options"}
ROUTE_DECORATORS = HTTP_METHODS | {"route", "api_route", "websocket"}


def _dotted(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    elif isinstance(node, ast.Call):
        parts.append(_dotted(node.func) + "()")
    else:
        return ""
    return ".".join(reversed(parts))


def _const_str(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if hasattr(ast, "Str") and isinstance(node, getattr(ast, "Str")):  # Python < 3.8 safety
        return node.s
    return None


def _pattern(node):
    """String-ish expression -> pattern with '*' for unknown parts, or None."""
    s = _const_str(node)
    if s is not None:
        return s
    if isinstance(node, ast.JoinedStr):
        out = []
        for v in node.values:
            c = _const_str(v)
            out.append(c if c is not None else "*")
        return "".join(out)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Mod)):
        left = _pattern(node.left)
        if left is not None:
            right = _pattern(node.right)
            return left + (right if (right is not None and isinstance(node.op, ast.Add)) else "*")
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format":
        base = _pattern(node.func.value)
        if base is not None:
            return re.sub(r"\{[^}]*\}", "*", base)
    return None


class _Visitor(ast.NodeVisitor):
    def __init__(self):
        self.imports, self.env, self.routes, self.calls, self.dyn = [], [], [], [], []
        self.exports, self.main = {}, False
        self._type_depth = 0
        self._depth = 0
        self._decorators = set()

    # --- imports -------------------------------------------------------------------------
    def _kind(self):
        return "type" if self._type_depth else "static"

    def visit_Import(self, node):
        for a in node.names:
            self.imports.append({"spec": a.name, "line": node.lineno, "kind": self._kind(),
                                 "names": [("*", a.asname or a.name.split(".")[0])]})

    def visit_ImportFrom(self, node):
        spec = "." * (node.level or 0) + (node.module or "")
        names = [(a.name, a.asname or a.name) for a in node.names]
        self.imports.append({"spec": spec, "line": node.lineno, "kind": self._kind(), "names": names})

    def visit_If(self, node):
        test = _dotted(node.test) if isinstance(node.test, (ast.Name, ast.Attribute)) else ""
        if test.endswith("TYPE_CHECKING"):
            self._type_depth += 1
            for child in node.body:
                self.visit(child)
            self._type_depth -= 1
            for child in node.orelse:
                self.visit(child)
            return
        if (isinstance(node.test, ast.Compare) and isinstance(node.test.left, ast.Name)
                and node.test.left.id == "__name__" and node.test.comparators
                and _const_str(node.test.comparators[0]) == "__main__"):
            self.main = True
        self.generic_visit(node)

    # --- top-level definitions ----------------------------------------------------------------
    def _top(self, name, line):
        if self._depth == 0 and not name.startswith("__"):
            self.exports.setdefault(name, line)

    def visit_FunctionDef(self, node):
        self._top(node.name, node.lineno)
        for dec in node.decorator_list:
            self._route_decorator(dec)
            self._decorators.add(id(dec))
        self._depth += 1
        self.generic_visit(node)
        self._depth -= 1

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_ClassDef(self, node):
        self._top(node.name, node.lineno)
        self._depth += 1
        self.generic_visit(node)
        self._depth -= 1

    def visit_Assign(self, node):
        if self._depth == 0:
            for t in node.targets:
                if isinstance(t, ast.Name):
                    if t.id == "__all__" and isinstance(node.value, (ast.List, ast.Tuple)):
                        names = [_const_str(e) for e in node.value.elts]
                        self.exports = {n: node.lineno for n in names if n}
                        self.exports["__all__"] = node.lineno
                    else:
                        self._top(t.id, node.lineno)
        self.generic_visit(node)

    def visit_AnnAssign(self, node):
        if self._depth == 0 and isinstance(node.target, ast.Name):
            self._top(node.target.id, node.lineno)
        self.generic_visit(node)

    # --- routes, env, http calls, dynamic imports --------------------------------------------
    def _route_decorator(self, dec):
        if not isinstance(dec, ast.Call) or not isinstance(dec.func, ast.Attribute):
            return
        attr = dec.func.attr.lower()
        if attr not in ROUTE_DECORATORS or not dec.args:
            return
        path = _const_str(dec.args[0])
        if path is None or not path.startswith("/"):
            return
        method = attr.upper() if attr in HTTP_METHODS else "ANY"
        for kw in dec.keywords:
            if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple)) and len(kw.value.elts) == 1:
                m = _const_str(kw.value.elts[0])
                if m:
                    method = m.upper()
        self.routes.append([method, path, dec.lineno])

    def visit_Subscript(self, node):
        if _dotted(node.value).endswith("environ"):
            key = node.slice
            if hasattr(ast, "Index") and isinstance(key, getattr(ast, "Index")):  # Python 3.8
                key = key.value
            s = _const_str(key)
            if s:
                self.env.append([s, node.lineno])
        self.generic_visit(node)

    def visit_Call(self, node):
        func = node.func
        name = _dotted(func)
        first = node.args[0] if node.args else None
        if first is not None:
            last = name.rsplit(".", 1)[-1]
            if (name.endswith("environ.get") or name.endswith("environ.setdefault")
                    or name.endswith("environ.pop") or last == "getenv"):
                s = _const_str(first)
                if s:
                    self.env.append([s, node.lineno])
            elif last in ("import_module", "__import__"):
                pat = _pattern(first)
                if pat is None:
                    self.dyn.append({"line": node.lineno, "expr": name + "(...)"})
                elif "*" in pat:
                    self.imports.append({"spec": pat, "line": node.lineno, "kind": "dynamic-pattern", "names": []})
                else:
                    self.imports.append({"spec": pat, "line": node.lineno, "kind": "dynamic", "names": []})
            elif id(node) in self._decorators:
                pass  # @app.get("/x") defines a route; it is not an HTTP call
            elif isinstance(func, ast.Attribute) and func.attr.lower() in HTTP_METHODS | {"request", "urlopen"}:
                pat = _pattern(first)
                if func.attr == "request" and len(node.args) > 1:
                    pat = _pattern(node.args[1])
                if pat and (pat.startswith("/") or pat.startswith("http") or pat.startswith("*/")):
                    method = func.attr.upper() if func.attr.lower() in HTTP_METHODS else "ANY"
                    self.calls.append([method, pat, node.lineno])
            elif isinstance(func, ast.Name) and func.id in ("path", "re_path") and self._is_urls:
                s = _const_str(first)
                if s is not None:
                    self.routes.append(["ANY", "/" + s.lstrip("^/").rstrip("$"), node.lineno])
        self.generic_visit(node)


_FALLBACK_DEF = re.compile(r"^(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)", re.M)
_FALLBACK_ENV = re.compile(r"\b(?:environ\.get|getenv|environ\.setdefault)\(\s*['\"](\w+)['\"]|\benviron\[\s*['\"](\w+)['\"]\s*\]")
_FALLBACK_ROUTE = re.compile(r"^\s*@\w+(?:\.\w+)*\.(get|post|put|patch|delete|route|api_route)\(\s*['\"](/[^'\"]*)['\"]", re.M)
_FALLBACK_IMPORT = re.compile(r"^\s*(?:from\s+([.\w]+)\s+import\s+([\w\s,*()]+)|import\s+([\w.]+))", re.M)


def parse(src: str, rel: str = "") -> dict:
    v = _Visitor()
    v._is_urls = rel.endswith("urls.py")
    err = None
    try:
        tree = ast.parse(src)
        v.visit(tree)
    except (SyntaxError, ValueError, RecursionError) as exc:
        err = "%s: %s" % (type(exc).__name__, getattr(exc, "msg", str(exc)))
        for m in _FALLBACK_IMPORT.finditer(src):
            line = src.count("\n", 0, m.start()) + 1
            if m.group(1):
                names = [(n.strip(), n.strip()) for n in m.group(2).strip("() \n").split(",") if n.strip()]
                v.imports.append({"spec": m.group(1), "line": line, "kind": "static", "names": names})
            else:
                v.imports.append({"spec": m.group(3), "line": line, "kind": "static",
                                  "names": [("*", m.group(3).split(".")[0])]})
        def ln(m):
            return src.count("\n", 0, m.start()) + 1
        for m in _FALLBACK_DEF.finditer(src):
            if not m.group(1).startswith("__"):
                v.exports.setdefault(m.group(1), ln(m))
        for m in _FALLBACK_ENV.finditer(src):
            v.env.append([m.group(1) or m.group(2), ln(m)])
        for m in _FALLBACK_ROUTE.finditer(src):
            meth = m.group(1).upper()
            v.routes.append([meth if meth.lower() in HTTP_METHODS else "ANY", m.group(2), ln(m)])
        v.main = bool(re.search(r"^if\s+__name__\s*==\s*['\"]__main__['\"]", src, re.M))
    return {"imports": v.imports, "exports": v.exports, "env": v.env, "routes": v.routes, "calls": v.calls,
            "dyn": v.dyn, "mounts": [], "main": v.main, "err": err}
