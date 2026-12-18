"""The OpenCode configuration of one delegation, passed through the environment.

tandem never edits the developer's `opencode.json`. Each run gets `OPENCODE_CONFIG_CONTENT`, which OpenCode merges
over the global config, and `OPENCODE_DISABLE_PROJECT_CONFIG=1`, without which a repository's own `opencode.json`
could add permission rules to tandem's agents (verified on OpenCode 1.19).
"""

from __future__ import annotations

import json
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
