# Launch kit (prepared, not published)

## GitHub repository

- **Name:** `changeprobe`
- **Description:** Predict before you change. Evidence-backed impact analysis and isolated what-if experiments for Claude Code — runs your real tests in a throwaway copy, never in your project.
- **Topics:** `claude-code`, `claude-code-plugin`, `agent-skills`, `impact-analysis`, `blast-radius`, `regression-testing`, `test-selection`, `static-analysis`, `refactoring`, `developer-tools`, `git`, `python`, `typescript`
- **Social preview:** `assets/icon.svg` on a dark background with the slogan.

## Release v0.1.0 notes

> **ChangeProbe 0.1.0 — predict before you change**
>
> ChangeProbe answers "what happens if I change X?" for Claude Code with evidence instead of guesses.
>
> - `impact` — dependents, tests, features and hidden couplings of a file, symbol, package, env var or route.
> - `diff` — what your working tree, branch or PR breaks: removed exports still imported, routes still called, undocumented env vars, files you usually change together but forgot.
> - `fork` / `verify` — try the change in an isolated copy and diff your real test results against an untouched baseline. The original project is fingerprinted before and after.
> - `probe` — break a file in a copy and see which tests really depend on it at runtime, including dependencies static analysis cannot see.
>
> Zero dependencies (Python ≥ 3.8 standard library). JavaScript/TypeScript and Python import graphs; history, text and experiments for every language. Tested on macOS and Linux (CI); Windows experimental. See BENCHMARKS.md for honest numbers and LIMITS.md for what it cannot see.

## Community post (Show HN / r/ClaudeAI / r/ClaudeCode)

> **ChangeProbe: a Claude Code plugin that tries your change in a throwaway copy before you make it**
>
> Coding agents are good at editing and bad at knowing what an edit will break elsewhere: a frontend that
> calls the route you renamed, a plugin loaded by a computed import, a migration that always changes with
> `db.ts`. ChangeProbe gives Claude a deterministic answer first: a cached import graph (JS/TS + Python) plus
> git co-change, env vars, HTTP route matching and config mentions, each finding labelled *fact*,
> *inferred* or *unknown*.
>
> When that is not enough, it forks your working tree (uncommitted work included, `.env` excluded) into a
> throwaway copy, applies the change there and runs *your* test command against an untouched baseline. A
> "break probe" deliberately breaks one file in the copy to see which tests really depend on it — that is
> how it finds dependencies static analysis cannot see.
>
> Benchmarks, fixtures and the with/without-plugin eval are in the repo, including where it does not help.
> Install: paste this into Claude Code — "Install the ChangeProbe plugin for me: run `claude plugin marketplace add zenloriacontact-max/changeprobe` then `claude plugin install changeprobe@changeprobe --scope user`."
>
> Stdlib Python only, MIT. Feedback on false positives and missed dependencies is very welcome.

## Checklist before publishing (needs the owner's approval)
1. ~~Confirm the name and owner~~ — done 2026-11-28: **ChangeProbe**, `zenloriacontact-max/changeprobe`.
2. Confirm the copyright line in `LICENSE` ("ChangeProbe contributors").
3. ~~Create the repository, push `main`, CI green~~ — done 2026-11-28 (Linux + macOS green, Windows experimental).
4. ~~Tag `v0.1.0`, publish the release~~ — done 2026-11-28.
5. Optionally submit to plugin directories / awesome lists.

## Exact publish commands (run only after the owner's explicit go)
```bash
cd ~/projet/changeprobe
gh repo create zenloriacontact-max/changeprobe --public --source . --remote origin --push \
  --description "Predict before you change. Evidence-backed impact analysis and isolated what-if experiments for Claude Code."
gh repo edit zenloriacontact-max/changeprobe --add-topic claude-code,claude-code-plugin,agent-skills,impact-analysis,blast-radius,regression-testing,test-selection,static-analysis,refactoring,developer-tools
gh run watch --repo zenloriacontact-max/changeprobe        # CI must be green before the release
git tag v0.1.0 && git push origin v0.1.0
gh release create v0.1.0 --repo zenloriacontact-max/changeprobe --title "ChangeProbe 0.1.0" --notes-file docs/release-notes-0.1.0.md
```
