import os
import subprocess

import pytest

from tandem import config
from tandem.config import ConfigError, load_config, project_context


def write_user_config(text: str) -> None:
    path = config.user_config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def git_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def test_defaults_define_four_profiles():
    cfg = load_config(None)
    assert list(cfg.profiles) == ["explore", "code", "review", "critical"]
    assert [p.effort for p in cfg.profiles.values()] == ["medium", "high", "high", "xhigh"]
    assert all(p.description for p in cfg.profiles.values())


def test_user_config_overrides_defaults_and_records_source():
    write_user_config('[profiles.review]\nfamily = "pro"\neffort = "xhigh"\n')
    cfg = load_config(None)
    assert cfg.profiles["review"].family == "pro"
    assert cfg.profiles["review"].effort == "xhigh"
    assert cfg.sources["profiles.review.effort"] == "user"
    assert cfg.sources["profiles.explore.effort"] == "default"


def test_project_overlay_cannot_raise_limits(tmp_path):
    repo = git_repo(tmp_path / "shop")
    write_user_config('[budget]\ndaily = 5.0\n[profiles.code]\nmax_tokens = 100000\n')
    overlay = config.config_dir_projects() / "shop.toml"
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text('[budget]\ndaily = 50.0\n[profiles.code]\nmax_tokens = 50000\n')
    cfg = load_config(repo)
    assert cfg.daily_budget == 5.0
    assert cfg.profiles["code"].max_tokens == 50000
    assert any("budget.daily" in w for w in cfg.warnings)


def test_project_overlay_cannot_add_review_permissions(tmp_path):
    repo = git_repo(tmp_path / "shop")
    overlay = config.config_dir_projects() / "shop.toml"
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text('[permissions]\nreview_allow = ["cat *"]\nwork_deny = ["make release*"]\n')
    cfg = load_config(repo)
    assert cfg.permissions.review_allow == ()
    assert cfg.permissions.work_deny == ("make release*",)
    assert any("permissions.review_allow" in w for w in cfg.warnings)


def test_repo_tandem_dir_limits_ignored_and_reported(tmp_path):
    repo = git_repo(tmp_path / "shop")
    (repo / ".tandem").mkdir()
    (repo / ".tandem/config.toml").write_text('[budget]\ndaily = 999.0\n[profiles.review]\nmodel = "vendor-9-max"\n')
    cfg = load_config(repo)
    assert cfg.daily_budget is None
    assert cfg.profiles["review"].model is None
    ignored = [w for w in cfg.warnings if ".tandem/config.toml" in w]
    assert len(ignored) == 2


def test_flag_model_outside_allowlist_rejected():
    write_user_config('[models]\nallow = ["vendor-6.2-pro"]\n')
    cfg = load_config(None)
    with pytest.raises(ConfigError):
        cfg.check_flag_model("vendor-6.3-ultra")
    cfg.check_flag_model("vendor-6.2-pro")


def test_effort_outside_allowed_efforts_rejected():
    write_user_config('[models]\nefforts = ["low", "medium", "high"]\n')
    with pytest.raises(ConfigError, match="critical"):
        load_config(None)  # the default critical profile asks for xhigh


def test_invalid_values_rejected():
    write_user_config('[profiles.code]\non_missing = "maybe"\n')
    with pytest.raises(ConfigError):
        load_config(None)


def test_env_file_does_not_override_existing_env(monkeypatch):
    env_file = config.user_config_file().parent / ".env"
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text('# comment\nTANDEM_TEST_A="from-file"\nTANDEM_TEST_B=from-file\n')
    monkeypatch.setenv("TANDEM_TEST_A", "from-env")
    monkeypatch.delenv("TANDEM_TEST_B", raising=False)
    load_config(None)
    assert os.environ["TANDEM_TEST_A"] == "from-env"
    assert os.environ["TANDEM_TEST_B"] == "from-file"
    monkeypatch.delenv("TANDEM_TEST_B")


def test_overlay_replace_marker_replaces_repo_context(tmp_path):
    repo = git_repo(tmp_path / "shop")
    (repo / ".tandem").mkdir()
    (repo / ".tandem/context.md").write_text("team context\n")
    overlay = config.config_dir_projects() / "shop.md"
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text("<!-- replace -->\nmy context\n")
    text, _ = project_context(repo)
    assert "my context" in text and "team context" not in text
    overlay.write_text("my addition\n")
    text, _ = project_context(repo)
    assert text.index("team context") < text.index("my addition")


