import os
import unittest

import helpers
from changeprobe_lib import graph, impact
from changeprobe_lib.history import History


def load(d):
    return graph.Project.load(d, use_cache=False)


class ResolutionTest(unittest.TestCase):
    def test_js_resolution(self):
        d = helpers.make_repo({
            "package.json": '{"name": "root", "workspaces": ["packages/*"]}',
            "tsconfig.json": '{ // comment\n "compilerOptions": {"baseUrl": ".", "paths": {"@/*": ["src/*"]},},}',
            "src/a.ts": 'import { b } from "./b.js";\nimport c from "@/c";\nimport d from "./dir";\n'
                        'import u from "@acme/ui/button";\nimport fs from "node:fs";\nimport r from "react";\n',
            "src/b.ts": "export const b = 1;",
            "src/c.tsx": "export default 1;",
            "src/dir/index.ts": "export default 1;",
            "packages/ui/package.json": '{"name": "@acme/ui", "main": "dist/index.js"}',
            "packages/ui/src/button.tsx": "export default 1;",
        })
        p = load(d)
        dst = {e["dst"] for e in p.deps["src/a.ts"]}
        self.assertEqual(dst, {"src/b.ts", "src/c.tsx", "src/dir/index.ts", "packages/ui/src/button.tsx"})
        self.assertIn("react", p.pkg_edges)
        self.assertNotIn("fs", p.pkg_edges)

    def test_python_resolution_and_pkginit(self):
        d = helpers.make_repo({
            "app/__init__.py": "",
            "app/core/__init__.py": "",
            "app/core/models.py": "class M: pass",
            "app/core/util.py": "",
            "app/views.py": "from .core import models\nfrom app.core.util import x\nimport requests\nimport json\n",
        })
        p = load(d)
        edges = {(e["dst"], e["kind"]) for e in p.deps["app/views.py"]}
        self.assertIn(("app/core/models.py", "static"), edges)
        self.assertIn(("app/core/util.py", "static"), edges)
        self.assertIn(("app/core/__init__.py", "pkginit"), edges)
        self.assertIn("requests", p.pkg_edges)
        self.assertNotIn("json", p.pkg_edges)

    def test_route_matching(self):
        n = graph.normalize_route
        self.assertEqual(graph.route_match(n("/api/users/42"), n("/api/users/:id")), "exact")
        self.assertEqual(graph.route_match(n("*/items/*"), n("/items/<sku>")), "exact")
        self.assertEqual(graph.route_match(n("/api/v1/orders"), n("/orders")), "suffix")
        self.assertIsNone(graph.route_match(n("/api/users"), n("/api/orders")))
        self.assertIsNone(graph.route_match(n("/x"), n("/:id")))  # no literal agreement
        self.assertEqual(graph.route_match(n("/blog/a/b"), n("/blog/[...slug]")), "exact")


class FixtureImpactTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ts = helpers.fixture("acme-shop")
        cls.py = helpers.fixture("inventory")
        cls.tsp = load(cls.ts)
        cls.pyp = load(cls.py)
        cls.tsh = History.load(cls.tsp.root, cls.tsp.cache_dir)
        cls.pyh = History.load(cls.pyp.root, cls.pyp.cache_dir)

    def run_ts(self, targets, mode="change"):
        return impact.analyze(self.tsp, targets, mode=mode, history=self.tsh)

    def test_delete_format_breaks_importers(self):
        r = self.run_ts(["src/billing/format.ts"], "delete")
        direct = {d["file"] for d in r["direct"]}
        self.assertEqual(direct, {"src/billing/invoice.ts", "web/invoices.ts", "test/format.test.ts"})
        self.assertTrue(all(d.get("breaks") for d in r["direct"]))
        self.assertEqual(r["risk"]["level"], "high")
        tests = {t["file"] for t in r["tests"]}
        self.assertTrue({"test/format.test.ts", "test/billing.test.ts", "test/web.test.ts"} <= tests)

    def test_db_hidden_cochange_with_migration(self):
        r = self.run_ts(["src/db.ts"])
        cc = [c for c in r["hidden"]["cochange"] if not c["linked"]]
        self.assertEqual([c["file"] for c in cc], ["migrations/001_init.sql"])
        self.assertEqual((cc[0]["together"], cc[0]["of"]), (5, 5))
        self.assertIn("R6", [x["id"] for x in r["risk"]["rules"]])

    def test_route_precision(self):
        r = self.run_ts(["src/billing/invoice.ts"])
        files = {t["file"] for t in r["transitive"]}
        self.assertIn("web/invoices.ts", files)
        self.assertNotIn("web/profile.ts", files)  # calls /api/users, whose handler does not use invoices
        self.assertEqual([f["label"] for f in r["features"]], ["route GET /api/invoices"])

    def test_env_shared_and_documented(self):
        r = self.run_ts(["src/billing/invoice.ts"])
        env = {e["var"]: e for e in r["hidden"]["env"]}
        self.assertEqual([x["file"] for x in env["INVOICE_PREFIX"]["also_read_by"]], ["scripts/cleanup.ts"])
        self.assertEqual({m["file"] for m in env["INVOICE_PREFIX"]["mentioned_in"]},
                         {".env.example", "docker-compose.yml"})

    def test_config_mention_and_http_consumers(self):
        r = self.run_ts(["src/server.ts"])
        self.assertIn("Dockerfile", {m["file"] for m in r["hidden"]["mentions"]})
        self.assertEqual({h["file"] for h in r["http"]}, {"web/profile.ts", "web/invoices.ts"})

    def test_no_risk_leaf(self):
        r = self.run_ts(["src/legacy/unused.ts"], "delete")
        self.assertEqual(r["direct"] + r["transitive"], [])
        self.assertEqual(r["risk"]["level"], "low")

    def test_dynamic_import_is_reported_unknown(self):
        r = self.run_ts(["src/plugins/slack.ts"], "delete")
        self.assertEqual(r["direct"], [])
        self.assertTrue(any("dynamic import" in u for u in r["unknowns"]))
        self.assertEqual(r["risk"]["confidence"], "limited")

    def test_symbol_narrowing(self):
        r = self.run_ts(["src/db.ts#query"])
        self.assertTrue(all(d.get("uses") for d in r["direct"]))
        r2 = self.run_ts(["src/db.ts#dbName"])
        self.assertEqual(r2["direct"], [])

    def test_python_fixture(self):
        r = impact.analyze(self.pyp, ["inventory/models.py"], history=self.pyh)
        self.assertEqual([c["file"] for c in r["hidden"]["cochange"] if not c["linked"]],
                         ["migrations/0001_items.sql"])
        self.assertIn("client/sync.py", {t["file"] for t in r["transitive"]})  # via HTTP route match
        r = impact.analyze(self.pyp, ["inventory/plugins/csv_export.py"], mode="delete", history=self.pyh)
        self.assertEqual([(d["file"], d["kind"]) for d in r["direct"]],
                         [("inventory/plugins/__init__.py", "dynamic-pattern")])
        self.assertIn("tests/test_plugins.py", {t["file"] for t in r["tests"]})
        r = impact.analyze(self.pyp, ["env:INVENTORY_DB"], history=self.pyh)
        self.assertEqual(r["files"], ["inventory/settings.py"])
        self.assertIn("docker-compose.yml", {m["file"] for m in r["hidden"]["env"][0]["mentioned_in"]})

    def test_target_errors(self):
        with self.assertRaises(impact.TargetError) as cm:
            impact.analyze(self.tsp, ["src/billing/formatt.ts"])
        self.assertIn("did you mean", str(cm.exception))

    def test_index_cache_reuse(self):
        p1 = graph.Project.load(self.ts)
        p2 = graph.Project.load(self.ts)
        self.assertEqual(p2.stats["parsed"], 0)
        self.assertEqual(p2.stats["reused"], p1.stats["code_files"])
        path = os.path.join(self.ts, "src", "legacy", "unused.ts")
        with open(path, "a") as f:
            f.write("\nexport const extra = 1;\n")
        p3 = graph.Project.load(self.ts)
        self.assertEqual(p3.stats["parsed"], 1)
        self.assertIn("extra", p3.records["src/legacy/unused.ts"]["exports"])


if __name__ == "__main__":
    unittest.main()
