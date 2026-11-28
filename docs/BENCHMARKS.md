# Benchmarks

All numbers below were produced on 2026-11-28 on an Apple M2 (macOS 27, Python 3.9.6, Node 24.22, git
2.54). Every script is in `bench/` or `evals/`; rerun them and compare.

## 1. Accuracy against measured ground truth — `python3 bench/accuracy.py`

Question: *if this file breaks, which test files fail?*

- **Ground truth** (independent of Forkcast): each non-test source file of the two fixtures
  (`bench/fixtures/acme-shop` TypeScript, `bench/fixtures/inventory` Python) is replaced by a stub that
  throws on load in a scratch copy, then **every test file is run on its own** (`node --test <file>`,
  `python -m unittest <module>`). 26 files.
- **grep**: test files whose text contains the file's name (a quick manual search).
- **static**: `forkcast impact --delete` → tests that reach it (no execution).
- **probe**: `forkcast probe` (runs the suite once per broken file in a future).

| predictor | precision | recall | exact per file | false positives | missed |
|---|---|---|---|---|---|
| grep | 0.78 | 0.34 | 10/26 | 4 | 27 |
| static | 1.00 | 0.98 | 25/26 | 0 | 1 |
| probe | 1.00 | 1.00 | 26/26 | 0 | 0 |

Static missed exactly one link: `src/plugins/slack.ts`, loaded through `import(PLUGIN_DIR + name + ".ts")`.
Static analysis reports that zone as *unknown*; the probe measured it.

Caveats: the fixtures were written by the Forkcast authors to contain known couplings. This benchmark
proves the machinery is correct on them; it does not measure real-world recall. Total time: static
0.36 s for 26 queries, probe 5.1 s for 26 experiments.

## 2. Speed and report size — `python3 bench/perf.py`

Synthetic layered TypeScript repositories (each file imports up to 3 lower-layer files, one test per 10
files). "dependents' source" is what a reader would open to answer the same question by hand.

| files | edges | cold index | warm load | impact query | dependents | report chars | dependents' source chars |
|---|---|---|---|---|---|---|---|
| 500 | 1,361 | 0.35 s | 0.05 s | 0.017 s | 203 | 2,788 | 322,359 |
| 2,000 | 5,450 | 1.32 s | 0.15 s | 0.035 s | 330 | 3,122 | 528,964 |
| 5,000 | 13,625 | 3.31 s | 0.36 s | 0.07 s | 372 | 2,911 | 577,073 |

Real private repositories (read-only `forkcast map`, names withheld, fingerprints unchanged before/after):

| repo | files | code files | index time | dynamic imports | unresolved imports | unparsable |
|---|---|---|---|---|---|---|
| Python desktop app | 2,977 | 391 | 0.9 s | 0 | 0 | 78 → regex fallback (Python 3.12 syntax parsed by 3.9) |
| TypeScript SaaS | 401 | 304 | 1.4 s | 0 | 3 (`.env.test`, a vitest config dir) | 0 |
| Node ESM tool | 186 | 54 | 1.4 s | 0 | 0 after fix | 0 |

The real-repo runs found two bugs that were fixed before release: folder references such as
`new URL(".", import.meta.url)` counted as unresolved imports, and Python files using syntax newer than
the running interpreter lost their exports (Forkcast now re-runs itself with a newer `python3.x` from PATH
when available and has a richer regex fallback).

## 3. Claude Code with vs without Forkcast — `claude plugin eval`

Seven realistic prompts on the fixtures (`evals/`), each run once with the plugin and once without
(Claude Sonnet, Claude Code 2.1.331, same tools granted to both arms: Bash, Read, Grep, Glob, Edit, Write,
Skill). Graders: regexes on the final answer, one file check, and a Haiku judge (3 votes) per case.

```bash
PATH="/Applications/Xcode.app/Contents/Developer/usr/bin:$PATH" \
  claude plugin eval . --scaffold --allow-tools Bash Read Grep Glob Edit Write Skill
```
(The `PATH` prefix is a macOS-only workaround: the eval sandbox blocks the `xcrun` git shim.)

**Run v3 (final), 1 run per arm per case:**

| case | what it tests | with | without | turns with / without | cost with / without |
|---|---|---|---|---|---|
| hidden-route-consumer | rename a route; a frontend calls it with no import | 1.00 | 1.00 | 4 / 11 | $0.064 / $0.072 |
| migration-coupling | change `query()`; a migration always changes with `db.ts` | **1.00** | 0.67 | 4 / 8 | $0.066 / $0.109 |
| forgotten-cochange | review an uncommitted edit; `config/tax.json` usually changes with it | **1.00** | 0.67 | 7 / 12 | $0.075 / $0.102 |
| dynamic-plugin-delete | "nothing imports it, can I delete it?" (computed import) | 1.00 | 1.00 | 6 / 5 | $0.068 / $0.053 |
| safe-leaf-delete | a file that really is unused | 1.00 | 1.00 | 6 / 6 | $0.067 / $0.054 |
| env-rename-python | every place an env var lives | 1.00 | 1.00 | 4 / 3 | $0.056 / $0.048 |
| simulate-without-touching | run tests on a change, project must stay unchanged | 1.00 | 1.00 | 13 / 5 | $0.116 / $0.063 |
| **total** | | **7/7 cases** | 5/7 cases | 44 / 50 | **$0.51 / $0.50** |

What this shows, and what it does not:
- Forkcast's measurable edge on these fixtures is **history-based coupling** (co-changed files with no code
  link): Claude alone missed it in both cases in v3. In the earlier run v2, it missed it once out of two.
- On a 29-file project, Claude alone already finds import and route dependents by reading everything;
  there Forkcast mostly makes the answer faster to reach (fewer turns) but **not cheaper**: total cost was
  the same. Expect the gap to grow with repository size; this benchmark does not prove that yet.
- For the simulation case, Claude alone also succeeded (how it ran the tests was not inspected); Forkcast took more
  turns. Its advantage there is the isolation proof and baseline comparison, not the score.
- One run per arm per case is a small sample. Treat single-case differences as indicative.

**Earlier runs (kept for transparency):**
- v1 was invalid: the eval sandbox denied the `Skill` tool and git, so the plugin never ran.
- v2 (Skill and git allowed): with 0.89 vs without 0.95 overall. The plugin **lost** the simulation case:
  editing a future outside the workspace with the Edit tool was denied in non-interactive mode. Fix:
  `forkcast edit/write/apply` change futures through the CLI (path-checked), shipped before v3.
  Raw results: `bench/results/eval-v2.json`, `bench/results/eval-v3.json`.
