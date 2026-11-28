"""Project discovery: root, file listing, sensitive-file policy, fingerprints, cache paths."""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys

# Directories never walked when the project is not a git repository.
DEFAULT_IGNORES = {
    ".git", "node_modules", ".venv", "venv", "__pycache__", ".mypy_cache", ".pytest_cache",
    ".tox", ".nox", "dist", "build", ".next", ".nuxt", ".svelte-kit", "target", "coverage",
    ".turbo", ".cache", ".idea", ".vscode", ".gradle", "Pods", "DerivedData", ".parcel-cache",
}

# Dependency directories that futures link to instead of copying (they are big and read-mostly).
DEP_DIRS = ("node_modules", ".venv", "venv", ".yarn")

MAX_PARSE_BYTES = 1_000_000

_SENSITIVE = re.compile(
    r"(^|/)("
    r"\.env(\.[^/]*)?"                      # .env, .env.local, .env.production ...
    r"|[^/]*\.(pem|key|p12|pfx|keystore|jks|der|crt)"
    r"|id_(rsa|dsa|ecdsa|ed25519)[^/]*"
    r"|\.npmrc|\.pypirc|\.netrc|\.git-credentials"
    r"|credentials(\.(json|ya?ml|toml|ini|txt|cfg|conf))?"
    r"|secrets?(\.(json|ya?ml|toml|ini|txt|cfg|conf))?"
    r"|[^/]*\.tfstate(\.backup)?"
    r")$",
    re.IGNORECASE,
)
_ENV_TEMPLATE = re.compile(r"(^|/)\.env\.(example|sample|template|dist|defaults)$", re.IGNORECASE)


def tracked_files(root):
    """Set of files tracked by git (empty outside git)."""
    rc, out = git(root, "ls-files", "-z")
    return set(out.split("\0")) - {""} if rc == 0 else set()


def is_sensitive(rel: str) -> bool:
    """True for files whose content ChangeProbe must never read (secrets, keys, real .env files)."""
    if _ENV_TEMPLATE.search(rel):
        return False
    return bool(_SENSITIVE.search(rel))


def run(cmd, cwd=None, input_bytes=None, timeout=60):
    """Run a command without a shell. Returns (returncode, stdout_text). Never raises on failure."""
    try:
        p = subprocess.run(
            cmd, cwd=cwd, input=input_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=timeout,
        )
        out = p.stdout.decode("utf-8", "replace")
        if p.returncode != 0:  # keep the reason: error messages built from this output must not be empty
            out += p.stderr.decode("utf-8", "replace")
        return p.returncode, out
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)


# Read-only git: GIT_OPTIONAL_LOCKS=0 keeps index refreshes in memory; no fsmonitor hook from repo config.
_GIT_SAFE = ["-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false"]


def run_env(extra):
    env = dict(os.environ)
    env.update(extra)
    return env


def git(root, *args, timeout=60):
    try:
        p = subprocess.run(["git", *_GIT_SAFE, "-C", root, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           timeout=timeout, env=run_env({"GIT_OPTIONAL_LOCKS": "0"}))
        return p.returncode, p.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)


def find_root(start: str):
    """Return (root, is_git). Root is the git top-level when inside a repository."""
    start = os.path.abspath(start)
    if not os.path.isdir(start):
        start = os.path.dirname(start)
    rc, out = git(start, "rev-parse", "--show-toplevel")
    if rc == 0 and out.strip():
        return os.path.realpath(out.strip()), True
    return os.path.realpath(start), False


def _inside_cache(root):
    """Repo-relative prefix of the ChangeProbe cache when it lives inside the project (else None)."""
    try:
        rel = os.path.relpath(os.path.realpath(cache_home()), os.path.realpath(root))
    except ValueError:  # different drives on Windows
        return None
    return None if rel.startswith("..") else rel.replace(os.sep, "/").rstrip("/") + "/"


