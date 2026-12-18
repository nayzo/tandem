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


def manifest(name):
    return json.loads((ROOT / ".claude-plugin" / name).read_text())


def test_plugin_version_matches_package():
    assert manifest("plugin.json")["version"] == tandem.__version__ == "0.3.0"


def test_plugin_paths_exist():
    skills = ROOT / manifest("plugin.json")["skills"]
    assert (skills / "tandem" / "SKILL.md").is_file()
    market = manifest("marketplace.json")
    assert market["name"] == "tandem" and market["plugins"][0]["name"] == "tandem"
    assert market["plugins"][0]["source"] == "./"


def hook_commands():
    hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]
    return {event: [h["command"] for e in entries for h in e["hooks"]] for event, entries in hooks.items()}


def test_hooks_call_bin_tandem_quoted():
    assert hook_commands() == {
        "SessionStart": ['"${CLAUDE_PLUGIN_ROOT}/bin/tandem" hook session-start'],
        "UserPromptSubmit": ['"${CLAUDE_PLUGIN_ROOT}/bin/tandem" hook prompt-submit'],
    }


def test_hooks_run_from_a_path_with_spaces(tmp_path):
    root = tmp_path / "my plugins" / "tandem"
    shutil.copytree(ROOT / "bin", root / "bin")
    shutil.copytree(ROOT / "src", root / "src", ignore=shutil.ignore_patterns("__pycache__"))
    for commands in hook_commands().values():
        for command in commands:
            out = run(["sh", "-c", command.replace("${CLAUDE_PLUGIN_ROOT}", str(root))], input="{}",
                      env={"HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path / "cfg"),
                           "XDG_STATE_HOME": str(tmp_path / "state")})
            assert out.returncode == 0, out.stderr


def test_commands_never_interactive():
    for path in (ROOT / "commands").glob("*.md"):
        text = path.read_text()
        assert "tandem configure" not in text, path.name
        for line in text.splitlines():
            if "tandem init" in line:
                assert "--yes" in line, f"{path.name}: {line}"


def test_wrapper_announces_plugin_root(tmp_path):
    fake = tmp_path / "py"
    fake.write_text('#!/bin/sh\nif [ "$1" = "-c" ]; then echo True; else echo "root=$TANDEM_PLUGIN_ROOT"; fi\n')
    fake.chmod(0o755)
    out = run([str(WRAPPER), "--version"], env={"TANDEM_PYTHON": str(fake)})
    assert out.stdout.strip() == f"root={ROOT}"
