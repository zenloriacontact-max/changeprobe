#!/usr/bin/env python3
"""Materialise a benchmark fixture as a git repository with a scripted, deterministic history.

    python3 bench/make_fixture.py acme-shop /tmp/acme-shop

The history encodes known hidden couplings (files that always change together without any import
link), so co-change detection can be scored against ground truth.
"""
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

HISTORY = {
    "acme-shop": [
        ("db: add index", ["src/db.ts", "migrations/001_init.sql"]),
        ("db: users email", ["src/db.ts", "migrations/001_init.sql"]),
        ("billing: tax update", ["src/billing/invoice.ts", "config/tax.json"]),
        ("db: perf", ["src/db.ts", "migrations/001_init.sql"]),
        ("billing: tax rounding", ["src/billing/invoice.ts", "config/tax.json"]),
        ("api: profile endpoint", ["src/server.ts", "web/profile.ts"]),
        ("billing: currency", ["src/billing/format.ts"]),
        ("billing: tax 2027", ["src/billing/invoice.ts", "config/tax.json"]),
        ("db: invoices table", ["src/db.ts", "migrations/001_init.sql"]),
        ("plugins: slack wording", ["src/plugins/slack.ts"]),
    ],
    "inventory": [
        ("models: qty", ["inventory/models.py", "migrations/0001_items.sql"]),
        ("models: name", ["inventory/models.py", "migrations/0001_items.sql"]),
        ("settings: db url", ["inventory/settings.py", "docker-compose.yml"]),
        ("models: sku index", ["inventory/models.py", "migrations/0001_items.sql"]),
        ("settings: page size", ["inventory/settings.py", "docker-compose.yml"]),
        ("api: item route", ["inventory/api.py", "client/sync.py"]),
    ],
}

COMMENT = {".ts": "//", ".js": "//", ".py": "#", ".sql": "--", ".yml": "#", ".yaml": "#", ".toml": "#"}


def git(dest, *args, date=None):
    env = dict(os.environ, GIT_AUTHOR_NAME="fixture", GIT_AUTHOR_EMAIL="fixture@example.com",
               GIT_COMMITTER_NAME="fixture", GIT_COMMITTER_EMAIL="fixture@example.com")
    if date:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = date
    subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "core.hooksPath=/dev/null",
                    "-c", "init.defaultBranch=main", "-C", dest, *args],
                   check=True, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def touch(path, n):
    ext = os.path.splitext(path)[1]
    if ext == ".json":
        with open(path) as f:
            data = json.load(f)
        data["rev"] = n
        with open(path, "w") as f:
            json.dump(data, f)
            f.write("\n")
        return
    with open(path, "a") as f:
        f.write("%s rev %d\n" % (COMMENT.get(ext, "#"), n))


def build(name, dest):
    src = os.path.join(HERE, "fixtures", name)
    if not os.path.isdir(src):
        raise SystemExit("unknown fixture %s (have: %s)" % (name, ", ".join(sorted(HISTORY))))
    if os.path.exists(dest) and os.listdir(dest):
        raise SystemExit("destination is not empty: %s" % dest)  # never delete anything
    os.makedirs(dest, exist_ok=True)
    for item in os.listdir(src):
        s, d = os.path.join(src, item), os.path.join(dest, item)
        shutil.copytree(s, d) if os.path.isdir(s) else shutil.copy2(s, d)
    git(dest, "init", "-q")
    git(dest, "add", "-A")
    git(dest, "commit", "-q", "-m", "initial import", date="2026-09-01T10:00:00")
    for i, (msg, files) in enumerate(HISTORY.get(name, []), 1):
        for f in files:
            touch(os.path.join(dest, f), i)
        git(dest, "add", "-A")
        git(dest, "commit", "-q", "-m", msg, date="2026-09-%02dT10:00:00" % (1 + i))
    return dest


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    print(build(sys.argv[1], os.path.abspath(sys.argv[2])))
