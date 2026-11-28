# Roadmap

Ordered by expected value. Nothing here is promised; issues and PRs move items up.

**0.2**
- Go and Rust import graphs (module-level), Java/Kotlin package-level.
- Copy-on-write dependency folders (APFS clones / reflinks) so tests can never write into the originals.
- `verify --related`: run only the tests ChangeProbe predicts, then widen on surprise.
- Symbol-level ripple beyond the first hop (follow re-exports and call sites).

**0.3**
- Optional LSP mode (when a language server is installed) for exact references.
- HTML/Mermaid ripple graph export for PR comments.
- GitHub Action: post `changeprobe diff --base` as a PR comment (no LLM needed).

**Later**
- Container-backed futures (network off) for untrusted repositories.
- Coverage-assisted test selection when a coverage report exists.

Out of scope: load testing, production migrations, anything that needs a hosted service.
