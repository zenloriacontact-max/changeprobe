#!/usr/bin/env python3
"""Accuracy benchmark: which tests really break when a file breaks?

For every non-test source file of each fixture, ground truth is measured independently of ChangeProbe:
the file is replaced by a stub that throws on load in a scratch copy, and every test file is run on
its own. Three predictors are then scored against that truth:

  grep      test files whose text mentions the file's name (what a quick manual search finds)
  static    `changeprobe impact --delete` -> "Tests that reach it" (no execution)
  probe     `changeprobe probe` (executed in a future)

    python3 bench/accuracy.py [--json results.json]
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "skills", "changeprobe", "scripts"))
os.environ.setdefault("CHANGEPROBE_HOME", tempfile.mkdtemp(prefix="changeprobe-bench-home-"))

import make_fixture  # noqa: E402
from changeprobe_lib import graph, impact, sandbox  # noqa: E402
from changeprobe_lib import checks as checks_mod  # noqa: E402

STUB = {".ts": 'throw new Error("bench: broken");\nexport {};\n', ".py": 'raise RuntimeError("bench: broken")\n'}


def run_one_test(fixture, cwd, test):
    if fixture == "acme-shop":
        cmd = ["node", "--test", test]
    else:
        cmd = [sys.executable, "-m", "unittest", os.path.splitext(test)[0].replace("/", ".")]
    p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120,
                       env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    return p.returncode == 0


def ground_truth(fixture, src_dir, target, tests):
    work = tempfile.mkdtemp(prefix="bench-gt-")
    try:
        tree = os.path.join(work, "t")
        shutil.copytree(src_dir, tree, ignore=shutil.ignore_patterns(".git"))
        ext = os.path.splitext(target)[1]
        with open(os.path.join(tree, target), "w") as f:
            f.write(STUB.get(ext, "broken\n"))
        return {t for t in tests if not run_one_test(fixture, tree, t)}
    finally:
        shutil.rmtree(work, ignore_errors=True)


def grep_predict(proj, target):
    stem = os.path.splitext(os.path.basename(target))[0]
    if stem == "__init__":
        stem = os.path.basename(os.path.dirname(target))
    hits = set()
    for t in proj.tests:
        with open(os.path.join(proj.root, t), encoding="utf-8") as f:
            if stem in f.read():
                hits.add(t)
    return hits


def score(rows, key):
    tp = sum(len(r[key] & r["truth"]) for r in rows)
    fp = sum(len(r[key] - r["truth"]) for r in rows)
    fn = sum(len(r["truth"] - r[key]) for r in rows)
    prec = tp / float(tp + fp) if tp + fp else 1.0
    rec = tp / float(tp + fn) if tp + fn else 1.0
    exact = sum(1 for r in rows if r[key] == r["truth"])
    return {"tp": tp, "fp": fp, "fn": fn, "precision": round(prec, 3), "recall": round(rec, 3),
            "exact_files": exact, "files": len(rows)}


def main():
    out_json = sys.argv[sys.argv.index("--json") + 1] if "--json" in sys.argv else None
    all_rows = []
    timing = {}
    for fixture in ("acme-shop", "inventory"):
        base = tempfile.mkdtemp(prefix="bench-fx-")
        src = make_fixture.build(fixture, os.path.join(base, fixture))
        proj = graph.Project.load(src, use_cache=False)
        checks = checks_mod.detect(src)
        if fixture == "acme-shop":
            checks = [{"name": "tests", "cmd": "node --test", "runner": "node-test"}]
        tests = [t for t in proj.tests if t.endswith((".test.ts", ".py")) and "/test_" in "/" + t
                 or t.endswith(".test.ts")]
        targets = [f for f in proj.files if f in proj.records and f not in proj.test_set
                   and not f.endswith("__init__.py")]
        m = sandbox.create(proj, name="bench")
        t_static = t_probe = 0.0
        for target in targets:
            truth = ground_truth(fixture, src, target, tests)
            t0 = time.time()
            res = impact.analyze(proj, [target], mode="delete", history=None)
            t_static += time.time() - t0
            static = {t["file"] for t in res["tests"]} & set(tests)
            t0 = time.time()
            path = os.path.join(m["tree"], target)
            with open(path, "w") as f:
                f.write(sandbox.probe_stub(target))
            cmp = sandbox.experiment(proj, m, checks, timeout=120)
            sandbox.restore(m, target)
            t_probe += time.time() - t0
            probe = checks_mod.failure_files([x["id"] for x in cmp["new_failures"]], proj.tests, proj.root) & set(tests)
            all_rows.append({"fixture": fixture, "target": target, "truth": truth, "grep": grep_predict(proj, target)
                             & set(tests), "static": static, "probe": probe})
        sandbox.drop(proj.root, "bench")
        timing[fixture] = {"targets": len(targets), "static_seconds_total": round(t_static, 3),
                           "probe_seconds_total": round(t_probe, 2)}
        shutil.rmtree(base, ignore_errors=True)
    summary = {k: score(all_rows, k) for k in ("grep", "static", "probe")}
    misses = [{"target": r["target"], "method": k, "missed": sorted(r["truth"] - r[k]),
               "extra": sorted(r[k] - r["truth"])}
              for r in all_rows for k in ("static", "probe") if r[k] != r["truth"]]
    print("# ChangeProbe accuracy benchmark (%d broken files, 2 fixtures)\n" % len(all_rows))
    print("| predictor | precision | recall | exact per file | false positives | missed |")
    print("|---|---|---|---|---|---|")
    for k, s in summary.items():
        print("| %s | %.2f | %.2f | %d/%d | %d | %d |" % (k, s["precision"], s["recall"], s["exact_files"],
                                                        s["files"], s["fp"], s["fn"]))
    print("\nTiming:", json.dumps(timing))
    if misses:
        print("\nDisagreements with ground truth:")
        for x in misses:
            print("- %(method)s %(target)s missed=%(missed)s extra=%(extra)s" % x)
    if out_json:
        os.makedirs(os.path.dirname(os.path.abspath(out_json)), exist_ok=True)
        with open(out_json, "w") as f:
            json.dump({"summary": summary, "timing": timing, "misses": misses,
                       "rows": [dict(r, truth=sorted(r["truth"]), grep=sorted(r["grep"]), static=sorted(r["static"]),
                                     probe=sorted(r["probe"])) for r in all_rows]}, f, indent=1)


if __name__ == "__main__":
    main()
