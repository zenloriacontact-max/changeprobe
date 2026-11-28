import os
import subprocess
import unittest

import helpers
from changeprobe_lib import changes, checks, graph, repo, sandbox
from changeprobe_lib.cli import main
from changeprobe_lib.history import History


def snapshot_git(d):
    out = subprocess.check_output(["git", "-C", d, "status", "--porcelain", "-uall"]).decode()
    refs = subprocess.check_output(["git", "-C", d, "for-each-ref"]).decode()
    stash = subprocess.run(["git", "-C", d, "stash", "list"], stdout=subprocess.PIPE).stdout.decode()
    wt = subprocess.check_output(["git", "-C", d, "worktree", "list", "--porcelain"]).decode()
    return out, refs, stash, wt


class ChangesTest(unittest.TestCase):
    def setUp(self):
        self.d = helpers.make_repo({
            "src/lib.ts": "export function keep() {}\nexport function gone() {}\n",
            "src/use.ts": 'import { gone } from "./lib.ts";\nimport { x } from "./old.ts";\n',
            "src/old.ts": "export const x = 1;\n",
            "server.py": '@app.get("/items")\ndef items(): ...\n',
            "client.py": 'requests.get("/items")\n',
            ".env.example": "KNOWN=\n",
        })

    def test_removed_export_deleted_file_removed_route_new_env(self):
        helpers.write_tree(self.d, {
            "src/lib.ts": "export function keep() {}\nconst k = process.env.NEW_SECRET_NAME;\n",
            "server.py": "def items(): ...\n",
        })
        os.remove(os.path.join(self.d, "src/old.ts"))
        p = graph.Project.load(self.d, use_cache=False)
        ch, base = changes.git_changes(self.d)
        res = changes.analyze(p, ch, base)
        whys = " | ".join(b["why"] for b in res["breaks"])
        self.assertIn("`gone`", whys)
        self.assertIn("./old.ts", whys)
        self.assertIn("route GET /items removed", whys)
        self.assertEqual([n["var"] for n in res["new_env"]], ["NEW_SECRET_NAME"])
        ids = [r["id"] for r in res["risk"]["rules"]]
        self.assertEqual(res["risk"]["level"], "high")
        self.assertIn("C1", ids)
        self.assertIn("C3", ids)

    def test_forgotten_cochange(self):
        for i in range(3):
            helpers.write_tree(self.d, {"src/old.ts": "export const x = %d;\n" % i, ".env.example": "KNOWN=%d\n" % i})
            helpers.git(self.d, "commit", "-qam", "pair %d" % i)
        helpers.write_tree(self.d, {"src/old.ts": "export const x = 9;\n"})
        p = graph.Project.load(self.d, use_cache=False)
        h = History.load(p.root, p.cache_dir)
        ch, base = changes.git_changes(self.d)
        res = changes.analyze(p, ch, base, history=h)
        self.assertEqual([f["file"] for f in res["forgotten"]], [".env.example"])


