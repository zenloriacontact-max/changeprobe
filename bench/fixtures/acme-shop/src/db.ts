import { config } from "./config.ts";

type Row = Record<string, unknown>;
const tables: Record<string, Row[]> = {
  users: [{ id: "1", first: "Ada", last: "Lovelace" }, { id: "2", first: "Alan", last: "Turing" }],
  invoices: [{ id: "i1", user_id: "1", cents: 1250 }, { id: "i2", user_id: "2", cents: 990 }],
};

export const dbName = config.databaseUrl;

export function query(table: string, where: Row = {}): Row[] {
  const rows = tables[table] ?? [];
  return rows.filter((r) => Object.entries(where).every(([k, v]) => r[k] === v));
}
