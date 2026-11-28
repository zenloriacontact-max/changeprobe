import { test } from "node:test";
import assert from "node:assert/strict";
import { installFetch } from "./helpers.ts";
import { loadProfile } from "../web/profile.ts";

test("profile page loads through the API", async () => {
  installFetch();
  const p = await loadProfile("2");
  assert.equal(p.name, "Alan TURING");
});