class SandboxTest(unittest.TestCase):
    def setUp(self):
        self.d = helpers.make_repo({
            "pkg/__init__.py": "",
            "pkg/core.py": "def answer():\n    return 42\n",
            "pkg/plugins.py": "import importlib\ndef load(n):\n    return importlib.import_module(n)\n",
            "pkg/hidden.py": "VALUE = 7\n",
            "tests/__init__.py": "",
            "tests/test_core.py": "import unittest\nfrom pkg.core import answer\n"
                                  "class T(unittest.TestCase):\n    def test_a(self):\n        self.assertEqual(answer(), 42)\n",
            "tests/test_loader.py": "import unittest\nfrom pkg.plugins import load\n"
                                    "class H(unittest.TestCase):\n    def test_h(self):\n"
                                    "        self.assertEqual(load('pkg.' + 'hidden').VALUE, 7)\n",
            ".gitignore": ".env\nnode_modules/\n",
        })
        with open(os.path.join(self.d, ".env"), "w") as f:
            f.write("SECRET=do-not-copy\n")
        with open(os.path.join(self.d, "untracked_note.py"), "w") as f:
            f.write("X = 1\n")
        self.p = graph.Project.load(self.d, use_cache=False)
        self.checks = checks.detect(self.d)

    def test_fork_is_isolated(self):
        before = snapshot_git(self.d)
        fp = repo.fingerprint(self.d, repo.list_files(self.d, True))
        m = sandbox.create(self.p, name="iso")
        tree = m["tree"]
        self.assertFalse(os.path.exists(os.path.join(tree, ".env")), "ignored secrets must not be copied")
        self.assertTrue(os.path.exists(os.path.join(tree, "untracked_note.py")), "untracked work is copied")
        self.assertTrue(os.path.isdir(os.path.join(tree, ".git")))
        self.assertFalse(os.path.realpath(tree).startswith(os.path.realpath(self.d)))
        with open(os.path.join(tree, "pkg", "core.py"), "w") as f:
            f.write("def answer():\n    return 41\n")
        cmp = sandbox.experiment(self.p, m, self.checks, timeout=120)
        self.assertEqual(cmp["status"], "broke")
        self.assertTrue(cmp["isolation"]["original_unchanged"])
        self.assertEqual(snapshot_git(self.d), before)
        self.assertEqual(repo.fingerprint(self.d, repo.list_files(self.d, True)), fp)
        with open(os.path.join(self.d, "pkg", "core.py")) as f:
            self.assertIn("42", f.read())
        patch = sandbox.patch_text(m)
        self.assertIn("-    return 42", patch)
        sandbox.drop(self.p.root, "iso")
        self.assertFalse(os.path.exists(m["dir"]))

    def test_edit_write_apply_stay_inside_future(self):
        os.makedirs(os.path.join(self.d, "node_modules", "pkg"), exist_ok=True)
        with open(os.path.join(self.d, "node_modules", "pkg", "index.js"), "w") as f:
            f.write("module.exports = 1;\n")
        m = sandbox.create(self.p, name="edits")
        self.assertIn("node_modules", m["linked_deps"])
        self.assertFalse(os.path.islink(os.path.join(m["tree"], "node_modules")), "node_modules is mirrored")
        sandbox.edit(m, "pkg/core.py", "return 42", "return 43")
        with open(os.path.join(m["tree"], "pkg", "core.py")) as f:
            self.assertIn("43", f.read())
        with self.assertRaises(sandbox.FutureError):
            sandbox.edit(m, "pkg/core.py", "not there", "x")
        for bad in ("../../escape.py", ".git/config", ".GIT/config", "node_modules/pkg/index.js"):
            with self.assertRaises(sandbox.FutureError, msg=bad):
                sandbox.write(m, bad, "x")
        sandbox.write(m, "node_modules/.vite/cache.json", "{}")  # tool caches land in the copy
        self.assertFalse(os.path.exists(os.path.join(self.d, "node_modules", ".vite")))
        with open(os.path.join(self.d, "node_modules", "pkg", "index.js")) as f:
            self.assertEqual(f.read(), "module.exports = 1;\n")
        sandbox.write(m, "pkg/new.py", "Y = 2\n")
        sandbox.apply_patch(m, "--- a/pkg/hidden.py\n+++ b/pkg/hidden.py\n@@ -1 +1 @@\n-VALUE = 7\n+VALUE = 8\n")
        with open(os.path.join(m["tree"], "pkg", "hidden.py")) as f:
            self.assertEqual(f.read(), "VALUE = 8\n")
        with open(os.path.join(self.d, "pkg", "hidden.py")) as f:
            self.assertEqual(f.read(), "VALUE = 7\n")
        sandbox.drop(self.p.root, "edits")

    def test_drop_refuses_outside_paths(self):
        with self.assertRaises(sandbox.FutureError):
            sandbox.drop(self.p.root, "../../..")
        with self.assertRaises(sandbox.FutureError):
            sandbox.create(self.p, name="../escape")

    def test_probe_result_content(self):
        import io
        import json
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            main(["probe", "pkg/hidden.py", "pkg/core.py", "-C", self.d, "--json"])
        res = {r["file"]: r for r in json.loads(buf.getvalue())}
        self.assertEqual(res["pkg/hidden.py"]["failed_tests"], ["tests/test_loader.py"])
        self.assertEqual(res["pkg/hidden.py"]["surprises"], ["tests/test_loader.py"])  # invisible statically
        self.assertEqual(res["pkg/core.py"]["failed_tests"], ["tests/test_core.py"])
        self.assertEqual(res["pkg/core.py"]["surprises"], [])
        self.assertEqual(sandbox.listing(self.p.root), [], "probe futures are cleaned up")


