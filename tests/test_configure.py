import builtins

import pytest

from tandem import cli, configure
from tandem.config import ConfigError, load_config, user_config_file

BASE = ('# my comment\nreport_language = "fr"\n\n[provider]\npreset = "litellm"\nbase_url = "https://gw.example.test"\n'
        'key_env = "K"\n\n[profiles.code]\nfamily = "mid"   # keep me\n\n[profiles.review]\nfamily = "pro"\n')


def write(text=BASE):
    path = user_config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_set_key_replaces_in_place_and_keeps_comments():
    text = configure.set_key(BASE, "profiles.code.family", "pro")
    assert 'family = "pro"' in text and "# my comment" in text and text.count("[profiles.code]") == 1


def test_set_key_adds_to_existing_section():
    text = configure.set_key(BASE, "profiles.code.runner", "codex")
    section = text.split("[profiles.code]")[1].split("[profiles.review]")[0]
    assert 'runner = "codex"' in section


def test_set_key_creates_section():
    text = configure.set_key(BASE, "runners.codex.auth", "chatgpt")
    assert '[runners.codex]\nauth = "chatgpt"' in text


def test_set_top_level_key():
    text = configure.set_key(BASE, "max_parallel", 2)
    assert text.index("max_parallel = 2") < text.index("[provider]")


def test_unset_key():
    text = configure.unset_key(BASE, "profiles.code.family")
    assert "keep me" not in text and "[profiles.code]" in text


def test_parse_value():
    assert configure.parse_value("3") == 3
    assert configure.parse_value("true") is True
    assert configure.parse_value('["a", "b"]') == ["a", "b"]
    assert configure.parse_value("codex") == "codex"


def test_apply_validates_and_restores_on_error():
    path = write()
    with pytest.raises(ConfigError):
        configure.apply([("profiles.code.runner", "aider")])
    assert path.read_text() == BASE


def test_apply_refuses_unknown_key():
    write()
    with pytest.raises(ConfigError, match="not a setting"):
        configure.apply([("profiles.code.colour", "blue")])


def test_cli_config_set_and_unset(capsys):
    write()
    assert cli.main(["config", "set", "profiles.code.runner", "codex"]) == 0
    assert load_config(None).profiles["code"].runner == "codex"
    assert cli.main(["config", "unset", "profiles.code.runner"]) == 0
    assert load_config(None).profiles["code"].runner == "opencode"
    assert cli.main(["config", "set", "profiles.code.effort", "insane"]) == 2
    assert "effort" in capsys.readouterr().err


def test_configure_interactive_changes_a_profile(monkeypatch, capsys):
    write()
    answers = iter(["code", "runner", "codex", "effort", "xhigh", "", ""])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))
    monkeypatch.setattr(configure, "detect", lambda config: configure.Environment("1.19.4", "codex-cli 1", True, True))
    assert cli.main(["configure"]) == 0
    profile = load_config(None).profiles["code"]
    assert (profile.runner, profile.effort) == ("codex", "xhigh")
    assert "# my comment" in user_config_file().read_text()


def test_configure_interactive_eco_and_budget(monkeypatch):
    write()
    answers = iter(["eco", "five_hour", "70", "weekly", "90", "", "budget", "daily", "3.5", "", ""])
    monkeypatch.setattr(builtins, "input", lambda prompt="": next(answers))
    monkeypatch.setattr(configure, "detect", lambda config: configure.Environment(None, None, None, None))
    assert cli.main(["configure"]) == 0
    cfg = load_config(None)
    assert (cfg.eco.five_hour, cfg.eco.weekly, cfg.daily_budget) == (70, 90, 3.5)


def test_apply_restores_on_value_error():
    path = write()
    with pytest.raises(ConfigError):
        configure.apply([("budget.daily", "abc")])
    assert path.read_text() == BASE


def test_cli_config_set_delegation_and_worktree(capsys):
    write()
    assert cli.main(["config", "set", "delegation.mode", "on-demand"]) == 0
    assert cli.main(["config", "set", "worktree.create", "wt create {branch}"]) == 0
    cfg = load_config(None)
    assert (cfg.delegation_mode, cfg.worktree_create) == ("on-demand", "wt create {branch}")
    assert cli.main(["config", "set", "worktree.create", "wt create"]) == 2
