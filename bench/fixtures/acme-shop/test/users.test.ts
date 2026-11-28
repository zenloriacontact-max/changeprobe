import { test } from "node:test";
import assert from "node:assert/strict";
import { getProfile } from "../src/users/service.ts";

test("profile has formatted name", () => {
  assert.deepEqual(getProfile("1"), { id: "1", name: "Ada LOVELACE" });
});
