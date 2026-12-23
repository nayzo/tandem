"""The OpenCode configuration of one delegation, passed through the environment.

tandem never edits the developer's `opencode.json`. Each run gets `OPENCODE_CONFIG_CONTENT`, which OpenCode merges
over the global config, and `OPENCODE_DISABLE_PROJECT_CONFIG=1`, without which a repository's own `opencode.json`
could add permission rules to tandem's agents (verified on OpenCode 1.19).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from tandem.config import Config
from tandem.permissions import agent_permissions
from tandem.selection import Choice

PROVIDER_ID = "tandem"
AGENTS = {"review": "tandem-review", "work": "tandem-work"}
NPM = {"openai": "@ai-sdk/openai"}
DEFAULT_NPM = "@ai-sdk/openai-compatible"


def build(config: Config, choice: Choice, mode: str, memory_dir: Path | None = None) -> dict:
    model_entry: dict = {"name": choice.model, "reasoning": choice.info.reasoning is not False}
    if choice.effort != "none":
        model_entry["options"] = {"reasoningEffort": choice.effort}
    options: dict = {"baseURL": f"{config.provider.base_url}/v1"}
    if config.provider.key_env:
        options["apiKey"] = "{env:" + config.provider.key_env + "}"
    description = {
        "review": "tandem: read-only analysis for Claude Code",
        "work": "tandem: bounded edits in a git worktree for Claude Code",
    }[mode]
    return {
        "provider": {
            PROVIDER_ID: {
                "npm": NPM.get(config.provider.preset, DEFAULT_NPM),
                "name": "tandem",
                "options": options,
                "models": {choice.model: model_entry},
            }
        },
        "agent": {
            AGENTS[mode]: {
                "description": description,
                "mode": "primary",
                "model": f"{PROVIDER_ID}/{choice.model}",
                "permission": agent_permissions(mode, config.permissions, memory_dir),
            }
        },
    }


def run_env(config: Config, choice: Choice, mode: str, memory_dir: Path | None = None) -> dict[str, str]:
    return {
        "OPENCODE_CONFIG_CONTENT": json.dumps(build(config, choice, mode, memory_dir)),
        "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
    }


def global_configs(env: dict[str, str] | None = None, cwd: Path | None = None) -> list[Path]:
    """The OpenCode config files merged into every run: the user's, the system's (Linux and macOS), the directory named
    by OPENCODE_CONFIG_DIR and the file named by OPENCODE_CONFIG. `env` and `cwd` are the runner's: a relative path
    is resolved where the runner starts."""
    env = os.environ if env is None else env
    base = Path.cwd() if cwd is None else cwd

    def resolve(value: str) -> Path:
        path = Path(value).expanduser()
        return path if path.is_absolute() else base / path

    home = Path(env.get("HOME") or Path.home())
    dirs = [Path(env.get("XDG_CONFIG_HOME") or home / ".config") / "opencode", Path("/etc/opencode"),
            Path("/Library/Application Support/opencode")]
    if env.get("OPENCODE_CONFIG_DIR"):
        dirs.append(resolve(env["OPENCODE_CONFIG_DIR"]))
    found = [folder / name for folder in dirs for name in ("opencode.json", "opencode.jsonc")]
    if env.get("OPENCODE_CONFIG"):
        found.append(resolve(env["OPENCODE_CONFIG"]))
    return [path for path in found if path.is_file()]


def _strip(text: str, drop) -> str:
    """Copy `text` outside JSON strings through `drop(text, i)`, which returns where to resume or None to keep the
    character; strings are copied untouched, escapes included."""
    out, i, in_string = [], 0, False
    while i < len(text):
        char = text[i]
        if in_string:
            out.append(char)
            if char == "\\":
                out.append(text[i + 1:i + 2])
                i += 1
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
            out.append(char)
        else:
            resume = drop(text, i)
            if resume is not None:
                i = resume
                continue
            out.append(char)
        i += 1
    return "".join(out)


def _comment(text: str, i: int) -> int | None:
    if text.startswith("//", i):
        end = text.find("\n", i)
        return len(text) if end < 0 else end
    if text.startswith("/*", i):
        end = text.find("*/", i + 2)
        return len(text) if end < 0 else end + 2
    return None


def _trailing_comma(text: str, i: int) -> int | None:
    if text[i] != ",":
        return None
    rest = text[i + 1:].lstrip()
    return i + 1 if rest[:1] in ("}", "]") else None


def _loose_json(text: str) -> object:
    """JSON with comments and trailing commas (JSONC), as OpenCode accepts it. Both are removed outside strings only."""
    return json.loads(_strip(_strip(text, _comment), _trailing_comma))


def agent_overrides(env: dict[str, str] | None = None, cwd: Path | None = None) -> list[str]:
    """What the global OpenCode configs set on tandem's agents. OpenCode merges it into every run, and one V2 field
    there (`permissions`, `system`...) makes the whole agent read as V2, so tandem's V1 permission rules are dropped.
    A file that cannot be read or parsed is reported too: tandem cannot tell it leaves the agents alone."""
    found = []
    for path in global_configs(env, cwd):
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            found.append(f"{path}: cannot be read, so tandem cannot check it leaves its agents alone")
            continue
        try:
            data = _loose_json(text)
        except ValueError:
            if any(name in text for name in AGENTS.values()):
                found.append(f"{path}: not valid JSON, and it names tandem's agents")
            continue
        if not isinstance(data, dict):
            continue
        for section in ("agent", "agents"):
            agents = data.get(section)
            if not isinstance(agents, dict):
                continue
            for name in AGENTS.values():
                entry = agents.get(name)
                if entry is None:
                    continue
                keys = list(entry) if isinstance(entry, dict) else ["(value)"]
                found += [f"{path}: {section}.{name}.{key}" for key in keys] or [f"{path}: {section}.{name}"]
    return found
