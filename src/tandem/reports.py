"""Run history, estimated cost and the effective configuration."""

from __future__ import annotations

import json
import re
import shutil
import sys
from collections import defaultdict
from datetime import datetime, timedelta

from tandem import budget, paths
from tandem.budget import total_tokens
from tandem.catalog import ProviderAuthError, ProviderUnreachable, load_catalog
from tandem.config import Config
from tandem.selection import SelectionError, choose


def load_runs(prefix: str = "") -> list[dict]:
    runs = paths.runs_dir()
    if not runs.is_dir():
        return []
    found = []
    for run in sorted(runs.glob(prefix + "*")):
        try:
            meta = json.loads((run / "meta.json").read_text())
        except (OSError, json.JSONDecodeError):
            continue
        meta["run_dir"] = str(run)
        meta["stamp"] = run.name[:15]
        found.append(meta)
    return found


def _cost(value: float | None, billing: str | None = None) -> str:
    if billing == "subscription":
        return "subscription"
    return "unknown" if value is None else f"{value:.4f}"


RUN_NAME = re.compile(r"^\d{8}-\d{6}-[A-Za-z0-9-]+$")


def _finished(run) -> bool:
    try:
        return bool(json.loads((run / "meta.json").read_text()).get("status"))
    except (OSError, ValueError, AttributeError):
        return False


def prune(days: int) -> int:
    """Delete everything but meta.json in runs older than `days`: costs and history stay, briefs and code do not."""
    if days < 0:
        print("tandem: --prune takes a number of days, 0 or more", file=sys.stderr)
        return 2
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y%m%d-%H%M%S")
    live = {entry.get("run_dir") for entry in budget.running()}
    pruned = 0
    root = paths.runs_dir()
    for run in sorted(root.iterdir()) if root.is_dir() and not root.is_symlink() else []:
        # Only real run folders tandem made, finished (their meta.json has a status), never through a link.
        if run.is_symlink() or not run.is_dir() or not RUN_NAME.match(run.name) or run.name[:15] >= cutoff:
            continue
        if str(run) in live or not _finished(run):
            continue
        removed = False
        for item in run.iterdir():
            if item.name == "meta.json":
                continue
            shutil.rmtree(item) if item.is_dir() and not item.is_symlink() else item.unlink()
            removed = True
        pruned += removed
    print(f"pruned {pruned} run(s) older than {days} days (meta.json kept for costs)")
    return 0


def runs(today: bool, last: int) -> int:
    selected = load_runs(datetime.now().strftime("%Y%m%d-") if today else "")
    for meta in selected[-last:] if last else selected:
        when = datetime.strptime(meta["stamp"], "%Y%m%d-%H%M%S").strftime("%m-%d %H:%M")
        print(f"{when}  {meta.get('status', '?'):<11} {meta.get('profile', '?'):<9} {meta.get('model', '?'):<24} "
              f"{meta.get('effort', '?'):<7} {meta.get('duration_s', 0):>5}s {total_tokens(meta.get('tokens') or {}):>9} tok "
              f"{_cost(meta.get('cost'), meta.get('billing')):>12}  {meta.get('title', '')}")
    if not selected:
        print("no delegation yet")
    return 0


def cost(month: bool) -> int:
    prefix = datetime.now().strftime("%Y%m" if month else "%Y%m%d-")
    by_model: dict[str, list[float]] = defaultdict(lambda: [0, 0.0, 0])
    by_profile: dict[str, list[float]] = defaultdict(lambda: [0, 0.0, 0])
    unknown = subscription = 0
    for meta in load_runs(prefix):
        tokens = total_tokens(meta.get("tokens") or {})
        cost_value = meta.get("cost")
        if meta.get("unmetered"):  # interrupted before reporting: the worst case counted by the budget
            tokens += int(meta.get("assumed_tokens") or 0)
            if meta.get("assumed_cost") is not None:
                cost_value = (cost_value or 0.0) + float(meta["assumed_cost"])
        for table, key in ((by_model, meta.get("model", "?")), (by_profile, meta.get("profile", "?"))):
            table[key][0] += 1
            table[key][2] += tokens
            if cost_value is not None:
                table[key][1] += float(cost_value)
        if meta.get("billing") == "subscription":
            subscription += 1
        elif cost_value is None and tokens:
            unknown += 1
    period = "this month" if month else "today"
    total = sum(row[1] for row in by_model.values())
    print(f"estimated cost {period}: {total:.4f} (catalog prices times reported tokens, not an invoice)")
    for title, table in (("by model", by_model), ("by profile", by_profile)):
        print(f"{title}:")
        for key, (count, value, tokens) in sorted(table.items(), key=lambda item: -item[1][1]):
            print(f"  {key:<26} {int(count):>4} runs {int(tokens):>11} tok {value:>10.4f}")
    if subscription:
        print(f"{subscription} run(s) on a subscription: tokens counted, no cost")
    if unknown:
        print(f"{unknown} run(s) with unknown price, not counted in the cost")
    return 0


def config_show(config: Config, profiles_only: bool) -> int:
    if profiles_only:
        from tandem.selection import is_subscription, subscription_choice
        catalog = None
        if not all(is_subscription(config, p) for p in config.profiles.values()):
            try:
                catalog = load_catalog(config)
            except (ProviderUnreachable, ProviderAuthError) as exc:
                print(f"(catalog unavailable: {exc})")
        for name, profile in config.profiles.items():
            resolved = "?"
            if is_subscription(config, profile):
                try:
                    choice = subscription_choice(config, name)
                    resolved = f"{choice.model}, effort {choice.effort} (codex, ChatGPT subscription)"
                except SelectionError as exc:
                    resolved = f"unavailable ({exc})"
            elif catalog is not None:
                try:
                    choice = choose(config, name, catalog, remember=False)
                    resolved = f"{choice.model}, effort {choice.effort}"
                except SelectionError as exc:
                    resolved = f"unavailable ({exc})"
            print(f"{name}: {profile.description}\n  -> {resolved}")
        return 0
    for key in sorted(config.sources):
        value = _lookup(config, key)
        print(f"{key} = {value!r}  [{config.sources[key]}]")
    if config.project:
        print(f"(project: {config.project})")
    for warning in config.warnings:
        print(f"note: {warning}")
    return 0


def _lookup(config: Config, dotted: str):
    parts = dotted.split(".")
    if parts[0] == "profiles" and len(parts) == 3 and parts[1] in config.profiles:
        return getattr(config.profiles[parts[1]], parts[2], None)
    mapping = {
        "provider": config.provider, "permissions": config.permissions, "eco": config.eco, "memory": config.memory,
    }
    if dotted == "delegation.mode":
        return config.delegation_mode
    if dotted == "worktree.create":
        return config.worktree_create
    if parts[0] == "context" and parts[1:] == ["always_attach"]:
        return config.always_attach
    if parts[0] == "runners" and len(parts) == 3 and parts[1] == "codex":
        return getattr(config.codex, parts[2], None)
    if parts[0] in mapping and len(parts) == 2:
        return getattr(mapping[parts[0]], parts[1], None)
    if parts[0] == "models" and len(parts) == 2:
        return getattr(config, parts[1], None)
    if parts[0] == "budget" and len(parts) == 2:
        return {"daily": config.daily_budget, "daily_tokens": config.daily_token_budget, "hard": config.hard_daily_budget}.get(parts[1])
    return getattr(config, dotted, None)

