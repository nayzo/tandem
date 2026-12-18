"""Economy mode: when Claude's own quota runs low, Claude delegates as much as it can.

Sources, by priority:
1. forced: `tandem eco on [hours]` (expires by itself);
2. suspended: `tandem eco off`, until the current 5-hour window resets;
3. automatic: the latest Claude rate limits seen by the status line cross a threshold of `[eco]`.

Economy mode changes how much Claude delegates, never the budgets or the profiles.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path

from tandem import paths
from tandem.config import EcoSettings

DEFAULT_FORCE_HOURS = 5.0


@dataclass(frozen=True)
class EcoState:
    active: bool
    source: str  # forced, suspended, auto, off
    until: float | None
    why: str


def _forced() -> Path:
    return paths.state_dir() / "eco-until"


def _suspended() -> Path:
    return paths.state_dir() / "eco-off-until"


def _rate_file() -> Path:
    return paths.state_dir() / "claude-rate.json"


def _epoch(path: Path) -> float | None:
    try:
        value = float(path.read_text().strip())
    except (OSError, ValueError):
        return None
    if value <= time.time():
        path.unlink(missing_ok=True)
        return None
    return value


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def record_rate(rate_limits: dict) -> None:
    """Called by the status line with Claude Code's `rate_limits` payload."""
    if rate_limits:
        _write(_rate_file(), json.dumps({"at": time.time(), **rate_limits}))


def rate(settings: EcoSettings) -> dict:
    try:
        data = json.loads(_rate_file().read_text())
    except (OSError, ValueError):
        return {}
    return data if time.time() - data.get("at", 0) < settings.max_age_hours * 3600 else {}


def state(settings: EcoSettings) -> EcoState:
    now = time.time()
    forced = _epoch(_forced())
    if forced:
        return EcoState(True, "forced", forced, "forced by hand")
    suspended = _epoch(_suspended())
    if suspended:
        return EcoState(False, "suspended", suspended, "suspended by hand")
    limits = rate(settings)
    five, week = limits.get("five_hour") or {}, limits.get("seven_day") or {}
    week_pct, week_reset = week.get("used_percentage"), week.get("resets_at")
    if week_pct is not None and week_pct >= settings.weekly and week_reset and week_reset > now:
        return EcoState(True, "auto", week_reset, f"weekly Claude quota at {week_pct:.0f}%")
    five_pct, five_reset = five.get("used_percentage"), five.get("resets_at")
    if (five_pct is not None and five_pct >= settings.five_hour and five_reset
            and five_reset - now > settings.min_reset_minutes * 60):
        return EcoState(True, "auto", five_reset, f"5-hour Claude quota at {five_pct:.0f}%")
    return EcoState(False, "off", None, "")


def force(hours: float | None) -> float:
    until = time.time() + (hours or DEFAULT_FORCE_HOURS) * 3600
    _suspended().unlink(missing_ok=True)
    _write(_forced(), str(until))
    return until


def suspend(settings: EcoSettings) -> float:
    """Until the current 5-hour window resets, or 5 hours when it is unknown."""
    _forced().unlink(missing_ok=True)
    reset = (rate(settings).get("five_hour") or {}).get("resets_at")
    until = reset if reset and reset > time.time() else time.time() + DEFAULT_FORCE_HOURS * 3600
    _write(_suspended(), str(until))
    return until


def auto() -> None:
    _forced().unlink(missing_ok=True)
    _suspended().unlink(missing_ok=True)


def when(epoch: float) -> str:
    moment = datetime.fromtimestamp(epoch)
    if moment.date() == date.today():
        return moment.strftime("%H:%M")
    if moment.date() == date.today() + timedelta(days=1):
        return moment.strftime("tomorrow %H:%M")
    return moment.strftime("%Y-%m-%d %H:%M")
