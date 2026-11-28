import { query } from "../db.ts";

export function findUser(id: string) {
  return query("users", { id })[0];
}
