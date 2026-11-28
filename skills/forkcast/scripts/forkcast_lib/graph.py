"""Project model: resolves extracted specifiers into a dependency graph with evidence on every edge."""
from __future__ import annotations

import collections
import importlib.util
import json
import os
import posixpath
import re
import sys
import sysconfig

from . import index as index_mod
from . import lang_js, repo

NODE_BUILTINS = {
    "assert", "async_hooks", "buffer", "child_process", "cluster", "console", "constants", "crypto",
    "dgram", "diagnostics_channel", "dns", "domain", "events", "fs", "http", "http2", "https",
    "inspector", "module", "net", "os", "path", "perf_hooks", "process", "punycode", "querystring",
    "readline", "repl", "stream", "string_decoder", "sys", "timers", "tls", "trace_events", "tty",
    "url", "util", "v8", "vm", "wasi", "worker_threads", "zlib", "test", "sqlite",
}
TEST_RE = re.compile(
    r"(^|/)(tests?|__tests__|specs?|e2e|cypress|playwright)/"
    r"|\.(test|spec|e2e)\.[cm]?[jt]sx?$"
    r"|(^|/)test_[^/]*\.py$|_test\.py$|(^|/)conftest\.py$|_test\.go$|Tests?\.(java|kt|cs)$|_spec\.rb$"
)
LOCKFILES = re.compile(r"(^|/)(package-lock\.json|yarn\.lock|pnpm-lock\.yaml|poetry\.lock|Cargo\.lock|"
                       r"composer\.lock|Gemfile\.lock|uv\.lock|bun\.lockb?)$")
CONFIG_RE = re.compile(
    r"\.(json|jsonc|ya?ml|toml|ini|cfg|conf|sh|bash|zsh|properties|tf|hcl|sql|prisma|graphql|gql|xml|plist)$"
    r"|(^|/)(Dockerfile[^/]*|Containerfile|Makefile|Justfile|Procfile|Jenkinsfile|\.env\.(example|sample|template|dist|defaults)"
    r"|\.gitlab-ci\.yml|\.?babelrc|\.?eslintrc[^/]*|\.?prettierrc[^/]*|crontab)$",
    re.IGNORECASE,
)
JS_EXTS = lang_js.EXTS + (".json",)
RUNTIME_KINDS = {"static", "require", "dynamic", "reexport", "dynamic-pattern", "asset", "mock", "http", "pkginit"}

_stdlib_cache = {}


def is_stdlib(name: str) -> bool:
    names = getattr(sys, "stdlib_module_names", None)
    if names is not None:
        return name in names
    if name in _stdlib_cache:
        return _stdlib_cache[name]
    ok = name in sys.builtin_module_names
    if not ok:
        try:
            spec = importlib.util.find_spec(name)
            origin = (spec.origin or "") if spec else ""
            std = sysconfig.get_paths().get("stdlib", "")
            ok = bool(spec) and (origin in ("built-in", "frozen") or
                                 (std and origin.startswith(std) and "site-packages" not in origin))
        except (ImportError, ValueError, AttributeError):
            ok = False
    _stdlib_cache[name] = ok
    return ok


def _load_jsonc(text):
    if text is None:
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    try:
        cleaned = lang_js.strip_comments(text)
        cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
        return json.loads(cleaned)
    except ValueError:
        return None


def is_test(rel: str) -> bool:
    return bool(TEST_RE.search(rel))


def normalize_route(path: str):
    """'/api/users/${id}?x=1' -> (['api','users','*'], loose_prefix)."""
    p = re.sub(r"^https?://[^/]+", "", path.strip())
    loose = False
    if p.startswith("*"):
        loose = True
        p = p.lstrip("*")
    p = re.split(r"[?#]", p)[0]
    segs = []
    for s in p.split("/"):
        if not s:
            continue
        if s.startswith("[...") or s.startswith("[[...") or s in ("**", "(.*)", "*path"):
            segs.append("**")
        elif s[0] in ":[{<*" or "*" in s or "$" in s:
            segs.append("*")
        else:
            segs.append(s.lower())
    return segs, loose


def _seg_match(a, b):
    return a == b or a == "*" or b == "*"


