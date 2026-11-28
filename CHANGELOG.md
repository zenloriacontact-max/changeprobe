# Changelog

## 0.2.0 — 2026-11-28

- **Renamed Forkcast → ChangeProbe** (plugin, skill, CLI `changeprobe.py`, cache `~/.cache/changeprobe`, `CHANGEPROBE_HOME`, `.changeprobe.json`). Reinstall with `claude plugin install changeprobe@changeprobe`.
- Windows: all tests pass in CI (git error output kept, patches applied across CRLF, POSIX paths in notes, cross-drive paths, read-only git objects on cleanup).

## 0.1.0 — 2026-11-28

First public version (published as Forkcast).

- `impact` for files, symbols (`file#name`), directories, packages (`pkg:`), env vars (`env:`) and routes (`route:`).
- Dependency graph for JavaScript/TypeScript and Python with evidence on every edge; tsconfig paths, workspace packages, Python packages and `__init__` side effects.
- Hidden dependencies: git co-change, shared env vars, HTTP route ↔ client matching, config/CI/Docker mentions, dynamic-import zones.
- Route-level precision: only routes whose handler uses the changed code are reported.
- `diff` for the working tree, staged changes, a branch/PR (`--base`) or a future: removed exports still imported, deleted files still referenced, removed routes still called, undocumented new env vars, usually-co-changed files left out.
- Futures (`fork`, `verify`, `compare`, `patch`, `drop`): isolated copies with their own git, baseline vs change on your real checks, isolation proof, prediction vs experiment.
- `edit` / `write` / `apply`: change a future through the CLI, path-checked so nothing escapes the copy (also avoids permission prompts for out-of-project edits).
- `probe`: break files in a copy to measure real runtime dependents and reveal what static analysis missed.
- Incremental index cache outside the project; secret files never read; secret-looking env vars withheld from experiments.
