"""Impact analysis: what depends on a target, what hides behind it, which tests and features it reaches.

Every finding carries an evidence class:
  fact      read directly from the project (an import at file:line, a git log count)
  run       observed in an executed experiment (see sandbox.py)
  inferred  derived by a rule that can be wrong (transitive path, route string match, co-change)
  unknown   ChangeProbe cannot see it (dynamic import, unsupported language, unparsable file)
"""
from __future__ import annotations

import os
import posixpath
import re

from . import graph as graph_mod
from . import index as index_mod
from . import refs, repo

DIRECT_LIMIT = 40


class TargetError(ValueError):
    pass


def to_rel(project, path):
    """User path (relative to cwd or root, or absolute) -> repo-relative POSIX path, or None."""
    def rel(p):
        try:
            return os.path.relpath(os.path.realpath(p), project.root)
        except ValueError:  # Windows: different drives
            return ".."

    cands = []
    if os.path.isabs(path):
        cands.append(rel(path))
    else:
        origin = getattr(project, "origin", None)
        if origin and os.path.isdir(origin):
            cands.append(rel(os.path.join(origin, path)))
        cands.append(rel(os.path.join(os.getcwd(), path)))
        cands.append(path)
    for c in cands:
        c = posixpath.normpath(c.replace(os.sep, "/"))
        if c == ".." or c.startswith("../"):
            continue
        if c in project.fileset:
            return c
        prefix = c.rstrip("/") + "/"
        if c != "." and any(f.startswith(prefix) for f in project.files):
            return prefix
    return None


def suggest(project, path, n=3):
    base = posixpath.basename(path).lower()
    stem = posixpath.splitext(base)[0]
    hits = [f for f in project.files if posixpath.basename(f).lower().startswith(stem[:4])] if stem else []
    return hits[:n]


def parse_targets(project, raw):
    out = []
    for t in raw:
        if t.startswith("pkg:"):
            out.append(("pkg", t[4:]))
        elif t.startswith("env:"):
            out.append(("env", t[4:]))
        elif t.startswith("route:"):
            out.append(("route", t[6:]))
        else:
            path, _, sym = t.partition("#")
            rel = to_rel(project, path)
            if rel is None:
                hint = suggest(project, path)
                raise TargetError("not found in project: %s%s" % (
                    path, (" (did you mean: %s?)" % ", ".join(hint)) if hint else ""))
            if rel.endswith("/"):
                for f in project.files:
                    if f.startswith(rel):
                        out.append(("file", f, None))
            else:
                out.append(("file", rel, sym or None))
    return out


# ---------------------------------------------------------------------------- helpers
def _edge_names(e):
    return [n[0] for n in e.get("names") or []]


def _uses_symbol(e, sym):
    names = _edge_names(e)
    if e["kind"] in ("dynamic", "dynamic-pattern", "require", "mock", "asset", "pkginit"):
        return True  # whole-module usage: cannot narrow
    if not names:
        return e["kind"] != "http"
    return sym in names or "*" in names


def _usage_lines(project, rel, locals_, skip_line, limit=3):
    text = repo.read_text(project.root, rel)
    if not text or not locals_:
        return []
    pats = [re.compile(r"(?<![\w$])%s(?![\w$])" % re.escape(l)) for l in locals_ if l and l != "*"]
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        if i == skip_line:
            continue
        if any(p.search(line) for p in pats):
            out.append({"line": i, "text": repo.redact(line.strip())[:140]})
            if len(out) >= limit:
                break
    return out


def _evidence_for_edge(e):
    if e["kind"] == "http":
        return "inferred" if e["confidence"] == "inferred" else "fact"
    return "inferred" if e["confidence"] == "inferred" else "fact"


