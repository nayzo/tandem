"""`opencode run --format json`."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from tandem.opencode_config import AGENTS, PROVIDER_ID, run_env
from tandem.runners.base import Action, Failure, Started, StepFinished, StepStarted, Text, Tokens, Unmeasured, Update, valid_counts

EVENT_TYPES = {"step_start", "step_finish", "tool_use", "text", "error"}


class OpenCode:
    name = "OpenCode"
    usage_at_end = False  # usage comes per step: an open step is what counts as unmetered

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
        part = event.get("part")
        if not isinstance(part, dict):
            part = {}
        if kind == "tool_use":
            updates.append(Action(describe_tool(part)))
        elif kind == "text" and part.get("text"):
            updates.append(Text(part["text"]))
        elif kind == "step_start":
            updates.append(StepStarted())
        elif kind == "step_finish":
            updates.append(StepFinished())
            step = part.get("tokens")
            cache = step.get("cache", {}) if isinstance(step, dict) else None
            keys = ("input", "output", "reasoning")
            if (valid_counts(step, (*keys, "total")) and valid_counts(cache, ("read", "write"))
                    and "input" in step and "output" in step):  # both billed: one alone is an incomplete report
                updates.append(Tokens(step.get("input", 0), step.get("output", 0), step.get("reasoning", 0),
                                      cache.get("read", 0), cache.get("write", 0)))
            else:
                updates.append(Unmeasured())
        elif kind == "error":
            updates.append(Failure("OpenCode error: " + short(event.get("error", event), 200)))
        return updates


ADAPTER = OpenCode()
