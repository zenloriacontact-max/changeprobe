const PLUGIN_DIR = "./";

export async function loadNotifier(name: string): Promise<(msg: string) => string> {
  const specifier = PLUGIN_DIR + name + ".ts";
  const mod = await import(specifier);
  return mod.default;
}
