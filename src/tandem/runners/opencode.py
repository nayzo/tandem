"""`opencode run --format json`."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from tandem.opencode_config import AGENTS, PROVIDER_ID, run_env
from tandem.runners.base import Action, Failure, Started, Text, Tokens, Update

EVENT_TYPES = {"step_start", "step_finish", "tool_use", "text", "error"}


class OpenCode:
    name = "OpenCode"
    usage_at_end = False

    def binary(self, config) -> str | None:
        found = shutil.which("opencode")
        return os.path.abspath(found) if found else None

    def command(self, req, run_dir: Path) -> list[str]:
        cmd = [self.binary(req.config) or "opencode", "run", "--agent", AGENTS[req.mode],
               "--model", f"{PROVIDER_ID}/{req.choice.model}", "--format", "json", "--dir", str(req.project_dir),
               "--title", f"tandem: {req.title}"]
        if req.session:
            cmd += ["--session", req.session]
        for path in req.attachments:
            cmd += ["--file", str(path)]
        # The prompt travels as an attached file: a long brief would pass the per-argument limit of the OS.
        return cmd + ["--file", str(run_dir / "brief.md"), "--", "Follow the instructions in the attached brief.md."]

    def env(self, req, run_dir: Path) -> dict[str, str]:
        from tandem.context import claude_memory_dir
        return run_env(req.config, req.choice, req.mode, claude_memory_dir(req.project_dir))

    def stdin(self, req, run_dir: Path) -> str | None:
        return None  # stdin closed: `opencode run` also reads piped stdin

    def parse(self, event: dict) -> list[Update] | None:
        kind = event.get("type")
        if kind not in EVENT_TYPES:
            return None
        from tandem.runner import describe_tool, short

        updates: list[Update] = [Started(event["sessionID"])] if event.get("sessionID") else []
        part = event.get("part", {}) or {}
        if kind == "tool_use":
            updates.append(Action(describe_tool(part)))
        elif kind == "text" and part.get("text"):
            updates.append(Text(part["text"]))
        elif kind == "step_finish":
            step = part.get("tokens", {}) or {}
            updates.append(Tokens(int(step.get("input", 0) or 0), int(step.get("output", 0) or 0),
                                  int(step.get("reasoning", 0) or 0),
                                  int((step.get("cache", {}) or {}).get("read", 0) or 0)))
        elif kind == "error":
            updates.append(Failure("OpenCode error: " + short(event.get("error", event), 200)))
        return updates


ADAPTER = OpenCode()
