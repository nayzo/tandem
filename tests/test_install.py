import os
import json
import shutil
import time
from pathlib import Path

import pytest

from tandem import cli, install, paths
from tandem.catalog import Catalog, ModelInfo
from tandem.config import load_config


def m(id_, family, version, out):
    return ModelInfo(id_, family, version, out / 5, out, True, 900000)


CATALOG = Catalog({x.id: x for x in [m("vendor-6-lite", "lite", (6,), 0.5), m("vendor-6.1-mid", "mid", (6, 1), 5.0),
                                     m("vendor-6.2-pro", "pro", (6, 2), 10.0), m("vendor-6.3-ultra", "ultra", (6, 3), 40.0)]},
                  time.time())


@pytest.fixture(autouse=True)
def no_runner_probe(monkeypatch):
    """Init detects runners: never run the real opencode or codex of the machine in tests."""
    from tandem.detect import Environment
    monkeypatch.setattr(install, "detect", lambda config: Environment("1.19.4", None, None, None))


@pytest.fixture
def provider(monkeypatch):
    monkeypatch.setenv("TANDEM_TEST_KEY", "sk-sentinel")
    monkeypatch.setattr(install, "fetch_catalog", lambda provider, pattern, key: CATALOG)


def run_init(*extra):
    return cli.main(["init", "--yes", "--preset", "litellm", "--base-url", "https://gateway.example.test/v1",
                     "--key-env", "TANDEM_TEST_KEY", *extra])


def test_init_noninteractive_writes_config_and_links_skill(provider, isolated_home):
    assert run_init() == 0
    cfg = load_config(None)
    assert cfg.provider.base_url == "https://gateway.example.test"
    assert {n: p.family for n, p in cfg.profiles.items()} == {"explore": "lite", "code": "mid", "review": "pro", "critical": "ultra"}
    link = Path(isolated_home) / ".claude/skills/tandem"
    assert link.is_symlink() and (link / "SKILL.md").is_file()
    assert "sk-sentinel" not in paths.config_dir().joinpath("config.toml").read_text()


def test_init_hooks_backup_and_keep_user_statusline(provider, isolated_home):
    settings = Path(isolated_home) / ".claude/settings.json"
    settings.parent.mkdir(parents=True)
    settings.write_text(json.dumps({"statusLine": {"type": "command", "command": "my-line"}, "model": "x"}))
    assert run_init("--hooks") == 0
    data = json.loads(settings.read_text())
    assert "--wrap my-line" in data["statusLine"]["command"]
    assert data["model"] == "x"
    assert len(data["hooks"]["UserPromptSubmit"]) == 1
    assert list(settings.parent.glob("settings.json.bak.*"))


def test_init_is_idempotent(provider, isolated_home):
    run_init("--hooks")
    run_init("--hooks")
    data = json.loads((Path(isolated_home) / ".claude/settings.json").read_text())
    assert len(data["hooks"]["SessionStart"]) == 1 and len(data["hooks"]["UserPromptSubmit"]) == 1
    assert all(0 < h["timeout"] <= 15 for entries in data["hooks"].values() for e in entries for h in e["hooks"])


def test_uninstall_removes_only_recorded_items(provider, isolated_home):
    settings = Path(isolated_home) / ".claude/settings.json"
    settings.parent.mkdir(parents=True)
    other = {"hooks": [{"type": "command", "command": "their-hook"}]}
    settings.write_text(json.dumps({"statusLine": {"type": "command", "command": "my-line"},
                                    "hooks": {"SessionStart": [other]}}))
    run_init("--hooks")
    assert cli.main(["uninstall"]) == 0
    data = json.loads(settings.read_text())
    assert data["statusLine"] == {"type": "command", "command": "my-line"}
    assert data["hooks"] == {"SessionStart": [other]}
    assert not (Path(isolated_home) / ".claude/skills/tandem").exists()
    assert paths.config_dir().joinpath("config.toml").is_file()


