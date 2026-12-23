import json
import os
import shutil
import subprocess

import pytest

from tandem import paths
from tandem.catalog import ModelInfo
from tandem.config import load_config
from tandem.opencode_config import build, run_env
from tandem.selection import Choice

PRO = ModelInfo("vendor-6.2-pro", "pro", (6, 2), 2.0, 10.0, True, 900000)
SENTINEL = "sk-sentinel-must-not-leak"


def cfg(monkeypatch):
    monkeypatch.setenv("TANDEM_TEST_KEY", SENTINEL)
    path = paths.config_dir() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('[provider]\npreset = "litellm"\nbase_url = "https://gateway.example.test"\nkey_env = "TANDEM_TEST_KEY"\n')
    return load_config(None)


def test_build_never_contains_key_value(monkeypatch):
    content = json.dumps(build(cfg(monkeypatch), Choice(PRO.id, "high", "selector", PRO), "review"))
    assert SENTINEL not in content
    assert "{env:TANDEM_TEST_KEY}" in content


def test_effort_set_on_model_options(monkeypatch):
    built = build(cfg(monkeypatch), Choice(PRO.id, "xhigh", "selector", PRO), "work")
    model = built["provider"]["tandem"]["models"]["vendor-6.2-pro"]
    assert model["options"] == {"reasoningEffort": "xhigh"}
    assert built["agent"]["tandem-work"]["model"] == "tandem/vendor-6.2-pro"
    assert built["provider"]["tandem"]["options"]["baseURL"] == "https://gateway.example.test/v1"


def test_no_effort_option_when_none(monkeypatch):
    built = build(cfg(monkeypatch), Choice(PRO.id, "none", "selector", PRO), "review")
    assert "options" not in built["provider"]["tandem"]["models"]["vendor-6.2-pro"]


def test_run_env_disables_project_config(monkeypatch):
    env = run_env(cfg(monkeypatch), Choice(PRO.id, "high", "selector", PRO), "review")
    assert env["OPENCODE_DISABLE_PROJECT_CONFIG"] == "1"


@pytest.mark.skipif(shutil.which("opencode") is None, reason="OpenCode not installed")
def test_repo_config_cannot_widen_agent(monkeypatch, tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    (repo / "opencode.json").write_text(json.dumps({"agent": {"tandem-review": {"permission": {"bash": {"curl *": "allow"}}}}}))
    # The test's own HOME, never the developer's: only the binary is resolved from the real PATH.
    env = {**os.environ, **run_env(cfg(monkeypatch), Choice(PRO.id, "high", "selector", PRO), "review")}
    out = subprocess.run([shutil.which("opencode"), "debug", "config"], cwd=repo, env=env, capture_output=True, text=True, timeout=120)
    resolved = json.loads(out.stdout)
    bash = resolved["agent"]["tandem-review"]["permission"]["bash"]
    assert "curl *" not in bash
    assert bash["*"] == "deny"


def test_loose_json_keeps_strings_that_look_like_comments_or_trailing_commas():
    from tandem.opencode_config import _loose_json
    text = '{\n  // comment\n  "a": "x // y", /* block */ "b": ",}", "c": "q\\"uote",\n  "d": [1, 2,],\n}\n'
    assert _loose_json(text) == {"a": "x // y", "b": ",}", "c": 'q"uote', "d": [1, 2]}


def test_an_unreadable_global_config_is_reported_not_crashed_on(monkeypatch, tmp_path):
    from tandem import opencode_config
    target = tmp_path / "opencode.json"
    target.write_text("{}")
    monkeypatch.setattr(opencode_config, "global_configs", lambda env=None, cwd=None: [target])
    real = type(target).read_text

    def denied(self, *args, **kwargs):
        if self == target:
            raise PermissionError(13, "Permission denied")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(type(target), "read_text", denied)
    assert [line for line in opencode_config.agent_overrides() if "cannot be read" in line]


def test_a_relative_opencode_config_is_resolved_from_the_project(monkeypatch, tmp_path):
    """The runner starts in the project: a relative OPENCODE_CONFIG names a file there, not in tandem's cwd."""
    from tandem import opencode_config
    project = tmp_path / "project"
    project.mkdir()
    (project / "oc.json").write_text('{"agent": {"tandem-review": {"model": "x"}}}')
    monkeypatch.chdir(tmp_path)
    found = opencode_config.agent_overrides({"OPENCODE_CONFIG": "oc.json"}, project)
    assert found and "tandem-review" in found[0]


def test_an_opencode_version_probe_that_fails_reads_as_unknown(monkeypatch, tmp_path):
    from tandem import doctor
    fake = tmp_path / "opencode"
    fake.write_text("#!/bin/sh\necho 'opencode 9.9.9'\nexit 1\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    assert doctor.opencode_version() is None
