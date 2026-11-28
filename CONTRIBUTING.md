# Contributing

Thanks for helping. ChangeProbe has three rules that every change must keep:

1. **Standard library only.** No runtime dependencies. Python ≥ 3.8 syntax.
2. **Never write to the analysed project.** Experiments happen in futures, nowhere else.
3. **Evidence or it did not happen.** A new finding type must say whether it is `fact`, `run`,
   `inferred` or `unknown`, and a test must pin it.

## Setup

```bash
git clone <your fork> && cd changeprobe
cd tests && python3 -m unittest discover -s . -t .
```

Node ≥ 22.18 enables the TypeScript experiment tests (they are skipped otherwise).

## Benchmarks

```bash
python3 bench/accuracy.py          # ground-truth accuracy on the fixtures (deterministic, ~20 s)
python3 bench/perf.py              # indexing and query speed on synthetic repos
claude plugin eval . --scaffold --allow-tools Bash Read Grep Glob   # with/without plugin (uses your Claude plan)
```

If you change what ChangeProbe detects, add a fixture case in `bench/fixtures/` with a known outcome and
make `bench/accuracy.py` cover it. Please report benchmark numbers honestly in the PR, including regressions.

## Adding a language

Write `skills/changeprobe/scripts/changeprobe_lib/lang_<x>.py` returning the same record shape as `lang_js.parse`
(`imports`, `exports`, `env`, `routes`, `calls`, `dyn`, `mounts`, `main`, `err`), register the extension in
`index.lang_of`, add resolution in `graph.Project._add_import`, and add parser tests.

## Style

Small functions, comments only for the *why*, `python3 -m unittest` green, reports kept short: every
line of output costs the user tokens.
