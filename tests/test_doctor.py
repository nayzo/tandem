import json
import time

import pytest

from tandem import doctor, http, paths, probe
from tandem.catalog import Catalog, ModelInfo
from tandem.config import load_config

PRO = ModelInfo("vendor-6.2-pro", "pro", (6, 2), 2.0, 10.0, True, 900000)
PRO_NEW = ModelInfo("vendor-6.3-pro", "pro", (6, 3), 3.0, 15.0, True, 900000)


def cfg(text='[provider]\npreset = "litellm"\nbase_url = "https://gateway.example.test"\n[profiles.review]\nmodel = "vendor-6.2-pro"\n'):
    path = paths.config_dir() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return load_config(None)


@pytest.fixture
def offline(monkeypatch):
    monkeypatch.setattr(doctor, "opencode_version", lambda: (1, 19, 4))
    monkeypatch.setattr(doctor, "load_catalog", lambda config: Catalog({PRO.id: PRO, PRO_NEW.id: PRO_NEW}, time.time()))


def test_doctor_reports_user_agent_override(offline, capsys):
    oc = paths.config_dir().parent / "opencode" / "opencode.json"
    oc.parent.mkdir(parents=True, exist_ok=True)
    oc.write_text(json.dumps({"agent": {"tandem-review": {"permission": {"bash": {"curl *": "allow"}}}}}))
    assert doctor.run(cfg()) == 1
    assert "agent.tandem-review.permission" in capsys.readouterr().out


def test_doctor_lists_proposals(offline, capsys):
    text = '[provider]\npreset = "litellm"\nbase_url = "https://gateway.example.test"\n'
    for name in ("explore", "code", "critical", "review"):
        text += f'[profiles.{name}]\nmodel = "vendor-6.2-pro"\n'
    assert doctor.run(cfg(text)) == 0
    out = capsys.readouterr().out
    assert "vendor-6.3-pro available, 1.5x" in out
    assert "review    vendor-6.2-pro, effort high, by pinned" in out


def test_probe_records_refused_effort(monkeypatch):
    def post(url, key, body, timeout=120):
        if body.get("reasoning_effort") == "max":
            raise http.HttpError(400, "unsupported value")
        return {"choices": []}

    monkeypatch.setattr(http, "post_json", post)
    results = probe.run(cfg(), "vendor-6.2-pro")
    assert results["max"] is False and results["high"] is True
    assert probe.load()["vendor-6.2-pro"]["max"] is False


FAKES = __import__("pathlib").Path(__file__).parent / "fakes"
ALL_PINNED = "".join(f'[profiles.{n}]\nmodel = "vendor-6.2-pro"\n' for n in ("explore", "code", "critical"))
BASE = '[provider]\npreset = "litellm"\nbase_url = "https://gateway.example.test"\n'


def test_doctor_reports_missing_codex(offline, capsys):
    text = BASE + ALL_PINNED + '[profiles.review]\nmodel = "vendor-6.2-pro"\nrunner = "codex"\n[runners.codex]\nbinary = "codex-not-installed"\n'
    assert doctor.run(cfg(text)) == 1
    out = capsys.readouterr().out
    assert "Codex" in out and "codex-not-installed" in out and "1 problem" in out


def test_doctor_codex_version(offline, capsys, monkeypatch):
    monkeypatch.setenv("PATH", f"{FAKES}:{__import__('os').environ['PATH']}")
    text = BASE + ALL_PINNED + '[profiles.review]\nmodel = "vendor-6.2-pro"\nrunner = "codex"\n'
    assert doctor.run(cfg(text)) == 0
    assert "codex-cli 9.9.9" in capsys.readouterr().out


def test_doctor_chatgpt_login_checked(offline, capsys, monkeypatch):
    monkeypatch.setenv("PATH", f"{FAKES}:{__import__('os').environ['PATH']}")
    monkeypatch.setenv("FAKE_CODEX_LOGGED_IN", "0")
    text = (BASE + ALL_PINNED + '[profiles.review]\nmodel = "gpt-x"\nrunner = "codex"\n'
            '[runners.codex]\nauth = "chatgpt"\n')
    assert doctor.run(cfg(text)) == 1
    out = capsys.readouterr().out
    assert "codex login" in out
    assert "gpt-x" in out and "subscription" in out


def test_doctor_no_codex_section_without_codex_profiles(offline, capsys):
    doctor.run(cfg(BASE + ALL_PINNED + '[profiles.review]\nmodel = "vendor-6.2-pro"\n'))
    assert "Codex" not in capsys.readouterr().out


def test_doctor_opencode_optional_when_unused(offline, capsys, monkeypatch):
    monkeypatch.setenv("PATH", f"{FAKES}:{__import__('os').environ['PATH']}")
    monkeypatch.setattr(doctor, "opencode_version", lambda: None)
    text = BASE + "".join(f'[profiles.{n}]\nmodel = "vendor-6.2-pro"\nrunner = "codex"\n'
                          for n in ("explore", "code", "critical", "review"))
    assert doctor.run(cfg(text)) == 0
    assert "no profile uses it" in capsys.readouterr().out


