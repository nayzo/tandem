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
    env = {**os.environ, **run_env(cfg(monkeypatch), Choice(PRO.id, "high", "selector", PRO), "review")}
    # The real HOME: OpenCode must find its own install; the content above never contains a secret.
    env["HOME"] = os.path.expanduser(f"~{os.environ.get('USER', '')}") if os.environ.get("USER") else env["HOME"]
    out = subprocess.run(["opencode", "debug", "config"], cwd=repo, env=env, capture_output=True, text=True, timeout=120)
    resolved = json.loads(out.stdout)
    bash = resolved["agent"]["tandem-review"]["permission"]["bash"]
    assert "curl *" not in bash
    assert bash["*"] == "deny"
