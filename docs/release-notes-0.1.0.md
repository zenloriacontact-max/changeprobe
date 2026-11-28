**Forkcast 0.1.0 — predict before you change** (the project is now ChangeProbe)

ChangeProbe answers "what happens if I change X?" for Claude Code with evidence instead of guesses.

- `impact` — dependents, tests, features and hidden couplings of a file, symbol, package, env var or route.
- `diff` — what your working tree, branch or PR breaks: removed exports still imported, routes still called, undocumented env vars, files you usually change together but forgot.
- `fork` / `verify` — try the change in an isolated copy and diff your real test results against an untouched baseline. The original project is fingerprinted before and after.
- `probe` — break a file in a copy and see which tests really depend on it at runtime, including dependencies static analysis cannot see.

Zero dependencies (Python ≥ 3.8 standard library). JavaScript/TypeScript and Python import graphs; history, text and experiments for every language. Tested on macOS and Linux (CI); Windows experimental. See BENCHMARKS.md for honest numbers and LIMITS.md for what it cannot see.

Benchmarks: docs/BENCHMARKS.md · Limits: skills/changeprobe/reference/LIMITS.md · Security: SECURITY.md