def test_doctor_reports_broken_codex_sandbox(offline, capsys, monkeypatch):
    monkeypatch.setenv("PATH", f"{FAKES}:{__import__('os').environ['PATH']}")
    monkeypatch.setenv("FAKE_CODEX_SANDBOX", "0")
    text = BASE + ALL_PINNED + '[profiles.review]\nmodel = "vendor-6.2-pro"\nrunner = "codex"\n'
    assert doctor.run(cfg(text)) == 1
    out = capsys.readouterr().out
    assert "sandbox" in out and "RTM_NEWADDR" in out and "docs/security.md" in out


def test_doctor_chatgpt_only_skips_provider(capsys, monkeypatch):
    monkeypatch.setenv("PATH", f"{FAKES}:{__import__('os').environ['PATH']}")
    monkeypatch.setattr(doctor, "opencode_version", lambda: None)

    def no_catalog(config):
        raise AssertionError("no catalog without a provider")
    monkeypatch.setattr(doctor, "load_catalog", no_catalog)
    text = ('[provider]\npreset = "none"\n[runners.codex]\nauth = "chatgpt"\n'
            + "".join(f'[profiles.{n}]\nrunner = "codex"\nmodel = "gpt-x"\n' for n in ("explore", "code", "review", "critical")))
    assert doctor.run(cfg(text)) == 0
    out = capsys.readouterr().out
    assert "no API provider" in out and "gpt-x" in out


def test_doctor_reports_memory(offline, capsys, tmp_path, isolated_home):
    import re, subprocess
    from pathlib import Path
    project = tmp_path / "proj"
    project.mkdir()
    subprocess.run(["git", "init", "-q", str(project)], check=True)
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(project))
    folder = Path(isolated_home) / ".claude/projects" / slug / "memory"
    folder.mkdir(parents=True)
    (folder / "MEMORY.md").write_text("- [Gone](gone.md) : hook\n")
    doctor.run(cfg(), None, project)
    out = capsys.readouterr().out
    assert "== Memory" in out and "1 lines" in out and "gone.md" in out


def _plugin_installed(home):
    from pathlib import Path
    data = Path(home) / ".claude/plugins/installed_plugins.json"
    data.parent.mkdir(parents=True, exist_ok=True)
    data.write_text(json.dumps({"version": 2, "plugins": {"tandem@tandem": [{"scope": "user"}]}}))


def test_doctor_warns_plugin_and_init_install(offline, capsys, isolated_home):
    from pathlib import Path
    from tandem import install
    _plugin_installed(isolated_home)
    link = Path(isolated_home) / ".claude/skills/tandem"
    link.parent.mkdir(parents=True)
    link.symlink_to(install.skill_source())
    install._save_record({"skill_link": str(link)})
    assert doctor.run(cfg()) == 1
    out = capsys.readouterr().out
    assert "== Install" in out and "installed twice" in out and "tandem uninstall" in out


def test_doctor_quiet_with_plugin_only(offline, capsys, isolated_home):
    _plugin_installed(isolated_home)
    doctor.run(cfg())
    out = capsys.readouterr().out
    assert "Claude Code plugin" in out and "installed twice" not in out


def test_doctor_flags_unbounded_profiles_under_a_budget(offline, capsys):
    base = '[provider]\npreset = "litellm"\nbase_url = "https://gateway.example.test"\n[profiles.review]\nmodel = "vendor-6.2-pro"\n'
    doctor.run(cfg(base + '[budget]\ndaily = 5.0\n'))
    assert "review" in capsys.readouterr().out.split("no max_tokens")[0].splitlines()[-1]
    assert doctor.run(cfg(base + '[budget]\ndaily = 5.0\nhard = true\n')) == 1
    assert "no max_tokens" in capsys.readouterr().out


def test_doctor_checks_the_budget_of_subscription_only_setups(offline, capsys):
    text = '[provider]\npreset = "none"\n[runners.codex]\nauth = "chatgpt"\n[budget]\ndaily_tokens = 100000\nhard = true\n'
    for name in ("explore", "code", "review", "critical"):
        text += f'[profiles.{name}]\nrunner = "codex"\nmodel = "gpt-x"\n'
    assert doctor.run(cfg(text)) == 1
    assert "no max_tokens" in capsys.readouterr().out


def test_doctor_prints_mode_and_worktree(offline, capsys):
    doctor.run(cfg())
    out = capsys.readouterr().out
    assert "delegation: proactive" in out and "worktree create: git" in out and "git version" in out


def test_doctor_flags_missing_template_program(offline, capsys):
    text = '[provider]\npreset = "litellm"\nbase_url = "https://gateway.example.test"\n[profiles.review]\nmodel = "vendor-6.2-pro"\n'
    assert doctor.run(cfg(text + '[worktree]\ncreate = "nope-tool-xyz create {branch}"\n')) == 1
    assert "nope-tool-xyz not found" in capsys.readouterr().out


def test_doctor_flags_old_git(offline, capsys, monkeypatch):
    monkeypatch.setattr(doctor, "git_version", lambda: (2, 25, 1))
    assert doctor.run(cfg()) == 1
    assert "2.31" in capsys.readouterr().out


def test_config_show_lists_new_settings(capsys):
    from tandem import cli
    cfg()
    assert cli.main(["config", "show"]) == 0
    out = capsys.readouterr().out
    assert "delegation.mode = 'proactive'" in out and "worktree.create = 'git'" in out
