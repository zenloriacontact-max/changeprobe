import { test } from "node:test";
import assert from "node:assert/strict";
import { listInvoices } from "../src/billing/invoice.ts";

test("invoices include tax", () => {
  assert.equal(listInvoices()[0].total, "15.00 EUR");
});
