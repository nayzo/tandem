"""Smoke-test a built wheel in an isolated environment, outside the checkout."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: python scripts/smoke_wheel.py dist/package.whl")
    wheel = Path(sys.argv[1]).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix="tandem-wheel-") as folder:
        root = Path(folder)
        home = root / "home"
        home.mkdir()
        env = {"HOME": str(home), "PATH": os.defpath, "XDG_CONFIG_HOME": str(home / "config"),
               "XDG_STATE_HOME": str(home / "state"), "XDG_CACHE_HOME": str(home / "cache"),
               "XDG_DATA_HOME": str(home / "data"), "CLAUDE_CONFIG_DIR": str(home / "claude")}

        def run(args: list[str], allowed: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess:
            result = subprocess.run(args, cwd=root, env=env, capture_output=True, text=True, timeout=120)
            if (result.returncode not in allowed or "Traceback (most recent call last)" in result.stderr
                    or "internal error" in result.stderr.lower()):
                raise RuntimeError(f"{args[0]} failed ({result.returncode}):\n{result.stdout}\n{result.stderr}")
            return result

        run([sys.executable, "-m", "venv", str(root / "venv")])
        python = root / "venv" / "bin" / "python"
        cli = root / "venv" / "bin" / "tandem"
        run([str(python), "-m", "pip", "install", "--no-deps", str(wheel)])
        resource_check = "\n".join([
            "from importlib.resources import files",
            "root = files('tandem')",
            "for path in ('defaults.toml', 'guard.py', 'assets/skills/tandem/SKILL.md'):",
            "    assert root.joinpath(path).is_file(), path",
        ])
        run([str(python), "-I", "-c", resource_check])
        version = run([str(cli), "--version"])
        if not version.stdout.startswith("tandem "):
            raise RuntimeError("unexpected version output")
        run([str(cli), "config", "show"])
        doctor = run([str(cli), "doctor"], allowed=(0, 1))
        if "== Install" not in doctor.stdout or ("problem(s)" not in doctor.stdout and "OK" not in doctor.stdout):
            raise RuntimeError("doctor did not finish its checks")
        print("Wheel smoke test passed")


if __name__ == "__main__":
    main()
