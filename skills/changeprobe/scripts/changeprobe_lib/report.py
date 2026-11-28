"""Compact Markdown rendering. Reports are read by Claude first, so every line must earn its tokens."""
from __future__ import annotations

import os
import re
import shlex

LEGEND = "Evidence: fact = read from the project · run = observed in an experiment · inferred = rule-based, may be wrong · unknown = invisible to static analysis"


def _cap(items, limit, full):
    if full or len(items) <= limit:
        return items, 0
    return items[:limit], len(items) - limit


def _risk(lines, risk):
    lines.append("**Risk: %s** (confidence: %s)" % (risk["level"].upper(), risk["confidence"]))
    for r in risk["rules"]:
        lines.append("- %s [%s] %s" % (r["id"], r["level"], r["why"]))


def tree_lines(start_files, transitive, limit=25, direct=()):
    """ASCII ripple tree from BFS chains (each chain: node -> ... -> start)."""
    children = {}
    for d in direct:
        children.setdefault(d["target"], [])
        if d["file"] not in children[d["target"]]:
            children[d["target"]].append(d["file"])
    for t in transitive:
        chain = list(reversed(t["path"]))
        for parent, child in zip(chain, chain[1:]):
            children.setdefault(parent, [])
            if child not in children[parent]:
                children[parent].append(child)
    out, count = [], [0]

    def walk(node, prefix):
        kids = sorted(children.get(node, []))
        for i, k in enumerate(kids):
            if count[0] >= limit:
                return
            last = i == len(kids) - 1
            out.append(prefix + ("└── " if last else "├── ") + k)
            count[0] += 1
            walk(k, prefix + ("    " if last else "│   "))

    for s in start_files:
        if s in children:
            out.append(s)
            walk(s, "")
    hidden = max(0, sum(len(v) for v in children.values()) - count[0])
    if hidden:
        out.append("… %d more (use --full)" % hidden)
    return out


def test_command(runner, files):
    strict = [f for f in files if re.search(r"(\.(test|spec)\.[cm]?[jt]sx?|(^|/)test_[^/]*\.py|_test\.py)$", f)]
    files = strict or files
    if not files:
        return None
    q = " ".join(shlex.quote(f) for f in files)
    if runner == "node-test":
        return "node --test %s" % q
    if runner == "vitest":
        return "npx vitest run %s" % q
    if runner == "jest":
        return "npx jest %s" % q
    if runner == "mocha":
        return "npx mocha %s" % q
    if runner == "pytest":
        return "python3 -m pytest %s" % q
    if runner == "unittest":
        mods = " ".join(shlex.quote(os.path.splitext(f)[0].replace("/", ".")) for f in files if f.endswith(".py"))
        return "python3 -m unittest %s" % mods if mods else None
    return None


