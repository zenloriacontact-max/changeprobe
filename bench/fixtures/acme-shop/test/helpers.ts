import { app } from "../src/server.ts";

export function installFetch(): void {
  globalThis.fetch = (async (url: string) => ({ json: async () => app.handle("GET", url) })) as typeof fetch;
}
