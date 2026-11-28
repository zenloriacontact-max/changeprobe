"""Command-line interface. Every command is read-only for the project; experiments run in futures."""
from __future__ import annotations

import argparse
import collections
import json
import os
import shlex
import sys
import time

from . import __version__
from . import changes as changes_mod
from . import checks as checks_mod
from . import graph as graph_mod
from . import impact as impact_mod
from . import index as index_mod
from . import report, repo, sandbox
from .history import History


def _out(args, data, text):
    if getattr(args, "json", False):
        print(json.dumps(data, indent=1, default=str))
    else:
        print(text)


def _load(args):
    return graph_mod.Project.load(args.C, use_cache=not args.no_cache)


def _history(proj, args):
    if getattr(args, "no_history", False) or not proj.is_git:
        return None
    return History.load(proj.root, proj.cache_dir)


def _runner(root):
    for c in checks_mod.detect(root):
        if c["runner"] not in ("tsc", "go", "cargo", "make", "custom"):
            return c["runner"]
    return None


def _checks(args, root):
    if args.check:
        out = []
        for i, c in enumerate(args.check):
            runner = next((r for r in ("vitest", "jest", "pytest", "unittest", "mocha") if r in c),
                          "node-test" if "node --test" in c else "custom")
            out.append({"name": "check%d" % (i + 1) if len(args.check) > 1 else "check", "cmd": c, "runner": runner})
        return out
    return checks_mod.detect(root)


def _future_project(m):
    files = repo.list_files(m["tree"], True)
    cache = os.path.join(m["dir"], "cache")
    os.makedirs(cache, exist_ok=True)
    records, stats = index_mod.load_index(m["tree"], files, cache)
    return graph_mod.Project(m["tree"], True, files, records, stats, cache)


# ---------------------------------------------------------------------------- commands
def cmd_map(args):
    proj = _load(args)
    hist = _history(proj, args)
    langs = collections.Counter(index_mod.lang_of(f) for f in proj.files)
    fan_in = collections.Counter()
    for e in proj.edges:
        if e["kind"] in graph_mod.RUNTIME_KINDS and e["kind"] != "pkginit":
            fan_in[e["dst"]] += 1
    env = collections.defaultdict(set)
    for rel, rec in proj.records.items():
        for var, _ in rec.get("env", []):
            env[var].add(rel)
    zones = [(rel, z) for rel, rec in proj.records.items() for z in rec.get("dyn", [])]
    errs = [rel for rel, rec in proj.records.items() if rec.get("err")]
    pkgs = sorted(((n, len({e["src"] for e in v})) for n, v in proj.pkg_edges.items()), key=lambda x: (-x[1], x[0]))
    hot = []
    if hist:
        hot = sorted(((f, hist.churn(f)) for f in proj.files if f in hist.by_file),
                     key=lambda x: (-x[1]["recent"], -x[1]["commits"]))[:8]
    checks = checks_mod.detect(proj.root)
    data = {"root": proj.root, "git": proj.is_git, "files": len(proj.files), "languages": dict(langs),
            "index": proj.stats, "tests": len(proj.tests), "routes": proj.routes, "entries": dict(proj.entries),
            "most_depended_on": fan_in.most_common(10), "env": {k: sorted(v) for k, v in env.items()},
            "packages": pkgs[:20], "dynamic_zones": len(zones), "unresolved": len(proj.unresolved),
            "parse_errors": errs, "hotspots": hot, "checks": checks,
            "history": {"commits": len(hist.commits), "bulk_skipped": hist.skipped_bulk} if hist else None}
    L = ["# ChangeProbe · project map", "Root: %s (%s)" % (proj.root, "git" if proj.is_git else "no git"),
         "Files: %d (js/ts %d, python %d, other %d) · tests: %d · index: %d parsed, %d reused in %.2fs" % (
             len(proj.files), langs.get("js", 0), langs.get("py", 0), langs.get("other", 0), len(proj.tests),
             proj.stats["parsed"], proj.stats["reused"], proj.stats["seconds"])]
    L.append("Checks ChangeProbe would run: " + (", ".join("`%s`" % c["cmd"] for c in checks) or
                                              "none detected (use --check or .changeprobe.json)"))
    if fan_in:
        L.append("")
        L.append("## Most depended-on files")
        L += ["- %s ← %d" % (f, n) for f, n in fan_in.most_common(10)]
    if proj.entries:
        L.append("")
        L.append("## Entry points / features (%d files)" % len(proj.entries))
        for f, labels in sorted(proj.entries.items())[: 40 if args.full else 15]:
            L.append("- %s — %s" % (f, "; ".join(labels[:3])))
    if env:
        L.append("")
        L.append("## Env vars read (%d)" % len(env))
        L.append(", ".join("%s(%d)" % (k, len(v)) for k, v in sorted(env.items())[:40]))
    if pkgs:
        L.append("")
        L.append("## External packages by importing files")
        L.append(", ".join("%s(%d)" % p for p in pkgs[:20]))
    if hot:
        L.append("")
        L.append("## Hotspots (commits in last 90 days / total)")
        L += ["- %s %d/%d" % (f, c["recent"], c["commits"]) for f, c in hot]
    L.append("")
    L.append("Blind spots: %d dynamic import(s), %d unresolved import(s), %d unparsable file(s)" % (
        len(zones), len(proj.unresolved), len(errs)))
    _out(args, data, "\n".join(L))