def _describe_edge(e):
    k = e["kind"]
    if k == "http":
        method, path = e["names"][0]
        return "calls %s (route %s %s)" % (e["spec"], method, path)
    if k == "dynamic-pattern":
        return "dynamic import pattern %s" % e["spec"]
    if k == "pkginit":
        return "imports a module of this package (runs __init__)"
    names = [n[0] for n in e.get("names") or []]
    what = ", ".join(n for n in names if n not in ("*",)) or ("whole module" if names else "side effects")
    return "%s import of %s (%s)" % (k, e["spec"], what)


# ---------------------------------------------------------------------------- main analysis
def analyze(project, raw_targets, mode="change", history=None, max_depth=None):
    targets = parse_targets(project, raw_targets)
    res = {
        "mode": mode, "targets": raw_targets, "files": [], "direct": [], "transitive": [], "type_only": [],
        "tests": [], "features": [], "http": [], "hidden": {"cochange": [], "env": [], "mentions": [],
                                                              "dynamic_zones": []},
        "packages": [], "unknowns": [], "history": {}, "notes": [],
    }
    files = [t[1] for t in targets if t[0] == "file"]
    symbols = {t[1]: t[2] for t in targets if t[0] == "file" and t[2]}
    route_only = {}
    for t in targets:
        if t[0] == "pkg":
            _package(project, t[1], res, files)
        elif t[0] == "env":
            _env_target(project, t[1], res, files)
        elif t[0] == "route":
            _route_target(project, t[1], res, files, route_only)
    res["files"] = sorted(set(files))
    fileset = set(res["files"])

    # direct dependents ---------------------------------------------------------------------
    kinds = set(graph_mod.RUNTIME_KINDS)
    if mode == "change":
        kinds.discard("pkginit")
    direct_files = set()
    for f in res["files"]:
        sym = symbols.get(f)
        for e in project.rdeps.get(f, []):
            if e["src"] in fileset:
                continue
            if sym and not _uses_symbol(e, sym):
                continue
            if f in route_only and (e["kind"] != "http" or tuple(e["names"][0]) not in route_only[f]):
                continue  # route target: only clients of that route depend on it
            if e["kind"] == "type":
                res["type_only"].append({"file": e["src"], "line": e["line"], "target": f})
                continue
            if e["kind"] not in kinds:
                continue
            item = {"file": e["src"], "line": e["line"], "target": f, "kind": e["kind"],
                    "why": _describe_edge(e), "evidence": _evidence_for_edge(e)}
            if sym:
                locals_ = [n[1] for n in e.get("names") or [] if n[0] in (sym, "*")]
                locals_ = [sym if l == "*" else l for l in locals_] if e["kind"] != "static" else locals_
                ns = [n[1] for n in e.get("names") or [] if n[0] == "*"]
                pats = [l for l in locals_ if l not in ns] + ["%s.%s" % (n, sym) for n in ns]
                item["uses"] = _usage_lines(project, e["src"], pats or [sym], e["line"])
            if mode == "delete" and e["kind"] in ("static", "require", "reexport"):
                item["breaks"] = "import fails: module not found"
            res["direct"].append(item)
            direct_files.add(e["src"])
        if f in project.records and project.records[f].get("calls") and mode != "delete":
            for e in project.deps.get(f, []):
                if e["kind"] == "http":
                    res["http"].append({"direction": "calls", "file": f, "line": e["line"], "server": e["dst"],
                                        "route": "%s %s" % tuple(e["names"][0]), "evidence": _evidence_for_edge(e)})
    for d in res["direct"]:
        if d["kind"] == "http":
            res["http"].append({"direction": "called-by", "file": d["file"], "line": d["line"], "server": d["target"],
                                "route": d["why"], "evidence": d["evidence"]})

    # transitive ------------------------------------------------------------------------------
    start_edges = {}
    for f in res["files"]:
        for e in project.rdeps.get(f, []):
            if e["src"] in direct_files:
                start_edges.setdefault(e["src"], []).append(e)
    seen = project.dependents(sorted(direct_files | (fileset - set(route_only))), kinds=kinds, max_depth=max_depth,
                              start_edges=start_edges, targets=fileset)
    for f, (depth, e) in sorted(seen.items(), key=lambda kv: (kv[1][0], kv[0])):
        if f in direct_files or f in fileset:
            continue
        chain = project.path_to(seen, f)
        res["transitive"].append({"file": f, "depth": depth + 1, "path": chain, "kind": e["kind"],
                                  "evidence": "inferred"})
    affected = direct_files | {t["file"] for t in res["transitive"]}

    # tests ------------------------------------------------------------------------------------
    tests = {}
    for f in sorted(affected):
        if f in project.test_set:
            how = "imports it" if f in direct_files else "reaches it through imports"
            tests[f] = {"file": f, "how": how, "evidence": "fact" if f in direct_files else "inferred"}
    for f in res["files"]:
        stem = posixpath.splitext(posixpath.basename(f))[0]
        if not stem or stem in ("index", "__init__"):
            continue
        for t in project.tests:
            tb = posixpath.basename(t)
            if t not in tests and re.match(r"^(test_)?%s([._-](test|spec))?(_test)?\.[\w.]+$" % re.escape(stem), tb):
                tests[t] = {"file": t, "how": "named after it (no import found)", "evidence": "inferred"}
    res["tests"] = sorted(tests.values(), key=lambda x: (x["evidence"] != "fact", x["file"]))

    # features / entry points -----------------------------------------------------------------
    feats = []
    reached = fileset | affected
    for f in sorted(fileset | affected):
        if f in project.test_set:
            continue
        used = None
        if f not in fileset:
            locals_ = project.bindings_into(f, reached)
            used = project.routes_using(f, locals_) if locals_ else None
        for label in project.entries.get(f, []):
            if used is not None and label.startswith("route "):
                method, _, path = label[6:].partition(" ")
                if (method, path) not in used:
                    continue  # this route's handler does not touch what changed
            feats.append({"file": f, "label": label, "evidence": "fact" if f in fileset else "inferred"})
    res["features"] = feats

    # hidden dependencies ----------------------------------------------------------------------
    linked = fileset | affected
    for f in res["files"]:
        for e in project.deps.get(f, []):
            linked.add(e["dst"])
    if history is not None:
        for f in res["files"]:
            res["history"][f] = history.churn(f)
            for c in history.cochange(f):
                if c["file"] in fileset:
                    continue
                c = dict(c, target=f, linked=c["file"] in linked, exists=c["file"] in project.fileset,
                         evidence="fact")
                res["hidden"]["cochange"].append(c)
    else:
        res["unknowns"].append("no git history: co-change analysis skipped")

    env_vars = {}
    for f in res["files"]:
        for var, line in (project.records.get(f) or {}).get("env", []):
            env_vars.setdefault(var, []).append({"file": f, "line": line})
    if env_vars:
        readers = refs.env_readers(project, env_vars.keys())
        mentions = refs.env_mentions(project, list(env_vars.keys()))
        for var in sorted(env_vars):
            others = [r for r in readers[var] if r["file"] not in fileset]
            res["hidden"]["env"].append({"var": var, "read_here": env_vars[var], "also_read_by": others,
                                         "mentioned_in": mentions.get(var, [])[:8], "evidence": "fact"})

    import_lines = {(e["src"], e["line"]) for f in res["files"] for e in project.rdeps.get(f, [])}
    for f in res["files"]:
        for m in refs.path_mentions(project, f, import_lines):
            if m["file"] in fileset:
                continue
            m["target"] = f
            m["evidence"] = "fact" if m["specific"] else "inferred"
            res["hidden"]["mentions"].append(m)

    zones = []
    for rel, rec in project.records.items():
        for z in rec.get("dyn", []):
            zones.append({"file": rel, "line": z["line"], "expr": z["expr"]})
    res["hidden"]["dynamic_zones"] = zones[:20]
    if zones:
        res["unknowns"].append("%d dynamic import(s) cannot be resolved statically; they may load the target"
                               " (run `probe` to check at runtime)" % len(zones))

    # unknowns -------------------------------------------------------------------------------
    for f in res["files"]:
        if index_mod.lang_of(f) == "other":
            res["unknowns"].append("%s: no import parser for this file type; using history, text mentions and"
                                   " experiments only" % f)
        err = (project.records.get(f) or {}).get("err")
        if err:
            res["unknowns"].append("%s could not be parsed (%s); regex fallback used" % (f, err))
    if not project.tests:
        res["unknowns"].append("no test files detected: regressions cannot be checked by tests")
    res["risk"] = assess(res)
    return res


