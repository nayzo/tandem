"""Safe writes for files that two processes may change at once: settings.json, the config, small state files."""

from __future__ import annotations

import contextlib
import fcntl
import os
import tempfile
import threading
from pathlib import Path


def atomic_write(path: Path, text: str) -> None:
    """Write through a unique temporary file in the same folder, then rename: readers never see half a file, and the
    file keeps its permissions. A symbolic link (dotfiles) stays a link: its target is written."""
    if path.is_symlink():
        path = path.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode = path.stat().st_mode & 0o777
    except FileNotFoundError:
        mode = None
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


_held: dict[str, int] = {}
_guard = threading.Lock()
_owners: dict[str, threading.RLock] = {}


@contextlib.contextmanager
def locked(path: Path):
    """Exclusive lock for a read-modify-write of `path`, held on a side file `.<name>.lock`: between processes by
    flock, between threads by a lock per path; reentrant within one thread."""
    path.parent.mkdir(parents=True, exist_ok=True)
    key = str(path.parent.resolve() / path.name)
    with _guard:
        owner = _owners.setdefault(key, threading.RLock())
    with owner:
        if _held.get(key):
            _held[key] += 1
            try:
                yield
            finally:
                _held[key] -= 1
            return
        with open(path.parent / f".{path.name}.lock", "w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            _held[key] = 1
            try:
                yield
            finally:
                _held[key] = 0
                fcntl.flock(handle, fcntl.LOCK_UN)
