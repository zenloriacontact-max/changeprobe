#!/usr/bin/env python3
"""ChangeProbe entry point: `python3 changeprobe.py <command> ...` (see `--help`)."""
import os
import sys

# Parse modern Python syntax with the newest interpreter on PATH (ChangeProbe itself needs only 3.8+).
# Only PATH interpreters are considered: never a binary shipped inside the analysed repository.
if sys.version_info < (3, 11) and not os.environ.get("CHANGEPROBE_NO_REEXEC"):
    import shutil
    for _v in ("3.14", "3.13", "3.12", "3.11"):
        _exe = shutil.which("python" + _v)
        if _exe and not os.path.realpath(_exe).startswith(os.path.realpath(os.getcwd()) + os.sep):
            os.environ["CHANGEPROBE_NO_REEXEC"] = "1"
            os.execv(_exe, [_exe] + sys.argv)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from changeprobe_lib.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