def test_init_refuses_missing_key(monkeypatch, isolated_home):
    monkeypatch.delenv("TANDEM_TEST_KEY", raising=False)
    assert run_init() == 2


def test_two_families_still_fill_every_profile():
    small = Catalog({x.id: x for x in [m("vendor-6-lite", "lite", (6,), 0.5), m("vendor-6.2-pro", "pro", (6, 2), 10.0)]}, 0)
    profiles, _ = install.propose_profiles(small)
    assert {n: p["family"] for n, p in profiles.items()} == {"explore": "lite", "code": "lite", "review": "pro", "critical": "pro"}


def test_uninstall_keeps_relinked_skill_and_survives_removed_hooks(provider, isolated_home):
    run_init("--hooks")
    link = Path(isolated_home) / ".claude/skills/tandem"
    link.unlink()
    elsewhere = Path(isolated_home) / "my-skill"
    elsewhere.mkdir()
    link.symlink_to(elsewhere)
    settings = Path(isolated_home) / ".claude/settings.json"
    data = json.loads(settings.read_text())
    data.pop("hooks")
    settings.write_text(json.dumps(data))
    assert cli.main(["uninstall"]) == 0
    assert link.is_symlink()


from tandem.detect import Environment  # noqa: E402

WITH_CODEX = Environment("1.19.4", "codex-cli 1", True, True)
CODEX_ONLY = Environment(None, "codex-cli 1", True, True)


def test_init_codex_profiles_flag(provider, isolated_home, monkeypatch):
    monkeypatch.setattr(install, "detect", lambda config: WITH_CODEX)
    assert run_init("--codex-profiles", "code,review") == 0
    cfg = load_config(None)
    assert {n: p.runner for n, p in cfg.profiles.items()} == {"explore": "opencode", "code": "codex", "review": "codex",
                                                               "critical": "opencode"}
    assert cfg.codex.auth == "api"


