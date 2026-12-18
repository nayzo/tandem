"""The repository as a Claude Code plugin: bin/tandem, manifests, hooks and commands."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import tandem

ROOT = Path(__file__).resolve().parent.parent
WRAPPER = ROOT / "bin" / "tandem"


def run(cmd, **kw):
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "TANDEM_PYTHON", "CLAUDE_PLUGIN_ROOT")}
    env.update(kw.pop("env", {}))
    return subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=60, **kw)


def test_wrapper_runs_bundled_tandem():
    out = run([str(WRAPPER), "--version"])
    assert out.returncode == 0 and out.stdout.strip() == f"tandem {tandem.__version__}"


def test_wrapper_passes_exit_code():
    assert run([str(WRAPPER), "delegate"]).returncode == 2


def test_wrapper_through_symlink(tmp_path):
    link = tmp_path / "t"
    link.symlink_to(WRAPPER)
    assert run([str(link), "--version"]).returncode == 0


def test_wrapper_refuses_old_python(tmp_path):
    fake = tmp_path / "python3.10"
    fake.write_text("#!/bin/sh\necho False\n")
    fake.chmod(0o755)
    out = run([str(WRAPPER), "--version"], env={"TANDEM_PYTHON": str(fake)})
    assert out.returncode == 2 and "Python 3.11" in out.stderr