def _package(project, name, res, files):
    users = project.pkg_edges.get(name, [])
    surface = {}
    for e in users:
        files.append(e["src"])
        locals_ = [n[1] for n in e.get("names") or [] if n[1] and n[1] != "*"]
        text = repo.read_text(project.root, e["src"]) or ""
        # one hop: const client = createClient(...) makes `client` a binding too
        for l in list(locals_):
            for m in re.finditer(r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:await\s+)?%s\s*[.(]" %
                                 re.escape(l), text):
                locals_.append(m.group(1))
            for m in re.finditer(r"^\s*([A-Za-z_]\w*)\s*=\s*%s\s*[.(]" % re.escape(l), text, re.M):
                locals_.append(m.group(1))
        for l in set(locals_):
            for m in re.finditer(r"(?<![\w$.])%s((?:\s*\.\s*[A-Za-z_$][\w$]*){1,2})" % re.escape(l), text):
                chain = re.sub(r"\s+", "", m.group(1)).lstrip(".")
                surface[chain] = surface.get(chain, 0) + 1
            if re.search(r"(?<![\w$.])%s\s*\(" % re.escape(l), text):
                surface[l + "()"] = surface.get(l + "()", 0) + 1
    key = re.sub(r"[^A-Z0-9]", "", name.split("/")[-1].upper().replace("-JS", ""))[:12]
    related_env = set()
    for rel, rec in project.records.items():
        for var, _ in rec.get("env", []):
            if key and key in var.replace("_", ""):
                related_env.add(var)
    res["packages"].append({
        "name": name, "used_in": sorted({e["src"] for e in users}),
        "imports": [{"file": e["src"], "line": e["line"], "spec": e["spec"], "names": [n[0] for n in e["names"]]}
                    for e in users],
        "surface": sorted(surface.items(), key=lambda kv: (-kv[1], kv[0]))[:25],
        "related_env": sorted(related_env), "evidence": "fact",
    })
    if not users:
        res["notes"].append("package '%s' is not imported anywhere ChangeProbe can parse" % name)


