"""Analyse a set of changes (working tree, staged, branch/PR, or a future): contract breaks,
broken imports, forgotten co-changed files, new env vars, and the merged ripple."""
from __future__ import annotations

import posixpath

from . import graph as graph_mod
from . import impact, refs, repo
from . import index as index_mod


def _parse_name_status_z(out):
    items = out.split("\0")
    res, i = [], 0
    while i < len(items):
        st = items[i]
        if not st:
            i += 1
            continue
        code = st[0]
        if code in "RC" and i + 2 < len(items):
            res.append((code, items[i + 2], items[i + 1]))
            i += 3
        elif i + 1 < len(items):
            res.append((code, items[i + 1], None))
            i += 2
        else:
            break
    return res


def git_changes(root, base=None, staged=False):
    """Return (changes, base_rev). changes: [(status, path, old_path)] with status in A/M/D/R/C/T."""
    rc, head = repo.git(root, "rev-parse", "--verify", "-q", "HEAD")
    has_head = rc == 0
    base_rev = "HEAD" if has_head else None
    if base:
        rc, mb = repo.git(root, "merge-base", base, "HEAD")
        if rc != 0:
            raise ValueError("cannot find merge-base of %s and HEAD" % base)
        base_rev = mb.strip()
    if staged:
        args = ["diff", "--cached", "--name-status", "-M", "-z"] + ([base_rev] if base_rev else [])
    elif base_rev:
        args = ["diff", "--name-status", "-M", "-z", base_rev]
    else:
        args = None
    changes = []
    if args:
        rc, out = repo.git(root, *args)
        if rc != 0:
            raise ValueError("git diff failed: %s" % out.strip()[:200])
        changes = _parse_name_status_z(out)
    if not staged:
        rc, out = repo.git(root, "ls-files", "-z", "-o", "--exclude-standard")
        if rc == 0:
            known = {c[1] for c in changes}
            changes += [("A", p, None) for p in out.split("\0") if p and p not in known]
    return changes, base_rev


def _old_text(root, rev, path):
    if not rev or repo.is_sensitive(path):
        return None
    rc, out = repo.git(root, "show", "%s:%s" % (rev, path))
    return out if rc == 0 else None


def _path_key(rel):
    root, _ = posixpath.splitext(rel)
    for suffix in ("/index", "/__init__"):
        if root.endswith(suffix):
            return root[: -len(suffix)]
    return root


def _unresolved_pointing(project, path):
    """Imports that no longer resolve because `path` disappeared."""
    key = _path_key(path)
    out = []
    for u in project.unresolved:
        spec = u["spec"]
        if spec.startswith("."):
            if u["file"].endswith(".py"):
                level = len(spec) - len(spec.lstrip("."))
                base = posixpath.dirname(u["file"])
                for _ in range(level - 1):
                    base = posixpath.dirname(base)
                cand = posixpath.join(base, spec[level:].replace(".", "/"))
            else:
                cand = posixpath.normpath(posixpath.join(posixpath.dirname(u["file"]), spec))
            if key in (cand, _path_key(cand)):  # `./user.service` keeps its real dot
                out.append(u)
        elif "/" not in spec and "." in spec and u["file"].endswith(".py"):
            mod = spec.replace(".", "/")
            if key == mod or key.endswith("/" + mod):
                out.append(u)
    return out


