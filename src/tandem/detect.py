"""What is installed on this machine: the runners and the state of Codex (login, sandbox)."""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass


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


def detect(config) -> Environment:
    binary = shutil.which(config.codex.binary)
    if binary is None:
        return Environment(opencode_version(), None, None, None)
    _, version = _run([binary, "--version"])
    logged = _run([binary, "login", "status"])[0] == 0
    code, detail = _run([binary, "sandbox", "--", "true"])
    return Environment(opencode_version(), version or "?", logged, code == 0, "" if code == 0 else detail[:160])


def describe_lines(env: Environment) -> list[str]:
    lines = [f"OpenCode: {env.opencode or 'not installed'}"]
    if env.codex is None:
        lines.append("Codex: not installed")
    else:
        lines.append(f"Codex: {env.codex}, ChatGPT login {'yes' if env.codex_logged_in else 'no'}, "
                     f"sandbox {'ok' if env.codex_sandbox else 'NOT working (see docs/security.md)'}")
    return lines
