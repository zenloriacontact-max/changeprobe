"""JavaScript / TypeScript extraction (regex over comment-stripped source).

Extracts import edges, exports, env-var reads, HTTP route definitions, HTTP client calls and
dynamic-import zones. It is deliberately a lexer-level approach: robust to syntax the project's
own toolchain accepts (JSX, TS, Vue/Svelte script blocks) and dependency-free. Known limits are
documented in skills/changeprobe/reference/LIMITS.md.
"""
from __future__ import annotations

import bisect
import re

EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".vue", ".svelte", ".astro")

HTTP_METHODS = ("get", "post", "put", "patch", "delete", "head", "options", "all")
_SERVER_BASES = {"app", "server", "fastify", "hono", "routes", "r", "route", "express", "koa", "api_router"}
_CLIENT_BASES = {"axios", "http", "client", "request", "ky", "got", "superagent", "agent", "api",
                 "$http", "httpclient", "fetcher", "instance", "supertest", "wretch", "$fetch", "ofetch"}


def strip_comments(src: str) -> str:
    """Blank out // and /* */ comments, keeping string/template contents and every newline."""
    out = []
    i, n = 0, len(src)
    stack = []  # template-literal nesting: each entry = brace depth inside ${ }
    state = "code"
    quote = ""
    while i < n:
        c = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if state == "code":
            if c == "/" and nxt == "/":
                j = src.find("\n", i)
                j = n if j == -1 else j
                out.append(" " * (j - i))
                i = j
                continue
            if c == "/" and nxt == "*":
                j = src.find("*/", i + 2)
                j = n if j == -1 else j + 2
                out.append(re.sub(r"[^\n]", " ", src[i:j]))
                i = j
                continue
            if c in "'\"":
                state, quote = "str", c
            elif c == "`":
                state = "tpl"
            elif c == "{" and stack:
                stack[-1] += 1
            elif c == "}" and stack:
                if stack[-1] == 0:
                    stack.pop()
                    state = "tpl"
                else:
                    stack[-1] -= 1
            out.append(c)
            i += 1
            continue
        if state == "str":
            out.append(c)
            if c == "\\" and nxt:
                out.append(nxt)
                i += 2
                continue
            if c == quote or c == "\n":
                state = "code"
            i += 1
            continue
        # template literal
        out.append(c)
        if c == "\\" and nxt:
            out.append(nxt)
            i += 2
            continue
        if c == "`":
            state = "code"
        elif c == "$" and nxt == "{":
            out.append("{")
            stack.append(0)
            state = "code"
            i += 2
            continue
        i += 1
    return "".join(out)


class _Lines:
    def __init__(self, text):
        self.starts = [0] + [m.end() for m in re.finditer(r"\n", text)]

    def at(self, pos):
        return bisect.bisect_right(self.starts, pos)


_ID = r"[A-Za-z_$][\w$]*"
_CLAUSE = r"[\w$*\s{},]+?"
RE_IMPORT_FROM = re.compile(r"\bimport\s+(type\s+)?(" + _CLAUSE + r")\s*from\s*(['\"])([^'\"\n]+)\3")
RE_IMPORT_BARE = re.compile(r"\bimport\s*(['\"])([^'\"\n]+)\1")
RE_EXPORT_FROM = re.compile(r"\bexport\s+(type\s+)?(" + _CLAUSE + r")\s*from\s*(['\"])([^'\"\n]+)\3")
RE_CALL_SPEC = re.compile(r"(?<![\w$.])(import|require|jest\.mock|vi\.mock|jest\.requireActual|vi\.importActual)\s*\(\s*")
RE_URL_ASSET = re.compile(r"\bnew\s+URL\s*\(\s*(['\"])([^'\"\n]+)\1\s*,\s*import\.meta\.url")
RE_EXPORT_DECL = re.compile(
    r"\bexport\s+(?:declare\s+)?(default\s+)?(?:async\s+)?(?:abstract\s+)?"
    r"(?:function\s*\*?|class|const|let|var|interface|type|enum)\s+(" + _ID + r")")