def cmd_impact(args):
    proj = _load(args)
    hist = _history(proj, args)
    res = impact_mod.analyze(proj, args.targets, mode="delete" if args.delete else "change", history=hist)
    res["index"] = proj.stats
    runner = _runner(proj.root) if res["tests"] else None
    text = report.impact(res, runner=runner, full=args.full)
    if not args.json:
        f = [t for t in res["files"]][:3]
        if f:
            text += "\nNext (optional, runs your tests in an isolated copy): `changeprobe probe %s`" % " ".join(
                shlex.quote(x) for x in f)
    _out(args, res, text)


def cmd_diff(args):
    if args.future:
        m = sandbox.load(repo.find_root(args.C)[0], args.future)
        proj = _future_project(m)
        orig = graph_mod.Project.load(m["source_root"])
        hist = _history(orig, args)
        ch, base = changes_mod.git_changes(m["tree"])
        title = "future %s vs its base" % args.future
    else:
        proj = _load(args)
        if not proj.is_git:
            raise SystemExit("changeprobe diff needs a git repository")
        hist = _history(proj, args)
        ch, base = changes_mod.git_changes(proj.root, base=args.base, staged=args.staged)
        title = ("staged vs HEAD" if args.staged else
                 ("merge-base(%s) .. working tree" % args.base if args.base else "working tree vs HEAD"))
    if not ch:
        _out(args, {"changes": []}, "# ChangeProbe · changes (%s)\nNo changes." % title)
        return
    res = changes_mod.analyze(proj, ch, base, history=hist)
    runner = _runner(proj.root)
    _out(args, res, report.changes(res, runner=runner, full=args.full, title=title))


def cmd_fork(args):
    proj = _load(args)
    m = sandbox.create(proj, name=args.name, patch=args.apply, note=args.note)
    data = {k: v for k, v in m.items()}
    L = ["# ChangeProbe · future `%s` created" % m["name"],
         "Path: %s" % m["tree"],
         "Copied %d files in %.2fs; linked: %s" % (m["files"], m["copy_seconds"], ", ".join(m["linked_deps"]) or "none"),
         "Original project unchanged during copy: %s" % ("yes" if m["isolation"]["original_unchanged_during_fork"] else "NO"),
         "Ignored files were not copied" + (
             "; secret-looking untracked files left behind: %s" % ", ".join(m["not_copied"][:6])
             if m.get("not_copied") else "") + "." + (" Patch applied: %s" % m["patch"] if m["patch"] else ""),
         ] + ["Note: %s" % n for n in m.get("notes", [])] + [
         "", "Change it with `changeprobe edit %s <file> --old ... --new ...`, `changeprobe write %s <file> < content`"
             " or `changeprobe apply %s <patch|->` (or edit files under the path above). Never edit the original."
             % (m["name"], m["name"], m["name"]),
         "Then run: `changeprobe verify %s`" % m["name"]]
    _out(args, data, "\n".join(L))


def _prediction(m, cmp, orig_hist):
    fproj = _future_project(m)
    ch, base = changes_mod.git_changes(m["tree"])
    if not ch:
        return None, None, fproj
    res = changes_mod.analyze(fproj, ch, base, history=orig_hist)
    predicted = set(t["file"] for t in (res["impact"] or {}).get("tests", []))
    predicted |= {c[1] for c in ch if c[1] in fproj.test_set}
    failing = checks_mod.failure_files([f["id"] for f in cmp["new_failures"]], fproj.tests, fproj.root)
    static = {"confirmed": sorted(predicted & failing), "surprises": sorted(failing - predicted),
              "not_failed": sorted(predicted - failing)}
    return static, res, fproj