def test_init_interactive_offers_codex_when_opencode_missing(provider, isolated_home, monkeypatch, capsys):
    monkeypatch.setattr(install, "detect", lambda config: CODEX_ONLY)
    answers = iter(["litellm", "https://gateway.example.test", "TANDEM_TEST_KEY", "", "", "", "", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert cli.main(["init"]) == 0
    assert "OpenCode: not installed" in capsys.readouterr().out
    assert {p.runner for p in load_config(None).profiles.values()} == {"codex"}


def test_init_chatgpt_only_needs_no_provider(isolated_home, monkeypatch):
    monkeypatch.setattr(install, "detect", lambda config: CODEX_ONLY)

    def no_catalog(*args):
        raise AssertionError("no provider with a ChatGPT subscription only")
    monkeypatch.setattr(install, "fetch_catalog", no_catalog)
    assert cli.main(["init", "--yes", "--preset", "none", "--codex-auth", "chatgpt", "--codex-model", "gpt-x"]) == 0
    cfg = load_config(None)
    assert cfg.codex.auth == "chatgpt" and cfg.provider.preset == "none"
    assert {(p.runner, p.model) for p in cfg.profiles.values()} == {("codex", "gpt-x")}


def test_init_chatgpt_needs_a_model(isolated_home, monkeypatch, capsys):
    monkeypatch.setattr(install, "detect", lambda config: CODEX_ONLY)
    assert cli.main(["init", "--yes", "--preset", "none", "--codex-auth", "chatgpt"]) == 2
    assert "--codex-model" in capsys.readouterr().err


def test_init_without_provider_puts_every_profile_on_codex(isolated_home, monkeypatch):
    monkeypatch.setattr(install, "detect", lambda config: CODEX_ONLY)
    assert cli.main(["init", "--yes", "--preset", "none", "--codex-auth", "chatgpt", "--codex-model", "gpt-x",
                     "--codex-profiles", "review"]) == 0
    assert {p.runner for p in load_config(None).profiles.values()} == {"codex"}


def test_skill_source_is_the_plugin_skill():
    src = install.skill_source()
    assert src.name == "tandem" and src.parent.name == "skills" and (src / "SKILL.md").is_file()


def test_uninstall_removes_link_to_legacy_skill_path(isolated_home, tmp_path):
    legacy = tmp_path / "pkg" / "tandem" / "assets" / "skill"
    legacy.mkdir(parents=True)
    link = install.claude_dir() / "skills" / "tandem"
    link.parent.mkdir(parents=True)
    link.symlink_to(legacy)
    install._save_record({"skill_link": str(link)})
    install.uninstall()
    assert not link.exists() and not link.is_symlink()


@pytest.fixture
def plugin(monkeypatch, tmp_path):
    root = tmp_path / "plugins cache" / "tandem" / "0.3.0"
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "tandem").write_text("#!/bin/sh\n")
    monkeypatch.setenv("TANDEM_PLUGIN_ROOT", str(root))
    return root


def settings_data(home):
    return json.loads((Path(home) / ".claude/settings.json").read_text())


def test_plugin_root_from_env(plugin):
    assert install.plugin_root() == plugin


def test_no_plugin_root_without_env(monkeypatch):
    monkeypatch.delenv("TANDEM_PLUGIN_ROOT", raising=False)
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT", raising=False)
    assert install.plugin_root() is None


def test_plugin_mode_init_links_no_skill_and_adds_no_hook(provider, isolated_home, plugin, capsys):
    assert run_init("--hooks") == 0
    assert not (Path(isolated_home) / ".claude/skills/tandem").exists()
    data = settings_data(isolated_home)
    assert "hooks" not in data or not data["hooks"]
    assert data["statusLine"]["command"].startswith(launcher_word() + " hook statusline")
    assert str(plugin / "bin/tandem") in install.launcher_path().read_text()
    assert "plugin" in capsys.readouterr().out


def test_init_statusline_only(provider, isolated_home):
    assert run_init("--statusline") == 0
    data = settings_data(isolated_home)
    assert install.TAG in data["statusLine"]["command"] and not data.get("hooks")


def write_settings(home, data):
    path = Path(home) / ".claude/settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data) if isinstance(data, dict) else data)
    return path


def launcher_word():
    import shlex
    return shlex.quote(str(install.launcher_path()))


def test_refresh_moves_an_old_plugin_path_to_the_launcher_keeps_wrap(isolated_home, plugin):
    old = "'/x/plugins cache/tandem/0.2.9/bin/tandem' hook statusline --wrap 'python3 /h/mine.py'"
    path = write_settings(isolated_home, {"statusLine": {"type": "command", "command": old, "refreshInterval": 15}})
    assert install.refresh_statusline(plugin) is True
    line = settings_data(isolated_home)["statusLine"]
    assert line["command"] == f"{launcher_word()} hook statusline --wrap 'python3 /h/mine.py'"
    assert line["refreshInterval"] == 15
    assert str(plugin / "bin/tandem") in install.launcher_path().read_text()
    assert list(path.parent.glob("settings.json.bak.*"))
    assert install.refresh_statusline(plugin) is False


def test_a_plugin_update_only_retargets_the_launcher(isolated_home, plugin, tmp_path):
    write_settings(isolated_home, {"statusLine": {"type": "command", "command": "'/old/bin/tandem' hook statusline"}})
    install.refresh_statusline(plugin)
    before = settings_data(isolated_home)
    newer = tmp_path / "plugins cache" / "tandem" / "0.3.1"
    (newer / "bin").mkdir(parents=True)
    (newer / "bin" / "tandem").write_text("#!/bin/sh\n")
    assert install.refresh_statusline(newer) is True
    assert settings_data(isolated_home) == before  # settings.json is not rewritten on every update
    assert str(newer / "bin/tandem") in install.launcher_path().read_text()


def test_the_launcher_runs_the_plugin_then_the_user_line_once_the_plugin_is_gone(isolated_home, plugin):
    import subprocess
    tandem = plugin / "bin" / "tandem"
    tandem.write_text("#!/bin/sh\necho from-plugin\n")
    tandem.chmod(0o755)
    write_settings(isolated_home, {"statusLine": {"type": "command", "command": "'/old/bin/tandem' hook statusline --wrap 'cat >/dev/null; echo mine'"}})
    install.refresh_statusline(plugin)
    command = settings_data(isolated_home)["statusLine"]["command"]

    def status_line():
        return subprocess.run(["sh", "-c", command], input="{}", capture_output=True, text=True).stdout.strip()

    assert status_line() == "from-plugin"
    shutil.rmtree(plugin)  # /plugin uninstall: tandem gets no chance to restore the user's line
    assert status_line() == "mine"


def test_refresh_leaves_foreign_statusline(isolated_home, plugin):
    write_settings(isolated_home, {"statusLine": {"type": "command", "command": "python3 mine.py"}})
    assert install.refresh_statusline(plugin) is False
    assert settings_data(isolated_home)["statusLine"]["command"] == "python3 mine.py"


def test_refresh_leaves_package_statusline(isolated_home, plugin):
    command = "/usr/bin/python3 -m tandem hook statusline"
    write_settings(isolated_home, {"statusLine": {"type": "command", "command": command}})
    assert install.refresh_statusline(plugin) is False


def test_refresh_ignores_invalid_settings(isolated_home, plugin):
    path = write_settings(isolated_home, "{")
    assert install.refresh_statusline(plugin) is False
    assert path.read_text() == "{"


def test_session_start_refreshes_in_plugin_mode(isolated_home, plugin, monkeypatch, capsys):
    import io
    from tandem import hooks
    old = "'/old/bin/tandem' hook statusline"
    write_settings(isolated_home, {"statusLine": {"type": "command", "command": old}})
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    assert hooks.session_start() == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert len(lines) == 1 and json.loads(lines[0])["systemMessage"]
    assert settings_data(isolated_home)["statusLine"]["command"].startswith(launcher_word())
    assert str(plugin) in install.launcher_path().read_text()


def test_package_hook_commands_ignore_the_current_directory(monkeypatch):
    monkeypatch.delenv("TANDEM_PLUGIN_ROOT", raising=False)
    monkeypatch.delenv("CLAUDE_PLUGIN_ROOT", raising=False)
    assert " -P -m tandem hook statusline" in install.hook_command("statusline")


def test_harden_adds_isolation_to_old_package_commands(isolated_home):
    old = "/opt/py/bin/python -m tandem hook statusline --wrap 'python3 mine.py'"
    hook = "/opt/py/bin/python -m tandem hook prompt-submit"
    write_settings(isolated_home, {"statusLine": {"type": "command", "command": old},
                                   "hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": hook}]}]}})
    assert install.harden_commands() is True
    data = settings_data(isolated_home)
    assert data["statusLine"]["command"] == "/opt/py/bin/python -P -m tandem hook statusline --wrap 'python3 mine.py'"
    assert data["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"] == "/opt/py/bin/python -P -m tandem hook prompt-submit"
    assert install.harden_commands() is False


