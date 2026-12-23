"""`tandem doctor`: everything a delegation depends on, checked and explained. Never prints a key."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from tandem import http, memory, probe
from tandem.catalog import Catalog, ProviderAuthError, ProviderUnreachable, load_catalog
from tandem.context import claude_memory_index
from tandem.config import Config
from tandem.detect import detect
from tandem.opencode_config import AGENTS
from tandem.selection import SelectionError, choose, is_subscription, proposals

MIN_OPENCODE = (1, 19)


def _section(title: str) -> None:
    print(f"\n== {title}")


def opencode_version() -> tuple[int, ...] | None:
    binary = shutil.which("opencode")
    if not binary:
        return None
    try:
        done = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None  # a failing probe says nothing about the version
    out = done.stdout
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", out)
    return tuple(int(part) for part in match.groups() if part is not None) if match else None


def opencode_user_config() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "opencode" / "opencode.json"


def user_agent_overrides() -> list[str]:
    """What the global OpenCode configs set on tandem's agents: delegations refuse to run while there is any."""
    from tandem.opencode_config import agent_overrides
    return agent_overrides()


def _price(value: float | None) -> str:
    return "?" if value is None else f"{value:g}"


def codex_check(config: Config) -> int:
    """Codex section: binary, version, sandbox, and the ChatGPT login when a subscription is used. Returns the problems."""
    _section("Codex")
    env = detect(config)
    if env.codex is None:
        print(f"  {config.codex.binary} not found: install Codex CLI or set [runners.codex] binary")
        return 1
    print(f"  {env.codex}, auth {config.codex.auth}")
    problems = 0
    if not env.codex_sandbox:
        print(f"  sandbox does not start ({env.sandbox_detail}): every command of a Codex delegate will be denied, "
              "see docs/security.md (Codex sandbox on Linux)")
        problems += 1
    if config.codex.auth == "chatgpt" and not env.codex_logged_in:
        print("  not logged in: run `codex login` with your ChatGPT account")
        problems += 1
    return problems


def memory_check(config: Config, project_dir: Path | None) -> None:
    """Warnings only: a heavy memory costs tokens but never breaks a delegation."""
    index = claude_memory_index(project_dir) if project_dir else None
    if index is None:
        return
    _section("Memory")
    report = memory.check(index, config.memory, deep=False)  # quick; `tandem memory audit` runs every check
    print(f"  {index}: {report.lines} lines, {(report.size + 1023) // 1024} KB, {report.notes} notes")
    for warning in memory.warnings(report, config.memory):
        print(f"  WARNING {warning}")
    print("  duplicates and copied rules: `tandem memory audit`")


def install_check() -> int:
    from tandem import install
    _section("Install")
    plugin = install.plugin_installed()
    print("  Claude Code plugin" if plugin else "  Python package (skill and hooks from `tandem init`)")
    leftovers = install.init_leftovers() if plugin else []
    if leftovers:
        print(f"  WARNING installed twice: the plugin and `tandem init` ({', '.join(leftovers)}). "
              "Run `tandem uninstall` (outside the plugin) then `/tandem:setup` for the status line")
    return 1 if leftovers else 0


MIN_GIT = (2, 31)


