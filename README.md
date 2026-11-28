<p align="center"><img src="assets/icon.svg" width="88" alt=""></p>

<h1 align="center">ChangeProbe</h1>
<p align="center"><b>Predict before you change.</b><br>
Evidence-backed impact analysis and isolated what-if experiments for Claude Code.</p>

---

Coding agents edit well and foresee poorly. The bug is rarely in the file being changed: it is the
frontend that calls the route you renamed, the plugin loaded through a computed `import()`, the migration
that always changes with `db.ts`, the env var another service also reads.

ChangeProbe gives Claude a deterministic answer **before** the edit:

- **Ripple** — every file, test and feature that depends on a file, symbol, package, env var or route,
  with the exact import line and the path that links it.
- **Hidden dependencies** — git co-change with no code link, shared env vars, HTTP clients of a route,
  config/CI/Docker mentions, dynamic-import blind spots.
- **Futures** — the change is tried for real in a throwaway copy of your working tree; your own tests
  run against an untouched baseline; the original project is fingerprinted before and after.
- **Break probe** — deliberately break a file in the copy and see which tests really depend on it at
  runtime, including what static analysis cannot see.

Every finding is labelled **fact**, **run** (observed in an experiment), **inferred** or **unknown**.
Risk is a set of named rules with reasons, never an invented score.

## Install in 10 seconds: paste this into Claude Code

```text
Install the ChangeProbe plugin for me: run `claude plugin marketplace add zenloriacontact-max/changeprobe`
then `claude plugin install changeprobe@changeprobe --scope user`, check it with `claude plugin list`,
and tell me to open a new Claude Code session so the plugin loads.
```

Then just ask things like *"what breaks if I delete src/billing/format.ts?"*.

## A 60-second example

You ask Claude: *"I want to rename `/api/users/:id` to `/api/profile/:id`. What breaks?"*
Nothing imports `src/server.ts` from the frontend, so a search for importers finds nothing.
ChangeProbe tries the change in a future (real output, trimmed):

```
# ChangeProbe · experiment: future `route-rename`
**Result: BROKE — new failures caused by the change** [run]
Isolation: original project UNCHANGED during the experiment (29 files fingerprinted)
- tests `npm test --silent`: pass → fail (0.2s)
  - NEW FAIL profile page loads through the API [run]
## Prediction vs experiment
- predicted and confirmed: test/web.test.ts

# ChangeProbe · changes (future route-rename vs its base)
**Risk: HIGH**
- C1 [high] 1 reference(s) break: removed export, deleted file or removed route still used
- C2 [medium] 1 file(s) that usually change together were not changed
## Breaks (1)
- web/profile.ts:2 — calls /api/users/*, matching route GET /api/users/:id removed from src/server.ts [inferred]
## Usually changed together, not in this change
- web/profile.ts — with src/server.ts in 2/2 commits [fact]
```

And a dependency no import graph can see:

```
$ changeprobe probe src/plugins/slack.ts
## src/plugins/slack.ts (break) — BROKE
- runtime dependents (tests that failed): test/plugins.test.ts [run]
- static prediction: none
- HIDDEN: failed at runtime but invisible to static analysis: test/plugins.test.ts
Isolation: original project UNCHANGED.
```

## What it adds to Claude Code alone

| | Claude Code alone | With ChangeProbe |
|---|---|---|
| Who imports X | grep + reading files | full reverse graph with import lines, cached, in milliseconds |
| Indirect dependents | as far as the reading goes | complete transitive ripple with the path for each file |
| Callers of an HTTP route | only if it thinks to search the string | route ↔ client matching, handler-level precision |
| Files that change together | not without mining `git log` | co-change ratios, "forgotten file" warnings on diffs |
| "Would this break tests?" | edit your files, run tests, revert | try it in a future; your files are never touched |
| Dynamic imports | invisible | flagged as unknown; the probe measures them |
| Confidence | prose | evidence class per claim, named risk rules |

Honest note: on small, well-named projects Claude Code alone already does most of this by reading
files. ChangeProbe matters most on larger codebases, on couplings that live in git history or HTTP calls,
and when you want a real test run without touching your working tree. See [benchmarks](docs/BENCHMARKS.md).

## Install

Requires Python ≥ 3.8 and git. Nothing else: no packages, no server, no API key, no network.
Context cost (`claude plugin details changeprobe`): ~130 tokens per session, ~1.5 k when the skill fires.

```bash
claude plugin marketplace add zenloriacontact-max/changeprobe
claude plugin install changeprobe@changeprobe
```

Inside a session the same works with `/plugin marketplace add zenloriacontact-max/changeprobe`.

Command-line tool only (also needed by the Claude directory edition of the skill, which ships no scripts):

```bash
uv tool install git+https://github.com/zenloriacontact-max/changeprobe
```
or `pipx install git+https://github.com/zenloriacontact-max/changeprobe`. Then `changeprobe --help`.
Skill only (any Agent Skills client): copy `skills/changeprobe/` into `~/.claude/skills/`.
CLI only: `python3 skills/changeprobe/scripts/changeprobe.py --help`.

## Use

Just ask. Claude picks the depth:

