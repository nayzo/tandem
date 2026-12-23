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
    cache_write: int = 0


@dataclass(frozen=True)
class StepStarted:
    pass


@dataclass(frozen=True)
class StepFinished:
    pass


@dataclass(frozen=True)
class Unmeasured:
    pass


def valid_counts(data: object, keys: tuple[str, ...]) -> bool:
    """Absent fields are allowed; present counts must be non-negative integers."""
    return isinstance(data, dict) and all(type(data[key]) is int and data[key] >= 0 for key in keys if key in data)


@dataclass(frozen=True)
class Failure:
    message: str


Update = Started | Action | Text | Tokens | StepStarted | StepFinished | Unmeasured | Failure


class Adapter(Protocol):
    name: str

    def binary(self, config: Config) -> str | None:
        """Resolved path of the tool, or None when it is not installed."""

    def command(self, req: RunRequest, run_dir: Path) -> list[str]: ...

    usage_at_end: bool  # tokens arrive only when the run completes: a run that never reported them is unmetered

    def env(self, req: RunRequest, run_dir: Path) -> dict[str, str]: ...

    def stdin(self, req: RunRequest, run_dir: Path) -> str | None: ...

    def parse(self, event: dict) -> list[Update] | None:
        """Updates of one event; None when the event is not one of the tool's known events."""