def analyze(project, changes, base_rev, history=None, root_for_old=None):
    root_for_old = root_for_old or project.root
    res = {"base": base_rev, "changes": [{"status": s, "path": p, "old": o} for s, p, o in changes],
           "breaks": [], "contracts": {}, "forgotten": [], "new_env": [], "notes": []}
    changed_paths = {p for _, p, _ in changes} | {o for _, _, o in changes if o}
    live = sorted(p for s, p, _ in changes if s != "D" and p in project.fileset)
    gone = sorted([p for s, p, _ in changes if s == "D"] + [o for s, _, o in changes if s == "R" and o])

    for p in gone:
        for u in _unresolved_pointing(project, p):
            if u["file"] in changed_paths and u["file"] not in project.fileset:
                continue
            res["breaks"].append({"file": u["file"], "line": u["line"], "evidence": "fact",
                                  "why": "imports %s, which this change deletes/renames (%s)" % (u["spec"], p)})

    for s, p, o in changes:
        if s not in ("M", "R", "T") or p not in project.records:
            continue
        old_src = _old_text(root_for_old, base_rev, o or p)
        if old_src is None:
            continue
        old_rec = index_mod.parse_text(o or p, old_src)
        diff = impact.contract_diff(old_rec, project.records.get(p))
        if any(diff.values()):
            res["contracts"][p] = diff
        for name in diff["exports_removed"]:
            for e in project.rdeps.get(p, []):
                if name in [n[0] for n in e.get("names") or []]:
                    res["breaks"].append({"file": e["src"], "line": e["line"], "evidence": "fact",
                                          "why": "imports `%s` from %s, which is no longer exported" % (name, p)})
        for method, path in diff["routes_removed"]:
            cn_target = graph_mod.normalize_route(path)
            still = [r for r in project.routes
                     if graph_mod.route_match(cn_target, graph_mod.normalize_route(r["path"])) == "exact"]
            if still:
                continue
            for rel, rec in project.records.items():
                for m, cp, line in rec.get("calls", []):
                    if graph_mod.route_match(graph_mod.normalize_route(cp), cn_target):
                        res["breaks"].append({"file": rel, "line": line, "evidence": "inferred",
                                              "why": "calls %s, matching route %s %s removed from %s" % (
                                                  cp, method, path, p)})
        if diff["env_added"]:
            mentions = refs.env_mentions(project, diff["env_added"])
            for var in diff["env_added"]:
                documented = [m for m in mentions.get(var, []) if m["where"] in ("config", "docs")]
                res["new_env"].append({"var": var, "file": p, "documented_in": documented[:5],
                                       "evidence": "fact"})

    for s, p, _ in changes:
        if s == "A" and p in project.records:
            for var, _line in project.records[p].get("env", []):
                if not any(n["var"] == var for n in res["new_env"]):
                    mentions = refs.env_mentions(project, [var])
                    res["new_env"].append({"var": var, "file": p, "evidence": "fact",
                                           "documented_in": [m for m in mentions[var] if m["where"] in ("config", "docs")][:5]})

    res["impact"] = impact.analyze(project, live, mode="change", history=history) if live else None
    if history is not None:
        seen = set()
        for p in sorted(changed_paths):
            for c in history.cochange(p):
                f = c["file"]
                if f in changed_paths or f in seen or f not in project.fileset or c["ratio"] < 0.5:
                    continue
                seen.add(f)
                res["forgotten"].append(dict(c, changed=p, evidence="fact"))
    risk = res["impact"]["risk"] if res["impact"] else {"level": "low", "confidence": "normal", "rules": []}
    rules = list(risk["rules"])
    if res["breaks"]:
        rules.insert(0, {"level": "high", "id": "C1", "why": "%d reference(s) break: removed export, deleted file or"
                                                               " removed route still used" % len(res["breaks"])})
    if res["forgotten"]:
        rules.append({"level": "medium", "id": "C2", "why": "%d file(s) that usually change together were not"
                                                             " changed" % len(res["forgotten"])})
    undocumented = [n for n in res["new_env"] if not n["documented_in"]]
    if undocumented:
        rules.append({"level": "medium", "id": "C3", "why": "new env var(s) not documented in any config: %s" %
                                                            ", ".join(n["var"] for n in undocumented)})
    rules = [r for r in rules if r["id"] != "R0"] or [{"level": "low", "id": "R0", "why": "no breaks found"}]
    order = {"high": 3, "medium": 2, "low": 1}
    level = max(rules, key=lambda r: order[r["level"]])["level"]
    res["risk"] = {"level": level, "confidence": risk["confidence"], "rules": rules}
    return res