RE_EXPORT_DEFAULT = re.compile(r"\bexport\s+default\b")
RE_EXPORT_LIST = re.compile(r"\bexport\s+(?:type\s+)?\{([^}]*)\}(?!\s*from)")
RE_CJS_OBJ = re.compile(r"\bmodule\.exports\s*=\s*\{([^}]*)\}")
RE_CJS_ANY = re.compile(r"\bmodule\.exports\s*=")
RE_CJS_NAMED = re.compile(r"\b(?:module\.)?exports\.(" + _ID + r")\s*=")
RE_ENV = [
    re.compile(r"\bprocess\.env\.([A-Za-z_][A-Za-z0-9_]*)"),
    re.compile(r"\bprocess\.env\[\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]\s*\]"),
    re.compile(r"\bimport\.meta\.env\.([A-Za-z_][A-Za-z0-9_]*)"),
    re.compile(r"\bDeno\.env\.get\(\s*['\"]([A-Za-z_][A-Za-z0-9_]*)['\"]"),
    re.compile(r"\bBun\.env\.([A-Za-z_][A-Za-z0-9_]*)"),
]
RE_ENV_DESTRUCT = re.compile(r"\{([^{}]*)\}\s*=\s*process\.env\b")
RE_FETCH = re.compile(r"(?<![\w$.])(fetch|\$fetch|ofetch|useFetch|useSWR|useQuery|got|ky)\s*\(\s*(['\"`])")
RE_METHOD_CALL = re.compile(
    r"(" + _ID + r"(?:\s*\.\s*" + _ID + r")*(?:\s*\([^()\n]*\))?)\s*\.\s*(" + "|".join(HTTP_METHODS + ("use", "route")) +
    r")\s*\(\s*(['\"`])")


def _read_string(text, pos, quote):
    """Return (content, end_pos) of a string literal starting right after its opening quote."""
    i = pos
    buf = []
    depth = 0
    while i < len(text):
        c = text[i]
        if c == "\\":
            buf.append(text[i:i + 2])
            i += 2
            continue
        if quote == "`":
            if c == "$" and text[i + 1:i + 2] == "{":
                depth += 1
                buf.append("${")
                i += 2
                continue
            if c == "}" and depth:
                depth -= 1
                buf.append("}")
                i += 1
                continue
        if c == quote and not depth:
            return "".join(buf), i + 1
        if c == "\n" and quote != "`":
            return None, i
        buf.append(c)
        i += 1
    return None, i


def template_to_pattern(s: str) -> str:
    """`./plugins/${name}.ts` -> ./plugins/*.ts"""
    out, i, depth = [], 0, 0
    while i < len(s):
        if s.startswith("${", i):
            depth = 1
            j = i + 2
            while j < len(s) and depth:
                if s[j] == "{":
                    depth += 1
                elif s[j] == "}":
                    depth -= 1
                j += 1
            out.append("*")
            i = j
            continue
        out.append(s[i])
        i += 1
    return "".join(out)


def parse_clause(clause: str):
    """Import clause -> [(imported, local)]. 'default' and '*' are special imported names."""
    names = []
    m = re.search(r"\{([^}]*)\}", clause)
    if m:
        for item in m.group(1).split(","):
            item = item.strip()
            if not item:
                continue
            item = re.sub(r"^type\s+", "", item)
            parts = re.split(r"\s+as\s+", item)
            imported = parts[0].strip()
            local = parts[-1].strip()
            if imported:
                names.append((imported, local))
        clause = clause[:m.start()] + clause[m.end():]
    for tok in clause.split(","):
        tok = tok.strip()
        if not tok:
            continue
        m2 = re.match(r"\*\s+as\s+(" + _ID + r")", tok)
        if m2:
            names.append(("*", m2.group(1)))
        elif re.match(_ID + r"$", tok):
            names.append(("default", tok))
    return names


def _base_name(receiver: str) -> str:
    receiver = re.sub(r"\([^()]*\)\s*$", "", receiver).strip()
    last = re.split(r"\s*\.\s*", receiver)[-1]
    first = re.split(r"\s*\.\s*", receiver)[0]
    # supertest style: request(app).get('/x') -> base "request"
    return (last if last not in ("this",) else first).lower()


def _classify_receiver(receiver: str):
    base = _base_name(receiver)
    if base in _SERVER_BASES or base.endswith("router") or base.endswith("routes"):
        return "server"
    if base in _CLIENT_BASES or base.endswith("client") or base.endswith("api") or base.endswith("http"):
        return "client"
    return None