def _env_target(project, var, res, files):
    readers = refs.env_readers(project, [var])[var]
    for r in readers:
        files.append(r["file"])
    res["hidden"]["env"].append({"var": var, "read_here": readers, "also_read_by": [],
                                 "mentioned_in": refs.env_mentions(project, [var])[var][:12], "evidence": "fact"})
    if not readers:
        res["notes"].append("env var %s is not read by any parsed code" % var)


def _route_target(project, path, res, files, route_only):
    want = graph_mod.normalize_route(path)
    for r in project.routes:
        if graph_mod.route_match(want, graph_mod.normalize_route(r["path"])) == "exact":
            files.append(r["file"])
            route_only.setdefault(r["file"], set()).add((r["method"], r["path"]))
            res["notes"].append("route %s %s is defined in %s:%d" % (r["method"], r["path"], r["file"], r["line"]))
    if not files:
        res["notes"].append("no server route matching %s was found" % path)


# ---------------------------------------------------------------------------- risk
def assess(res, experiment=None):
    """Transparent rule-based risk. Each fired rule is listed; there is no hidden score."""
    rules = []
    n_direct = len(res["direct"])
    n_all = n_direct + len(res["transitive"])
    n_tests = len(res["tests"])
    hidden_cc = [c for c in res["hidden"]["cochange"] if not c["linked"] and c["ratio"] >= 0.5 and c["exists"]]
    http_in = [h for h in res["http"] if h["direction"] == "called-by"]
    shared_env = [e for e in res["hidden"]["env"] if e["also_read_by"]]
    specific_mentions = [m for m in res["hidden"]["mentions"] if m["specific"] and m["where"] in ("config", "code")]

    if experiment and experiment.get("new_failures"):
        rules.append(("high", "R1", "%d check(s) newly fail in the experiment" % len(experiment["new_failures"])))
    if res["mode"] == "delete":
        breaking = [d for d in res["direct"] if d.get("breaks")]
        if breaking:
            rules.append(("high", "R2", "%d file(s) import it and will fail to load" % len(breaking)))
        if specific_mentions:
            rules.append(("medium", "R2b", "%d config/code line(s) reference its path" % len(specific_mentions)))
    if n_all >= 10 and n_tests == 0:
        rules.append(("high", "R3", "%d dependents and no test reaches it" % n_all))
    elif n_all >= 3 or (res["mode"] == "delete" and n_all >= 1):
        rules.append(("medium", "R4", "%d dependent file(s) (%d direct)" % (n_all, n_direct)))
    dyn_in = [d for d in res["direct"] if d["kind"] == "dynamic-pattern"]
    if dyn_in:
        rules.append(("medium", "R9", "loaded dynamically by %s (pattern match: which name is loaded is decided at"
                                      " runtime)" % ", ".join(sorted({d["file"] for d in dyn_in})[:3])))
    if http_in:
        rules.append(("medium", "R5", "%d HTTP consumer(s) with no import link" % len(http_in)))
    if hidden_cc:
        rules.append(("medium", "R6", "%d file(s) usually change with it but are not linked by code (%s)" % (
            len(hidden_cc), ", ".join(c["file"] for c in hidden_cc[:3]))))
    if shared_env:
        rules.append(("medium", "R7", "shares env var(s) %s with other modules" % ", ".join(e["var"] for e in shared_env)))
    if n_all > 0 and n_tests == 0 and n_all < 10:
        rules.append(("medium", "R8", "no test reaches it or its dependents"))
    if not rules:
        rules.append(("low", "R0", "no dependents, hidden coupling or contract breaks found"))
    order = {"high": 3, "medium": 2, "low": 1}
    level = max(rules, key=lambda r: order[r[0]])[0]
    confidence = "normal"
    if res["unknowns"]:
        confidence = "limited"
    if experiment and experiment.get("status") == "inconclusive":
        confidence = "limited"
    return {"level": level, "confidence": confidence,
            "rules": [{"level": l, "id": i, "why": w} for l, i, w in rules]}


# ---------------------------------------------------------------------------- contract diff
def contract_diff(old_rec, new_rec):
    """Compare two parsed versions of a file: exports, routes, env vars."""
    old_rec = old_rec or {}
    new_rec = new_rec or {}
    oe, ne = set(old_rec.get("exports", {})), set(new_rec.get("exports", {}))
    orr = {(m, p) for m, p, _ in old_rec.get("routes", [])}
    nr = {(m, p) for m, p, _ in new_rec.get("routes", [])}
    ov = {v for v, _ in old_rec.get("env", [])}
    nv = {v for v, _ in new_rec.get("env", [])}
    return {
        "exports_removed": sorted(oe - ne - {"__all__"}), "exports_added": sorted(ne - oe - {"__all__"}),
        "routes_removed": sorted(orr - nr), "routes_added": sorted(nr - orr),
        "env_removed": sorted(ov - nv), "env_added": sorted(nv - ov),
    }