def test_is_tandem_only_matches_tandem_shapes():
    assert install.is_tandem("/p/python -P -m tandem hook statusline")
    assert install.is_tandem("'/a b/bin/tandem' hook statusline --wrap 'x'")
    assert not install.is_tandem("echo 'tandem hook statusline'")
    assert not install.is_tandem("my-tandem hook statusline")


def test_refresh_with_hook_in_the_plugin_path(isolated_home, monkeypatch, tmp_path):
    root = tmp_path / "my hook plugins" / "tandem" / "0.3.1"
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "tandem").write_text("")
    old = "'/x/my hook plugins/tandem/0.3.0/bin/tandem' hook statusline --wrap 'python3 m.py'"
    write_settings(isolated_home, {"statusLine": {"type": "command", "command": old}})
    assert install.refresh_statusline(root) is True
    assert settings_data(isolated_home)["statusLine"]["command"] == f"{launcher_word()} hook statusline --wrap 'python3 m.py'"


def test_init_relinks_a_dangling_legacy_skill_link(provider, isolated_home, monkeypatch, tmp_path):
    monkeypatch.delenv("TANDEM_PLUGIN_ROOT", raising=False)
    link = Path(isolated_home) / ".claude/skills/tandem"
    link.parent.mkdir(parents=True)
    link.symlink_to(tmp_path / "gone" / "tandem" / "assets" / "skill")
    install._save_record({"skill_link": str(link)})
    assert run_init() == 0
    assert link.resolve() == install.skill_source().resolve()


