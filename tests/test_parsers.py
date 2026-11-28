import unittest

import helpers  # noqa: F401  (sets paths and CHANGEPROBE_HOME)
from changeprobe_lib import lang_js, lang_py


class JsParserTest(unittest.TestCase):
    def test_imports_and_kinds(self):
        src = '''
import React, { useState as useS, type Props } from "react";
import type { Config } from './config';
import { type A, type B } from "./types";
import "./side-effect.css";
export { helper } from "./helper.js";
export * from "./all";
const x = require('./cjs');
const lazy = () => import("./lazy.ts");
const plugin = await import(`./plugins/${name}.ts`);
const unknown = await import(someVar);
jest.mock("./mocked");
const w = new URL("./worker.ts", import.meta.url);
// import { ghost } from "./commented-out";
/* import "./also-commented" */
const s = "import fake from './in-a-string'";
'''
        rec = lang_js.parse(src)
        by = {(i["spec"], i["kind"]) for i in rec["imports"]}
        self.assertIn(("react", "static"), by)
        self.assertIn(("./config", "type"), by)
        self.assertIn(("./types", "type"), by)
        self.assertIn(("./side-effect.css", "static"), by)
        self.assertIn(("./helper.js", "reexport"), by)
        self.assertIn(("./all", "reexport"), by)
        self.assertIn(("./cjs", "require"), by)
        self.assertIn(("./lazy.ts", "dynamic"), by)
        self.assertIn(("./plugins/*.ts", "dynamic-pattern"), by)
        self.assertIn(("./mocked", "mock"), by)
        self.assertIn(("./worker.ts", "asset"), by)
        specs = {i["spec"] for i in rec["imports"]}
        self.assertNotIn("./commented-out", specs)
        self.assertNotIn("./also-commented", specs)
        self.assertEqual(len(rec["dyn"]), 1)
        react = next(i for i in rec["imports"] if i["spec"] == "react")
        self.assertIn(("default", "React"), [tuple(n) for n in react["names"]])
        self.assertIn(("useState", "useS"), [tuple(n) for n in react["names"]])

    def test_exports_env_routes_calls(self):
        src = '''
export async function getUser() {}
export default class Thing {}
export const LIMIT = 3, other = 4;
const a = 1, b = 2;
export { a, b as bee };
module.exports.legacy = 1;
const { API_URL, DEBUG: debugFlag } = process.env;
const key = process.env.STRIPE_KEY || process.env["OTHER"];
const v = import.meta.env.VITE_MODE;
app.get("/api/users/:id", handler);
router.post('/orders', create);
app.use("/v1", router);
fetch(`/api/users/${id}`);
axios.delete("/api/orders/" + id);
api.get("/health");
cache.get("/not-a-route-receiver");
'''
        rec = lang_js.parse(src)
        for name in ("getUser", "default", "LIMIT", "a", "bee", "legacy"):
            self.assertIn(name, rec["exports"])
        env = {e[0] for e in rec["env"]}
        self.assertEqual(env, {"API_URL", "DEBUG", "STRIPE_KEY", "OTHER", "VITE_MODE"})
        self.assertIn(["GET", "/api/users/:id", 11], rec["routes"])
        self.assertIn(["POST", "/orders", 12], rec["routes"])
        self.assertEqual(rec["mounts"], [["/v1", 13]])
        calls = {(c[0], c[1]) for c in rec["calls"]}
        self.assertIn(("ANY", "/api/users/*"), calls)
        self.assertIn(("DELETE", "/api/orders/"), calls)
        self.assertIn(("GET", "/health"), calls)
        self.assertNotIn("/not-a-route-receiver", {c[1] for c in rec["calls"]})

    def test_template_and_strings_do_not_break_lexer(self):
        src = 'const s = `a ${b ? "x" : `y${z}`} // not a comment`;\nimport q from "./after";\n'
        rec = lang_js.parse(src)
        self.assertEqual([i["spec"] for i in rec["imports"]], ["./after"])
        self.assertEqual(rec["imports"][0]["line"], 2)


class PyParserTest(unittest.TestCase):
    def test_imports(self):
        src = '''
import os, json as j
from . import sibling
from ..pkg.mod import thing as t
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from .types import OnlyForTypes
import importlib
m = importlib.import_module("app.plugins.base")
p = importlib.import_module(f"app.plugins.{name}")
q = importlib.import_module(name)
'''
        rec = lang_py.parse(src)
        by = {(i["spec"], i["kind"]) for i in rec["imports"]}
        self.assertIn(("os", "static"), by)
        self.assertIn((".", "static"), by)
        self.assertIn(("..pkg.mod", "static"), by)
        self.assertIn((".types", "type"), by)
        self.assertIn(("app.plugins.base", "dynamic"), by)
        self.assertIn(("app.plugins.*", "dynamic-pattern"), by)
        self.assertEqual(len(rec["dyn"]), 1)

    def test_env_routes_calls_main(self):
        src = '''
import os
A = os.environ["DB_URL"]
B = os.environ.get("TOKEN_NAME", "x")
C = os.getenv("PORT")
@app.get("/items/{item_id}")
def read(item_id): ...
@bp.route("/login", methods=["POST"])
def login(): ...
def go():
    requests.get(f"{BASE}/items/{x}")
    client.post("/login", json={})
    d.get("not-a-url")
if __name__ == "__main__":
    go()
'''
        rec = lang_py.parse(src)
        self.assertEqual({e[0] for e in rec["env"]}, {"DB_URL", "TOKEN_NAME", "PORT"})
        self.assertIn(["GET", "/items/{item_id}", 6], rec["routes"])
        self.assertIn(["POST", "/login", 8], rec["routes"])
        calls = {(c[0], c[1]) for c in rec["calls"]}
        self.assertIn(("GET", "*/items/*"), calls)
        self.assertIn(("POST", "/login"), calls)
        self.assertEqual(len(calls), 2)
        self.assertTrue(rec["main"])
        self.assertIn("go", rec["exports"])

    def test_syntax_error_fallback(self):
        rec = lang_py.parse("from .models import Item\ndef broken(:\n")
        self.assertTrue(rec["err"])
        self.assertEqual(rec["imports"][0]["spec"], ".models")


if __name__ == "__main__":
    unittest.main()
