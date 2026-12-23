"""Daily spend, from the runs of today plus what running delegations may still spend.

Costs are estimates: tokens reported by OpenCode times the catalog prices, never the provider's invoice. Each running
delegation reserves its worst case (`max_tokens` at the output price) in `<state dir>/current/<pid>.json`, so parallel
delegations are counted before they spend.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
from datetime import datetime
from pathlib import Path

from tandem import fileio, paths
from tandem.catalog import ModelInfo
from tandem.config import Config, Profile
from tandem.selection import Choice


class BudgetExceeded(Exception):
    pass


def total_tokens(tokens: dict[str, int]) -> int:
    return sum(int(tokens.get(k, 0)) for k in ("input", "cache_read", "cache_write", "output", "reasoning"))


def estimate_cost(tokens: dict[str, int], info: ModelInfo) -> float | None:
    if info.input_price is None or info.output_price is None:
        return None
    cache_price = info.input_price if info.cache_price is None else info.cache_price
    cache_write_price = info.input_price if info.cache_write_price is None else info.cache_write_price
    writing = int(tokens.get("output", 0)) + int(tokens.get("reasoning", 0))
    return (int(tokens.get("input", 0)) * info.input_price + int(tokens.get("cache_read", 0)) * cache_price
            + int(tokens.get("cache_write", 0)) * cache_write_price + writing * info.output_price) / 1_000_000


def worst_case_cost(max_tokens: int | None, info: ModelInfo) -> float | None:
    """Every token at the highest known price: an upper bound whatever the mix turns out to be."""
    if max_tokens is None or info.output_price is None:
        return None
    prices = [p for p in (info.input_price, info.output_price, info.cache_price, info.cache_write_price) if p is not None]
    return max_tokens * max(prices) / 1_000_000


def worst_case(profile: Profile, info: ModelInfo) -> tuple[int | None, float | None]:
    if profile.max_tokens is None:
        return None, None
    cost = None if info.output_price is None else profile.max_tokens * info.output_price / 1_000_000
    return profile.max_tokens, cost


def spent_today() -> tuple[int, float, bool]:
    tokens, cost, unknown, _ = _spent(datetime.now().strftime("%Y%m%d-"))
    return tokens, cost, unknown


def _spent(prefix: str) -> tuple[int, float, bool, set[str]]:
    """Today's spend, and the run folders it counted (so their reservations are not counted again)."""
    tokens, cost, unknown, counted = 0, 0.0, False, set()
    runs = paths.runs_dir()
    if not runs.is_dir():
        return 0, 0.0, False, counted
    for run in runs.glob(prefix + "*"):
        try:
            meta = json.loads((run / "meta.json").read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(meta, dict):
            continue
        counted.add(str(run))
        tokens += total_tokens(meta.get("tokens") or {})
        if meta.get("unmetered"):
            if meta.get("cost") is not None:
                cost += float(meta["cost"])
            elif total_tokens(meta.get("tokens") or {}) and meta.get("billing") != "subscription":
                unknown = True
            tokens += int(meta.get("assumed_tokens") or 0)
            if meta.get("assumed_cost") is not None:
                cost += float(meta["assumed_cost"])
            elif meta.get("billing") != "subscription":
                unknown = True
            continue
        if meta.get("cost") is None:
            # A subscription run has no price by nature: not a gap in the estimate.
            unknown = unknown or (bool(meta.get("tokens")) and meta.get("billing") != "subscription")
        else:
            cost += float(meta["cost"])
    return tokens, round(cost, 6), unknown, counted


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _entry(pid: int) -> Path:
    return paths.current_dir() / f"{pid}.json"


@contextlib.contextmanager
def admission_lock():
    """Inter-process lock around 'check running delegations and budget, then reserve'."""
    paths.state_dir().mkdir(mode=0o700, parents=True, exist_ok=True)  # a first delegation creates it private
    paths.secure_state_dir()
    with open(paths.state_dir() / "admission.lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def reserve(pid: int, tokens: int | None, cost: float | None, meta: dict | None = None) -> None:
    paths.current_dir().mkdir(parents=True, exist_ok=True)
    payload = {**(meta or {}), "pid": pid, "reserved_tokens": tokens or 0, "reserved_cost": cost or 0.0}
    tmp = paths.current_dir() / f".{pid}.tmp"  # never read half-written: running() only globs *.json
    tmp.write_text(json.dumps(payload))
    tmp.replace(_entry(pid))


def release(pid: int) -> None:
    """Under the admission lock: a check never reads the spend before a run's meta.json and the reservations after its
    release, which would count that run nowhere."""
    with admission_lock():
        _entry(pid).unlink(missing_ok=True)


def _finished(run_dir: str | None) -> bool:
    """The run wrote its final record (a meta.json with a status): its spend is counted from there."""
    if not run_dir:
        return False
    try:
        return bool(json.loads((Path(run_dir) / "meta.json").read_text()).get("status"))
    except (OSError, ValueError, AttributeError):
        return False


def _reconcile(entry: dict) -> bool:
    """A delegation killed before its final record still spent: record its reservation as its cost. False when that
    record could not be written, so the reservation is kept."""
    run_dir = entry.get("run_dir")
    if not run_dir or not Path(run_dir).is_dir() or _finished(run_dir):
        return True
    meta = {key: entry.get(key) for key in ("mode", "profile", "model", "effort", "runner")}
    meta.update({"status": "interrupted", "tokens": {}, "cost": None, "unmetered": True,
                 "assumed_tokens": int(entry.get("reserved_tokens") or 0),
                 "assumed_cost": float(entry.get("reserved_cost") or 0.0)})
    try:
        fileio.atomic_write(Path(run_dir) / "meta.json", json.dumps(meta, indent=2))
    except OSError:
        return False
    return True


def running(reconcile: bool = True) -> list[dict]:
    """Live delegations; entries of dead processes are recorded as spent and removed (unless `reconcile` is False,
    for a read that must change nothing)."""
    entries = []
    current = paths.current_dir()
    if not current.is_dir():
        return entries
    for path in current.glob("*.json"):
        try:
            data = json.loads(path.read_text())
            pid = int(data["pid"])
        except (FileNotFoundError, json.JSONDecodeError, KeyError, ValueError):
            if reconcile:
                path.unlink(missing_ok=True)
            continue
        if _alive(pid):
            entries.append(data)
        elif reconcile and _reconcile(data):
            path.unlink(missing_ok=True)
        elif reconcile:
            entries.append(data)  # its record could not be written: keep counting its reservation
    return entries


def _started_on(entry: dict, day: str) -> bool:
    """A delegation's spend belongs to the day it started, the day its run folder is named after (where its final
    record will be counted); one with neither counts (the safe side)."""
    name = Path(entry.get("run_dir") or "").name
    if len(name) >= 9 and name[:8].isdigit() and name[8] == "-":
        return name[:9] == day
    try:
        return datetime.fromtimestamp(float(entry["started"])).strftime("%Y%m%d-") == day
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return True


def reserved(exclude_pid: int | None = None, entries: list[dict] | None = None,
             counted: set[str] | None = None, day: str | None = None) -> tuple[int, float]:
    """What live delegations may still spend, except the runs whose record the spend already `counted`, and, with
    `day`, those started another day (their spend belongs to that day's budget)."""
    tokens, cost = 0, 0.0
    for entry in running() if entries is None else entries:
        if entry["pid"] == exclude_pid or (counted is not None and entry.get("run_dir") in counted):
            continue
        if day is not None and not _started_on(entry, day):
            continue
        tokens += int(entry.get("reserved_tokens", 0))
        cost += float(entry.get("reserved_cost", 0.0))
    return tokens, round(cost, 6)


def check(config: Config, profile: Profile, choice: Choice, over_budget: bool, reconcile: bool = True) -> list[str]:
    """Warnings to show; raises BudgetExceeded when today's spend, reservations and this worst case pass a budget."""
    warnings: list[str] = []
    if config.daily_budget is None and config.daily_token_budget is None:
        return warnings
    # Live delegations first (dead ones become spend), then the spend: each run is counted once, as one or the other.
    entries = running(reconcile=reconcile)
    today = datetime.now().strftime("%Y%m%d-")
    spent_tokens, spent_cost, unknown, counted = _spent(today)
    held_tokens, held_cost = reserved(exclude_pid=os.getpid(), entries=entries, counted=counted, day=today)
    worst_tokens, worst_cost = worst_case(profile, choice.info)
    if worst_tokens is None:
        if config.hard_daily_budget:
            raise BudgetExceeded(f"profile {profile.name} has no max_tokens: a hard budget needs every delegation bounded "
                                 f"(set max_tokens in [profiles.{profile.name}])")
        warnings.append(f"profile {profile.name} has no max_tokens: this delegation is not bounded by the daily budget")
    problems = []
    if config.daily_token_budget is not None:
        planned = spent_tokens + held_tokens + (worst_tokens or 0)
        if planned > config.daily_token_budget:
            problems.append(f"tokens: {spent_tokens} spent + {held_tokens} reserved + {worst_tokens or 0} worst case > {config.daily_token_budget}")
    if config.daily_budget is not None and choice.rule != "subscription":
        if choice.info.output_price is None:
            warnings.append(f"price of {choice.model} unknown: only the token budget applies to it")
        else:
            planned_cost = spent_cost + held_cost + (worst_cost or 0.0)
            if planned_cost > config.daily_budget:
                problems.append(f"cost: {spent_cost:.2f} spent + {held_cost:.2f} reserved + {worst_cost or 0:.2f} worst case > {config.daily_budget:.2f}")
        if unknown:
            warnings.append("some runs of today have an unknown cost: the spent amount is a lower bound")
    if not problems:
        return warnings
    message = "daily budget exceeded (" + "; ".join(problems) + ")"
    if over_budget and not config.hard_daily_budget:
        return warnings + [f"running over budget on request: {message}"]
    if over_budget:
        raise BudgetExceeded(message + ": the budget is hard ([budget] hard = true), --over-budget refused")
    raise BudgetExceeded(message + ": pass --over-budget to run anyway")