def test_uninstall_keeps_a_personal_link_to_another_assets_skill(isolated_home, tmp_path):
    mine = tmp_path / "mine" / "assets" / "skill"
    mine.mkdir(parents=True)
    link = install.claude_dir() / "skills" / "tandem"
    link.parent.mkdir(parents=True)
    link.symlink_to(mine)
    install._save_record({"skill_link": str(link), "skill_target": str(tmp_path / "other")})
    install.uninstall()
    assert link.is_symlink()


def test_leftovers_see_a_link_to_another_tandem_copy(isolated_home, tmp_path):
    other = tmp_path / "site-packages" / "tandem" / "assets" / "skills" / "tandem"
    other.mkdir(parents=True)
    link = install.claude_dir() / "skills" / "tandem"
    link.parent.mkdir(parents=True)
    link.symlink_to(other)
    install._save_record({"skill_link": str(link), "skill_target": str(other)})
    assert install.init_leftovers() == [f"skill link {link}"]


def test_uninstall_backs_up_and_leaves_link_on_invalid_settings(provider, isolated_home, monkeypatch):
    monkeypatch.delenv("TANDEM_PLUGIN_ROOT", raising=False)
    assert run_init("--hooks") == 0
    settings = Path(isolated_home) / ".claude/settings.json"
    settings.write_text("{")
    assert install.uninstall() != 0
    assert (Path(isolated_home) / ".claude/skills/tandem").is_symlink() and settings.read_text() == "{"


def test_uninstall_restores_with_a_backup(provider, isolated_home, monkeypatch):
    monkeypatch.delenv("TANDEM_PLUGIN_ROOT", raising=False)
    assert run_init("--hooks") == 0
    settings = Path(isolated_home) / ".claude/settings.json"
    for old in settings.parent.glob("settings.json.bak.*"):
        old.unlink()
    assert install.uninstall() == 0
    assert list(settings.parent.glob("settings.json.bak.*"))


def test_uninstall_keeps_a_personal_command_mentioning_tandem_hook(provider, isolated_home, monkeypatch):
    monkeypatch.delenv("TANDEM_PLUGIN_ROOT", raising=False)
    assert run_init("--hooks") == 0
    settings = Path(isolated_home) / ".claude/settings.json"
    data = json.loads(settings.read_text())
    data["statusLine"] = {"type": "command", "command": "my-line --label 'tandem hook statusline'"}
    settings.write_text(json.dumps(data))
    install.uninstall()
    assert json.loads(settings.read_text())["statusLine"]["command"].startswith("my-line")


def test_statusline_setup_refreshes_an_old_plugin_path(provider, isolated_home, plugin):
    write_settings(isolated_home, {"statusLine": {"type": "command", "command": "'/old/bin/tandem' hook statusline"}})
    assert run_init("--statusline") == 0
    assert settings_data(isolated_home)["statusLine"]["command"].startswith(launcher_word())
    assert str(plugin) in install.launcher_path().read_text()


def test_claude_config_dir_is_honoured(monkeypatch, tmp_path):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "profile"))
    assert install.claude_dir() == tmp_path / "profile"


def test_uninstall_removes_the_launcher_with_the_status_line(provider, isolated_home, plugin):
    write_settings(isolated_home, {"statusLine": {"type": "command", "command": "echo mine"}})
    assert run_init("--statusline") == 0
    assert install.launcher_path().exists()
    install.uninstall()
    assert settings_data(isolated_home)["statusLine"]["command"] == "echo mine"
    assert not install.launcher_path().exists()


