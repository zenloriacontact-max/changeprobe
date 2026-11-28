"""Detect, run and parse a project's own checks (tests, type-check), and diff two runs."""
from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time

from . import repo

DEFAULT_TIMEOUT = 600
_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

FAILURE_PATTERNS = [
    ("pytest", re.compile(r"^(?:FAILED|ERROR)\s+(\S+?)(?:\s+-\s+.*)?$")),
    ("unittest", re.compile(r"^(?:FAIL|ERROR):\s+(\S+)\s+\(([\w.]+)\)")),
    ("jest-file", re.compile(r"^\s*FAIL\s+(\S+\.\w+)")),
    ("jest-test", re.compile(r"^\s*●\s+(.+?)\s*$")),
    ("vitest", re.compile(r"^\s*(?:×|✗|✕)\s+(.+?)(?:\s+\d+ms)?\s*$")),
    ("tap", re.compile(r"^\s*not ok \d+\s*-?\s*(.+?)\s*(?:#\s*(?!TODO|SKIP).*)?$")),
    ("node-spec", re.compile(r"^\s*✖\s+(.+?)(?:\s+\([\d.]+m?s\))?\s*$")),
    ("go-test", re.compile(r"^\s*--- FAIL: (\S+)")),
    ("go-pkg", re.compile(r"^FAIL\s+(\S+)\s+[\d.]+s")),
    ("cargo", re.compile(r"^test (\S+) \.\.\. FAILED")),
    ("tsc", re.compile(r"^(.+?)\(\d+,\d+\): error (TS\d+): (.*)$")),
    ("tsc-pretty", re.compile(r"^(.+?):\d+:\d+ - error (TS\d+): (.*)$")),
]
_IGNORE_IDS = re.compile(r"^(failing tests:?|tests? suite failed to run|\d+ (tests?|failed).*|\((errors|failures|skipped)=.*)$", re.I)


# ---------------------------------------------------------------------------- detection
def _pm(root):
    for lock, pm in (("pnpm-lock.yaml", "pnpm"), ("yarn.lock", "yarn"), ("bun.lockb", "bun"), ("bun.lock", "bun")):
        if os.path.exists(os.path.join(root, lock)):
            return pm
    return "npm"


def _python(root):
    for v in (".venv", "venv"):
        for exe in ("bin/python", "Scripts/python.exe"):
            p = os.path.join(root, v, exe)
            if os.path.exists(p):
                return os.path.join(v, exe)
    return "python3" if sys.platform != "win32" else "python"


def _pytest_installed(root, py):
    """Decide whether pytest is available WITHOUT executing anything (detection must stay read-only)."""
    import glob
    if "/" in py or "\\" in py:  # project virtualenv: look for the installed package
        venv = os.path.join(root, py.replace("\\", "/").split("/")[0])
        return bool(glob.glob(os.path.join(venv, "lib", "python*", "site-packages", "pytest")) or
                    glob.glob(os.path.join(venv, "Lib", "site-packages", "pytest")))
    import importlib.util
    return importlib.util.find_spec("pytest") is not None


