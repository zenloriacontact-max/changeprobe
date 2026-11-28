import { findUser } from "./repo.ts";
import { formatName } from "../text/names.ts";

export function getProfile(id: string) {
  const u = findUser(id);
  if (!u) return { status: 404 };
  return { id, name: formatName(String(u.first), String(u.last)) };
}
