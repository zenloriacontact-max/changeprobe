"""Git history intelligence: co-change (temporal coupling) and churn, cached per HEAD."""
from __future__ import annotations

import collections
import json
import os
import time

from . import repo

MAX_COMMITS = 1500
BULK_COMMIT = 40  # commits touching more files than this are formatting/refactor noise


class History:
    def __init__(self, commits, skipped_bulk, head):
        self.commits = commits  # list of (timestamp, [files])
        self.skipped_bulk = skipped_bulk
        self.head = head
        self.by_file = collections.defaultdict(list)
        for i, (_, files) in enumerate(commits):
            for f in files:
                self.by_file[f].append(i)

    @classmethod
    def load(cls, root, cache_dir, max_commits=MAX_COMMITS):
        rc, head = repo.git(root, "rev-parse", "HEAD")
        if rc != 0:
            return None
        head = head.strip()
        path = os.path.join(cache_dir, "history-%s-%d.json" % (head[:16], max_commits))
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    d = json.load(f)
                return cls([tuple(c) for c in d["commits"]], d["skipped_bulk"], head)
            except (OSError, ValueError, KeyError):
                pass
        rc, out = repo.git(root, "log", "--no-merges", "-n", str(max_commits), "--format=%x1e%ct",
                           "--name-only", timeout=120)
        if rc != 0:
            return None
        commits, skipped = [], 0
        for block in out.split("\x1e"):
            lines = [l for l in block.split("\n") if l.strip()]
            if not lines:
                continue
            try:
                ts = int(lines[0])
            except ValueError:
                continue
            files = sorted(set(lines[1:]))
            if len(files) > BULK_COMMIT:
                skipped += 1
                continue
            commits.append((ts, files))
        # drop older cache files for this project (they are keyed by HEAD; one is enough)
        for old in os.listdir(cache_dir):
            if old.startswith("history-") and old != os.path.basename(path):
                try:
                    os.remove(os.path.join(cache_dir, old))
                except OSError:
                    pass
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"commits": commits, "skipped_bulk": skipped}, f, separators=(",", ":"))
        except OSError:
            pass
        return cls(commits, skipped, head)

    def churn(self, rel, days=90):
        idx = self.by_file.get(rel, [])
        if not idx:
            return {"commits": 0, "recent": 0, "last": None}
        cutoff = time.time() - days * 86400
        recent = sum(1 for i in idx if self.commits[i][0] >= cutoff)
        return {"commits": len(idx), "recent": recent, "last": self.commits[idx[0]][0]}

    def cochange(self, rel, min_together=2, min_ratio=0.3, limit=15):
        idx = self.by_file.get(rel, [])
        n = len(idx)
        if n < min_together:
            return []
        counter = collections.Counter()
        for i in idx:
            for f in self.commits[i][1]:
                if f != rel:
                    counter[f] += 1
        out = []
        for f, c in counter.items():
            ratio = c / float(n)
            if c >= min_together and ratio >= min_ratio:
                out.append({"file": f, "together": c, "of": n, "ratio": round(ratio, 2),
                            "partner_commits": len(self.by_file.get(f, []))})
        out.sort(key=lambda x: (-x["ratio"], -x["together"], x["file"]))
        return out[:limit]