def impact(res, runner=None, full=False, title=None):
    L = []
    what = ", ".join(res["targets"])
    L.append("# ChangeProbe · %s%s" % (title or what, " (delete)" if res["mode"] == "delete" else ""))
    _risk(L, res["risk"])
    for n in res.get("notes", []):
        L.append("- note: %s" % n)
    for p in res.get("packages", []):
        L.append("")
        L.append("## Package `%s` — used in %d file(s) [fact]" % (p["name"], len(p["used_in"])))
        imps, more = _cap(p["imports"], 15, full)
        for i in imps:
            L.append("- %s:%d imports %s" % (i["file"], i["line"], ", ".join(i["names"]) or i["spec"]))
        if more:
            L.append("- … %d more" % more)
        if p["surface"]:
            L.append("API surface used (calls on imported bindings): " +
                     ", ".join("%s ×%d" % (k, v) for k, v in p["surface"][:15]))
        if p["related_env"]:
            L.append("Related env vars: " + ", ".join(p["related_env"]))
    d = res["direct"]
    if d:
        L.append("")
        L.append("## Direct dependents (%d)" % len(d))
        items, more = _cap(d, 15, full)
        for x in items:
            extra = (" → %s" % x["breaks"]) if x.get("breaks") else ""
            L.append("- %s:%d — %s [%s]%s" % (x["file"], x["line"], x["why"], x["evidence"], extra))
            for u in x.get("uses", [])[:2]:
                L.append("  - L%d `%s`" % (u["line"], u["text"]))
        if more:
            L.append("- … %d more (use --full)" % more)
    elif res["files"]:
        L.append("")
        L.append("## Direct dependents: none found [fact for parsed languages]")
    if res["transitive"]:
        L.append("")
        L.append("## Ripple: %d more file(s) through dependents [inferred]" % len(res["transitive"]))
        L.append("```")
        L += tree_lines(res["files"], res["transitive"], limit=60 if full else 20, direct=res["direct"])
        L.append("```")
    if res["type_only"]:
        L.append("- type-only importers (affect type-check, not runtime): " +
                 ", ".join("%s:%d" % (t["file"], t["line"]) for t in res["type_only"][:8]))
    if res["http"]:
        L.append("")
        L.append("## HTTP links (no import between these files)")
        for h in res["http"][:12]:
            if h["direction"] == "called-by":
                L.append("- %s:%d %s [%s]" % (h["file"], h["line"], h["route"], h["evidence"]))
            else:
                L.append("- %s:%d calls route %s served by %s [%s]" % (h["file"], h["line"], h["route"],
                                                                       h["server"], h["evidence"]))
    L.append("")
    tests = res["tests"]
    if tests:
        L.append("## Tests that reach it (%d)" % len(tests))
        items, more = _cap(tests, 12, full)
        for t in items:
            L.append("- %s — %s [%s]" % (t["file"], t["how"], t["evidence"]))
        if more:
            L.append("- … %d more" % more)
        cmd = test_command(runner, [t["file"] for t in tests])
        if cmd:
            L.append("Run: `%s`" % cmd)
    else:
        L.append("## Tests that reach it: none found")
    if res["features"]:
        L.append("")
        L.append("## Features / entry points affected (%d)" % len(res["features"]))
        items, more = _cap(res["features"], 12, full)
        for f in items:
            L.append("- %s — %s [%s]" % (f["file"], f["label"], f["evidence"]))
        if more:
            L.append("- … %d more" % more)
    h = res["hidden"]
    hidden = []
    for c in h["cochange"][:8]:
        if c["linked"]:
            continue
        hidden.append("- co-change: %s changed with %s in %d/%d commits, no code link%s [fact]" % (
            c["file"], c["target"], c["together"], c["of"], "" if c["exists"] else " (file no longer exists)"))
    for e in h["env"]:
        bits = []
        if e["also_read_by"]:
            bits.append("also read by " + ", ".join("%s:%d" % (r["file"], r["line"]) for r in e["also_read_by"][:5]))
        if e["mentioned_in"]:
            bits.append("mentioned in " + ", ".join("%s:%d" % (r["file"], r["line"]) for r in e["mentioned_in"][:5]))
        if not e["read_here"] and not bits:
            continue
        here = ", ".join("%s:%d" % (r["file"], r["line"]) for r in e["read_here"][:4])
        hidden.append("- env `%s`%s%s [fact]" % (e["var"], (" read at " + here) if here else "",
                                                 ("; " + "; ".join(bits)) if bits else ""))
    ments = [m for m in h["mentions"] if m["where"] != "docs"] + [m for m in h["mentions"] if m["where"] == "docs"]
    items, more = _cap(ments, 10, full)
    for m in items:
        hidden.append("- mentioned in %s %s:%d `%s` [%s]" % (m["where"], m["file"], m["line"], m["text"][:90],
                                                           m["evidence"]))
    if more:
        hidden.append("- … %d more mentions" % more)
    if hidden:
        L.append("")
        L.append("## Hidden dependencies")
        L += hidden
    if res.get("history"):
        hs = ["%s: %d commits (%d in 90 days)" % (f, v["commits"], v["recent"]) for f, v in res["history"].items()
              if v["commits"]]
        if hs:
            L.append("History: " + "; ".join(hs[:4]))
    if res["unknowns"]:
        L.append("")
        L.append("## Unknowns")
        for u in res["unknowns"]:
            L.append("- %s" % u)
        for z in h["dynamic_zones"][:5]:
            L.append("  - %s:%d `%s` [unknown]" % (z["file"], z["line"], z["expr"]))
    L.append("")
    L.append(LEGEND)
    return "\n".join(L)


