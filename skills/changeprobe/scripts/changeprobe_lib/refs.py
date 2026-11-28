"""Text references that imports cannot see: config files, scripts, CI, docs, string paths, env vars."""
from __future__ import annotations

import posixpath
import re

from . import repo

GENERIC_STEMS = {
    "index", "main", "utils", "util", "helpers", "helper", "types", "type", "config", "app", "server",
    "client", "test", "tests", "api", "db", "models", "model", "common", "base", "core", "constants",
    "settings", "setup", "init", "__init__", "router", "routes", "styles", "style", "page", "layout",
    "route", "lib", "mod", "data", "default", "readme", "package", "schema", "service", "store",
}
DOC_RE = re.compile(r"\.(md|mdx|rst|txt|adoc)$", re.IGNORECASE)


def variants(rel: str):
    """Ways other files may mention `rel`, most specific first."""
    out = [rel]
    root, ext = posixpath.splitext(rel)
    if "/" in root:
        out.append(root)
        stem = re.sub(r"^(src|lib|app|source)/", "", root)
        if stem != root and "/" in stem:
            out.append(stem)
    base = posixpath.basename(rel)
    bstem = posixpath.splitext(base)[0]
    if bstem.lower() not in GENERIC_STEMS and len(bstem) >= 4:
        out.append(base)
        built = {".ts": ".js", ".tsx": ".js", ".mts": ".mjs", ".cts": ".cjs"}.get(ext)
        if built:
            out.append(bstem + built)
    if ext == ".py":
        dotted = root.replace("/", ".")
        dotted = re.sub(r"^src\.", "", dotted)
        if dotted.endswith(".__init__"):
            dotted = dotted[: -len(".__init__")]
        if "." in dotted:
            out.append(dotted)
    seen, res = set(), []
    for v in out:
        if v and v not in seen:
            seen.add(v)
            res.append(v)
    return res


def grep_fixed(project, needles, word=False, limit=400):
    """Yield (file, line, text) for lines containing any needle. Uses git grep when possible."""
    hits = []
    if not needles:
        return hits
    if project.is_git:
        args = ["grep", "-n", "-I", "--untracked", "--no-color", "-F"]
        if word:
            args.append("-w")
        for n in needles:
            args += ["-e", n]
        rc, out = repo.git(project.root, *args, timeout=60)
        if rc in (0, 1):
            for line in out.splitlines():
                parts = line.split(":", 2)
                if len(parts) < 3 or repo.is_sensitive(parts[0]) or parts[0] not in project.fileset:
                    continue
                try:
                    hits.append((parts[0], int(parts[1]), parts[2]))
                except ValueError:
                    continue
                if len(hits) >= limit:
                    break
            return hits
    pats = [re.compile((r"\b%s\b" if word else "%s") % re.escape(n)) for n in needles]
    for rel in project.files:
        text = repo.read_text(project.root, rel)
        if text is None:
            continue
        for i, l in enumerate(text.splitlines(), 1):
            if any(p.search(l) for p in pats):
                hits.append((rel, i, l))
                if len(hits) >= limit:
                    return hits
    return hits


def classify(project, rel):
    if rel in project.test_set:
        return "test"
    if DOC_RE.search(rel):
        return "docs"
    if rel in project.records:
        return "code"
    return "config"


def path_mentions(project, target, skip_lines=()):
    """Non-import mentions of `target` anywhere in the project."""
    vs = variants(target)
    skip = set(skip_lines)
    out = []
    for f, line, text in grep_fixed(project, vs):
        if f == target or (f, line) in skip:
            continue
        which = next((v for v in vs if v in text), vs[-1])
        out.append({"file": f, "line": line, "text": repo.redact(text.strip())[:160], "matched": which,
                    "where": classify(project, f), "specific": which != vs[-1] or len(vs) == 1})
    return out


def env_readers(project, names):
    """{VAR: [{file, line}]} from parsed code."""
    names = set(names)
    res = {n: [] for n in names}
    for rel, rec in project.records.items():
        for var, line in rec.get("env", []):
            if var in names:
                res[var].append({"file": rel, "line": line})
    return res


def env_mentions(project, names):
    """Config/docs mentions of env var names (word match), excluding parsed code reads."""
    out = {n: [] for n in names}
    if not names:
        return out
    code_lines = {(r, l) for r, rec in project.records.items() for _, l in rec.get("env", [])}
    for f, line, text in grep_fixed(project, sorted(names), word=True):
        if (f, line) in code_lines:
            continue
        for n in names:
            if re.search(r"\b%s\b" % re.escape(n), text):
                out[n].append({"file": f, "line": line, "where": classify(project, f)})
    return out
