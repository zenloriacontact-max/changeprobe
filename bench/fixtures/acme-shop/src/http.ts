export type Params = Record<string, string>;
export type Handler = (params: Params) => unknown;

interface Route { method: string; parts: string[]; handler: Handler }

export function createApp() {
  const routes: Route[] = [];
  const add = (method: string, path: string, handler: Handler) => {
    routes.push({ method, parts: path.split("/").filter(Boolean), handler });
  };
  return {
    get(path: string, handler: Handler) { add("GET", path, handler); },
    post(path: string, handler: Handler) { add("POST", path, handler); },
    handle(method: string, url: string): unknown {
      const parts = url.split("?")[0].split("/").filter(Boolean);
      for (const r of routes) {
        if (r.method !== method || r.parts.length !== parts.length) continue;
        const params: Params = {};
        const ok = r.parts.every((p, i) => (p.startsWith(":") ? ((params[p.slice(1)] = parts[i]), true) : p === parts[i]));
        if (ok) return r.handler(params);
      }
      return { status: 404 };
    },
  };
}