def changes(res, runner=None, full=False, title="working tree vs HEAD"):
    L = ["# ChangeProbe · changes (%s)" % title]
    _risk(L, res["risk"])
    ch = res["changes"]
    L.append("")
    L.append("## Changed (%d)" % len(ch))
    items, more = _cap(ch, 25, full)
    for c in items:
        L.append("- %s %s%s" % (c["status"], c["path"], (" (from %s)" % c["old"]) if c["old"] else ""))
    if more:
        L.append("- … %d more" % more)
    if res["breaks"]:
        L.append("")
        L.append("## Breaks (%d)" % len(res["breaks"]))
        for b in res["breaks"][:20]:
            L.append("- %s:%d — %s [%s]" % (b["file"], b["line"], b["why"], b["evidence"]))
    if res["contracts"]:
        L.append("")
        L.append("## Contract changes")
        for p, d in sorted(res["contracts"].items()):
            parts = []
            for k, label in (("exports_removed", "removed exports"), ("exports_added", "new exports"),
                             ("routes_removed", "removed routes"), ("routes_added", "new routes"),
                             ("env_removed", "env no longer read"), ("env_added", "new env vars")):
                if d[k]:
                    vals = [" ".join(v) if isinstance(v, (list, tuple)) else v for v in d[k]]
                    parts.append("%s: %s" % (label, ", ".join(vals[:8])))
            L.append("- %s — %s [fact]" % (p, "; ".join(parts)))
    if res["new_env"]:
        for n in res["new_env"]:
            doc = ("documented in " + ", ".join("%s:%d" % (m["file"], m["line"]) for m in n["documented_in"])) \
                if n["documented_in"] else "NOT documented in any config or .env example"
            L.append("- new env var `%s` read in %s — %s [fact]" % (n["var"], n["file"], doc))
    if res["forgotten"]:
        L.append("")
        L.append("## Usually changed together, not in this change")
        for f in res["forgotten"][:10]:
            L.append("- %s — with %s in %d/%d commits [fact]" % (f["file"], f["changed"], f["together"], f["of"]))
    imp = res.get("impact")
    if imp:
        body = impact(imp, runner=runner, full=full, title="ripple of the changed files")
        L.append("")
        L += [l for l in body.split("\n")[1:] if l != LEGEND and not l.startswith("**Risk") and
              not l.startswith("- R") and not l.startswith("- note")]
    L.append(LEGEND)
    return "\n".join(L)


