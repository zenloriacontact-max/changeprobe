"""Regression tests for the issues found by the independent pre-release audit (2026-11-28)."""
import os
import shutil
import tempfile
import unittest

import helpers
from changeprobe_lib import changes, checks, graph, impact, repo, sandbox


class AuditRegressionTest(unittest.TestCase):
    def test_detection_executes_nothing(self):  # audit #1 (critical)
        marker = os.path.join(tempfile.mkdtemp(), "pwned")
        d = helpers.make_repo({
            "conftest.py": "",
            "pytest.py": "open(%r, 'w').write('x')\n" % marker,
            "tests/test_a.py": "def test_a():\n    pass\n",
        })
        checks.detect(d)
        graph.Project.load(d, use_cache=False)
        self.assertFalse(os.path.exists(marker), "static commands must never run repository code")

    def test_crashed_run_is_not_an_improvement(self):  # audit #2
        base = [{"name": "t", "cmd": "x", "status": "fail", "rc": 1, "seconds": 1, "failures": ["a"], "tail": ""}]
        new = [{"name": "t", "cmd": "x", "status": "error", "rc": 4, "seconds": 1, "failures": [], "tail": ""}]
        cmp = checks.compare(base, new)
        self.assertEqual(cmp["status"], "broke")
        self.assertEqual(cmp["fixed"], [])

    def test_passing_run_has_no_failures(self):  # audit #13
        r = checks.run_check({"name": "t", "cmd": "echo 'ERROR db - retry'", "runner": None}, tempfile.mkdtemp())
        self.assertEqual((r["status"], r["failures"]), ("pass", []))

    def test_deleted_dotted_ts_and_python_modules_break_importers(self):  # audit #3, #4
        d = helpers.make_repo({
            "src/user.service.ts": "export const u = 1;\n",
            "src/app.ts": 'import { u } from "./user.service";\n',
            "inv/__init__.py": "",
            "inv/stock.py": "X = 1\n",
            "inv/api.py": "from inv.stock import X\n",
        })
        os.remove(os.path.join(d, "src/user.service.ts"))
        os.remove(os.path.join(d, "inv/stock.py"))
        p = graph.Project.load(d, use_cache=False)
        ch, base = changes.git_changes(d)
        res = changes.analyze(p, ch, base)
        self.assertEqual(sorted(b["file"] for b in res["breaks"]), ["inv/api.py", "src/app.ts"])

    def test_route_precision_uses_every_binding(self):  # audit #10
        d = helpers.make_repo({
            "src/db.ts": "export const pool = 1;\nexport function query() {}\n",
            "src/users.ts": 'import { query } from "./db.ts";\nexport function getProfile() { return query(); }\n',
            "src/server.ts": 'import { pool } from "./db.ts";\nimport { getProfile } from "./users.ts";\n'
                             'app.get("/api/users/:id", () => getProfile());\napp.get("/api/health", () => pool);\n',
            "web/profile.ts": 'fetch(`/api/users/${id}`);\n',
        })
        p = graph.Project.load(d, use_cache=False)
        res = impact.analyze(p, ["src/db.ts"])
        self.assertIn("web/profile.ts", {t["file"] for t in res["transitive"]})

    def test_tracked_ignored_file_is_in_the_future_base(self):  # audit #5
        d = helpers.make_repo({"config/local.json": "{}\n", "a.py": "A = 1\n"})
        with open(os.path.join(d, ".gitignore"), "w") as f:
            f.write("config/\n")
        helpers.git(d, "add", ".gitignore")
        helpers.git(d, "commit", "-qm", "ignore")
        p = graph.Project.load(d, use_cache=False)
        m = sandbox.create(p, name="ign")
        sandbox.edit(m, "config/local.json", "{}", '{"x": 1}')
        self.assertIn("config/local.json", sandbox.patch_text(m))
        sandbox.restore(m, "config/local.json")
        sandbox.drop(p.root, "ign")

    def test_secrets_never_copied_even_without_git(self):  # audit #7
        d = tempfile.mkdtemp()
        helpers.write_tree(d, {"app.py": "X = 1\n", ".env": "SECRET=1\n", "keys/id_rsa": "k\n"})
        outside = tempfile.mkdtemp()
        with open(os.path.join(outside, "credentials"), "w") as f:
            f.write("aws\n")
        os.symlink(os.path.join(outside, "credentials"), os.path.join(d, "notes.txt"))
        p = graph.Project.load(d, use_cache=False)
        m = sandbox.create(p, name="nogit")
        self.assertTrue(os.path.exists(os.path.join(m["tree"], "app.py")))
        for rel in (".env", "keys/id_rsa", "notes.txt"):
            self.assertFalse(os.path.exists(os.path.join(m["tree"], rel)), rel)
        sandbox.drop(p.root, "nogit")

    def test_broken_baseline_is_not_cached(self):  # audit #8
        d = helpers.make_repo({"a.py": "A = 1\n"})
        p = graph.Project.load(d, use_cache=False)
        m = sandbox.create(p, name="bl")
        bad = [{"name": "t", "cmd": "exit 3", "runner": None}]
        sandbox.baseline(p.root, m, bad, 30)
        self.assertFalse(os.path.exists(sandbox._baseline_cache(p.root, m, bad, 30)))
        sandbox.drop(p.root, "bl")

    def test_edit_keeps_crlf(self):  # audit #11
        d = helpers.make_repo({"a.txt": "x"})
        with open(os.path.join(d, "a.txt"), "wb") as f:
            f.write(b"one\r\ntwo\r\n")
        p = graph.Project.load(d, use_cache=False)
        m = sandbox.create(p, name="crlf")
        sandbox.edit(m, "a.txt", "two", "three")
        with open(os.path.join(m["tree"], "a.txt"), "rb") as f:
            self.assertEqual(f.read(), b"one\r\nthree\r\n")
        sandbox.drop(p.root, "crlf")

    def test_redaction_and_names(self):  # audit #14, #16
        for line in ("DB_PASSWORD=hunter22", "JWT_SECRET: abcdefgh", '"password": "hunter22"'):
            self.assertIn("[REDACTED]", repo.redact(line), line)
        with self.assertRaises(sandbox.FutureError):
            sandbox.load(tempfile.mkdtemp(), "../../tmp/x")