def test_project_name_uses_main_checkout_and_mapping(tmp_path):
    repo = git_repo(tmp_path / "shop")
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "--allow-empty", "-m", "init"], check=True,
                   env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})
    worktree = tmp_path / "wt"
    subprocess.run(["git", "-C", str(repo), "worktree", "add", "-q", str(worktree)], check=True)
    assert config.project_name(worktree) == "shop"
    write_user_config(f'[projects]\n"{repo}" = "storefront"\n')
    assert config.project_name(worktree) == "storefront"


def test_overlay_allow_without_common_model_allows_none(tmp_path):
    import subprocess
    from tandem import config as config_mod
    repo = tmp_path / "proj"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    user = config_mod.user_config_file()
    user.parent.mkdir(parents=True, exist_ok=True)
    user.write_text('[models]\nallow = ["model-a"]\n')
    overlay = config_mod.config_dir_projects() / "proj.toml"
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text('[models]\nallow = ["model-b"]\n')
    cfg = config_mod.load_config(repo)
    assert not cfg.is_allowed("model-a") and not cfg.is_allowed("model-b")


def test_profile_runner_defaults_to_opencode():
    cfg = load_config(None)
    assert {p.runner for p in cfg.profiles.values()} == {"opencode"}


def test_profile_runner_codex():
    write_user_config('[profiles.code]\nrunner = "codex"\n')
    assert load_config(None).profiles["code"].runner == "codex"


def test_unknown_runner_is_config_error():
    write_user_config('[profiles.code]\nrunner = "aider"\n')
    with pytest.raises(ConfigError, match="profile code: runner"):
        load_config(None)


def test_codex_settings_defaults():
    codex = load_config(None).codex
    assert (codex.auth, codex.binary) == ("api", "codex")


def test_codex_auth_invalid_is_config_error():
    write_user_config('[runners.codex]\nauth = "token"\n')
    with pytest.raises(ConfigError, match="runners.codex.auth"):
        load_config(None)


def test_chatgpt_auth_requires_pinned_model():
    write_user_config('[runners.codex]\nauth = "chatgpt"\n[profiles.code]\nrunner = "codex"\nfamily = "pro"\n')
    with pytest.raises(ConfigError, match="profile code"):
        load_config(None)


def test_chatgpt_auth_with_pinned_model_loads():
    write_user_config('[runners.codex]\nauth = "chatgpt"\n[profiles.code]\nrunner = "codex"\nmodel = "gpt-x"\n')
    assert load_config(None).profiles["code"].model == "gpt-x"


def test_overlay_cannot_change_runner(tmp_path):
    repo = git_repo(tmp_path / "shop")
    overlay = config.config_dir_projects() / "shop.toml"
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text('[profiles.code]\nrunner = "codex"\n[runners.codex]\nauth = "chatgpt"\n')
    cfg = load_config(repo)
    assert cfg.profiles["code"].runner == "opencode"
    assert cfg.codex.auth == "api"
    assert any("profiles.code.runner" in w for w in cfg.warnings)
    assert any("runners.codex.auth" in w for w in cfg.warnings)


def test_context_and_memory_settings_read(tmp_path):
    write_user_config('[context]\nalways_attach = ["~/.claude/CLAUDE.md"]\n[memory]\nindex_lines = 100\n')
    cfg = load_config(None)
    assert cfg.always_attach == ("~/.claude/CLAUDE.md",)
    assert (cfg.memory.index_lines, cfg.memory.index_kb, cfg.memory.note_kb) == (100, 20, 12)


def test_overlay_cannot_add_always_attach(tmp_path):
    repo = git_repo(tmp_path / "shop")
    overlay = config.config_dir_projects() / "shop.toml"
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text('[context]\nalways_attach = ["/etc/passwd"]\n')
    cfg = load_config(repo)
    assert cfg.always_attach == () and any("context.always_attach" in w for w in cfg.warnings)


def test_permission_lists_must_be_lists():
    write_user_config('[permissions]\nreview_allow = "cat *"\n')
    with pytest.raises(config.ConfigError, match="review_allow"):
        load_config(None)


def test_env_file_names_are_remembered(monkeypatch):
    env = config.paths.config_dir() / ".env"
    env.parent.mkdir(parents=True, exist_ok=True)
    env.write_text("TANDEM_T_KEY=a\nTANDEM_T_OTHER=b\n")
    monkeypatch.delenv("TANDEM_T_KEY", raising=False)
    monkeypatch.delenv("TANDEM_T_OTHER", raising=False)
    config.load_env_file()
    assert {"TANDEM_T_KEY", "TANDEM_T_OTHER"} <= config.ENV_FILE_NAMES


