"""The test browser helpers clean up after themselves, also when the test process is killed."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# A child that starts a process group (a stand-in for the headless browser) and its watchdog, then
# dies at once without running any cleanup, the way a test run killed by a timeout does.
_CHILD = """
import os, subprocess, sys
sys.path.insert(0, sys.argv[1])
from tests.apply_support import _group_watchdog
proc = subprocess.Popen(
    ["sleep", "300"], start_new_session=True,
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
watchdog = _group_watchdog(proc.pid)
print(proc.pid, watchdog.pid, flush=True)
os._exit(0)
"""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:  # pragma: no cover - another user's process took the number
        return False
    out = subprocess.run(
        ["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True, check=False
    )
    return bool(out.stdout.strip()) and not out.stdout.strip().startswith("Z")


def test_the_watchdog_ends_the_browser_group_when_the_test_process_dies() -> None:
    child = subprocess.run(
        [sys.executable, "-c", _CHILD, str(ROOT)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    pid, watchdog = (int(part) for part in child.stdout.split())
    deadline = time.monotonic() + 15
    while (_alive(pid) or _alive(watchdog)) and time.monotonic() < deadline:
        time.sleep(0.2)
    try:
        assert not _alive(pid), "the stand-in browser outlived the killed test process"
        assert not _alive(watchdog), "the watchdog outlived the group it ended"
    finally:
        for group in (pid, watchdog):
            if _alive(group):
                os.killpg(group, signal.SIGKILL)