def git_version() -> tuple[int, ...] | None:
    try:
        out = subprocess.run(["git", "--version"], capture_output=True, text=True, timeout=10, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", out)
    return tuple(int(g) for g in match.groups() if g is not None) if match else None


def _delegation_check(config: Config) -> int:
    """Delegation mode, worktree command, git version and tandem's worktrees; returns the number of problems."""
    import shutil
    from tandem import worktrees
    problems = 0
    _section("Delegation and worktrees")
    print(f"  delegation: {config.delegation_mode}")
    print(f"  worktree create: {config.worktree_create}")
    if config.worktree_create != "git":
        program = worktrees.parse_template(config.worktree_create)[0]
        if shutil.which(program) is None:
            print(f"  {program} not found: work worktrees cannot be created with your command")
            problems += 1
    version = git_version()
    if version is None:
        print("  git not found: --ref and --new-worktree need it")
        problems += 1
    else:
        ok = version[:2] >= MIN_GIT
        print(f"  git version {'.'.join(map(str, version))}" + ("" if ok else f" (tandem needs {'.'.join(map(str, MIN_GIT))} or later)"))
        problems += 0 if ok else 1
    recorded = worktrees.records()
    if recorded:
        removable = sum(1 for _, outcome in worktrees.clean(True) if outcome in ("would remove", "forgotten: no longer exists"))
        print(f"  {len(recorded)} worktree(s) created by tandem, {removable} removable by `tandem worktree clean`")
    return problems


def run(config: Config, probe_model: str | None = None, project_dir: Path | None = None) -> int:
    problems = install_check()
    memory_check(config, project_dir)
    if any(p.runner == "codex" for p in config.profiles.values()):
        problems += codex_check(config)
    _section("OpenCode")
    version = opencode_version()
    uses_opencode = any(p.runner == "opencode" for p in config.profiles.values())
    if version is None:
        print("  not found: install OpenCode (https://opencode.ai) and put `opencode` on PATH"
              + ("" if uses_opencode else " (no profile uses it)"))
        problems += 1 if uses_opencode else 0
    else:
        ok = version[:2] >= MIN_OPENCODE
        print(f"  version {'.'.join(map(str, version))}" + ("" if ok else f" (tandem needs {'.'.join(map(str, MIN_OPENCODE))} or later)"))
        problems += 0 if ok or not uses_opencode else 1
    overrides = user_agent_overrides() if uses_opencode else []
    for key in overrides:
        print(f"  WARNING {key}: it is merged into tandem's agents and could drop their permissions; OpenCode "
              "delegations refuse to run until it is removed")
    problems += len(overrides)

    if config.daily_budget is not None or config.daily_token_budget is not None:
        unbounded = [name for name, profile in config.profiles.items() if profile.max_tokens is None]
        if unbounded:
            _section("Budget")
            kind = "refused under the hard budget" if config.hard_daily_budget else "not bounded by the daily budget"
            print(f"  {', '.join(unbounded)}: no max_tokens, their delegations are {kind}")
            problems += 1 if config.hard_daily_budget else 0
    problems += _delegation_check(config)
    if all(is_subscription(config, p) for p in config.profiles.values()):
        _section("Profiles")
        print("  no API provider needed: every profile runs Codex on your ChatGPT subscription")
        for name, profile in config.profiles.items():
            print(f"  {name:<9} {profile.model}, effort {profile.effort}, by subscription (Codex, ChatGPT login)")
        for warning in config.warnings:
            print(f"  note: {warning}")
        print(f"\n{'OK' if not problems else f'{problems} problem(s)'}")
        return 0 if not problems else 1

    _section("Provider")
    print(f"  preset {config.provider.preset}, base_url {config.provider.base_url or '(not set: run `tandem init`)'}")
    if config.provider.key_env:
        print(f"  key from ${config.provider.key_env}: {'set' if config.api_key() else 'NOT SET'}")
        problems += 0 if config.api_key() else 1

    _section("Catalog")
    catalog: Catalog | None = None
    try:
        catalog = load_catalog(config)
        print(f"  {len(catalog.models)} chat models" + (" (cached copy: refresh failed)" if catalog.stale else ""))
        for info in sorted(catalog.models.values(), key=lambda m: (m.family or "~", m.version or ())):
            efforts = f", efforts {','.join(info.efforts)}" if info.efforts else ""
            print(f"  {info.id:<32} family {info.family or '-':<10} in {_price(info.input_price):>6} out "
                  f"{_price(info.output_price):>6} reasoning {info.reasoning}{efforts}")
    except (ProviderUnreachable, ProviderAuthError, http.HttpError) as exc:
        print(f"  {exc}")
        problems += 1

    if catalog is not None:
        _section("Profiles")
        for name in config.profiles:
            if is_subscription(config, config.profiles[name]):
                print(f"  {name:<9} {config.profiles[name].model}, effort {config.profiles[name].effort}, "
                      f"by subscription (Codex, ChatGPT login)")
                continue
            try:
                choice = choose(config, name, catalog, remember=False)
                notes = f" ({'; '.join(choice.notes)})" if choice.notes else ""
                print(f"  {name:<9} {choice.model}, effort {choice.effort}, by {choice.rule}{notes}")
            except SelectionError as exc:
                print(f"  {name:<9} {exc}")
                problems += 1
        lines = proposals(config, catalog)
        if lines:
            _section("Proposals (nothing changes without you)")
            for line in lines:
                print(f"  {line}")
        if probe_model:
            _section(f"Probe {probe_model}")
            try:
                results = probe.run(config, probe_model)
                print("  " + ", ".join(f"{effort} {'yes' if ok else 'no'}" for effort, ok in results.items()))
            except (http.HttpError, http.Unreachable) as exc:
                print(f"  probe failed: {exc}")
                problems += 1

    for warning in config.warnings:
        print(f"  note: {warning}")
    print(f"\n{'OK' if not problems else f'{problems} problem(s)'}")
    return 0 if not problems else 1
