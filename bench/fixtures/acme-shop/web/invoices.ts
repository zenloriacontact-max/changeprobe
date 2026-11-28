import { formatMoney } from "../src/billing/format.ts";

export async function renderInvoices(): Promise<string[]> {
  const res = await fetch("/api/invoices");
  const rows: Array<{ number: string; total: string }> = await res.json();
  return rows.map((r) => `${r.number}: ${r.total} (min ${formatMoney(100)})`);
}
