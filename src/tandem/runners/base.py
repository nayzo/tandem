"""What a runner adapter provides to the common run loop in `tandem.runner`.

An adapter turns a delegation request into a command line, an environment and an optional stdin, and turns each JSON
event of the tool's output into updates the loop understands.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from tandem.config import Config
    from tandem.runner import RunRequest


@dataclass(frozen=True)
class Started:
    session_id: str


@dataclass(frozen=True)
class Action:
    line: str


@dataclass(frozen=True)
class Text:
    text: str


@dataclass(frozen=True)
class Tokens:
    input: int
    output: int
    reasoning: int
    cache_read: int


@dataclass(frozen=True)
class Failure:
    message: str


Update = Started | Action | Text | Tokens | Failure


class Adapter(Protocol):
    name: str

    def binary(self, config: Config) -> str | None:
        """Resolved path of the tool, or None when it is not installed."""

    def command(self, req: RunRequest, run_dir: Path) -> list[str]: ...

    usage_at_end: bool  # tokens arrive only when the run completes: an interrupted run is unmetered

    def env(self, req: RunRequest, run_dir: Path) -> dict[str, str]: ...

    def stdin(self, req: RunRequest, run_dir: Path) -> str | None: ...

    def parse(self, event: dict) -> list[Update] | None:
        """Updates of one event; None when the event is not one of the tool's known events."""
