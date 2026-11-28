# How ChangeProbe works

```
             ┌──────────── static (milliseconds, no execution) ────────────┐
 your repo ──┤ index ──► graph ──► impact / diff ──► risk rules ──► report │──► Claude
             │   ▲          ▲            ▲                                 │
             │ cache   git history   config / env / routes                 │
             └──────────────────────────────────────────────────────────────┘
             ┌──────────── executed (seconds, your own checks) ─────────────┐
 your repo ──┤ fork ──► future (copy + own git) ──► edit / break ──► verify │──► report
             │              │                                 ▲            │
             │              └──► baseline (untouched copy) ───┘            │
             └──────────────────────────────────────────────────────────────┘
```

## 1. Index (`index.py`)
Lists tracked + untracked-not-ignored files (`git ls-files -co --exclude-standard`). Each JS/TS and Python
file is parsed once and cached in `~/.cache/changeprobe/projects/<name>-<hash>/index.json`, keyed by size,
mtime and content hash. Editing one file re-parses one file. Secret files are never read.

Per file it keeps: imports (with line, kind and imported names), exports / top-level definitions, env
var reads, HTTP route definitions, HTTP client calls, router mounts, dynamic-import zones, `__main__`.

## 2. Graph (`graph.py`)
Resolves specifiers into edges `importer → file` with a kind (`static`, `type`, `reexport`, `require`,
`dynamic`, `dynamic-pattern`, `mock`, `asset`, `pkginit`, `http`) and a confidence:
- JS/TS: relative paths, `.js`→`.ts` ESM mapping, `index` files, tsconfig `paths`/`baseUrl`, workspace
  packages (by `package.json` name and `main`/`exports`, falling back from `dist/` to `src/`).
- Python: module map over source roots (repo, `src/`, each `pyproject.toml` folder), relative imports,
  `from pkg import submodule`, and the implicit `__init__.py` executions (`pkginit`).
- HTTP: client calls are matched to route definitions (exact or by suffix for mounted routers).
- Framework conventions: Next.js `pages/` and `app/`, SvelteKit `src/routes`, `package.json` main/bin/
  scripts, `pyproject` console scripts.

## 3. Impact (`impact.py`)
Reverse BFS from the target with the shortest path kept for every dependent ("why is this affected").
Type-only imports are reported apart (they affect type-checking, not runtime). Route precision: when a
server file is reached through bindings *B*, only the routes whose handler mentions *B* are followed.
Then: tests among dependents (plus tests named after the target), features (entry points), and hidden
dependencies — git co-change partners with no code link, env vars shared with other modules or mentioned
in config, config/CI/Docker/doc mentions of the path, dynamic-import zones.

## 4. Changes (`changes.py`)
For a diff (working tree, staged, `--base` merge-base, or a future): parses the old version of each
modified file from git and compares contracts — removed exports still imported, deleted files still
imported, removed routes still called, new env vars not documented anywhere — and lists files that
usually change with the changed ones but were left out.

## 5. Futures (`sandbox.py`)
`fork` copies the working tree (including uncommitted and untracked work, excluding ignored files) into
the cache, symlinks dependency folders, and commits it into a *throwaway* git repository. `verify` runs the
same checks on an untouched baseline (a worktree of that throwaway repo at the base commit, cached by
content hash) and on the future, then diffs failures by test id. The original working tree is
fingerprinted before and after. `probe` uses one temporary future: for each file it writes a stub that
throws on load (or deletes it), runs the checks, restores it, and compares failing tests with the static
prediction.

## 6. Risk (`impact.assess`, `changes.analyze`)
Named rules, highest one wins, every fired rule printed with its reason:

| Rule | Level | Fires when |
|---|---|---|
| R1 | high | an experiment shows new failures |
| R2 | high | deleting a file that is imported (import fails) |
| C1 | high | a diff breaks a reference (export, file, route) |
| R3 | high | ≥ 10 dependents and no test reaches the target |
| R4 | medium | ≥ 3 dependents, or any dependent when deleting |
| R5 | medium | HTTP consumers with no import link |
| R6 | medium | co-change partner (≥ 50 % of commits) with no code link |
| R7 | medium | env var shared with other modules |
| R8 | medium | dependents exist but no test reaches them |
| R9 | medium | loaded through a dynamic-import pattern |
| C2 | medium | usually co-changed files left out of a diff |
| C3 | medium | new env var not documented in config |
| R0 | low | none of the above |

Confidence is `limited` when blind spots exist (dynamic imports, unparsed files, no tests, no git).

## Token economy
Claude reads a capped report (typically 1–4 k characters) instead of opening every dependent. The report
names the few lines worth opening. Analysis results are cached; experiments reuse a cached baseline when
the content and the checks are unchanged. See [BENCHMARKS.md](BENCHMARKS.md) for measured numbers.
