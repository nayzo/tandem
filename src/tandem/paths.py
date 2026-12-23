"""Where tandem keeps its config and state. XDG variables are honoured on Linux and macOS alike."""

from __future__ import annotations

import os
from pathlib import Path


def _xdg(variable: str, fallback: str) -> Path:
    value = os.environ.get(variable)
    base = Path(value) if value else Path.home() / fallback
    return base / "tandem"


def config_dir() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config")


def state_dir() -> Path:
    return _xdg("XDG_STATE_HOME", ".local/state")


def secure_state_dir() -> None:
    """The state folder holds runs, budgets, reservations and review snapshots: private to the user (0700), so the
    files inside need no mode of their own. A folder owned by someone else is left alone. Never raises."""
    state = state_dir()
    try:
        state.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = state.stat()
        if info.st_uid == os.getuid() and info.st_mode & 0o077:
            state.chmod(0o700)
    except OSError:
        pass


def claude_dir() -> Path:
    """Claude Code's config directory: CLAUDE_CONFIG_DIR when set, else ~/.claude."""
    custom = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(custom).expanduser() if custom else Path.home() / ".claude"


def runs_dir() -> Path:
    return state_dir() / "runs"


def current_dir() -> Path:
    return state_dir() / "current"


def catalog_file() -> Path:
    return state_dir() / "catalog.json"
