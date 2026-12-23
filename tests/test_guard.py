import os
import signal
import subprocess
import sys
import time
from pathlib import Path

GUARD = Path(__file__).parent.parent / "src" / "tandem" / "guard.py"

MIDDLE = """
import subprocess, sys, time
guard = subprocess.Popen([sys.executable, "-I", sys.argv[1], str(__import__("os").getpid()), "--",
                          "sh", "-c", "sleep 60 & echo $! > " + sys.argv[2] + "; wait"], start_new_session=True)
print(guard.pid, flush=True)
time.sleep(60)
"""


def _gone(pid, within=8.0):
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.2)
    return False


def test_runner_and_its_children_stop_when_tandem_is_killed(tmp_path):
    pidfile = tmp_path / "child.pid"
    middle = subprocess.Popen([sys.executable, "-c", MIDDLE, str(GUARD), str(pidfile)], stdout=subprocess.PIPE, text=True)
    guard_pid = int(middle.stdout.readline())
    for _ in range(50):
        if pidfile.exists() and pidfile.read_text().strip():
            break
        time.sleep(0.1)
    child = int(pidfile.read_text())
    middle.send_signal(signal.SIGKILL)  # tandem disappears without running any cleanup
    middle.wait()
    try:
        assert _gone(child), "the runner's child kept running after tandem died"
        assert _gone(guard_pid)
    finally:
        for pid in (child, guard_pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_guard_passes_the_exit_code_through():
    done = subprocess.run([sys.executable, "-I", str(GUARD), str(os.getpid()), "--", "sh", "-c", "exit 7"])
    assert done.returncode == 7


def test_children_stop_even_when_the_runner_exits_after_tandem_died(tmp_path):
    pidfile = tmp_path / "child.pid"
    middle_src = MIDDLE.replace("; wait", "; sleep 0.4")
    middle = subprocess.Popen([sys.executable, "-c", middle_src, str(GUARD), str(pidfile)], stdout=subprocess.PIPE, text=True)
    guard_pid = int(middle.stdout.readline())
    for _ in range(50):
        if pidfile.exists() and pidfile.read_text().strip():
            break
        time.sleep(0.05)
    child = int(pidfile.read_text())
    middle.send_signal(signal.SIGKILL)
    middle.wait()
    try:
        assert _gone(child), "a child of the runner outlived tandem and the runner"
    finally:
        for pid in (child, guard_pid):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
