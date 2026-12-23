"""Runs the delegate's command and stops its whole process group if tandem disappears without cleaning up (killed by
SIGKILL, out of memory, a closed terminal). Started as a script with `python -I`, so it imports nothing from tandem or
from the folder it runs in: standard library only.

Usage: guard.py <tandem pid> -- <command>...
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading

POLL_S = 1.0
GRACE_S = 5.0


def _code(returncode: int) -> int:
    return 128 - returncode if returncode < 0 else returncode


def _stop_group(child: subprocess.Popen) -> None:
    """SIGTERM to the group (this guard ignores it), a grace period, then SIGKILL to the group, this guard included.
    Only a guard that leads its own group signals it: otherwise just its child."""
    if os.getpgrp() != os.getpid():
        child.kill()
        return
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    try:
        os.killpg(os.getpgrp(), signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        child.wait(timeout=GRACE_S)
    except subprocess.TimeoutExpired:
        pass
    os.killpg(os.getpgrp(), signal.SIGKILL)


def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[1] != "--":
        print("usage: guard.py <tandem pid> -- <command>...", file=sys.stderr)
        return 2
    parent = int(argv[0])
    child = subprocess.Popen(argv[2:])  # stdin, stdout and stderr are inherited: tandem reads the runner directly
    # A thread waits for the child (Popen.wait with a timeout polls 20 times a second); this one checks tandem.
    done = threading.Event()
    threading.Thread(target=lambda: (child.wait(), done.set()), daemon=True).start()
    while not done.wait(POLL_S):
        if os.getppid() != parent:  # tandem is gone: this guard was handed to another parent
            _stop_group(child)
            return 1
    if os.getppid() != parent:  # the runner ended after tandem died: its children have no one left to stop them
        _stop_group(child)
    return _code(child.returncode)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