def test_init_refuses_a_url_with_credentials_before_any_request(isolated_home, monkeypatch, capsys):
    monkeypatch.setenv("TANDEM_TEST_KEY", "sk-sentinel")
    calls = []
    monkeypatch.setattr(install, "fetch_catalog", lambda *a: calls.append(a) or CATALOG)
    code = cli.main(["init", "--yes", "--preset", "litellm", "--base-url", "https://user:s3cret@gateway.example.test",
                     "--key-env", "TANDEM_TEST_KEY"])
    assert code == 2 and calls == []
    assert "s3cret" not in capsys.readouterr().err


def test_the_launcher_passes_stdin_to_the_plugin_and_to_the_user_line(isolated_home, plugin):
    import subprocess
    tandem = plugin / "bin" / "tandem"
    tandem.write_text("#!/bin/sh\nprintf 'plugin:'; cat\n")
    tandem.chmod(0o755)
    write_settings(isolated_home, {"statusLine": {"type": "command", "command": "'/old/bin/tandem' hook statusline --wrap 'printf mine:; cat'"}})
    install.refresh_statusline(plugin)
    command = settings_data(isolated_home)["statusLine"]["command"]
    run = lambda: subprocess.run(["sh", "-c", command], input='{"a":1}', capture_output=True, text=True).stdout
    assert run() == 'plugin:{"a":1}'
    shutil.rmtree(plugin)
    assert run() == 'mine:{"a":1}'


def test_the_launcher_never_replaces_or_removes_a_file_it_did_not_write(provider, isolated_home, plugin):
    launcher = install.launcher_path()
    launcher.parent.mkdir(parents=True, exist_ok=True)
    launcher.write_text("#!/bin/sh\necho mine\n")
    write_settings(isolated_home, {"statusLine": {"type": "command", "command": "'/old/bin/tandem' hook statusline"}})
    install.refresh_statusline(plugin)
    assert launcher.read_text() == "#!/bin/sh\necho mine\n"
    install.uninstall()
    assert launcher.read_text() == "#!/bin/sh\necho mine\n"


def test_generated_config_is_valid_toml_whatever_the_values_hold():
    import tomllib
    from tandem.config import Provider
    hint = 'Is the "VPN" on? See C:\\vpn\\help'
    text = install.config_text(Provider("litellm", "https://gateway.example.test", "MY_KEY", hint),
                               {"review": {"model": 'vendor/"odd"-model'}}, "fr")
    data = tomllib.loads(text)
    assert data["provider"]["unreachable_hint"] == hint
    assert data["profiles"]["review"]["model"] == 'vendor/"odd"-model'


def _fake_wt(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    marker = tmp_path / "wt-ran"
    tool = bin_dir / "wt"
    tool.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    return tool, marker


def test_init_yes_keeps_git_even_with_wt(provider, isolated_home, tmp_path, monkeypatch, capsys):
    _, marker = _fake_wt(tmp_path, monkeypatch)
    assert run_init() == 0
    assert load_config(None).worktree_create == "git" and not marker.exists()
    out = capsys.readouterr().out
    assert "proactive" in out and "provider" in out


def test_init_flag_sets_template_on_new_and_existing_config(provider, isolated_home):
    assert run_init("--worktree-create", "wt create {branch}") == 0
    assert load_config(None).worktree_create == "wt create {branch}"
    assert run_init("--worktree-create", "git") == 0  # config kept, only this key changes
    assert load_config(None).worktree_create == "git"
    assert run_init("--worktree-create", "wt create") == 2


def test_init_interactive_offers_wt_without_running_it(provider, isolated_home, tmp_path, monkeypatch, capsys):
    tool, marker = _fake_wt(tmp_path, monkeypatch)
    answers = iter(["litellm", "https://gateway.example.test", "TANDEM_TEST_KEY"])
    monkeypatch.setattr("builtins.input", lambda prompt="": "y" if "wt create" in prompt else next(answers, ""))
    assert cli.main(["init"]) == 0
    assert str(tool) in capsys.readouterr().out
    assert load_config(None).worktree_create == "wt create {branch}" and not marker.exists()