def cmd_verify(args):
    root = repo.find_root(args.C)[0]
    m = sandbox.load(root, args.name)
    proj = _load(args)
    checks = _checks(args, m["tree"])
    cmp = sandbox.experiment(proj, m, checks, timeout=args.timeout, repeat=args.repeat, keep_env=args.keep_env)
    static, res, _ = _prediction(m, cmp, _history(proj, args))
    cmp["prediction"] = static
    if res:
        cmp["risk"] = impact_mod.assess(res["impact"], experiment=cmp) if res["impact"] else None
        cmp["static_breaks"] = res["breaks"]
    record = dict(cmp, when=time.strftime("%Y-%m-%dT%H:%M:%S"), checks=checks)
    with open(os.path.join(m["dir"], "last_verify.json"), "w", encoding="utf-8") as f:
        json.dump(record, f, default=str)
    text = report.experiment(cmp, "future `%s`" % m["name"], static=static, full=args.full)
    if res and res["breaks"]:
        text += "\nStatic breaks also detected in this future: %d (run `changeprobe diff --future %s`)" % (
            len(res["breaks"]), m["name"])
    _out(args, cmp, text)


def cmd_probe(args):
    proj = _load(args)
    checks = _checks(args, proj.root)
    if not checks:
        raise SystemExit("no checks detected; pass --check \"<command>\"")
    targets = []
    for t in args.files:
        rel = impact_mod.to_rel(proj, t)
        if rel is None or rel.endswith("/"):
            raise SystemExit("not a project file: %s" % t)
        targets.append(rel)
    m = sandbox.create(proj, name="probe-%s" % time.strftime("%Y%m%d-%H%M%S"), note="probe")
    results = []
    try:
        for rel in targets:
            static = impact_mod.analyze(proj, [rel], mode="delete", history=None)
            predicted = {t["file"] for t in static["tests"]}
            path = os.path.join(m["tree"], rel)
            if args.mode == "delete":
                os.remove(path)
            else:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(sandbox.probe_stub(rel))
            try:
                cmp = sandbox.experiment(proj, m, checks, timeout=args.timeout, keep_env=args.keep_env)
            except sandbox.FutureError as exc:
                cmp = None
                results.append({"file": rel, "mode": args.mode, "status": "error", "error": str(exc)})
            try:
                sandbox.restore(m, rel)
            except sandbox.FutureError as exc:
                results.append({"file": rel, "mode": args.mode, "status": "error",
                                "error": "%s; remaining files were not probed" % exc})
                break
            if cmp is None:
                continue
            ids = [f["id"] for f in cmp["new_failures"]]
            failing = checks_mod.failure_files(ids, proj.tests, proj.root)
            mapped = {i for i in ids if checks_mod.failure_files([i], proj.tests, proj.root)}
            results.append({
                "file": rel, "mode": args.mode, "status": cmp["status"], "failed_tests": sorted(failing),
                "other_failures": sorted(set(ids) - mapped), "predicted": sorted(predicted),
                "surprises": sorted(failing - predicted), "not_failed": sorted(predicted - failing),
                "original_unchanged": cmp["isolation"]["original_unchanged"], "checks": cmp["checks"]})
    finally:
        if not args.keep:
            sandbox.drop(proj.root, m["name"])
    _out(args, results, report.probe(results, full=args.full))


