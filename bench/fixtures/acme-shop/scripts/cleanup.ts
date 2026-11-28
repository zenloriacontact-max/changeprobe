import { query } from "../src/db.ts";

const prefix = process.env.INVOICE_PREFIX ?? "INV";
console.log(`${prefix}: ${query("invoices").length} invoices kept`);
