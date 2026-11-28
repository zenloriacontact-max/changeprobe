import { readFileSync } from "node:fs";
import { query } from "../db.ts";
import { formatMoney } from "./format.ts";

const tax = JSON.parse(readFileSync(new URL("../../config/tax.json", import.meta.url), "utf8"));
const prefix = process.env.INVOICE_PREFIX ?? "INV";

export function listInvoices() {
  return query("invoices").map((i) => ({
    number: `${prefix}-${i.id}`,
    total: formatMoney(Math.round(Number(i.cents) * (1 + tax.rate))),
  }));
}