def parse(src: str) -> dict:
    text = strip_comments(src)
    lines = _Lines(text)
    imports, exports, env, routes, calls, dyn, mounts = [], {}, [], [], [], [], []

    for m in RE_IMPORT_FROM.finditer(text):
        kind = "type" if m.group(1) else "static"
        clause = m.group(2)
        names = parse_clause(clause)
        braced = re.search(r"\{([^}]*)\}", clause)
        outside = (clause[:braced.start()] + clause[braced.end():]) if braced else clause
        items = [x.strip() for x in braced.group(1).split(",") if x.strip()] if braced else []
        if kind == "static" and items and not outside.strip(" ,\n\t") and all(x.startswith("type ") for x in items):
            kind = "type"  # import { type A, type B } from 'x' is erased at runtime
        imports.append({"spec": m.group(4), "line": lines.at(m.start()), "kind": kind, "names": names})
    for m in RE_IMPORT_BARE.finditer(text):
        imports.append({"spec": m.group(2), "line": lines.at(m.start()), "kind": "static", "names": []})
    for m in RE_EXPORT_FROM.finditer(text):
        clause = m.group(2).strip()
        line = lines.at(m.start())
        if clause.startswith("*"):
            alias = re.match(r"\*\s*as\s+(" + _ID + ")", clause)
            names = [("*", alias.group(1))] if alias else [("*", "*")]
            if alias:
                exports[alias.group(1)] = line
            else:
                exports.setdefault("*", line)
        else:
            names = parse_clause(clause)
            for _, local in names:
                exports[local] = line
        imports.append({"spec": m.group(4), "line": line, "kind": "type" if m.group(1) else "reexport",
                        "names": names})
    # export * from 'x' (clause regex needs a name before 'from'; handle bare star explicitly)
    for m in re.finditer(r"\bexport\s*\*\s*from\s*(['\"])([^'\"\n]+)\1", text):
        line = lines.at(m.start())
        if not any(i["line"] == line and i["spec"] == m.group(2) for i in imports):
            imports.append({"spec": m.group(2), "line": line, "kind": "reexport", "names": [("*", "*")]})
            exports.setdefault("*", line)

    for m in RE_CALL_SPEC.finditer(text):
        fn = m.group(1)
        pos = m.end()
        line = lines.at(m.start())
        ch = text[pos:pos + 1]
        kind = {"import": "dynamic", "require": "require"}.get(fn, "mock")
        if fn in ("jest.requireActual", "vi.importActual"):
            kind = "mock"
        if ch in ("'", '"', "`"):
            s, _ = _read_string(text, pos + 1, ch)
            if s is None:
                continue
            if ch == "`" and "${" in s:
                imports.append({"spec": template_to_pattern(s), "line": line, "kind": "dynamic-pattern",
                                "names": []})
            else:
                imports.append({"spec": s, "line": line, "kind": kind, "names": []})
        elif fn in ("import", "require"):
            dyn.append({"line": line, "expr": text[m.start():m.start() + 60].split("\n")[0].strip()})

    for m in RE_URL_ASSET.finditer(text):
        imports.append({"spec": m.group(2), "line": lines.at(m.start()), "kind": "asset", "names": []})

    for m in RE_EXPORT_DECL.finditer(text):
        line = lines.at(m.start())
        exports[m.group(2)] = line
        if m.group(1):
            exports["default"] = line
    for m in RE_EXPORT_DEFAULT.finditer(text):
        exports.setdefault("default", lines.at(m.start()))
    for m in RE_EXPORT_LIST.finditer(text):
        line = lines.at(m.start())
        for item in m.group(1).split(","):
            item = re.sub(r"^type\s+", "", item.strip())
            if item:
                exports[re.split(r"\s+as\s+", item)[-1].strip()] = line
    for m in RE_CJS_OBJ.finditer(text):
        line = lines.at(m.start())
        for item in m.group(1).split(","):
            key = re.split(r"[:\s(]", item.strip())[0]
            if re.match(_ID + "$", key or ""):
                exports[key] = line
        exports.setdefault("default", line)
    for m in RE_CJS_ANY.finditer(text):
        exports.setdefault("default", lines.at(m.start()))
    for m in RE_CJS_NAMED.finditer(text):
        exports[m.group(1)] = lines.at(m.start())

    for pat in RE_ENV:
        for m in pat.finditer(text):
            env.append([m.group(1), lines.at(m.start())])
    for m in RE_ENV_DESTRUCT.finditer(text):
        line = lines.at(m.start())
        for item in m.group(1).split(","):
            key = re.split(r"[:=\s]", item.strip())[0]
            if re.match(r"[A-Za-z_][A-Za-z0-9_]*$", key or ""):
                env.append([key, line])

    for m in RE_FETCH.finditer(text):
        s, _ = _read_string(text, m.end(), m.group(2))
        if s and (s.startswith("/") or s.startswith("http") or s.startswith("${")):
            calls.append(["ANY", template_to_pattern(s), lines.at(m.start())])
    for m in RE_METHOD_CALL.finditer(text):
        role = _classify_receiver(m.group(1))
        if role is None:
            continue
        s, _ = _read_string(text, m.end(), m.group(3))
        if not s or not (s.startswith("/") or s.startswith("http") or s.startswith("${")):
            continue
        method = m.group(2).upper()
        line = lines.at(m.start())
        path = template_to_pattern(s)
        if role == "server":
            if method == "USE":
                mounts.append([path, line])
            else:
                routes.append(["ANY" if method in ("ALL", "ROUTE") else method, path, line])
        elif method not in ("USE", "ROUTE"):
            calls.append([method, path, line])

    return {"imports": imports, "exports": exports, "env": env, "routes": routes, "calls": calls,
            "dyn": dyn, "mounts": mounts, "main": False}
