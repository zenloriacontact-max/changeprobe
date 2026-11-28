export async function loadProfile(id: string) {
  const res = await fetch(`/api/users/${id}`);
  return res.json();
}
