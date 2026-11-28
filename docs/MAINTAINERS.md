# Maintainer notes (state, decisions, how to resume)

Read this first if you are a new session or contributor picking the project up.

## Layout
```
.claude-plugin/        plugin.json, marketplace.json (repo = plugin = marketplace), icon.png
skills/changeprobe/       SKILL.md (what Claude reads), reference/LIMITS.md, scripts/changeprobe.py (entry)
  scripts/changeprobe_lib repo, index, lang_js, lang_py, graph, history, refs, impact, changes,
                       checks, sandbox, report, cli
tests/                 unittest suite (python3 -m unittest discover -s . -t . from tests/)
bench/                 fixtures/ (2 projects), make_fixture.py (scripted git history), accuracy.py, perf.py
evals/                 `claude plugin eval` cases (with vs without plugin)
docs/                  HOW-IT-WORKS, BENCHMARKS, RESEARCH, LAUNCH, this file
```

## Decisions (with reasons)
- **Name ChangeProbe** (2026-11-28): "Time Machine" collided with an existing Claude Code plugin, a PyPI
  package and an Apple trademark; the first public name "Forkcast" was crowded too. ChangeProbe had no
  GitHub, PyPI, npm or web use on that date. Old URLs redirect from zenloriacontact-max/forkcast.
- **Plugin + skill + stdlib CLI, no MCP server**: nothing to install or keep running; the skill folder also
  works alone (Agent Skills layout). MCP would add a process and a dependency for no measured gain.
- **Lexical JS/TS parsing, `ast` for Python**: zero dependencies beats tree-sitter's precision for v0.1;
  accuracy is measured on fixtures and real repos instead of assumed.
- **Cache outside the project** (`~/.cache/changeprobe`): analysis must never write into the repo.
- **Futures copy the working tree** (not `git worktree`): uncommitted and untracked work is included and the
  user's `.git` is never touched. `node_modules` is mirrored as links (workspaces re-pointed), `.venv` linked.
- **Experiments withhold secret-looking env vars by default**: a test run must not reach a real database.
- **No numeric risk score**: named rules with reasons, highest wins.

## Known issues / next steps
- CI green on Linux (Python 3.10–3.13), macOS (3.9–3.13) and Windows (3.12), 2026-11-28. Windows never used by hand.
- Writes inside installed packages / `.venv` during experiments reach the original folders (detected, reported).
- Name-only test failures map to files only when the title is unique.
- See ROADMAP.md for planned work.

## Resume checklist
1. `cd tests && python3 -m unittest discover -s . -t .` (expect all green; TS tests need Node ≥ 22.18).
2. `python3 bench/accuracy.py` (expect probe 1.00/1.00 on fixtures).
3. Read CHANGELOG.md "unreleased" and docs/LAUNCH.md checklist.

## Audit (2026-11-28)
Independent review (Opus, read-only) found 1 critical, 6 high, 7 medium, 3 low issues; all fixed (regression tests for 10 of
them in `tests/test_audit_regressions.py`: detection executed a repo file; crashed runs
counted as improvements; dotted/Python deleted modules missed; tracked-but-ignored files left out of the
future base; dependency folders shared without detection; secrets copied without git; error baselines
cached; first-edge-only route precision; CRLF loss; unquoted paths; log lines in green runs; redaction gaps).
Second review of the fixes (same reviewer) found 2 high and 4 medium issues introduced by them (tracked
secret-looking files excluded from futures, workspace packages without built output, single-pass route
precision, stat-dirty files in `git diff`, `--pathspec-from-file` portability, pytest detection mismatch);
all fixed, with regression tests in `SecondReviewRegressionTest`. The with/without eval (v4) ran before this
second round; unit tests, accuracy and the demo were re-run after it.
