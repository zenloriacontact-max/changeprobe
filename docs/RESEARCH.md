# Prior art and positioning (research of 2026-11-28)

Method: web search and page reads, plus the official Claude Code docs. **[F]** = seen in a source on that
date. **[A]** = our assumption, not verified. Star counts are approximate and change daily. Some GitHub
pages were read through a summariser. Absence of evidence below is not evidence of absence.

## Static impact for coding agents — crowded

| Project | What it does | Overlap with ChangeProbe |
|---|---|---|
| [vk0dev/code-impact-mcp](https://github.com/vk0dev/code-impact-mcp) | MCP server, reverse-dependency BFS, pre-commit "safety gate", read-only [F] | static blast radius |
| [lzehrung/codegraph](https://github.com/lzehrung/codegraph) | `impact` and `affected` tests from changed files [F] | static test selection |
| [repowise](https://github.com/repowise-dev/repowise) | risk, impacted tests, hotspots from git; hosted "Foresight" model that names what a change forgot [F] | co-change / forgotten files |
| [DeusData/codebase-memory-mcp](https://github.com/DeusData/codebase-memory-mcp) | `detect_changes`, `trace_path`, experimental test selection [F] | graph + selection |
| [oraios/serena](https://github.com/oraios/serena) | LSP-backed symbol retrieval and references [F] | precise references |
| [CodeGraphContext](https://github.com/CodeGraphContext/CodeGraphContext), [code-graph-rag](https://github.com/vitali87/code-graph-rag), [Claude Context](https://github.com/zilliztech/claude-context), [graphify](https://github.com/Graphify-Labs/graphify) | code graphs / semantic search [F] | context retrieval |

None of the pages we read described running the project's tests in an isolated copy, breaking a file
to observe runtime dependents, or labelling each claim with an evidence class [F, limited to pages read].

## Classic tools

- [CodeScene change coupling](https://codescene.io/docs/guides/technical/change-coupling.html) and code-maat:
  temporal coupling from git [F]; not agent-facing, no execution.
- [pytest-blast-radius](https://pypi.org/project/pytest-blast-radius/) style runtime recorders select tests
  from coverage-like traces [F]; they need instrumentation and work on real diffs, not hypotheticals.
- [Stryker](https://stryker-mutator.io/) and mutation testing: sandboxed mutants to grade test quality [F].
  The break probe borrows the idea (break, run, observe) but asks a different question: *who depends on
  this file at runtime?*
- nx affected, turbo `--filter`, `jest --findRelatedTests`, dependency-cruiser, madge, knip,
  Launchable/Datadog TIA, Sourcegraph, Greptile, CodeRabbit, OpenRewrite [A: from background knowledge,
  not re-verified]: import-graph selection, code search, review bots or refactoring engines.

## Claude Code native features

- Checkpoints/rewind undo Claude's own edits; they do not predict ([docs](https://code.claude.com/docs/en/checkpointing)) [F].
- Worktree isolation exists for sessions and subagents ([docs](https://code.claude.com/docs/en/worktrees)) [F].
  ChangeProbe futures differ: they copy uncommitted work, never touch the user's `.git`, and run a baseline.
- We found no built-in impact analysis [F: absent from pages read].

## Developer pain (sample)

- [r/ClaudeCode: why Claude Code keeps breaking things](https://www.reddit.com/r/ClaudeCode/comments/1tjmpzu/i_figured_out_why_claude_code_keeps_breaking/)
- [r/ClaudeAI: stopping assistants from breaking other parts of the app](https://www.reddit.com/r/ClaudeAI/comments/1qptx2f/how_do_you_stop_ai_coding_assistants_from/)
- [anthropics/claude-code#32508: "action-before-understanding bias"](https://github.com/anthropics/claude-code/issues/32508)

## What ChangeProbe adds (and what it must not claim)

Credible gaps: executed what-if in a fingerprint-verified copy; break probe compared with the static graph;
one report bundling co-change, env vars, HTTP routes, config mentions and dynamic-import zones; evidence
classes; zero dependencies.

Must not claim: "first" or "only" impact tool; "first to run tests to find dependents"; "catches all
dependencies"; "guarantees no regressions".

## Name

"Time Machine" was the working name. It collides with an existing Claude Code plugin
([midudev/better-claude `time-machine`](https://github.com/midudev/better-claude/blob/main/plugins/time-machine/README.md)),
a popular PyPI package ([time-machine](https://pypi.org/project/time-machine/)) and Apple's trademark list [F].
"Premortem" and "Foresight" are taken by adjacent tools [F]. The project was first published as
"Forkcast" (fork + forecast), but that name is crowded too (an Ethereum upgrade tracker, a PyPI futures
package, an npm A/B testing package, several apps). It was renamed **ChangeProbe** on 2026-11-28: no
GitHub repository, no PyPI or npm package and no web result used that name on that date [F]. It names
what the tool does: probe a change before making it.
