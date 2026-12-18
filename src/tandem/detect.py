"""What is installed on this machine: the runners and the state of Codex (login, sandbox)."""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass


SANDBOX_MARKER = "tandem-sandbox-ok"


@dataclass(frozen=True)
class Environment:
    opencode: str | None          # version, None when not installed
    codex: str | None             # version line, None when not installed
    codex_logged_in: bool | None  # ChatGPT login; None when Codex is absent
    codex_sandbox: bool | None    # `codex sandbox -- true` works; None when Codex is absent
    sandbox_detail: str = ""


def _run(cmd: list[str], timeout: int = 30) -> tuple[int, str]:
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return done.returncode, (done.stdout + done.stderr).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, str(exc)


def opencode_version() -> str | None:
    binary = shutil.which("opencode")
    if binary is None:
        return None
    code, out = _run([binary, "--version"])
    found = re.search(r"\d+(?:\.\d+)+", out)
    return found.group(0) if code == 0 and found else "?"


def chatgpt_login(binary: str) -> bool:
    """True only for a ChatGPT login: `codex login status` also succeeds with an API key."""
    code, out = _run([binary, "login", "status"])
    return code == 0 and "chatgpt" in out.lower()


def detect(config) -> Environment:
    binary = shutil.which(config.codex.binary)
    if binary is None:
        return Environment(opencode_version(), None, None, None)
    _, version = _run([binary, "--version"])
    logged = chatgpt_login(binary)
    # The exit code alone is not trusted: a sandbox that fails to start can still return 0. A command must really run.
    code, out = _run([binary, "sandbox", "--", "echo", SANDBOX_MARKER])
    works = code == 0 and SANDBOX_MARKER in out
    detail = "" if works else out.replace(SANDBOX_MARKER, "").strip()[:160]
    return Environment(opencode_version(), version or "?", logged, works, detail)


def describe_lines(env: Environment) -> list[str]:
    lines = [f"OpenCode: {env.opencode or 'not installed'}"]
    if env.codex is None:
        lines.append("Codex: not installed")
    else:
        lines.append(f"Codex: {env.codex}, ChatGPT login {'yes' if env.codex_logged_in else 'no'}, "
                     f"sandbox {'ok' if env.codex_sandbox else 'NOT working (see docs/security.md)'}")
    return lines
