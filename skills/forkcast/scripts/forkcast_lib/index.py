"""Incremental per-file index, cached outside the project.

A file is re-parsed only when its size/mtime changed AND its content hash changed. The cache is
invalidated per file, so editing one file costs one parse, not a full rebuild.
"""
from __future__ import annotations

import hashlib
import json
import os
import time

from . import __version__, lang_js, lang_py, repo

SCHEMA = 3
PY_EXTS = (".py", ".pyi")


def lang_of(rel: str) -> str:
    low = rel.lower()
    if low.endswith(lang_js.EXTS):
        return "js"
    if low.endswith(PY_EXTS):
        return "py"
    return "other"


def _parse(lang, text, rel):
    if lang == "js":
        rec = lang_js.parse(text)
        rec["err"] = None
    else:
        rec = lang_py.parse(text, rel)
    # JSON round-trip friendly: tuples -> lists
    for imp in rec["imports"]:
        imp["names"] = [list(n) for n in imp["names"]]
    return rec


def load_index(root: str, files, cache_dir: str | None = None, use_cache: bool = True):
    """Return (records, stats). records: rel -> {lang, h, ...parsed fields} for js/py files."""
    t0 = time.time()
    cache_dir = cache_dir or repo.project_cache_dir(root)
    path = os.path.join(cache_dir, "index.json")
    old = {}
    if use_cache and os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if data.get("schema") == SCHEMA and data.get("version") == __version__:
                old = data.get("files", {})
        except (OSError, ValueError):
            old = {}
    new, records = {}, {}
    reused = parsed = skipped = 0
    for rel in files:
        lang = lang_of(rel)
        if lang == "other":
            continue
        full = os.path.join(root, rel)
        try:
            st = os.stat(full)
        except OSError:
            continue
        prev = old.get(rel)
        if prev and prev["size"] == st.st_size and prev["mtime"] == st.st_mtime_ns:
            new[rel] = prev
            records[rel] = prev["rec"]
            reused += 1
            continue
        text = repo.read_text(root, rel)
        if text is None:
            skipped += 1
            continue
        digest = hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()
        if prev and prev["h"] == digest:
            rec = prev["rec"]
            reused += 1
        else:
            rec = _parse(lang, text, rel)
            rec["lang"] = lang
            parsed += 1
        new[rel] = {"size": st.st_size, "mtime": st.st_mtime_ns, "h": digest, "rec": rec}
        records[rel] = rec
    if use_cache:
        tmp = path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"schema": SCHEMA, "version": __version__, "files": new}, f, separators=(",", ":"))
            os.replace(tmp, path)
        except OSError:
            pass
    stats = {"code_files": len(records), "parsed": parsed, "reused": reused, "skipped": skipped,
             "seconds": round(time.time() - t0, 3)}
    return records, stats


def parse_text(rel: str, text: str):
    """Parse content that is not on disk (e.g. a file at a git revision)."""
    lang = lang_of(rel)
    if lang == "other":
        return None
    rec = _parse(lang, text, rel)
    rec["lang"] = lang
    return rec