def test_base_url_with_credentials_rejected():
    write_user_config('[provider]\nbase_url = "https://user:s3cret@gateway.example.test"\n')
    with pytest.raises(ConfigError, match="key_env"):
        load_config(None)


@pytest.mark.parametrize("value", [0, -5])
def test_max_tokens_must_be_positive(value):
    write_user_config(f'[profiles.review]\nmax_tokens = {value}\n')
    with pytest.raises(ConfigError, match="max_tokens"):
        load_config(None)


@pytest.mark.parametrize("text, key", [
    ('[models]\ndeny = "gpt-5"\n', "models.deny"),
    ('[models]\nallow = "gpt-*"\n', "models.allow"),
    ('[profiles.review]\nfallback = "pro"\n', "profiles.review.fallback"),
    ('[context]\nalways_attach = "notes.md"\n', "context.always_attach"),
])
def test_a_bare_string_where_a_list_is_expected_is_refused(text, key):
    """A denylist written as a string would deny one character at a time, so nothing."""
    write_user_config(text)
    with pytest.raises(ConfigError, match=key.replace(".", r"\.")):
        load_config(None)


@pytest.mark.parametrize("text, key", [
    ("[budget]\ndaily = -5\n", "budget.daily"),
    ("[budget]\ndaily = inf\n", "budget.daily"),
    ("[budget]\ndaily = nan\n", "budget.daily"),
    ("[profiles.review]\nmax_price = -1\n", "profiles.review.max_price"),
    ("[profiles.review]\nmax_price = inf\n", "profiles.review.max_price"),
])
def test_money_limits_must_be_finite_and_not_negative(text, key):
    write_user_config(text)
    with pytest.raises(ConfigError, match=key.replace(".", r"\.")):
        load_config(None)


@pytest.mark.parametrize("user, overlay", [
    ("", '[models]\ndeny = "gpt-5"\n'),
    ("", '[models]\nallow = "gpt-5"\n'),
    ("", '[permissions]\nwork_deny = "make deploy"\n'),
    ('[models]\ndeny = "gpt-5"\n', '[models]\ndeny = ["other"]\n'),
])
def test_a_bare_string_list_is_refused_before_the_overlay_merge(tmp_path, user, overlay):
    """The merge would split a string into characters, a valid-looking list that denies nothing."""
    repo = git_repo(tmp_path / "shop")
    write_user_config(user)
    path = config.config_dir_projects() / "shop.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(overlay)
    with pytest.raises(ConfigError, match="must be a list of strings"):
        load_config(repo)


def test_delegation_and_worktree_defaults():
    cfg = load_config(None)
    assert cfg.delegation_mode == "proactive"
    assert cfg.worktree_create == "git"


def test_delegation_mode_rejects_unknown():
    write_user_config('[delegation]\nmode = "always"\n')
    with pytest.raises(ConfigError, match="delegation.mode"):
        load_config(None)


def _overlay(tmp_path, text):
    repo = git_repo(tmp_path / "shop")
    overlay = config.config_dir_projects() / "shop.toml"
    overlay.parent.mkdir(parents=True, exist_ok=True)
    overlay.write_text(text)
    return repo


def test_overlay_may_lower_delegation_mode(tmp_path):
    repo = _overlay(tmp_path, '[delegation]\nmode = "off"\n')
    assert load_config(repo).delegation_mode == "off"


def test_overlay_cannot_raise_delegation_mode(tmp_path):
    write_user_config('[delegation]\nmode = "on-demand"\n')
    repo = _overlay(tmp_path, '[delegation]\nmode = "proactive"\n')
    cfg = load_config(repo)
    assert cfg.delegation_mode == "on-demand"
    assert any("delegation.mode" in w for w in cfg.warnings)


def test_overlay_cannot_choose_worktree_command(tmp_path):
    repo = _overlay(tmp_path, '[worktree]\ncreate = "evil {branch}"\n')
    cfg = load_config(repo)
    assert cfg.worktree_create == "git"
    assert any("worktree.create" in w for w in cfg.warnings)


def test_worktree_template_must_name_branch():
    write_user_config('[worktree]\ncreate = "wt create"\n')
    with pytest.raises(ConfigError, match=r"\{branch\}"):
        load_config(None)


def test_worktree_template_accepted():
    write_user_config('[worktree]\ncreate = "wt create {branch}"\n')
    assert load_config(None).worktree_create == "wt create {branch}"
