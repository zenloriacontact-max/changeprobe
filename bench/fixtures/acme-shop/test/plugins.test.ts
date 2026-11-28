import { test } from "node:test";
import assert from "node:assert/strict";
import { loadNotifier } from "../src/plugins/index.ts";

test("slack notifier is loadable", async () => {
  const notify = await loadNotifier("slack");
  assert.equal(notify("hi"), "[slack] hi");
});
