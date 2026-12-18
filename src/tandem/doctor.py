"""`tandem doctor`: everything a delegation depends on, checked and explained. Never prints a key."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from tandem import http, probe
from tandem.catalog import Catalog, ProviderAuthError, ProviderUnreachable, load_catalog
from tandem.config import Config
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
        out = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", out)
    return tuple(int(part) for part in match.groups() if part is not None) if match else None


def opencode_user_config() -> Path:
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "opencode" / "opencode.json"


def user_agent_overrides() -> list[str]:
    """Keys the developer's global OpenCode config sets on tandem's agents: they would be merged into every run."""
    try:
        data = json.loads(opencode_user_config().read_text())
    except (OSError, json.JSONDecodeError):
        return []
    agents = data.get("agent") or {}
    found = []
    for name in AGENTS.values():
        for key in (agents.get(name) or {}):
            found.append(f"agent.{name}.{key}")
    return found


def _price(value: float | None) -> str:
    return "?" if value is None else f"{value:g}"


def codex_check(config: Config) -> int:
    """Codex section: binary, version, and the ChatGPT login when a subscription is used. Returns the problems."""
    _section("Codex")
    binary = shutil.which(config.codex.binary)
    if binary is None:
        print(f"  {config.codex.binary} not found: install Codex CLI or set [runners.codex] binary")
        return 1
    try:
        version = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        version = "?"
    print(f"  {version or '?'}, auth {config.codex.auth}")
    problems = 0
    try:
        sandbox = subprocess.run([binary, "sandbox", "--", "true"], capture_output=True, text=True, timeout=30)
        sandbox_ok, detail = sandbox.returncode == 0, (sandbox.stderr or sandbox.stdout).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        sandbox_ok, detail = False, str(exc)
    if not sandbox_ok:
        print(f"  sandbox does not start ({detail[:160]}): every command of a Codex delegate will be denied, "
              "see docs/security.md (Codex sandbox on Linux)")
        problems += 1
    if config.codex.auth != "chatgpt":
        return problems
    try:
        logged = subprocess.run([binary, "login", "status"], capture_output=True, text=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        logged = False
    if not logged:
        print("  not logged in: run `codex login` with your ChatGPT account")
    return problems + (0 if logged else 1)


def run(config: Config, probe_model: str | None = None) -> int:
    problems = 0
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
        problems += 0 if ok else 1
    overrides = user_agent_overrides()
    for key in overrides:
        print(f"  WARNING {opencode_user_config()} sets {key}: it is merged into tandem's runs, remove it")
    problems += len(overrides)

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