class ChecksParsingTest(unittest.TestCase):
    def test_failure_patterns(self):
        sample = "\n".join([
            "FAILED tests/test_a.py::test_x - AssertionError: boom",
            "ERROR tests/test_b.py",
            "FAIL: test_low (tests.test_stock.StockTest)",
            "FAIL: test_low (tests.test_stock.StockTest.test_low)",
            " FAIL  src/a.test.ts",
            "  ● Users › creates a user",
            "not ok 3 - handles empty input",
            "✖ profile page loads (1.2ms)",
            "--- FAIL: TestParse (0.00s)",
            "test parser::tests::empty ... FAILED",
            "src/x.ts(3,7): error TS2304: Cannot find name 'y'.",
            "FAILED (errors=1)",
            "✖ failing tests:",
        ])
        ids = checks.parse_failures(sample)
        for want in ("tests/test_a.py::test_x", "tests/test_b.py", "tests.test_stock.StockTest.test_low",
                     "src/a.test.ts", "Users › creates a user", "handles empty input", "profile page loads",
                     "TestParse", "parser::tests::empty", "src/x.ts: TS2304 Cannot find name 'y'."):
            self.assertIn(want, ids)
        self.assertNotIn("(errors=1)", ids)
        self.assertNotIn("failing tests:", ids)

    def test_compare(self):
        base = [{"name": "t", "cmd": "x", "status": "fail", "rc": 1, "seconds": 1, "failures": ["a", "b"], "tail": ""}]
        new = [{"name": "t", "cmd": "x", "status": "fail", "rc": 1, "seconds": 1, "failures": ["b", "c"], "tail": ""}]
        cmp = checks.compare(base, new)
        self.assertEqual(cmp["status"], "broke")
        self.assertEqual([f["id"] for f in cmp["new_failures"]], ["c"])
        self.assertEqual([f["id"] for f in cmp["fixed"]], ["a"])
        broken_base = [dict(base[0], status="error", failures=[])]
        self.assertEqual(checks.compare(broken_base, new)["status"], "inconclusive")

    def test_redaction(self):
        token = "sk_" + "live_" + "a" * 24
        self.assertNotIn(token, repo.redact("key=%s" % token))
        self.assertIn("[REDACTED]", repo.redact("postgres://user:hunter2@db/x"))
        self.assertTrue(repo.is_sensitive(".env.production"))
        self.assertFalse(repo.is_sensitive(".env.example"))
        self.assertTrue(repo.is_sensitive("deploy/id_rsa"))


@unittest.skipUnless(helpers.node_strips_types(), "needs Node >= 22.18 (TypeScript type stripping)")
class TsExperimentTest(unittest.TestCase):
    def test_ts_probe_reveals_dynamic_plugin(self):
        import io
        import json
        from contextlib import redirect_stdout
        d = helpers.fixture("acme-shop")
        buf = io.StringIO()
        with redirect_stdout(buf):
            main(["probe", "src/plugins/slack.ts", "-C", d, "--json"])
        r = json.loads(buf.getvalue())[0]
        self.assertEqual(r["failed_tests"], ["test/plugins.test.ts"])
        self.assertEqual(r["surprises"], ["test/plugins.test.ts"])


if __name__ == "__main__":
    unittest.main()