- "What breaks if I delete `src/billing/format.ts`?" → `impact --delete`
- "Which tests should I run before merging this branch?" → `diff --base origin/main`
- "Simulate replacing `formatMoney` and tell me what fails." → `fork` → edit in the copy → `verify`
- "Compare these two ways to split the users module." → two futures → `verify` each → `compare`
- "Is anything loading this file dynamically?" → `probe`

Or call it directly with `/changeprobe:changeprobe <target>`.

| Command | Purpose |
|---|---|
| `map` | entry points, most-depended-on files, env vars, hotspots, blind spots, detected checks |
| `impact <target>` | `path`, `path#symbol`, `dir/`, `pkg:name`, `env:VAR`, `route:/path`; `--delete` |
| `diff` | working tree vs HEAD, `--staged`, `--base origin/main`, `--future NAME` |
| `fork` | create a future; `--apply pr.patch` to load a PR into it |
| `edit`, `write`, `apply` | change files inside a future only (path-checked; no edits to your project) |
| `verify NAME` | baseline vs future on your checks; `--repeat 2` separates flaky failures |
| `probe FILE…` | break each file in a copy, compare runtime dependents with the static prediction |
| `compare A B…` | blast radius and test outcome of several futures side by side |
| `futures`, `patch NAME`, `drop NAME` | list, export as a diff, delete ChangeProbe's own copies |
| `doctor` | environment and detected test commands |

Common flags: `--json`, `--full`, `-C <dir>`, `--check "<cmd>"`, `--timeout`.
Project config (optional): `.changeprobe.json` → `{"checks": ["npm test", "npx tsc --noEmit"]}`.

## Safety and privacy

- Analysis never writes to your project; the index and futures live in `~/.cache/changeprobe`
  (`CHANGEPROBE_HOME` to move it).
- Futures copy tracked and untracked files but **not ignored ones, nor untracked secrets** (your `.env` stays home),
  get their own git repository, and never touch yours. Every experiment reports whether the original changed.
- Futures reuse your installed `node_modules`/`.venv` (mirrored or linked, not reinstalled). A test that
  writes inside an installed package writes into your original folder; ChangeProbe reports if they changed.
- Experiments run your own test commands with your user rights — file isolation, not a security sandbox.
  Secret-looking env vars (tokens, keys, DB URLs) are withheld unless you pass `--keep-env`.
- Secret files are never read; output is redacted for common token formats.
- No network calls, no telemetry. Details: [SECURITY.md](SECURITY.md).

## Benchmarks (reproducible)

Ground truth on the bundled fixtures (26 source files each broken in turn; truth measured by running
every test file independently, without ChangeProbe):

| predictor | precision | recall | exact per file |
|---|---|---|---|
| grep for the file name in tests | 0.78 | 0.34 | 10/26 |
| `changeprobe impact` (static, no execution) | 1.00 | 0.98 | 25/26 |
| `changeprobe probe` (executed) | 1.00 | 1.00 | 26/26 |

The single static miss is the computed dynamic import; the probe finds it. Fixtures were written by the
authors, so read these as a correctness check, not a real-world accuracy claim.

Speed on synthetic TypeScript repositories (Apple M2, macOS 27, Python 3.9): 5,000 files indexed in 3.4 s
cold, 0.41 s warm; an impact query on a hub with 372 dependents takes 0.08 s and fits in ~2.9 k
characters, where those dependents' sources total ~577 k characters.

With vs without the plugin (`claude plugin eval`, Claude Sonnet, 7 prompts, two independent runs): with
ChangeProbe 7/7 cases fully correct both times, without 5/7 both times — the misses were files coupled only
through git history. Cost was equal to 7 % higher with the plugin; on a 29-file project Claude alone finds
import and route dependents by reading everything. Per-case numbers, an earlier run where the plugin lost a case, and the fix:
[docs/BENCHMARKS.md](docs/BENCHMARKS.md).

## Compatibility

| | Status |
|---|---|
| macOS (Apple Silicon), Python 3.9–3.13, Node 24, git 2.x | tested (locally and in CI) |
| Linux (Ubuntu, Python 3.10–3.13) | tested in CI |
| Windows (Python 3.12) | tests pass in CI; not yet used by hand |
| Import graph | JavaScript, TypeScript, JSX/TSX, Vue/Svelte scripts, Python |
| Any language | git co-change, text mentions, experiments, probe |
| Test output parsing | pytest, unittest, jest, vitest, node:test, TAP, go test, cargo, tsc |

What it cannot see is listed in [LIMITS.md](skills/changeprobe/reference/LIMITS.md).

## Uninstall

```bash
claude plugin uninstall changeprobe@changeprobe
claude plugin marketplace remove changeprobe
rm -rf ~/.cache/changeprobe                  # index and futures (or your CHANGEPROBE_HOME)
rm -rf ~/.claude/plugins/cache/changeprobe   # plugin files Claude Code may keep after uninstall
```

## Learn more

[How it works](docs/HOW-IT-WORKS.md) · [Benchmarks](docs/BENCHMARKS.md) · [Prior art](docs/RESEARCH.md) ·
[Roadmap](ROADMAP.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md)

MIT licensed.
