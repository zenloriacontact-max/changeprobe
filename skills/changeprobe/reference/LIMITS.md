# ChangeProbe limits (read when a result looks surprising)

- **Languages with an import graph:** JavaScript/TypeScript (incl. JSX, Vue/Svelte script blocks) and
  Python. Other languages get git co-change, text mentions and experiments only.
- **JS/TS parsing is lexical** (regex over comment-stripped source). Exotic syntax, regex literals that
  contain quotes, or generated code can hide an import. Re-exports and tsconfig `paths`/`baseUrl` are
  followed; `extends` chains and bundler-only aliases (webpack/vite `resolve.alias`) are not.
- **Python resolution** uses the repo root, `src/` and any folder with `pyproject.toml`/`setup.py` as
  source roots. Namespace packages without `__init__.py` resolve; `sys.path` tricks do not.
- **Dynamic imports:** a literal or a pattern with a static prefix (`import(\`./plugins/${x}\`)`,
  `import_module(f"app.plugins.{x}")`) gives *inferred* edges; a fully computed name is *unknown*.
  The break probe is the way to see these at runtime.
- **HTTP links** match route strings (Express-style, FastAPI/Flask decorators, Django `urls.py`,
  Next.js and SvelteKit file routes) to client calls (`fetch`, axios-like clients, `requests`/`httpx`).
  Router prefixes are matched by suffix (inferred). GraphQL, gRPC and message queues are not linked.
- **Route precision:** a route counts as affected only if its handler region (its line up to the next
  route, max 15 lines) mentions a binding imported from the changed code. Handlers defined elsewhere
  are matched through their imports instead.
- **Co-change** needs at least 2 shared commits and a 30% ratio; commits touching > 40 files are ignored.
  Renames break history continuity for the renamed file.
- **Experiments are file-isolated, not a security sandbox.** Tests run with your user rights and network
  access. Only tracked and untracked-not-ignored files are copied, so ignored inputs (e.g. `.env`) are
  missing. `node_modules` is mirrored as links (workspace packages re-pointed to the copy; top-level tool
  caches stay in the copy); `.venv`/`venv` are linked. Writes *inside* an installed package or the virtualenv
  reach the original folder; the experiment report says if those folders changed.
- **Python editable installs:** experiments prepend the copy (and its `src/`) to `PYTHONPATH` so the copy
  shadows the original; a project that imports itself through another mechanism may not be shadowed.
- **Failure mapping:** runner output is parsed for pytest, unittest, jest, vitest, node:test (spec and
  TAP), mocha-style TAP, go test, cargo test and tsc. Test titles map to files only when the title is
  unique across test files. Unknown runners fall back to exit codes.
- **Secrets:** `.env*`, keys, certificates and credentials/secrets config files are never *read* by the
  analysis (code files such as `secrets.ts` are parsed normally). Futures copy them only when git tracks
  them. Output is redacted for common token formats; redaction is best effort.
- **Project root** is the git top-level. Test commands are detected at that root (`package.json`
  scripts, pytest/unittest, go, cargo, Makefile); for a monorepo sub-package use `--check "<cmd>"` or
  `.changeprobe.json`.