def list_files(root: str, is_git: bool):
    """Repo-relative POSIX paths of regular files: tracked + untracked, minus ignored files.

    The ChangeProbe cache is excluded when CHANGEPROBE_HOME points inside the project, so futures never
    copy themselves recursively.
    """
    skip = _inside_cache(root)
    files = [f for f in _list_files(root, is_git) if not (skip and (f + "/").startswith(skip))]
    return files


def _list_files(root: str, is_git: bool):
    files = []
    if is_git:
        rc, out = git(root, "ls-files", "-z", "-co", "--exclude-standard", timeout=120)
        if rc == 0:
            seen = set()
            for rel in out.split("\0"):
                if not rel or rel in seen:
                    continue
                seen.add(rel)
                full = os.path.join(root, rel)
                if os.path.isfile(full) and not os.path.islink(full):
                    files.append(rel)
            files.sort()
            return files
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in DEFAULT_IGNORES)
        for name in sorted(filenames):
            full = os.path.join(dirpath, name)
            if os.path.islink(full):
                continue
            files.append(os.path.relpath(full, root).replace(os.sep, "/"))
    files.sort()
    return files


def fingerprint(root: str, files) -> str:
    """Stat-based fingerprint of the given files (path, size, mtime). Cheap; used to prove isolation."""
    h = hashlib.sha256()
    if os.path.exists(os.path.join(root, ".git")):
        # commits, checkouts and staging in the user's repo (semantic: a `git status` refresh by an IDE
        # rewrites .git/index without changing anything, so raw index stats would raise false alarms)
        for args in (("rev-parse", "-q", "--verify", "HEAD"), ("symbolic-ref", "-q", "HEAD"),
                     ("diff", "--cached", "--name-status", "-z")):
            h.update(git(root, *args)[1].encode("utf-8", "replace") + b"\n")
    for rel in files:
        try:
            st = os.stat(os.path.join(root, rel))
            h.update(("%s\0%d\0%d\n" % (rel, st.st_size, st.st_mtime_ns)).encode())
        except OSError:
            h.update(("%s\0missing\n" % rel).encode())
    return h.hexdigest()


def read_text(root: str, rel: str):
    """Read a project file as text, or None if sensitive, binary, too large or unreadable."""
    if is_sensitive(rel):
        return None
    full = os.path.join(root, rel)
    try:
        if os.path.getsize(full) > MAX_PARSE_BYTES:
            return None
        with open(full, "rb") as f:
            data = f.read()
    except OSError:
        return None
    if b"\0" in data[:8192]:
        return None
    return data.decode("utf-8", "replace")


def cache_home() -> str:
    env = os.environ.get("CHANGEPROBE_HOME")
    if env:
        return os.path.abspath(env)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "changeprobe")
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "changeprobe")


def project_cache_dir(root: str) -> str:
    """Per-project cache directory, outside the project so analysis never writes into it."""
    real = os.path.realpath(root)
    digest = hashlib.sha1(real.encode("utf-8")).hexdigest()[:12]
    name = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(real)) or "root"
    sub = os.path.join("projects", "%s-%s" % (name, digest))
    path = os.path.join(cache_home(), sub)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        # read-only home (sandboxes, CI): fall back to the system temp dir, still outside the project
        import tempfile
        path = os.path.join(tempfile.gettempdir(), "changeprobe-%s" % (os.getuid() if hasattr(os, "getuid") else "u"), sub)
        os.makedirs(path, exist_ok=True)
    return path


_SECRET_PATTERNS = [
    re.compile(r"\b(sk|pk|rk)_(live|test)_[A-Za-z0-9]{8,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)(?<![A-Z0-9_.-])[A-Z0-9_.-]*(password|passwd|secret|token|api[_-]?key|private[_-]?key)[A-Z0-9_]*['\"]?\s*[=:]\s*['\"]?[^\s'\",]{6,}"),
    re.compile(r"(?i)\b[a-z][a-z0-9+.-]*://[^\s:/@]+:[^\s@/]+@"),
]


def redact(text: str) -> str:
    """Mask secret-looking values before anything is printed (test output can echo env values)."""
    for pat in _SECRET_PATTERNS:
        text = pat.sub("[REDACTED]", text)
    return text