def detect(root):
    """Return [{name, cmd, runner}] — the project's own commands, never invented ones. Executes nothing."""
    cfg = os.path.join(root, ".changeprobe.json")
    if os.path.exists(cfg):
        try:
            with open(cfg, encoding="utf-8") as f:
                data = json.load(f)
            out = []
            items = data.get("checks", []) if isinstance(data, dict) else []
            for i, c in enumerate(items if isinstance(items, list) else []):
                if isinstance(c, str):
                    out.append({"name": "check%d" % (i + 1), "cmd": c, "runner": "custom"})
                elif isinstance(c, dict) and isinstance(c.get("cmd"), str):
                    out.append({"name": c.get("name") or "check%d" % (i + 1), "cmd": c["cmd"], "runner": "custom"})
            if out:
                return out
        except (OSError, ValueError):
            pass
    checks = []
    pkg = os.path.join(root, "package.json")
    if os.path.exists(pkg):
        try:
            with open(pkg, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            data = {}
        data = data if isinstance(data, dict) else {}
        scripts = data.get("scripts") if isinstance(data.get("scripts"), dict) else {}
        scripts = {k: v for k, v in scripts.items() if isinstance(v, str)}
        deps = {}
        for key in ("devDependencies", "dependencies"):
            if isinstance(data.get(key), dict):
                deps.update(data[key])
        pm = _pm(root)
        test = scripts.get("test", "")
        if test and "no test specified" not in test:
            runner = next((r for r in ("vitest", "jest", "mocha", "ava", "playwright") if r in test), None)
            if runner is None and "node --test" in test:
                runner = "node-test"
            runner = runner or next((r for r in ("vitest", "jest", "mocha") if r in deps), "unknown")
            checks.append({"name": "tests", "cmd": "%s test" % pm if pm != "npm" else "npm test --silent",
                           "runner": runner})
        tc = next((n for n in ("typecheck", "type-check", "check-types", "types", "tsc") if n in scripts), None)
        if tc:
            checks.append({"name": "typecheck", "cmd": "%s run %s" % (pm, tc), "runner": "tsc"})
        elif os.path.exists(os.path.join(root, "tsconfig.json")) and \
                os.path.exists(os.path.join(root, "node_modules", ".bin", "tsc")):
            checks.append({"name": "typecheck", "cmd": "node_modules/.bin/tsc --noEmit -p .", "runner": "tsc"})
    py_markers = [f for f in ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "pytest.ini",
                              "tox.ini", "conftest.py") if os.path.exists(os.path.join(root, f))]
    has_py_tests = os.path.isdir(os.path.join(root, "tests")) or os.path.isdir(os.path.join(root, "test"))
    if py_markers or (has_py_tests and not checks):
        py = _python(root)
        blob = ""
        for f in py_markers:
            try:
                with open(os.path.join(root, f), encoding="utf-8", errors="replace") as fh:
                    blob += fh.read(200000)
            except OSError:
                pass
        wants_pytest = "pytest" in blob or os.path.exists(os.path.join(root, "conftest.py"))
        if wants_pytest:  # the project asks for pytest: use it; a missing install shows up as an error, not a pass
            checks.append({"name": "pytest", "cmd": "%s -m pytest -q -rfE -p no:cacheprovider" % py,
                           "runner": "pytest"})
        elif has_py_tests or py_markers:
            start = "tests" if os.path.isdir(os.path.join(root, "tests")) else (
                "test" if os.path.isdir(os.path.join(root, "test")) else ".")
            checks.append({"name": "unittest", "cmd": "%s -m unittest discover -s %s -t ." % (py, start),
                           "runner": "unittest"})
    if os.path.exists(os.path.join(root, "go.mod")):
        checks.append({"name": "go-test", "cmd": "go test ./...", "runner": "go"})
    if os.path.exists(os.path.join(root, "Cargo.toml")):
        checks.append({"name": "cargo-test", "cmd": "cargo test", "runner": "cargo"})
    if not checks and os.path.exists(os.path.join(root, "Makefile")):
        try:
            with open(os.path.join(root, "Makefile"), encoding="utf-8", errors="replace") as f:
                if re.search(r"^test:", f.read(), re.M):
                    checks.append({"name": "make-test", "cmd": "make test", "runner": "make"})
        except OSError:
            pass
    return checks


def checks_key(checks):
    return hashlib.sha1(json.dumps([c["cmd"] for c in checks]).encode()).hexdigest()[:12]


# ---------------------------------------------------------------------------- running
_WITHHELD = re.compile(
    r"(SECRET|TOKEN|PASSWORD|PASSWD|API_?KEY|PRIVATE|CREDENTIAL|DATABASE_URL|DB_URL|_DSN$|CONNECTION_STRING"
    r"|^AWS_|^GCP_|^GOOGLE_APPLICATION|^AZURE_|^STRIPE_|^OPENAI_|^ANTHROPIC_|^SUPABASE_|^FIREBASE_|^VERCEL_|^NETLIFY_)",
    re.IGNORECASE)


def withheld_env():
    """Names of environment variables experiments do not receive (unless --keep-env)."""
    return sorted(k for k in os.environ if _WITHHELD.search(k))


def _env(cwd, keep_env=False):
    env = dict(os.environ)
    if not keep_env:
        for k in withheld_env():
            env.pop(k, None)  # experiments must not reach real databases or paid APIs by accident
    env.update({"CI": "1", "NO_COLOR": "1", "FORCE_COLOR": "0", "PYTHONDONTWRITEBYTECODE": "1",
                "CHANGEPROBE_EXPERIMENT": "1", "NODE_DISABLE_COLORS": "1"})
    paths = [cwd] + ([os.path.join(cwd, "src")] if os.path.isdir(os.path.join(cwd, "src")) else [])
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    return env


def normalize_output(text, cwd):
    text = _ANSI.sub("", text).replace("\r\n", "\n")
    for p in {cwd, os.path.realpath(cwd)}:
        text = text.replace(p + os.sep, "").replace(p, "<root>")
    return text


RUNNER_PATTERNS = {
    "pytest": {"pytest"}, "unittest": {"unittest"}, "jest": {"jest-file", "jest-test"},
    "vitest": {"vitest", "jest-file"}, "node-test": {"tap", "node-spec"}, "mocha": {"tap", "node-spec"},
    "go": {"go-test", "go-pkg"}, "cargo": {"cargo"}, "tsc": {"tsc", "tsc-pretty"},
}


def parse_failures(text, runner=None):
    ids = set()
    allowed = RUNNER_PATTERNS.get(runner)
    for line in text.splitlines():
        line = line.rstrip()
        for name, pat in FAILURE_PATTERNS:
            if allowed and name not in allowed:
                continue
            m = pat.match(line)
            if not m:
                continue
            if name == "unittest":
                test, where = m.group(1), m.group(2)
                fid = where if where.endswith("." + test) else "%s.%s" % (where, test)
            elif name in ("tsc", "tsc-pretty"):
                fid = "%s: %s %s" % (m.group(1).strip(), m.group(2), m.group(3).strip()[:80])
            else:
                fid = m.group(1).strip()
            if fid and not _IGNORE_IDS.match(fid):
                ids.add(fid[:200])
            break
    return ids