def route_match(client, server):
    """Return 'exact' | 'suffix' | None. Requires >= 1 literal segment to agree."""
    c, c_loose = client
    s, _ = server
    if not c or not s:
        return None
    if "**" in s:
        k = s.index("**")
        head = s[:k]
        if len(c) >= len(head) and all(_seg_match(x, y) for x, y in zip(c, head)) and \
                any(x == y and x != "*" for x, y in zip(c, head)):
            return "exact"
        return None
    if len(c) == len(s):
        if all(_seg_match(x, y) for x, y in zip(c, s)) and any(x == y and x != "*" for x, y in zip(c, s)):
            return "exact"
        return None
    shorter, longer = (s, c) if len(s) < len(c) else (c, s)
    if len(s) > len(c) and not c_loose:
        return None  # client path is complete and shorter than the route: cannot match
    tail = longer[len(longer) - len(shorter):]
    if all(_seg_match(x, y) for x, y in zip(tail, shorter)) and \
            sum(1 for x, y in zip(tail, shorter) if x == y and x != "*") >= 1:
        return "suffix"
    return None


class Project:
    def __init__(self, root, is_git, files, records, stats, cache_dir):
        self.root, self.is_git, self.files, self.records, self.stats = root, is_git, files, records, stats
        self.cache_dir = cache_dir
        self.fileset = set(files)
        self.edges = []
        self.rdeps = collections.defaultdict(list)
        self.deps = collections.defaultdict(list)
        self.pkg_edges = collections.defaultdict(list)
        self.unresolved = []
        self.routes = []      # {file, method, path, line, origin}
        self.entries = collections.defaultdict(list)
        self.tests = sorted(f for f in files if is_test(f))
        self.test_set = set(self.tests)
        self.config_files = [f for f in files if CONFIG_RE.search(f) and not LOCKFILES.search(f)
                             and not repo.is_sensitive(f)]
        self.workspaces = {}  # package name -> dir
        self.packages = {}    # dir -> parsed package.json
        self.tsconfigs = []   # (dir, base_dir, paths)
        self.modmap = {}
        self._route_cache = {}
        self._build()

    # ------------------------------------------------------------------ loading
    @classmethod
    def load(cls, path=".", use_cache=True):
        root, is_git = repo.find_root(path)
        files = repo.list_files(root, is_git)
        cache_dir = repo.project_cache_dir(root)
        records, stats = index_mod.load_index(root, files, cache_dir, use_cache=use_cache)
        proj = cls(root, is_git, files, records, stats, cache_dir)
        proj.origin = os.path.abspath(path)  # targets given relative to -C resolve from there
        return proj

    # ------------------------------------------------------------------ build
    def _build(self):
        self._load_packages()
        self._load_tsconfigs()
        self._build_modmap()
        for rel, rec in self.records.items():
            for imp in rec.get("imports", []):
                self._add_import(rel, rec["lang"], imp)
            for method, path, line in rec.get("routes", []):
                self.routes.append({"file": rel, "method": method, "path": path, "line": line, "origin": "code"})
            if rec.get("main"):
                self.entries[rel].append("script (python __main__ guard)")
        self._file_routes()
        self._package_entries()
        self._http_edges()
        for e in self.edges:
            self.rdeps[e["dst"]].append(e)
            self.deps[e["src"]].append(e)
        for r in self.routes:
            label = "route %s %s" % (r["method"], r["path"])
            if label not in self.entries[r["file"]]:
                self.entries[r["file"]].append(label)

    def _load_packages(self):
        for rel in self.files:
            if posixpath.basename(rel) != "package.json":
                continue
            data = _load_jsonc(repo.read_text(self.root, rel))
            if not isinstance(data, dict):
                continue
            d = posixpath.dirname(rel)
            self.packages[d] = data
            if isinstance(data.get("name"), str):
                self.workspaces[data["name"]] = d

    def _load_tsconfigs(self):
        for rel in self.files:
            base = posixpath.basename(rel)
            if not (base.startswith("tsconfig") or base.startswith("jsconfig")) or not base.endswith(".json"):
                continue
            data = _load_jsonc(repo.read_text(self.root, rel))
            if not isinstance(data, dict):
                continue
            opts = data.get("compilerOptions") or {}
            d = posixpath.dirname(rel)
            base_dir = posixpath.normpath(posixpath.join(d, opts.get("baseUrl", "."))) if opts.get("baseUrl") or \
                opts.get("paths") else None
            if base_dir == ".":
                base_dir = ""
            if base_dir is not None:
                self.tsconfigs.append((d, base_dir, opts.get("paths") or {}, bool(opts.get("baseUrl"))))
        self.tsconfigs.sort(key=lambda t: -len(t[0]))

    def _build_modmap(self):
        roots = {""}
        for rel in self.files:
            b = posixpath.basename(rel)
            if b in ("pyproject.toml", "setup.py", "setup.cfg"):
                roots.add(posixpath.dirname(rel))
        dirs = {posixpath.dirname(f) for f in self.files}
        for r in list(roots):
            src = posixpath.join(r, "src") if r else "src"
            if any(d == src or d.startswith(src + "/") for d in dirs):
                roots.add(src)
        self.py_roots = sorted(roots, key=len, reverse=True)
        for rel in self.files:
            if not rel.endswith(".py"):
                continue
            for r in self.py_roots:
                if r and not rel.startswith(r + "/"):
                    continue
                sub = rel[len(r) + 1:] if r else rel
                mod = sub[:-3].replace("/", ".")
                if mod.endswith(".__init__"):
                    mod = mod[: -len(".__init__")]
                elif mod == "__init__":
                    continue
                if mod and all(p.isidentifier() for p in mod.split(".")):
                    self.modmap.setdefault(mod, rel)

    # ------------------------------------------------------------------ resolution
    def _try_js(self, base):
        base = posixpath.normpath(base)
        if base.startswith("../") or base == "..":
            return None
        if base == ".":
            base = ""
        cands = [base] if base else []
        root, ext = posixpath.splitext(base)
        ts_map = {".js": (".ts", ".tsx"), ".jsx": (".tsx",), ".mjs": (".mts",), ".cjs": (".cts",)}
        for alt in ts_map.get(ext, ()):
            cands.append(root + alt)
        for e in JS_EXTS:
            cands.append(base + e)
        prefix = (base + "/") if base else ""
        for e in JS_EXTS:
            cands.append(prefix + "index" + e)
        for c in cands:
            if c in self.fileset:
                return c
        return None

    def _pkg_entry(self, d, sub):
        if sub:
            return self._try_js(posixpath.join(d, sub)) or self._try_js(posixpath.join(d, "src", sub))
        data = self.packages.get(d, {})
        cands = []
        exp = data.get("exports")
        if isinstance(exp, str):
            cands.append(exp)
        elif isinstance(exp, dict):
            dot = exp.get(".", exp)
            if isinstance(dot, str):
                cands.append(dot)
            elif isinstance(dot, dict):
                cands += [v for v in dot.values() if isinstance(v, str)]
        for k in ("source", "module", "main", "types"):
            if isinstance(data.get(k), str):
                cands.append(data[k])
        cands += ["src/index", "index"]
        for c in cands:
            hit = self._try_js(posixpath.join(d, c))
            if hit:
                return hit
            # built output -> source guess (dist/index.js -> src/index.ts)
            m = re.match(r"\.?/?(dist|build|lib|out)/(.+)$", c)
            if m:
                hit = self._try_js(posixpath.join(d, "src", posixpath.splitext(m.group(2))[0]))
                if hit:
                    return hit
        return None

    def _resolve_js(self, importer, spec):
        if spec in (".", "..", "./", "../") or spec.endswith("/") and spec.startswith("."):
            return ("dir", spec)  # new URL(".", import.meta.url) and friends point at folders
        if os.path.isabs(spec) and spec.startswith(self.root + "/"):
            spec = "/" + spec[len(self.root) + 1:]
        if spec.startswith("."):
            hit = self._try_js(posixpath.join(posixpath.dirname(importer), spec))
            return ("file", hit) if hit else ("unresolved", spec)
        if spec.startswith("/"):
            hit = self._try_js(spec.lstrip("/"))
            return ("file", hit) if hit else ("unresolved", spec)
        for d, base_dir, paths, has_base in self.tsconfigs:
            if d and not importer.startswith(d + "/"):
                continue
            for key, targets in paths.items():
                if key.endswith("*"):
                    pre = key[:-1]
                    if not spec.startswith(pre):
                        continue
                    rest = spec[len(pre):]
                elif key == spec:
                    rest = ""
                else:
                    continue
                for t in targets if isinstance(targets, list) else [targets]:
                    hit = self._try_js(posixpath.join(base_dir, t.replace("*", rest)))
                    if hit:
                        return ("file", hit)
            if has_base:
                hit = self._try_js(posixpath.join(base_dir, spec))
                if hit:
                    return ("file", hit)
            break
        if spec.startswith("node:"):
            return ("builtin", spec[5:])
        parts = spec.split("/")
        name = "/".join(parts[:2]) if spec.startswith("@") and len(parts) > 1 else parts[0]
        sub = "/".join(parts[2:] if spec.startswith("@") else parts[1:])
        if name in self.workspaces:
            hit = self._pkg_entry(self.workspaces[name], sub)
            return ("file", hit) if hit else ("unresolved", spec)
        if name in NODE_BUILTINS:
            return ("builtin", name)
        return ("pkg", name)

    def _py_file_for_dir(self, d):
        for c in (d + ".py", d + "/__init__.py"):
            c = c.lstrip("/")
            if c in self.fileset:
                return c
        return None

    def _resolve_py(self, importer, spec, names):
        """Return list of (kind, target, names_for_edge)."""
        level = len(spec) - len(spec.lstrip("."))
        mod = spec[level:]
        out = []
        if level:
            base = posixpath.dirname(importer)
            for _ in range(level - 1):
                base = posixpath.dirname(base)
            d = posixpath.join(base, mod.replace(".", "/")) if mod else base
            mod_file = self._py_file_for_dir(d)
            rest = []
            for imported, local in names:
                sub = self._py_file_for_dir(posixpath.join(d, imported)) if imported != "*" else None
                if sub:
                    out.append(("file", sub, [["*", local]]))
                else:
                    rest.append([imported, local])
            if mod_file and (rest or not names):
                out.append(("file", mod_file, rest))
            elif not mod_file and rest:
                out.append(("unresolved", spec, rest))
            return out
        parts = mod.split(".")
        rest = []
        for imported, local in names:
            full = mod + "." + imported
            if imported != "*" and full in self.modmap:
                out.append(("file", self.modmap[full], [["*", local]]))
            else:
                rest.append([imported, local])
        if rest or not names:
            for k in range(len(parts), 0, -1):
                cand = ".".join(parts[:k])
                if cand in self.modmap:
                    if k < len(parts):
                        # `a.b` exists but `a.b.c` does not: Python raises ModuleNotFoundError
                        out.append(("unresolved", spec, rest))
                    else:
                        out.append(("file", self.modmap[cand], rest))
                    break
            else:
                top = parts[0]
                out.append(("builtin" if is_stdlib(top) else "pkg", top, rest))
        return out

    def _pattern_targets(self, importer, lang, pattern):
        if lang == "js":
            if not pattern.startswith("."):
                return []
            full = posixpath.normpath(posixpath.join(posixpath.dirname(importer), pattern))
        else:
            level = len(pattern) - len(pattern.lstrip("."))
            body = pattern[level:]
            if level:
                base = posixpath.dirname(importer)
                for _ in range(level - 1):
                    base = posixpath.dirname(base)
                full = posixpath.join(base, body.replace(".", "/"))
            else:
                # absolute dotted pattern: map the literal prefix through the module map
                lit = body.split("*")[0].rstrip(".")
                rel = self.modmap.get(lit)
                if rel is None:
                    return []
                d = posixpath.dirname(rel) if rel.endswith("__init__.py") else rel[:-3]
                full = d + "/" + body[len(lit):].lstrip(".").replace(".", "/")
            full = full + ".py" if not full.endswith(".py") else full
        rx = re.compile("^" + ".+".join(re.escape(p) for p in full.split("*")) +
                        (r"(\.[A-Za-z0-9]+)?$" if lang == "js" else "$"))
        hits = [f for f in self.files if rx.match(f) and f != importer and not f.endswith("__init__.py")]
        return hits[:50]

    def _add_edge(self, src, dst, line, kind, names, spec, confidence="fact"):
        self.edges.append({"src": src, "dst": dst, "line": line, "kind": kind, "names": names,
                           "spec": spec, "confidence": confidence})

    def _add_import(self, rel, lang, imp):
        spec, kind, line, names = imp["spec"], imp["kind"], imp["line"], imp["names"]
        if kind == "dynamic-pattern":
            for t in self._pattern_targets(rel, lang, spec):
                self._add_edge(rel, t, line, kind, [], spec, "inferred")
            return
        if lang == "js":
            res = [self._resolve_js(rel, spec) + (names,)]
        else:
            res = self._resolve_py(rel, spec, names)
        for rkind, target, enames in res:
            if rkind == "file":
                if target == rel:
                    continue
                self._add_edge(rel, target, line, kind, enames, spec)
                if lang == "py":
                    d = posixpath.dirname(target)
                    while d:
                        init = d + "/__init__.py"
                        if init not in self.fileset or init == rel:
                            break
                        if init != target:
                            self._add_edge(rel, init, line, "pkginit", [], spec)
                        d = posixpath.dirname(d)
            elif rkind == "pkg":
                self.pkg_edges[target].append({"src": rel, "line": line, "kind": kind, "names": enames,
                                               "spec": spec})
            elif rkind == "unresolved":
                self.unresolved.append({"file": rel, "line": line, "spec": spec, "kind": kind})

    # ------------------------------------------------------------------ framework conventions
    def _file_routes(self):
        for rel in self.files:
            m = re.match(r"^(?:(.*?)/)?(?:src/)?(pages|app)/(.+)\.(tsx|ts|jsx|js|mdx)$", rel)
            if m and self._has_dep(m.group(1) or "", "next"):
                kind, rest = m.group(2), m.group(3)
                parts = [p for p in rest.split("/") if not (p.startswith("(") and p.endswith(")"))]
                leaf = parts[-1] if parts else ""
                if kind == "pages":
                    if leaf.startswith("_"):
                        self.entries[rel].append("next page shell")
                        continue
                    if leaf == "index":
                        parts = parts[:-1]
                    url = "/" + "/".join(parts)
                    if parts[:1] == ["api"]:
                        self.routes.append({"file": rel, "method": "ANY", "path": url, "line": 1, "origin": "file"})
                    else:
                        self.entries[rel].append("page " + url)
                else:
                    if leaf not in ("page", "route", "layout"):
                        continue
                    url = "/" + "/".join(parts[:-1])
                    if leaf == "route":
                        self.routes.append({"file": rel, "method": "ANY", "path": url, "line": 1, "origin": "file"})
                    else:
                        self.entries[rel].append("%s %s" % (leaf, url))
                continue
            m = re.match(r"^(?:(.*?)/)?src/routes/(.*?)/?\+(page|server|layout)(\.server)?\.(svelte|ts|js)$", rel)
            if m:
                parts = [p for p in (m.group(2) or "").split("/") if p and not p.startswith("(")]
                url = "/" + "/".join(parts)
                if m.group(3) == "server":
                    self.routes.append({"file": rel, "method": "ANY", "path": url, "line": 1, "origin": "file"})
                else:
                    self.entries[rel].append("%s %s" % (m.group(3), url))

    def _has_dep(self, d, name):
        while True:
            data = self.packages.get(d)
            if data:
                for key in ("dependencies", "devDependencies", "peerDependencies"):
                    if name in (data.get(key) or {}):
                        return True
            if not d:
                return False
            d = posixpath.dirname(d)

    def _package_entries(self):
        for d, data in self.packages.items():
            def add(path, label):
                if not isinstance(path, str):
                    return
                hit = self._pkg_entry(d, "") if path in (".", "./") else self._try_js(posixpath.join(d, path))
                if hit and label not in self.entries[hit]:
                    self.entries[hit].append(label)
            for k in ("main", "module"):
                add(data.get(k), "package %s" % k)
            b = data.get("bin")
            if isinstance(b, str):
                add(b, "bin %s" % data.get("name", ""))
            elif isinstance(b, dict):
                for name, p in b.items():
                    add(p, "bin %s" % name)
            for name, cmd in (data.get("scripts") or {}).items():
                if not isinstance(cmd, str):
                    continue
                for tok in re.findall(r"[\w@./-]+\.(?:[cm]?[jt]sx?|py|sh)\b", cmd):
                    hit = posixpath.normpath(posixpath.join(d, tok))
                    if hit in self.fileset:
                        self.entries[hit].append("npm script '%s'" % name)
        for rel in self.files:
            if posixpath.basename(rel) != "pyproject.toml":
                continue
            text = repo.read_text(self.root, rel) or ""
            for sec in re.finditer(r"^\[(project\.scripts|tool\.poetry\.scripts)\]\s*$(.*?)(?=^\[|\Z)", text, re.M | re.S):
                for name, target in re.findall(r"^\s*([\w.-]+)\s*=\s*['\"]([\w.]+):", sec.group(2), re.M):
                    f = self.modmap.get(target)
                    if f:
                        self.entries[f].append("console script '%s'" % name)

    def _http_edges(self):
        servers = [(r, normalize_route(r["path"])) for r in self.routes]
        for rel, rec in self.records.items():
            for method, path, line in rec.get("calls", []):
                cn = normalize_route(path)
                for r, sn in servers:
                    if r["file"] == rel:
                        continue
                    if method != "ANY" and r["method"] != "ANY" and method != r["method"]:
                        continue
                    how = route_match(cn, sn)
                    if how:
                        self._add_edge(rel, r["file"], line, "http", [[r["method"], r["path"]]], path,
                                       "inferred" if how == "suffix" or cn[1] else "fact-route")

    # ------------------------------------------------------------------ queries
    def route_idents(self, rel, line):
        """Identifiers in a route's handler region: its line up to the next route (max 15 lines)."""
        key = (rel, line)
        if key not in self._route_cache:
            text = repo.read_text(self.root, rel) or ""
            later = sorted(r["line"] for r in self.routes if r["file"] == rel and r["line"] > line)
            end = min(later[0] - 1 if later else line + 14, line + 14)
            lines = text.splitlines()[max(0, line - 1):end]
            self._route_cache[key] = set(re.findall(r"[A-Za-z_$][\w$]*", " ".join(lines)))
        return self._route_cache[key]

    def routes_using(self, rel, locals_):
        """Routes of `rel` whose handler mentions one of `locals_` (None if no route does)."""
        hit = set()
        for r in self.routes:
            if r["file"] == rel and r["origin"] == "code" and self.route_idents(rel, r["line"]) & locals_:
                hit.add((r["method"], r["path"]))
        return hit or None

    def edge_locals(self, e):
        return {n[1] for n in e.get("names") or [] if n[1] and n[1] != "*"}

    def bindings_into(self, node, reached):
        """Names `node` imports from any file in `reached`."""
        out = set()
        for e in self.deps.get(node, []):
            if e["dst"] in reached:
                out |= self.edge_locals(e)
        return out

    def _bfs(self, starts, kinds, max_depth, reached=None):
        seen = {}
        frontier = list(starts)
        start_set = set(starts)
        depth = 0
        while frontier and (max_depth is None or depth < max_depth):
            depth += 1
            nxt = []
            for node in frontier:
                allowed = None
                if reached is not None:
                    locals_ = self.bindings_into(node, reached)
                    allowed = self.routes_using(node, locals_) if locals_ else None
                for e in self.rdeps.get(node, []):
                    if e["kind"] not in kinds:
                        continue
                    if e["kind"] == "http" and allowed is not None and tuple(e["names"][0]) not in allowed:
                        continue
                    s = e["src"]
                    if s in start_set or s in seen:
                        continue
                    seen[s] = (depth, e)
                    nxt.append(s)
            frontier = nxt
        return seen

    def dependents(self, starts, kinds=RUNTIME_KINDS, max_depth=None, start_edges=None, targets=None):
        """Reverse BFS. Returns {file: (depth, via_edge)} excluding starts.

        Route precision, in two passes: first everything reachable; then an HTTP client of a server file is
        followed only if the route it calls has a handler mentioning a name the server imports from that
        reachable set (when at least one of its routes does). `start_edges` is kept for API compatibility.
        """
        full = self._bfs(starts, kinds, max_depth)
        reached = set(starts) | set(full) | set(targets or ())
        return self._bfs(starts, kinds, max_depth, reached=reached)

    def path_to(self, seen, node):
        """Chain node -> ... -> start using the BFS parents."""
        chain = [node]
        while node in seen:
            e = seen[node][1]
            node = e["dst"]
            chain.append(node)
        return chain
