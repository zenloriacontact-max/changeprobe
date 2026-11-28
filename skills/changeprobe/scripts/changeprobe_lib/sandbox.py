"""Futures: isolated, throwaway copies of the working tree where changes are tried for real.

Isolation model (file-level, not a security sandbox):
  * the copy lives in the ChangeProbe cache, outside the project;
  * only tracked + untracked-not-ignored files are copied (ignored files such as .env stay behind);
  * dependency folders (node_modules, .venv) are symlinked read-mostly, never copied back;
  * the copy has its own throwaway git repository; the user's .git is never written;
  * the original project is fingerprinted before and after every experiment and the result reported.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import time

from . import checks as checks_mod
from . import repo

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,47}$")
_GIT_ISOLATED = ["-c", "user.name=changeprobe", "-c", "user.email=changeprobe@localhost", "-c", "commit.gpgsign=false",
                 "-c", "core.hooksPath=/dev/null", "-c", "core.autocrlf=false", "-c", "init.defaultBranch=main"]


class FutureError(RuntimeError):
    pass


def _rmtree(path):
    """rmtree that also removes read-only files (git objects on Windows)."""
    import stat

    def onerror(func, p, _exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass
    shutil.rmtree(path, onerror=onerror)


def futures_dir(root):
    d = os.path.join(repo.project_cache_dir(root), "futures")
    os.makedirs(d, exist_ok=True)
    return d


def _sgit(tree, *args, timeout=300):
    return repo.run(["git", *_GIT_ISOLATED, "-C", tree, *args], timeout=timeout)


def _file_list_with_links(root, is_git):
    """Files to copy, and secret-looking files left behind.

    Secret-looking files are copied only when git tracks them (they are part of the project the user
    committed, e.g. `.env.test` or test certificates). Untracked ones, and all of them outside git, stay
    behind. Symlinks are copied only when they point inside the project.
    """
    tracked = repo.tracked_files(root) if is_git else set()
    files, skipped = [], []
    for f in repo.list_files(root, is_git):
        if repo.is_sensitive(f) and f not in tracked:
            skipped.append(f)
        else:
            files.append(f)
    links = []
    rc, out = repo.git(root, "ls-files", "-z", "-co", "--exclude-standard") if is_git else (1, "")
    cands = out.split("\0") if rc == 0 else []
    root_real = os.path.realpath(root)
    for rel in cands:
        full = os.path.join(root, rel)
        if rel and os.path.islink(full) and os.path.isfile(full) and \
                (not repo.is_sensitive(rel) or rel in tracked) and \
                os.path.realpath(full).startswith(root_real + os.sep):
            links.append(rel)
    return files, links, skipped


NM_SKIP = {".cache", ".vite", ".vitest", ".turbo", ".parcel-cache", ".angular", ".nx", ".eslintcache"}


def _pkg_entry_ok(pkg_dir):
    """True when a package folder has the file its package.json points at (or declares none)."""
    try:
        with open(os.path.join(pkg_dir, "package.json"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return True
    if not isinstance(data, dict):
        return True
    exp = data.get("exports")
    if isinstance(exp, dict):
        exp = exp.get(".", None)
        exp = exp if isinstance(exp, str) else None
    entry = next((v for v in (exp, data.get("module"), data.get("main")) if isinstance(v, str)), None)
    return entry is None or os.path.exists(os.path.join(pkg_dir, entry))


def _link_entry(src, dst, src_root, tree, notes):
    real = os.path.realpath(src)
    root_real = os.path.realpath(src_root)
    rel = os.path.relpath(real, root_real)
    target = real
    if real.startswith(root_real + os.sep) and "node_modules" not in rel.split(os.sep):
        copy = os.path.join(tree, rel)  # workspace package: prefer the copy, so its source changes count
        if _pkg_entry_ok(copy):
            target = copy
        else:
            notes.append("workspace package %s uses its original build output (its entry file is ignored by git"
                         " and was not copied): edits to its sources are not seen until rebuilt"
                         % rel.replace(os.sep, "/"))
    os.symlink(target, dst, target_is_directory=os.path.isdir(real))


def _mirror_node_modules(src_nm, dst_nm, src_root, tree, notes):
    """A real node_modules folder whose entries are links: tool caches written at its top level stay in
    the copy, and workspace packages resolve to their copied sources."""
    os.makedirs(dst_nm)
    failed = 0
    for entry in sorted(os.listdir(src_nm)):
        if entry in NM_SKIP:
            continue
        s, d = os.path.join(src_nm, entry), os.path.join(dst_nm, entry)
        try:
            if entry.startswith("@") and os.path.isdir(s) and not os.path.islink(s):
                os.makedirs(d)
                for sub in sorted(os.listdir(s)):
                    _link_entry(os.path.join(s, sub), os.path.join(d, sub), src_root, tree, notes)
            else:
                _link_entry(s, d, src_root, tree, notes)
        except OSError:
            failed += 1
    if failed:
        notes.append("%d node_modules entr%s could not be linked" % (failed, "y" if failed == 1 else "ies"))


def _dep_dirs(src_root, files):
    dirs = {""}
    for rel in files:
        if os.path.basename(rel) in ("package.json", "pyproject.toml", "requirements.txt", "setup.py"):
            dirs.add(os.path.dirname(rel))
    out = []
    for d in sorted(dirs):
        for dep in repo.DEP_DIRS:
            if os.path.isdir(os.path.join(src_root, d, dep)):
                out.append(os.path.join(d, dep).replace(os.sep, "/"))
    return out


def _link_deps(src_root, tree, files, notes=None):
    """Make dependency folders available in the copy. Returns the list of folders linked."""
    notes = notes if notes is not None else []
    made = []
    for rel in _dep_dirs(src_root, files):
        src, dst = os.path.join(src_root, rel), os.path.join(tree, rel)
        if os.path.lexists(dst):
            continue
        try:
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            if os.path.basename(rel) == "node_modules":
                _mirror_node_modules(src, dst, src_root, tree, notes)
            else:
                os.symlink(os.path.realpath(src), dst, target_is_directory=True)
            made.append(rel)
        except OSError:
            pass
    return made


def dep_fingerprint(src_root, linked):
    """Shallow fingerprint of the original dependency folders (entries + mtimes): detects an install or
    wipe that an experiment might cause through the shared folders."""
    h = hashlib.sha256()
    for rel in sorted(linked):
        d = os.path.join(src_root, rel)
        try:
            entries = sorted(os.listdir(d))
        except OSError:
            entries = []
        for e in entries:
            if e in NM_SKIP:  # caches written by running dev servers are not installs
                continue
            try:
                st = os.stat(os.path.join(d, e))
                h.update(("%s/%s\0%d\n" % (rel, e, st.st_mtime_ns)).encode())
            except OSError:
                h.update(("%s/%s\0?\n" % (rel, e)).encode())
    return h.hexdigest()


def _write_exclude(tree, linked):
    path = os.path.join(tree, ".git", "info", "exclude")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        for l in sorted(set(linked) | set(repo.DEP_DIRS)):
            f.write("/%s\n" % l if "/" in l else "%s\n" % l)


def _manifest_path(fdir):
    return os.path.join(fdir, "manifest.json")


def load(root, name):
    if not NAME_RE.match(name or ""):
        raise FutureError("invalid future name '%s'" % name)
    fdir = os.path.join(futures_dir(root), name)
    try:
        with open(_manifest_path(fdir), encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        raise FutureError("no future named '%s' (see `changeprobe futures`)" % name)
    m["dir"] = fdir
    m["tree"] = os.path.join(fdir, "tree")
    return m


def save(m):
    data = {k: v for k, v in m.items() if k not in ("dir", "tree")}
    with open(_manifest_path(m["dir"]), "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)


def listing(root):
    out = []
    d = futures_dir(root)
    for name in sorted(os.listdir(d)):
        try:
            out.append(load(root, name))
        except FutureError:
            continue
    return out


def create(project, name=None, patch=None, note=None):
    root = project.root
    name = name or time.strftime("f%Y%m%d-%H%M%S")
    if not NAME_RE.match(name):
        raise FutureError("invalid future name '%s' (letters, digits, . _ -; max 48)" % name)
    fdir = os.path.join(futures_dir(root), name)
    if os.path.exists(fdir):
        raise FutureError("future '%s' already exists; pick another name or drop it" % name)
    tree = os.path.join(fdir, "tree")
    os.makedirs(tree)
    files, links, skipped = _file_list_with_links(root, project.is_git)
    notes = []
    fp_before = repo.fingerprint(root, files)
    t0 = time.time()
    copied = 0
    try:
        for rel in files + links:
            src = os.path.join(root, rel)
            dst = os.path.join(tree, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)  # follows file symlinks: the copy never points back into the project
            copied += 1
        linked = _link_deps(root, tree, files, notes)
        rc, out = _sgit(tree, "init", "-q")
        if rc != 0:
            raise FutureError("git init failed in future: %s" % out[:200])
        _write_exclude(tree, linked)
        # add exactly what was copied (literal paths, even ones a .gitignore matches)
        listing = "".join(p + "\0" for p in files + links).encode("utf-8")
        rc, out = repo.run(["git", *_GIT_ISOLATED, "-C", tree, "update-index", "--add", "-z", "--stdin"],
                           input_bytes=listing, timeout=600)
        if rc != 0:
            raise FutureError("git add failed in future: %s" % out[:200])
        rc, out = _sgit(tree, "commit", "-q", "--no-verify", "--allow-empty", "-m", "changeprobe: base snapshot")
        if rc != 0:
            raise FutureError("git commit failed in future: %s" % out[:200])
        rc, base = _sgit(tree, "rev-parse", "HEAD")
        base = base.strip()
        applied = None
        if patch:
            ppath = os.path.abspath(patch)
            rc, out = _sgit(tree, "apply", "--whitespace=nowarn", ppath)
            if rc != 0:
                raise FutureError("patch does not apply to the current working tree: %s" % out.strip()[:300])
            applied = ppath
    except Exception:
        _rmtree(fdir)
        raise
    fp_after = repo.fingerprint(root, files)
    rc, head = repo.git(root, "rev-parse", "HEAD") if project.is_git else (1, "")
    m = {"name": name, "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "source_root": root,
         "source_head": head.strip() if rc == 0 else None, "base_commit": base, "files": copied,
         "linked_deps": linked, "patch": applied, "note": note, "not_copied": skipped, "notes": notes, "copy_seconds": round(time.time() - t0, 2),
         "source_fingerprint": fp_before, "isolation": {"original_unchanged_during_fork": fp_before == fp_after},
         "dir": fdir, "tree": tree}
    save(m)
    return m


def drop(root, name):
    base = os.path.realpath(futures_dir(root))
    fdir = os.path.realpath(os.path.join(base, name))
    if not fdir.startswith(base + os.sep) or not os.path.exists(os.path.join(fdir, "manifest.json")):
        raise FutureError("refusing to delete '%s': not a ChangeProbe future" % name)
    _rmtree(fdir)


def changed_files(m):
    from . import changes as changes_mod
    ch, _ = changes_mod.git_changes(m["tree"])
    return ch


def patch_text(m):
    _sgit(m["tree"], "add", "-A")
    rc, out = _sgit(m["tree"], "diff", "--cached", "--binary", m["base_commit"])
    _sgit(m["tree"], "reset", "-q")
    return out if rc == 0 else ""


def numstat(m):
    _sgit(m["tree"], "add", "-A")
    rc, out = _sgit(m["tree"], "diff", "--cached", "--numstat", m["base_commit"])
    _sgit(m["tree"], "reset", "-q")
    add = rem = 0
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0].isdigit() and parts[1].isdigit():
            add += int(parts[0])
            rem += int(parts[1])
    return add, rem


# ---------------------------------------------------------------------------- experiments
def _baseline_cache(root, m, checks, timeout):
    """Key: base content + commands + timeout + state of the dependency folders."""
    rc, tree_hash = _sgit(m["tree"], "rev-parse", "%s^{tree}" % m["base_commit"])
    deps = dep_fingerprint(m["source_root"], m.get("linked_deps") or [])[:12]
    d = os.path.join(repo.project_cache_dir(root), "baselines")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "%s-%s-%s-%d.json" % (tree_hash.strip()[:16], checks_mod.checks_key(checks), deps,
                                                  timeout))


def baseline(root, m, checks, timeout, keep_env=False):
    """Run the checks on the future's untouched base snapshot (cached by content hash)."""
    path = _baseline_cache(root, m, checks, timeout)
    if keep_env:
        path = path.replace(".json", "-env.json")
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            data["cached"] = True
            return data
        except (OSError, ValueError):
            pass
    bdir = os.path.join(m["dir"], "base")
    if os.path.exists(bdir):
        _rmtree(bdir)
        _sgit(m["tree"], "worktree", "prune")
    rc, out = _sgit(m["tree"], "worktree", "add", "-q", "--detach", bdir, m["base_commit"])
    if rc != 0:
        raise FutureError("cannot create baseline copy: %s" % out[:200])
    try:
        files = repo.list_files(bdir, True)
        _link_deps(m["source_root"], bdir, files)
        runs = [checks_mod.run_check(c, bdir, timeout, keep_env) for c in checks]
    finally:
        _rmtree(bdir)
        _sgit(m["tree"], "worktree", "prune")
    data = {"runs": runs, "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "cached": False}
    if all(r["status"] in ("pass", "fail") for r in runs):  # never cache a crashed or timed-out baseline
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
    return data


def experiment(project, m, checks, timeout=checks_mod.DEFAULT_TIMEOUT, repeat=1, keep_env=False):
    """Baseline vs future. Returns comparison + isolation proof."""
    root = project.root
    if not checks:
        raise FutureError("no checks detected; pass --check \"<command>\" or add .changeprobe.json")
    files = repo.list_files(root, project.is_git)
    fp0 = repo.fingerprint(root, files)
    dfp0 = dep_fingerprint(root, m.get("linked_deps") or [])
    base = baseline(root, m, checks, timeout, keep_env)
    runs = [checks_mod.run_check(c, m["tree"], timeout, keep_env) for c in checks]
    cmp = checks_mod.compare(base["runs"], runs)
    reproduced = None
    if cmp["new_failures"] and repeat > 1:
        stable = {(f["check"], f["id"]) for f in cmp["new_failures"]}
        for _ in range(repeat - 1):
            again = checks_mod.compare(base["runs"], [checks_mod.run_check(c, m["tree"], timeout, keep_env) for c in checks])
            stable &= {(f["check"], f["id"]) for f in again["new_failures"]}
        reproduced = {"runs": repeat, "stable": len(stable), "flaky": len(cmp["new_failures"]) - len(stable)}
        cmp["new_failures"] = [f for f in cmp["new_failures"] if (f["check"], f["id"]) in stable]
        if not cmp["new_failures"]:
            cmp["status"] = "inconclusive"
    fp1 = repo.fingerprint(root, repo.list_files(root, project.is_git))
    cmp["baseline_cached"] = base.get("cached", False)
    cmp["reproduced"] = reproduced
    cmp["isolation"] = {"original_unchanged": fp0 == fp1, "files_fingerprinted": len(files),
                        "experiment_dir": m["tree"], "shared_deps": m.get("linked_deps") or [],
                        "deps_unchanged": dfp0 == dep_fingerprint(root, m.get("linked_deps") or [])}
    cmp["env_withheld"] = [] if keep_env else checks_mod.withheld_env()
    return cmp


PROBE_STUBS = {
    "js": "throw new Error(\"changeprobe probe: this module was deliberately broken\");\nexport {};\n",
    "cjs": "throw new Error(\"changeprobe probe: this module was deliberately broken\");\n",
    "py": "raise RuntimeError(\"changeprobe probe: this module was deliberately broken\")\n",
    "json": "{ \"changeprobe probe\": deliberately broken\n",
    "other": "changeprobe probe: deliberately broken content\n",
}


def probe_stub(rel):
    low = rel.lower()
    if low.endswith((".cjs", ".cts")):
        return PROBE_STUBS["cjs"]
    if low.endswith((".ts", ".tsx", ".js", ".jsx", ".mjs", ".mts")):
        return PROBE_STUBS["js"]
    if low.endswith((".py",)):
        return PROBE_STUBS["py"]
    if low.endswith((".json",)):
        return PROBE_STUBS["json"]
    return PROBE_STUBS["other"]


def future_path(m, rel):
    """Absolute path of `rel` inside the future, refusing anything that escapes it.

    Symlinked dependency folders resolve outside the tree, so writes through them are refused too.
    """
    tree = os.path.realpath(m["tree"])
    target = os.path.realpath(os.path.join(tree, rel))
    inside = os.path.relpath(target, tree).replace(os.sep, "/")
    if not target.startswith(tree + os.sep) or inside.split("/")[0].lower() == ".git":
        raise FutureError("path escapes the future or targets its .git: %s" % rel)
    return target


def edit(m, rel, old, new, replace_all=False):
    path = future_path(m, rel)
    try:
        with open(path, encoding="utf-8", newline="") as f:
            text = f.read()
    except OSError:
        raise FutureError("no such file in future: %s" % rel)
    n = text.count(old) if old else 0
    if n == 0:
        raise FutureError("--old text not found in %s" % rel)
    if n > 1 and not replace_all:
        raise FutureError("--old text found %d times in %s; make it unique or pass --all" % (n, rel))
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace(old, new) if replace_all else text.replace(old, new, 1))
    return n if replace_all else 1


def write(m, rel, content):
    path = future_path(m, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(content)


def remove(m, rel):
    path = future_path(m, rel)
    if not os.path.isfile(path):
        raise FutureError("no such file in future: %s" % rel)
    os.remove(path)


def apply_patch(m, patch_text):
    data = patch_text.encode("utf-8")
    rc, out = repo.run(["git", *_GIT_ISOLATED, "-C", m["tree"], "apply", "--whitespace=nowarn", "-"], input_bytes=data)
    if rc != 0:  # LF patch on CRLF files (Windows checkouts): retry ignoring whitespace in context lines
        rc, out = repo.run(["git", *_GIT_ISOLATED, "-C", m["tree"], "apply", "--whitespace=nowarn",
                            "--ignore-whitespace", "-"], input_bytes=data)
    if rc != 0:
        raise FutureError("patch does not apply: %s" % out.strip()[:300])


def restore(m, rel):
    rc, out = _sgit(m["tree"], "checkout", "-q", m["base_commit"], "--", rel)
    if rc != 0:
        raise FutureError("could not restore %s in the probe copy: %s" % (rel, out.strip()[:200]))
