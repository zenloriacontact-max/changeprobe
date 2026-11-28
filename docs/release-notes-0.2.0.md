**ChangeProbe 0.2.0 — Forkcast is now ChangeProbe**

The project was renamed because "Forkcast" is used by several unrelated projects. Nothing else changed in behaviour.

- Install: `claude plugin marketplace add zenloriacontact-max/changeprobe` then `claude plugin install changeprobe@changeprobe`.
- Upgrading from Forkcast: `claude plugin uninstall forkcast@forkcast && claude plugin marketplace remove forkcast`, then install as above. Optional cleanup: `rm -rf ~/.cache/forkcast`.
- Renamed: skill `changeprobe`, CLI `changeprobe.py`, cache `~/.cache/changeprobe`, `CHANGEPROBE_HOME`, `.changeprobe.json`.
- Windows: all tests now pass in CI.

Benchmarks: docs/BENCHMARKS.md · Limits: skills/changeprobe/reference/LIMITS.md · Security: SECURITY.md
