import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "skills", "changeprobe", "scripts"))
sys.path.insert(0, os.path.join(ROOT, "bench"))

# Every test run gets a private cache so nothing touches the user's ~/.cache/changeprobe.
_HOME = tempfile.mkdtemp(prefix="changeprobe-test-home-")
os.environ["CHANGEPROBE_HOME"] = _HOME


def write_tree(base, files):
    for rel, content in files.items():
        path = os.path.join(base, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:  # exact bytes, LF on every OS
            f.write(content)


def git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false",
                    "-c", "core.hooksPath=/dev/null", "-c", "init.defaultBranch=main", "-C", cwd, *args],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def make_repo(files, commit=True):
    d = tempfile.mkdtemp(prefix="changeprobe-test-")
    write_tree(d, files)
    git(d, "init", "-q")
    if commit:
        git(d, "add", "-A")
        git(d, "commit", "-q", "-m", "init")
    return d


def fixture(name):
    import make_fixture
    d = tempfile.mkdtemp(prefix="changeprobe-fx-")
    return make_fixture.build(name, os.path.join(d, name))


def node_strips_types():
    node = shutil.which("node")
    if not node:
        return False
    out = subprocess.run([node, "-e", "const x: number = 1; console.log(x)", "--input-type=module-typescript"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if out.returncode == 0:
        return True
    try:
        major, minor = [int(x) for x in subprocess.check_output([node, "-p", "process.versions.node"]).decode()
                        .split(".")[:2]]
    except (ValueError, subprocess.CalledProcessError):
        return False
    return (major, minor) >= (23, 6) or (major == 22 and minor >= 18)
