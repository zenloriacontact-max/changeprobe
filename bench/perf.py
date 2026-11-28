#!/usr/bin/env python3
"""Performance and context-size benchmark on a synthetic TypeScript repository.

    python3 bench/perf.py [N_FILES ...]      (default: 500 2000 5000)

Measures cold and warm indexing, one impact query on a hub file, the size of ChangeProbe's report, and
the size of the source files a reader would otherwise open to answer the same question.
"""
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "changeprobe", "scripts"))
os.environ.setdefault("CHANGEPROBE_HOME", tempfile.mkdtemp(prefix="changeprobe-perf-home-"))
from changeprobe_lib import graph, impact, report  # noqa: E402


def generate(root, n, seed=7):
    """Layered DAG: file i imports up to 3 files from lower layers; every 10th file has a test."""
    rnd = random.Random(seed)
    layers = 8
    for i in range(n):
        layer = i * layers // n
        d = os.path.join(root, "src", "layer%d" % layer)
        os.makedirs(d, exist_ok=True)
        lines = []
        lower = [j for j in range(max(0, i - n // 2), i) if j * layers // n < layer]
        for j in sorted(set(rnd.sample(lower, min(3, len(lower))) if lower else [])):
            lines.append('import { f%d } from "../layer%d/m%d.ts";' % (j, j * layers // n, j))
        body = " + ".join("f%d()" % j for j in range(0)) or "1"
        lines.append("export function f%d(): number { return %s; }" % (i, body))
        lines += ["// filler line %d to give the file a realistic size" % k for k in range(30)]
        with open(os.path.join(d, "m%d.ts" % i), "w") as f:
            f.write("\n".join(lines) + "\n")
        if i % 10 == 0:
            os.makedirs(os.path.join(root, "test"), exist_ok=True)
            with open(os.path.join(root, "test", "m%d.test.ts" % i), "w") as f:
                f.write('import { f%d } from "../src/layer%d/m%d.ts";\n' % (i, layer, i))
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=b", "-c", "user.email=b@b", "-c", "commit.gpgsign=false", "add", "-A"],
                   cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=b", "-c", "user.email=b@b", "-c", "commit.gpgsign=false",
                    "commit", "-qm", "synthetic"], cwd=root, check=True)


def bench(n):
    root = tempfile.mkdtemp(prefix="changeprobe-perf-%d-" % n)
    try:
        generate(root, n)
        t0 = time.time()
        p = graph.Project.load(root)
        cold = time.time() - t0
        t0 = time.time()
        p = graph.Project.load(root)
        warm = time.time() - t0
        hub = max(p.rdeps, key=lambda k: len(p.rdeps[k]) if not k.startswith("test/") else 0)
        t0 = time.time()
        res = impact.analyze(p, [hub], history=None)
        q = time.time() - t0
        text = report.impact(res)
        affected = {d["file"] for d in res["direct"]} | {t["file"] for t in res["transitive"]}
        read_bytes = sum(os.path.getsize(os.path.join(root, f)) for f in affected)
        return {"files": n, "edges": len(p.edges), "cold_index_s": round(cold, 2), "warm_load_s": round(warm, 2),
                "impact_query_s": round(q, 3), "dependents": len(affected), "report_chars": len(text),
                "dependents_source_chars": read_bytes}
    finally:
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    sizes = [int(a) for a in sys.argv[1:]] or [500, 2000, 5000]
    rows = [bench(n) for n in sizes]
    print("| files | edges | cold index | warm load | impact query | dependents | report chars | dependents' source chars |")
    print("|---|---|---|---|---|---|---|---|")
    for r in rows:
        print("| {files} | {edges} | {cold_index_s}s | {warm_load_s}s | {impact_query_s}s | {dependents} | {report_chars} | {dependents_source_chars} |".format(**r))
    os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
    with open(os.path.join(HERE, "results", "perf.json"), "w") as f:
        json.dump({"python": sys.version.split()[0], "platform": sys.platform, "rows": rows}, f, indent=1)
