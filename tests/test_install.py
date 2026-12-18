import json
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
    assert "'" + str(plugin / "bin/tandem") + "' hook statusline" in data["statusLine"]["command"]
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


def test_refresh_rewrites_old_plugin_path_keeps_wrap(isolated_home, plugin):
    old = "'/x/plugins cache/tandem/0.2.9/bin/tandem' hook statusline --wrap 'python3 /h/mine.py'"
    path = write_settings(isolated_home, {"statusLine": {"type": "command", "command": old, "refreshInterval": 15}})
    assert install.refresh_statusline(plugin) is True
    line = settings_data(isolated_home)["statusLine"]
    assert line["command"] == f"'{plugin}/bin/tandem' hook statusline --wrap 'python3 /h/mine.py'"
    assert line["refreshInterval"] == 15
    assert list(path.parent.glob("settings.json.bak.*"))
    assert install.refresh_statusline(plugin) is False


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
    assert str(plugin) in settings_data(isolated_home)["statusLine"]["command"]