def run_check(check, cwd, timeout=DEFAULT_TIMEOUT, keep_env=False):
    t0 = time.time()
    kwargs = {}
    if os.name == "posix":
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(check["cmd"], shell=True, cwd=cwd, env=_env(cwd, keep_env), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kwargs)
    except OSError as exc:
        return {"name": check["name"], "cmd": check["cmd"], "status": "error", "rc": 127, "seconds": 0,
                "failures": [], "tail": str(exc)}
    try:
        out, _ = proc.communicate(timeout=timeout)
        status = None
    except subprocess.TimeoutExpired:
        if os.name == "posix":
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
        else:
            proc.kill()
        try:
            out, _ = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:  # a grandchild escaped the group and holds the pipe
            for pipe in (proc.stdout,):
                try:
                    pipe.close()
                except OSError:
                    pass
            out = b""
        status = "timeout"
    text = normalize_output(out.decode("utf-8", "replace"), cwd)
    rc = proc.returncode
    # a passing run has no failures, whatever its log says ("ERROR db - retry" in a green run)
    failures = sorted(parse_failures(text, check.get("runner"))) if rc != 0 else []
    if status is None:
        status = "pass" if rc == 0 else ("fail" if failures else "error")
    return {"name": check["name"], "cmd": check["cmd"], "status": status, "rc": rc,
            "seconds": round(time.time() - t0, 2), "failures": failures,
            "tail": repo.redact(text[-6000:])[-3000:]}


def compare(base_runs, new_runs):
    """Diff two lists of run results by check name."""
    base = {r["name"]: r for r in base_runs}
    out = {"checks": [], "new_failures": [], "fixed": [], "status": "clean"}
    inconclusive = False
    for r in new_runs:
        b = base.get(r["name"])
        entry = {"name": r["name"], "cmd": r["cmd"], "before": b["status"] if b else "missing",
                 "after": r["status"], "seconds": r["seconds"]}
        if b is None or b["status"] in ("error", "timeout"):
            entry["note"] = "baseline did not produce a usable result; differences cannot be attributed"
            inconclusive = True
            if b is not None and r["status"] == "pass":
                entry["note"] = "baseline was broken; the change makes this check pass"
        else:
            new = sorted(set(r["failures"]) - set(b["failures"]))
            fixed = sorted(set(b["failures"]) - set(r["failures"]))
            if r["status"] in ("error", "timeout"):
                # the run crashed or hung: its missing test ids prove nothing was fixed
                fixed = []
                new = new or ["<%s: %s (exit %s)>" % (r["name"], r["status"], r["rc"])]
            elif b["status"] == "pass" and r["status"] == "fail" and not new:
                new = ["<%s: %s (exit %s)>" % (r["name"], r["status"], r["rc"])]
            if r["status"] == "timeout":
                inconclusive = True
            entry["new"] = new
            entry["fixed"] = fixed
            entry["still_failing"] = sorted(set(r["failures"]) & set(b["failures"]))
            out["new_failures"] += [{"check": r["name"], "id": i} for i in new]
            out["fixed"] += [{"check": r["name"], "id": i} for i in fixed]
            if new or r["status"] != "pass":
                entry["tail"] = r["tail"][-1500:]
        out["checks"].append(entry)
    if out["new_failures"]:
        out["status"] = "broke"
    elif inconclusive:
        out["status"] = "inconclusive"
    elif out["fixed"]:
        out["status"] = "improved"
    return out


def failure_files(failure_ids, test_files, root=None):
    """Map runner failure ids back to test files.

    Path-like ids (pytest, TAP, jest FAIL lines) match by path or dotted module. Name-only ids
    (node spec, vitest, jest titles) match when the test title appears literally in exactly one
    test file — an inferred link, which is why ambiguous titles are left unmapped.
    """
    hits = set()
    texts = None
    for fid in failure_ids:
        found = set()
        for t in test_files:
            dotted = os.path.splitext(t)[0].replace("/", ".")
            if t in fid or re.search(r"(^|\W)%s($|\W)" % re.escape(dotted), fid) or \
                    (fid.startswith("<root>/") and fid[7:].startswith(t)):
                found.add(t)
        if not found and root:
            if texts is None:
                texts = {}
                for t in test_files:
                    try:
                        with open(os.path.join(root, t), encoding="utf-8", errors="replace") as f:
                            texts[t] = f.read(500000)
                    except OSError:
                        texts[t] = ""
            title = re.split(r"\s+(?:›|>|▶)\s+", fid)[-1].strip()
            if len(title) >= 4:
                cands = {t for t, txt in texts.items() if title in txt}
                if len(cands) == 1:
                    found = cands
        hits |= found
    return hits
