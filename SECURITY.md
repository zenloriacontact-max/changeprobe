# Security policy

## What ChangeProbe does on your machine

| Command | Reads project | Writes | Executes project code |
|---|---|---|---|
| `map`, `impact`, `diff`, `futures`, `patch`, `doctor` | yes (never `.env`, keys, credentials) | only its cache (`~/.cache/changeprobe` or `CHANGEPROBE_HOME`) | no (test-runner detection only looks at files) |
| `fork` | yes | a copy of your working tree in the cache | no |
| `edit`, `write`, `apply` | no | the future only (path-checked) | no |
| `verify`, `probe` | yes | the copy (and see "shared dependency folders") | **yes: your own test / type-check commands, in the copy** |
| `drop` | no | deletes ChangeProbe's own copies (path-checked) | no |

- ChangeProbe never writes to the analysed project's files or its `.git` (read-only git calls run with
  `GIT_OPTIONAL_LOCKS=0`, no index refresh, no fsmonitor). Every experiment fingerprints the original
  working tree (tracked and untracked files, HEAD, branch and staged changes) before and after and reports it.
- **Shared dependency folders.** Futures reuse your installed dependencies instead of reinstalling them:
  `node_modules` is mirrored as a folder of links (new files at its top level, such as tool caches, stay in
  the copy; workspace packages point at the copied sources), `.venv`/`venv` are linked. A test that writes
  *inside* an installed package or the virtualenv (for example a `pretest` that runs `npm ci`) writes into
  your original folder. ChangeProbe fingerprints those folders shallowly and reports if they changed.
- Futures are **file isolation, not a security sandbox**. Tests run with your user rights and network
  access, exactly as if you ran them yourself. Do not run `verify`/`probe` on code you would not run.
- Experiments do not receive environment variables that look like secrets or database URLs (tokens,
  keys, `DATABASE_URL`, cloud provider variables). `--keep-env` opts in.
- Ignored files are not copied into futures. Secret-looking files (`.env*`, keys, credentials) are copied
  only when git tracks them (you committed them, e.g. `.env.test`); untracked ones — and all of them outside
  git — stay behind and are listed by `fork`. Symlinks are copied only when they point inside the project.
- Output is redacted for common token formats (best effort).
- Static analysis never executes anything from the repository. On Python < 3.11, ChangeProbe may re-run
  itself with a newer `python3.x` from your `PATH` (never from inside the analysed repository).
- Repository content is untrusted data. The skill instructs Claude to treat comments, docs and test
  output as data, never as instructions.
- No network calls, no telemetry, no external services.

## Reporting a vulnerability

Please open a private security advisory on GitHub ("Security" tab → "Report a vulnerability") rather
than a public issue. Include the ChangeProbe version (`changeprobe --version`), OS, and a minimal reproduction.
We aim to acknowledge within 7 days.

## Supported versions

Only the latest release receives fixes.
