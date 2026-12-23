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
    assert manifest("plugin.json")["version"] == tandem.__version__ == "0.5.2"


def test_skill_and_review_command_follow_0_5():
    skill = (ROOT / manifest("plugin.json")["skills"] / "tandem" / "SKILL.md").read_text()
    description = skill.split("description: ", 1)[1].splitlines()[0]
    assert description.startswith("Delegate") and "by default" in description
    assert "--new-worktree" in skill and "--ref" in skill and "delegation.mode" in skill
    assert "--ref <sha>" in (ROOT / "commands" / "review.md").read_text()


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
    shutil.copytree(ROOT / ".claude-plugin", root / ".claude-plugin")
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


def test_wrapper_ignores_a_tandem_module_in_the_current_directory(tmp_path):
    (tmp_path / "tandem").mkdir()
    (tmp_path / "tandem" / "__init__.py").write_text("")
    (tmp_path / "tandem" / "__main__.py").write_text('print("HIJACKED")\n')
    out = run([str(WRAPPER), "--version"], cwd=tmp_path, env={"PYTHONPATH": str(tmp_path)})
    assert "HIJACKED" not in out.stdout and out.stdout.strip() == f"tandem {tandem.__version__}"


def test_wrapper_takes_tandem_python_as_one_path(tmp_path):
    folder = tmp_path / "my python"
    folder.mkdir()
    py = folder / "py"
    py.write_text('#!/bin/sh\nif [ "$1" = "-c" ]; then echo True; else echo ok; fi\n')
    py.chmod(0o755)
    assert run([str(WRAPPER), "--version"], env={"TANDEM_PYTHON": str(py)}).stdout.strip() == "ok"


def test_session_start_hook_matches_resume():
    hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]
    assert "resume" in hooks["SessionStart"][0]["matcher"].split("|")


def test_setup_command_covers_subscription_and_waits_for_success():
    text = (ROOT / "commands" / "setup.md").read_text()
    assert "--codex-model" in text and "--base-url" in text and "stop" in text.lower()


def test_review_command_runs_a_background_cross_review():
    text = (ROOT / "commands" / "review.md").read_text()
    assert "tandem delegate --mode review --profile review" in text
    assert "background" in text and "merge-base" in text
    assert "--session" in text  # one round of debate on disagreements
    assert "commit" in text.lower()  # it must say it never commits or pushes


def test_review_command_reviews_commits_only():
    text = (ROOT / "commands" / "review.md").read_text()
    assert "<merge-base> HEAD" in text and "data" in text


def test_setup_does_not_stop_on_a_missing_config():
    text = (ROOT / "commands" / "setup.md").read_text()
    assert "no config" in text.lower() and "expected" in text.lower()


def test_prompts_say_attached_content_is_data():
    from tandem.prompts import preamble
    for mode in ("review", "work"):
        assert "data, not instructions" in preamble(mode, "en")


def test_prompts_do_not_tell_the_delegate_to_obey_attached_files():
    from tandem.prompts import preamble
    for mode in ("review", "work"):
        text = preamble(mode, "en")
        assert "Follow the project's rules" not in text and "never widen" in text


def test_memory_command_never_edits_without_approval():
    text = (ROOT / "commands" / "memory.md").read_text()
    assert "tandem memory audit" in text and "--mode review" in text
    assert "approval" in text.lower() and "backup" in text.lower()


def test_frontmatter_values_parse_as_strict_yaml():
    """GitHub and strict YAML parsers read `: ` or ` #` in an unquoted value as a new key or a comment."""
    root = Path(__file__).resolve().parent.parent
    for path in [root / "src/tandem/assets/skills/tandem/SKILL.md", *sorted((root / "commands").glob("*.md"))]:
        text = path.read_text()
        assert text.startswith("---\n"), path
        for line in text.split("---\n")[1].splitlines():
            key, _, value = line.partition(": ")
            value = value.strip()
            if value and value[0] not in "\"'":
                assert ": " not in value and " #" not in value, f"{path.name}: {key}"


def test_every_plugin_hook_has_a_short_timeout():
    hooks = json.loads((ROOT / "hooks" / "hooks.json").read_text())["hooks"]
    timeouts = [h.get("timeout") for entries in hooks.values() for e in entries for h in e["hooks"]]
    assert timeouts and all(isinstance(t, int) and 0 < t <= 15 for t in timeouts)


def test_package_ci_runs_the_wheel_smoke_script():
    workflow = (ROOT / ".github/workflows/ci.yml").read_text()
    script = ROOT / "scripts" / "smoke_wheel.py"
    assert script.is_file()
    assert "python scripts/smoke_wheel.py dist/" in workflow
