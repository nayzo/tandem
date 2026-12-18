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
