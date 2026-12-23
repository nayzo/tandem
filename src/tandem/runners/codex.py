"""`codex exec --json`: Codex CLI with its OS sandbox (read-only for review, workspace-write for work).

The user's Codex config and rules are ignored; every setting tandem relies on is passed with `-c`. With API auth the
provider comes from tandem's config and the key stays in the environment variable Codex is told to read
(`env_key`), never in an argument. With ChatGPT auth Codex uses the developer's `codex login`.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from tandem.runners.base import Action, Failure, Started, Text, Tokens, Unmeasured, Update, valid_counts

PROVIDER_ID = "tandem"
SANDBOX = {"review": "read-only", "work": "workspace-write"}
EVENT_TYPES = {"thread.started", "turn.started", "turn.completed", "turn.failed", "item.started", "item.updated",
               "item.completed", "error"}


def _toml(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


class Codex:
    name = "Codex"
    usage_at_end = True

    def binary(self, config) -> str | None:
        # Absolute: the run starts in the project directory, where a relative path would name another file.
        found = shutil.which(config.codex.binary)
        return os.path.abspath(found) if found else None

    def command(self, req, run_dir: Path) -> list[str]:
        config = req.config
        cmd = [self.binary(config) or config.codex.binary, "exec", "--json", "--ignore-user-config",
               "--ignore-rules", "--skip-git-repo-check", "--cd", str(req.project_dir), "--model", req.choice.model, "--sandbox", SANDBOX[req.mode],
                "-c", 'approval_policy="never"', "-c", 'web_search="disabled"',
                "-c", "sandbox_workspace_write.network_access=false"]
        if not req.session:
            cmd.append("--no-subagents")  # on resume, the thread keeps the choice made at its start
        if req.choice.effort != "none":
            cmd += ["-c", f"model_reasoning_effort={_toml(req.choice.effort)}"]
        if req.mode == "work":
            # workspace-write also opens /tmp and $TMPDIR: temporary files go to the run directory instead.
            cmd += ["-c", "sandbox_workspace_write.exclude_slash_tmp=true",
                    "-c", "sandbox_workspace_write.exclude_tmpdir_env_var=true", "--add-dir", str(run_dir / "tmp")]
        if config.codex.auth == "chatgpt":
            cmd += ["-c", 'forced_login_method="chatgpt"']  # never bill an API key stored in Codex's login
        if config.codex.auth == "api":
            prefix = f"model_providers.{PROVIDER_ID}"
            cmd += ["-c", f"model_provider={_toml(PROVIDER_ID)}",
                    "-c", f"{prefix}.name={_toml(PROVIDER_ID)}",
                    "-c", f"{prefix}.base_url={_toml(config.provider.base_url + '/v1')}"]
            if config.provider.key_env:
                cmd += ["-c", f"{prefix}.env_key={_toml(config.provider.key_env)}"]
        # exec options go before `resume`: the subcommand refuses --cd and --sandbox after it
        if req.session:
            cmd += ["resume", req.session]
        return cmd + ["-"]  # the prompt comes on stdin: no per-argument size limit

    def env(self, req, run_dir: Path) -> dict[str, str]:
        if req.mode != "work":
            return {}
        tmp = run_dir / "tmp"
        tmp.mkdir(parents=True, exist_ok=True)
        return {"TMPDIR": str(tmp), "TMP": str(tmp), "TEMP": str(tmp)}

    def stdin(self, req, run_dir: Path) -> str | None:
        text = (run_dir / "brief.md").read_text()
        if req.attachments:
            listed = "\n".join(f"- {path}" for path in req.attachments)
            text += f"\n\n# Attached files\n\nRead these files, they are part of the brief:\n\n{listed}\n"
        return text

    def parse(self, event: dict) -> list[Update] | None:
        kind = event.get("type")
        if kind not in EVENT_TYPES:
            return None
        from tandem.runner import short

        if kind == "thread.started" and event.get("thread_id"):
            return [Started(str(event["thread_id"]))]
        if kind == "turn.completed":
            usage = event.get("usage")
            keys = ("input_tokens", "cached_input_tokens", "output_tokens")
            # input and output are both billed: a usage without either one is incomplete, not a zero.
            if (not valid_counts(usage, keys) or "input_tokens" not in usage or "output_tokens" not in usage
                    or ("cached_input_tokens" in usage and "input_tokens" not in usage)
                    or usage.get("cached_input_tokens", 0) > usage.get("input_tokens", 0)):
                return [Unmeasured()]
            cached = usage.get("cached_input_tokens", 0)
            return [Tokens(usage.get("input_tokens", 0) - cached, usage.get("output_tokens", 0), 0, cached)]
        if kind == "error":  # Codex retries after these: only turn.failed ends the run in error
            return [Action("warning: " + short(event.get("message", event), 200))]
        if kind == "turn.failed":
            error = event.get("error", event)
            message = error.get("message", error) if isinstance(error, dict) else error
            text = "Codex error: " + short(message, 200)
            if "responses" in str(message):
                text += " (Codex needs a provider that offers the Responses API, /v1/responses)"
            return [Failure(text)]
        if kind != "item.completed":
            return []
        item = event.get("item", {}) or {}
        kind = item.get("type")
        if kind == "agent_message" and item.get("text"):
            return [Text(item["text"])]
        if kind == "command_execution":
            code = item.get("exit_code")
            if "denied by sandbox" in str(item.get("aggregated_output", "")):
                suffix = " [denied by the sandbox]"
            else:
                suffix = "" if code is None else f" [exit {code}]"
            return [Action(f"shell: {short(item.get('command', ''))}{suffix}")]
        if kind == "file_change":
            changed = ", ".join(str(c.get("path", "?")) for c in item.get("changes", []) or [])
            return [Action(f"edit: {short(changed)}")]
        if kind == "error":
            return [Action(f"warning: {short(item.get('message', ''))}")]
        return []


ADAPTER = Codex()
