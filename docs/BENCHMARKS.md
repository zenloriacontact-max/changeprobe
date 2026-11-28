# Benchmarks

All numbers below were produced on 2026-11-28 on an Apple M2 (macOS 27, Python 3.9.6, Node 24.22, git
2.54). Every script is in `bench/` or `evals/`; rerun them and compare.

## 1. Accuracy against measured ground truth — `python3 bench/accuracy.py`

Question: *if this file breaks, which test files fail?*

- **Ground truth** (independent of ChangeProbe): each non-test source file of the two fixtures
  (`bench/fixtures/acme-shop` TypeScript, `bench/fixtures/inventory` Python) is replaced by a stub that
  throws on load in a scratch copy, then **every test file is run on its own** (`node --test <file>`,
  `python -m unittest <module>`). 26 files.
- **grep**: test files whose text contains the file's name (a quick manual search).
- **static**: `changeprobe impact --delete` → tests that reach it (no execution).
- **probe**: `changeprobe probe` (runs the suite once per broken file in a future).

| predictor | precision | recall | exact per file | false positives | missed |
|---|---|---|---|---|---|
| grep | 0.78 | 0.34 | 10/26 | 4 | 27 |
| static | 1.00 | 0.98 | 25/26 | 0 | 1 |
| probe | 1.00 | 1.00 | 26/26 | 0 | 0 |

Static missed exactly one link: `src/plugins/slack.ts`, loaded through `import(PLUGIN_DIR + name + ".ts")`.
Static analysis reports that zone as *unknown*; the probe measured it.

Caveats: the fixtures were written by the ChangeProbe authors to contain known couplings. This benchmark
proves the machinery is correct on them; it does not measure real-world recall. Total time: static
0.36 s for 26 queries, probe 5.1 s for 26 experiments.

## 2. Speed and report size — `python3 bench/perf.py`

Synthetic layered TypeScript repositories (each file imports up to 3 lower-layer files, one test per 10
files). "dependents' source" is what a reader would open to answer the same question by hand.

| files | edges | cold index | warm load | impact query | dependents | report chars | dependents' source chars |
|---|---|---|---|---|---|---|---|
| 500 | 1,361 | 0.36 s | 0.06 s | 0.018 s | 203 | 2,786 | 322,359 |
| 2,000 | 5,450 | 1.39 s | 0.16 s | 0.035 s | 330 | 3,120 | 528,964 |
| 5,000 | 13,625 | 3.39 s | 0.41 s | 0.079 s | 372 | 2,909 | 577,073 |

Real private repositories (read-only `changeprobe map`, names withheld, fingerprints unchanged before/after):

| repo | files | code files | index time | dynamic imports | unresolved imports | unparsable |
|---|---|---|---|---|---|---|
| Python desktop app | 2,977 | 391 | 0.9 s | 0 | 0 | 78 → regex fallback (Python 3.12 syntax parsed by 3.9) |
| TypeScript SaaS | 401 | 304 | 1.4 s | 0 | 3 (`.env.test`, a vitest config dir) | 0 |
| Node ESM tool | 186 | 54 | 1.4 s | 0 | 0 after fix | 0 |

The real-repo runs found two bugs that were fixed before release: folder references such as
`new URL(".", import.meta.url)` counted as unresolved imports, and Python files using syntax newer than
the running interpreter lost their exports (ChangeProbe now re-runs itself with a newer `python3.x` from PATH
when available and has a richer regex fallback).

## Context cost of the plugin itself

`claude plugin details changeprobe` (Claude Code 2.1.331): ~128 tokens always-on (the skill description),
~1.5 k tokens each time the skill fires (SKILL.md). Reports are capped (typically 1–4 k characters).

## 3. Claude Code with vs without ChangeProbe — `claude plugin eval`

Seven realistic prompts on the fixtures (`evals/`), each run once with the plugin and once without
(Claude Sonnet, Claude Code 2.1.331, same tools granted to both arms: Bash, Read, Grep, Glob, Edit, Write,
Skill). Graders: regexes on the final answer, one file check, and a Haiku judge (3 votes) per case.

```bash
PATH="/Applications/Xcode.app/Contents/Developer/usr/bin:$PATH" \
  claude plugin eval . --scaffold --allow-tools Bash Read Grep Glob Edit Write Skill
```
(The `PATH` prefix is a macOS-only workaround: the eval sandbox blocks the `xcrun` git shim.)

**Run v3, 1 run per arm per case** (v4, run after the audit fixes, is summarised right below the table):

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

**Run v4 (after the audit fixes, final code), same protocol:** with 7/7 cases fully correct, without 5/7 —
the same two history-coupling cases failed the judge again (`migration-coupling`, `forgotten-cochange`).
Totals: 43 / 45 turns, **$0.50 / $0.47** (+7 % with the plugin), 115 s / 116 s. The skill fired in 6/7 cases
(not in `dynamic-plugin-delete`, which Claude answered correctly anyway). Raw: `bench/results/eval-v4.json`.

What this shows, and what it does not:
- ChangeProbe's measurable edge on these fixtures is **history-based coupling** (co-changed files with no code
  link): Claude alone missed it in both cases in v3 and again in v4; in v2, once out of two.
- On a 29-file project, Claude alone already finds import and route dependents by reading everything;
  there ChangeProbe reaches the answer in slightly fewer turns but is **not cheaper**: total cost was equal (v3)
  to 7 % higher (v4). Expect the gap to grow with repository size; this benchmark does not prove that yet.
- For the simulation case, Claude alone also succeeded (how it ran the tests was not inspected); ChangeProbe took more
  turns. Its advantage there is the isolation proof and baseline comparison, not the score.
- One run per arm per case is a small sample. Treat single-case differences as indicative.

**Earlier runs (kept for transparency):**
- v1 was invalid: the eval sandbox denied the `Skill` tool and git, so the plugin never ran.
- v2 (Skill and git allowed): with 0.89 vs without 0.95 overall. The plugin **lost** the simulation case:
  editing a future outside the workspace with the Edit tool was denied in non-interactive mode. Fix:
  `changeprobe edit/write/apply` change futures through the CLI (path-checked), shipped before v3.
  Raw results: `bench/results/eval-v2.json`, `bench/results/eval-v3.json`.
