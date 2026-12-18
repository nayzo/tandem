"""Runner adapters: the tools a delegation can run through."""

from __future__ import annotations

from tandem.runners.base import Adapter


def get(runner: str) -> Adapter:
    if runner == "opencode":
        from tandem.runners.opencode import ADAPTER
    elif runner == "codex":
        from tandem.runners.codex import ADAPTER
    else:
        raise ValueError(f"unknown runner {runner!r}")
    return ADAPTER
