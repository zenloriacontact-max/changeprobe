import { test } from "node:test";
import assert from "node:assert/strict";
import { formatMoney } from "../src/billing/format.ts";

test("formats cents", () => {
  assert.equal(formatMoney(1234), "12.34 EUR");
});