def cmd_compare(args):
    root = repo.find_root(args.C)[0]
    orig = graph_mod.Project.load(root)
    hist = _history(orig, args)
    rows = []
    for name in args.names:
        m = sandbox.load(root, name)
        fproj = _future_project(m)
        ch, base = changes_mod.git_changes(m["tree"])
        res = changes_mod.analyze(fproj, ch, base, history=hist) if ch else None
        add, rem = sandbox.numstat(m)
        new_deps = []
        for c in ch:
            if os.path.basename(c[1]) == "package.json" and c[0] == "M":
                old = changes_mod._old_text(m["tree"], base, c[1])
                try:
                    od = json.loads(old or "{}")
                    nd = json.load(open(os.path.join(m["tree"], c[1]), encoding="utf-8"))
                except ValueError:
                    continue
                for k in ("dependencies", "devDependencies"):
                    new_deps += sorted(set((nd.get(k) or {})) - set((od.get(k) or {})))
        exp = "—"
        lv = os.path.join(m["dir"], "last_verify.json")
        if os.path.exists(lv):
            with open(lv, encoding="utf-8") as f:
                v = json.load(f)
            exp = "%s (%d new fail)" % (v["status"], len(v["new_failures"]))
        imp = (res or {}).get("impact") or {}
        rows.append({"name": name, "changed": len(ch), "added": add, "removed": rem,
                     "breaks": len((res or {}).get("breaks", [])),
                     "ripple": len(imp.get("direct", [])) + len(imp.get("transitive", [])),
                     "tests": len(imp.get("tests", [])), "new_deps": new_deps, "experiment": exp,
                     "risk": (res or {}).get("risk", {}).get("level", "low")})
    _out(args, rows, report.compare_table(rows))


def cmd_edit(args):
    m = sandbox.load(repo.find_root(args.C)[0], args.name)
    n = sandbox.edit(m, args.file, args.old, args.new, args.all)
    print("edited %s in future %s (%d replacement%s). Next: changeprobe verify %s" % (
        args.file, args.name, n, "" if n == 1 else "s", args.name))


def cmd_write(args):
    m = sandbox.load(repo.find_root(args.C)[0], args.name)
    if args.remove:
        sandbox.remove(m, args.file)
        print("removed %s from future %s" % (args.file, args.name))
        return
    content = sys.stdin.read()
    sandbox.write(m, args.file, content)
    print("wrote %s in future %s (%d bytes)" % (args.file, args.name, len(content.encode("utf-8"))))


def cmd_apply(args):
    m = sandbox.load(repo.find_root(args.C)[0], args.name)
    text = sys.stdin.read() if args.patch == "-" else open(args.patch, encoding="utf-8").read()
    sandbox.apply_patch(m, text)
    print("patch applied in future %s" % args.name)


def cmd_futures(args):
    root = repo.find_root(args.C)[0]
    fs = sandbox.listing(root)
    data = [{k: m[k] for k in ("name", "created", "files", "note", "tree")} for m in fs]
    if not fs:
        _out(args, data, "No futures for this project.")
        return
    L = ["# ChangeProbe · futures"] + ["- %s (%s, %d files)%s — %s" % (
        m["name"], m["created"], m["files"], (" — " + m["note"]) if m.get("note") else "", m["tree"]) for m in fs]
    _out(args, data, "\n".join(L))


def cmd_patch(args):
    root = repo.find_root(args.C)[0]
    m = sandbox.load(root, args.name)
    text = sandbox.patch_text(m)
    if args.output:
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(text)
        print("wrote %s (%d bytes). Review it, then apply with: git apply %s" % (args.output, len(text), args.output))
    else:
        sys.stdout.write(text)


def cmd_drop(args):
    root = repo.find_root(args.C)[0]
    names = [m["name"] for m in sandbox.listing(root)] if args.all else args.names
    for n in names:
        sandbox.drop(root, n)
        print("dropped future %s" % n)


def cmd_doctor(args):
    root, is_git = repo.find_root(args.C)
    rc, gv = repo.run(["git", "--version"])
    L = ["# ChangeProbe doctor", "changeprobe %s · python %s · %s" % (__version__, sys.version.split()[0],
                                                                  gv.strip() if rc == 0 else "git NOT found"),
         "project root: %s (%s)" % (root, "git" if is_git else "no git: history and diff disabled"),
         "cache: %s" % repo.project_cache_dir(root)]
    for c in checks_mod.detect(root):
        L.append("check: %s `%s` (runner: %s)" % (c["name"], c["cmd"], c["runner"]))
    print("\n".join(L))