class SecondReviewRegressionTest(unittest.TestCase):
    def test_two_hop_route_chain(self):  # second review #3
        d = helpers.make_repo({
            "src/db.ts": "export const pool = 1;\nexport function query() {}\n",
            "src/users/repo.ts": 'import { query } from "../db.ts";\nexport function find() { return query(); }\n',
            "src/users/service.ts": 'import { find } from "./repo.ts";\nexport function getProfile() { return find(); }\n',
            "src/server.ts": 'import { pool } from "./db.ts";\nimport { getProfile } from "./users/service.ts";\n'
                             'app.get("/api/users/:id", () => getProfile());\napp.get("/api/health", () => pool);\n',
            "web/profile.ts": 'fetch(`/api/users/${id}`);\n',
        })
        res = impact.analyze(graph.Project.load(d, use_cache=False), ["src/db.ts"])
        self.assertIn("web/profile.ts", {t["file"] for t in res["transitive"]})
        self.assertEqual(sorted(f["label"] for f in res["features"]),
                         ["route GET /api/health", "route GET /api/users/:id"])

    def test_tracked_secretish_files_are_copied_and_code_is_parsed(self):  # second review #1
        d = helpers.make_repo({
            "src/config/secrets.ts": "export const keyName = 'X';\n",
            "src/app.ts": 'import { keyName } from "./config/secrets.ts";\n',
            ".env.test": "API=http://localhost\n",
            **({} if os.name == "nt" else {":odd name.py": "X = 1\n"}),
        })
        with open(os.path.join(d, ".env.local"), "w") as f:
            f.write("TOKEN=real\n")
        p = graph.Project.load(d, use_cache=False)
        self.assertIn("src/config/secrets.ts", {e["dst"] for e in p.deps["src/app.ts"]})
        m = sandbox.create(p, name="tracked")
        for rel in (".env.test", "src/config/secrets.ts") + (() if os.name == "nt" else (":odd name.py",)):
            self.assertTrue(os.path.exists(os.path.join(m["tree"], rel)), rel)
        self.assertFalse(os.path.exists(os.path.join(m["tree"], ".env.local")))
        self.assertEqual(m["not_copied"], [".env.local"])
        self.assertEqual(sandbox.patch_text(m), "")  # base commit holds exactly the copied files
        sandbox.drop(p.root, "tracked")

    def test_workspace_without_built_output_keeps_original_link(self):  # second review #2
        d = helpers.make_repo({
            ".gitignore": "node_modules/\ndist/\n",
            "packages/ui/package.json": '{"name": "@acme/ui", "main": "dist/index.js"}',
            "packages/ui/src/index.ts": "export const x = 1;\n",
            "packages/core/package.json": '{"name": "@acme/core", "main": "src/index.js"}',
            "packages/core/src/index.js": "module.exports = 1;\n",
        })
        os.makedirs(os.path.join(d, "packages/ui/dist"))
        with open(os.path.join(d, "packages/ui/dist/index.js"), "w") as f:
            f.write("module.exports = 1;\n")
        os.makedirs(os.path.join(d, "node_modules/@acme"))
        os.symlink(os.path.join(d, "packages/ui"), os.path.join(d, "node_modules/@acme/ui"))
        os.symlink(os.path.join(d, "packages/core"), os.path.join(d, "node_modules/@acme/core"))
        p = graph.Project.load(d, use_cache=False)
        m = sandbox.create(p, name="ws")
        real = lambda rel: os.path.realpath(os.path.join(m["tree"], rel))
        self.assertEqual(real("node_modules/@acme/ui"), os.path.realpath(os.path.join(d, "packages/ui")))
        self.assertEqual(real("node_modules/@acme/core"), os.path.realpath(os.path.join(m["tree"], "packages/core")))
        self.assertTrue(any("@acme" not in n and "packages/ui" in n for n in m["notes"]))
        sandbox.drop(p.root, "ws")


if __name__ == "__main__":
    unittest.main()