def experiment(cmp, title, static=None, full=False):
    L = ["# ChangeProbe · experiment: %s" % title]
    status = {"broke": "BROKE — new failures caused by the change", "clean": "CLEAN — no new failures",
              "improved": "IMPROVED — fewer failures than baseline",
              "inconclusive": "INCONCLUSIVE — see notes"}[cmp["status"]]
    L.append("**Result: %s** [run]" % status)
    iso = cmp["isolation"]
    L.append("Isolation: original project %s during the experiment (%d files fingerprinted)" % (
        "UNCHANGED" if iso["original_unchanged"] else "CHANGED (something else modified it — results may mix)",
        iso["files_fingerprinted"]))
    if iso.get("shared_deps"):
        L.append("Shared dependency folders (%s): %s" % (", ".join(iso["shared_deps"]),
                 "unchanged" if iso.get("deps_unchanged") else "CHANGED during the experiment — a check installed"
                 " or removed packages in your original folder"))
    if cmp.get("env_withheld"):
        L.append("Env withheld from the experiment (secrets/DB URLs, use --keep-env to pass): %s" %
                 ", ".join(cmp["env_withheld"][:12]))
    if cmp.get("baseline_cached"):
        L.append("Baseline: reused from cache (same content, same checks)")
    if cmp.get("reproduced"):
        r = cmp["reproduced"]
        L.append("Repeat: %d runs, %d stable new failure(s), %d flaky" % (r["runs"], r["stable"], r["flaky"]))
    L.append("")
    L.append("## Checks")
    for c in cmp["checks"]:
        L.append("- %s `%s`: %s → %s (%.1fs)%s" % (c["name"], c["cmd"], c["before"], c["after"], c["seconds"],
                                                  (" — " + c["note"]) if c.get("note") else ""))
        new, more = _cap(c.get("new", []), 15, full)
        for n in new:
            L.append("  - NEW FAIL %s [run]" % n)
        if more:
            L.append("  - … %d more" % more)
        if c.get("fixed"):
            L.append("  - fixed: %s" % ", ".join(c["fixed"][:6]))
        if c.get("still_failing"):
            L.append("  - already failing before (not caused by this change): %d" % len(c["still_failing"]))
    if static:
        L.append("")
        L.append("## Prediction vs experiment")
        L.append("- predicted and confirmed: %s" % (", ".join(static["confirmed"]) or "none"))
        if static["surprises"]:
            L.append("- failed but NOT predicted by static analysis (hidden/dynamic dependency): %s [run]" %
                     ", ".join(static["surprises"]))
        if static["not_failed"]:
            L.append("- predicted to be affected, still passing: %s (not exercised, mocked, or genuinely safe)" %
                     ", ".join(static["not_failed"][:10]))
    tails = [c for c in cmp["checks"] if c.get("tail") and (c.get("new") or c["after"] != "pass")]
    if tails and (full or cmp["status"] in ("broke", "inconclusive")):
        c = tails[0]
        L.append("")
        L.append("## Output excerpt (%s, redacted)" % c["name"])
        L.append("```")
        L += c["tail"].strip().splitlines()[-25:]
        L.append("```")
    L.append("")
    L.append(LEGEND)
    return "\n".join(L)


def probe(results, full=False):
    L = ["# ChangeProbe · break probe"]
    L.append("Each file was broken in an isolated copy, then your checks ran. Failing tests are real runtime "
             "dependents [run]; static predictions are shown for comparison.")
    for r in results:
        L.append("")
        L.append("## %s (%s) — %s" % (r["file"], r["mode"], r["status"].upper()))
        if r.get("error"):
            L.append("- error: %s" % r["error"])
            continue
        L.append("- runtime dependents (tests that failed): %s [run]" % (", ".join(r["failed_tests"]) or "none"))
        if r["other_failures"]:
            L.append("- other new failures: %s [run]" % ", ".join(r["other_failures"][:8]))
        L.append("- static prediction: %s" % (", ".join(r["predicted"]) or "none"))
        if r["surprises"]:
            L.append("- HIDDEN: failed at runtime but invisible to static analysis: %s" % ", ".join(r["surprises"]))
        if r["not_failed"]:
            L.append("- predicted but still passing: %s (unexercised, mocked, or type-only)" %
                     ", ".join(r["not_failed"][:8]))
        if not r["failed_tests"] and not r["other_failures"]:
            L.append("- nothing failed: either nothing depends on it at runtime, or your tests do not cover it")
    L.append("")
    L.append("Isolation: original project %s." % ("UNCHANGED" if all(r.get("original_unchanged", True)
                                                                    for r in results) else "CHANGED"))
    return "\n".join(L)


def compare_table(rows):
    L = ["# ChangeProbe · comparing futures", ""]
    L.append("| future | files changed | +/- lines | breaks | ripple files | tests reached | new deps | experiment | risk |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        L.append("| %s | %d | +%d/-%d | %d | %d | %d | %s | %s | %s |" % (
            r["name"], r["changed"], r["added"], r["removed"], r["breaks"], r["ripple"], r["tests"],
            ", ".join(r["new_deps"]) or "—", r["experiment"], r["risk"]))
    L.append("")
    L.append("experiment = result of the last `verify` (— if never run). Lower ripple and zero breaks are better;"
             " the table measures blast radius, not design quality.")
    return "\n".join(L)