def main(argv=None):
    p = argparse.ArgumentParser(prog="changeprobe", description="Predict before you change: impact analysis and "
                                                              "isolated what-if experiments.")
    p.add_argument("--version", action="version", version="changeprobe " + __version__)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-C", default=".", help="project directory (default: current)")
    common.add_argument("--json", action="store_true", help="machine-readable output")
    common.add_argument("--full", action="store_true", help="do not truncate lists")
    common.add_argument("--no-cache", action="store_true", help="ignore and do not write the index cache")
    common.add_argument("--no-history", action="store_true", help="skip git history analysis")
    run_opts = argparse.ArgumentParser(add_help=False)
    run_opts.add_argument("--check", action="append", help="command to run (repeatable); default: detected")
    run_opts.add_argument("--timeout", type=int, default=checks_mod.DEFAULT_TIMEOUT, help="seconds per check")
    run_opts.add_argument("--keep-env", action="store_true",
                          help="pass secret-looking env vars (tokens, DB URLs) to experiments; off by default")
    sub = p.add_subparsers(dest="cmd")
    sub.required = True
    s = sub.add_parser("map", parents=[common], help="project overview: entry points, hotspots, blind spots")
    s.set_defaults(fn=cmd_map)
    s = sub.add_parser("impact", parents=[common], help="what depends on a file, symbol, package, env var or route")
    s.add_argument("targets", nargs="+", help="path | path#symbol | dir/ | pkg:name | env:NAME | route:/path")
    s.add_argument("--delete", action="store_true", help="analyse deletion instead of modification")
    s.set_defaults(fn=cmd_impact)
    s = sub.add_parser("diff", parents=[common], help="impact of git changes (working tree, staged, branch/PR, future)")
    s.add_argument("--base", help="compare from merge-base with this ref (e.g. origin/main)")
    s.add_argument("--staged", action="store_true")
    s.add_argument("--future", help="analyse the changes made inside a future")
    s.set_defaults(fn=cmd_diff)
    s = sub.add_parser("fork", parents=[common], help="create an isolated future (copy) to try a change in")
    s.add_argument("--name")
    s.add_argument("--apply", metavar="PATCH", help="apply a unified diff (e.g. a PR) inside the future")
    s.add_argument("--note")
    s.set_defaults(fn=cmd_fork)
    s = sub.add_parser("verify", parents=[common, run_opts], help="run checks: future vs untouched baseline")
    s.add_argument("name")
    s.add_argument("--repeat", type=int, default=1, help="re-run to separate stable failures from flaky ones")
    s.set_defaults(fn=cmd_verify)
    s = sub.add_parser("probe", parents=[common, run_opts], help="break files in a copy to find runtime dependents")
    s.add_argument("files", nargs="+")
    s.add_argument("--mode", choices=("break", "delete"), default="break")
    s.add_argument("--keep", action="store_true", help="keep the probe future for inspection")
    s.set_defaults(fn=cmd_probe)
    s = sub.add_parser("edit", parents=[common], help="exact text replacement inside a future")
    s.add_argument("name")
    s.add_argument("file", help="path relative to the project root")
    s.add_argument("--old", required=True)
    s.add_argument("--new", required=True)
    s.add_argument("--all", action="store_true", help="replace every occurrence")
    s.set_defaults(fn=cmd_edit)
    s = sub.add_parser("write", parents=[common], help="write a file inside a future from stdin (or --remove it)")
    s.add_argument("name")
    s.add_argument("file")
    s.add_argument("--remove", action="store_true")
    s.set_defaults(fn=cmd_write)
    s = sub.add_parser("apply", parents=[common], help="apply a unified diff inside a future (file or - for stdin)")
    s.add_argument("name")
    s.add_argument("patch")
    s.set_defaults(fn=cmd_apply)
    s = sub.add_parser("compare", parents=[common], help="compare futures side by side")
    s.add_argument("names", nargs="+")
    s.set_defaults(fn=cmd_compare)
    s = sub.add_parser("futures", parents=[common], help="list futures")
    s.set_defaults(fn=cmd_futures)
    s = sub.add_parser("patch", parents=[common], help="print a future's changes as a unified diff")
    s.add_argument("name")
    s.add_argument("-o", "--output")
    s.set_defaults(fn=cmd_patch)
    s = sub.add_parser("drop", parents=[common], help="delete futures (ChangeProbe's own copies only)")
    s.add_argument("names", nargs="*")
    s.add_argument("--all", action="store_true")
    s.set_defaults(fn=cmd_drop)
    s = sub.add_parser("doctor", parents=[common], help="environment check")
    s.set_defaults(fn=cmd_doctor)
    args = p.parse_args(argv)
    try:
        args.fn(args)
    except (impact_mod.TargetError, sandbox.FutureError, ValueError, OSError) as exc:
        print("changeprobe: error: %s" % exc, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
