import re
import subprocess
from pathlib import Path

import pytest

from tandem.context import attachments, is_linked_worktree
from tandem.prompts import preamble


def repo(tmp_path):
    path = tmp_path / "proj"
    path.mkdir()
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def test_agents_and_distinct_claude_attached(tmp_path):
    path = repo(tmp_path)
    (path / "AGENTS.md").write_text("rules")
    (path / "CLAUDE.md").write_text("more")
    assert attachments(path, [])[0] == [(path / "AGENTS.md").resolve(), (path / "CLAUDE.md").resolve()]


def test_claude_link_to_agents_skipped(tmp_path):
    path = repo(tmp_path)
    (path / "AGENTS.md").write_text("rules")
    (path / "CLAUDE.md").symlink_to("AGENTS.md")
    assert attachments(path, [])[0] == [(path / "AGENTS.md").resolve()]


def test_memory_index_found(tmp_path, isolated_home):
    path = repo(tmp_path)
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(path))
    memory = Path(isolated_home) / ".claude/projects" / slug / "memory/MEMORY.md"
    memory.parent.mkdir(parents=True)
    memory.write_text("- fact")
    assert memory in attachments(path, [])[0]


def test_main_checkout_is_not_linked_worktree(tmp_path):
    assert not is_linked_worktree(repo(tmp_path))


def test_preamble_language():
    assert "Write the whole report in French." in preamble("review", "fr")
    assert "READ-ONLY" in preamble("review", "en")


def test_repo_files_pointing_outside_are_ignored(tmp_path):
    path = repo(tmp_path)
    secret = tmp_path / "outside.txt"
    secret.write_text("sk-outside")
    (path / "AGENTS.md").symlink_to(secret)
    files, warnings = attachments(path, [])
    assert files == [] and "outside the repository" in warnings[0]


def test_context_link_outside_never_read(tmp_path):
    from tandem.config import project_context
    path = repo(tmp_path)
    secret = tmp_path / "key.txt"
    secret.write_text("sk-outside")
    (path / ".tandem").mkdir()
    (path / ".tandem/context.md").symlink_to(secret)
    text, warnings = project_context(path)
    assert "sk-outside" not in text and warnings


def test_always_attach_added_after_memory(tmp_path, isolated_home):
    path = repo(tmp_path)
    rules = Path(isolated_home) / ".claude/CLAUDE.md"
    rules.parent.mkdir(parents=True)
    rules.write_text("personal rules")
    files, warnings = attachments(path, [], always=("~/.claude/CLAUDE.md",))
    assert files[-1] == rules.resolve() and warnings == []


def test_always_attach_missing_file_is_a_warning(tmp_path):
    files, warnings = attachments(repo(tmp_path), [], always=("~/nowhere.md",))
    assert files == [] and any("always_attach" in w and "nowhere.md" in w for w in warnings)


def test_repo_context_never_reads_git_metadata(tmp_path):
    from tandem.config import repo_file
    path = repo(tmp_path)
    (path / ".tandem").mkdir()
    (path / ".tandem" / "context.md").symlink_to(path / ".git" / "config")
    target, warning = repo_file(path / ".tandem" / "context.md", path)
    assert target is None and ".git" in warning


def test_memory_index_honours_claude_config_dir(tmp_path, monkeypatch):
    path = repo(tmp_path)
    profile = tmp_path / "profile"
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(profile))
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(path))
    memory = profile / "projects" / slug / "memory/MEMORY.md"
    memory.parent.mkdir(parents=True)
    memory.write_text("- fact")
    assert memory in attachments(path, [])[0]


def test_always_attach_must_be_absolute_or_home(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "rules.md").write_text("x")
    files, warnings = attachments(repo(tmp_path), [], always=("rules.md",))
    assert files == [] and any("absolute" in w for w in warnings)


def test_non_utf8_context_is_read_with_a_warning(tmp_path):
    from tandem.config import project_context
    path = repo(tmp_path)
    (path / ".tandem").mkdir()
    (path / ".tandem" / "context.md").write_bytes(b"caf\xe9 rules")
    text, warnings = project_context(path)
    assert "caf" in text and any("UTF-8" in w for w in warnings)


@pytest.mark.parametrize("target", ["config/production.env", "config/app.secrets.json", "deploy/.aws/config", "keys/server.key"])
def test_links_to_secrets_inside_the_repository_are_never_read(tmp_path, target):
    """The same names OpenCode's permissions refuse: tandem reads these files itself, before those permissions apply."""
    from tandem.config import project_context
    path = repo(tmp_path)
    secret = path / target
    secret.parent.mkdir(parents=True, exist_ok=True)
    secret.write_text("sk-inside")
    (path / ".tandem").mkdir()
    (path / ".tandem/context.md").symlink_to(secret)
    (path / "AGENTS.md").symlink_to(secret)
    text, warnings = project_context(path)
    assert "sk-inside" not in text and warnings
    files, warnings = attachments(path, [])
    assert files == [] and "secret" in warnings[0]


def test_a_repository_whose_name_looks_secret_still_gets_its_files(tmp_path):
    (tmp_path / "secrets-vault").mkdir()
    path = repo(tmp_path / "secrets-vault")
    (path / "AGENTS.md").write_text("rules")
    assert attachments(path, [])[0] == [(path / "AGENTS.md").resolve()]


def test_an_oversized_context_file_is_left_out_with_a_warning(tmp_path, monkeypatch):
    from tandem import config as config_module
    from tandem.config import project_context
    monkeypatch.setattr(config_module, "MAX_CONTEXT_FILE", 1000)
    path = repo(tmp_path)
    (path / ".tandem").mkdir()
    (path / ".tandem" / "context.md").write_text("r" * 5000)
    text, warnings = project_context(path)
    assert "r" not in text and any("larger than" in w for w in warnings)  # never cut: a key could straddle the cut
