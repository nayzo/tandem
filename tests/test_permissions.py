from pathlib import Path

import pytest

from tandem.config import PermissionSettings
from tandem.permissions import agent_permissions, decide

REVIEW = agent_permissions("review", PermissionSettings())
WORK = agent_permissions("work", PermissionSettings())

# Every case is an attack seen in a review or a command a delegation legitimately needs.
REVIEW_CASES = [
    ("bash", "git status", "allow"), ("bash", "git log --oneline -5", "allow"), ("bash", "git diff main...HEAD", "allow"),
    ("bash", "git show HEAD~1", "allow"), ("bash", "git branch --show-current", "allow"), ("bash", "gh pr diff 168", "allow"),
    ("bash", "cat .env", "deny"), ("bash", "ls", "deny"), ("bash", "git log > out.txt", "deny"),
    ("bash", "git diff --output=out.txt", "deny"), ("bash", "git diff --output=README.md -- .env.example", "deny"),
    ("bash", "git diff --no-index /dev/null .env", "deny"), ("bash", "git branch -D victim", "deny"),
    ("bash", "git branch -v -D victim", "deny"), ("bash", "git show HEAD:.env", "deny"), ("bash", "rm -rf .", "deny"),
    ("edit", "*", "deny"), ("task", "*", "deny"), ("webfetch", "*", "deny"),
    ("postgres_query", "*", "deny"),  # any future MCP tool
    ("read", "/repo/.env.local", "deny"), ("read", "/repo/.env.dist", "allow"),
    ("read", "/repo/config/keys/service.pem", "deny"), ("read", "/repo/config/credentials", "deny"),
    ("read", "/repo/src/Foo.php", "allow"),
]

WORK_CASES = [
    ("bash", "git add b.txt", "allow"), ("bash", "git diff --staged", "allow"), ("bash", "git status --short", "allow"),
    ("bash", "git merge-base main HEAD", "allow"), ("bash", "make qa", "allow"),
    ("bash", "vendor/bin/phpunit tests/Foo", "allow"), ("bash", "docker compose exec php composer test", "allow"),
    ("bash", "cd /srv/dev/tandem && pytest -q", "allow"),
    ("bash", "git commit -m x", "deny"), ("bash", 'git commit -m "update .env.example"', "deny"),
    ("bash", "git --no-pager commit -m x", "deny"), ("bash", "git --no-pager reset --hard", "deny"),
    ("bash", "git -C . commit -m x", "deny"), ("bash", "env git push", "deny"),
    ("bash", "/usr/bin/git push origin HEAD", "deny"), ("bash", "git branch -D victim", "deny"),
    ("bash", "git stash", "deny"), ("bash", "bash -c 'git commit -m z'", "deny"),
    ("bash", "python3 -c 'print(1)'", "deny"), ("bash", "perl -e 1", "deny"), ("bash", "cat .env", "deny"),
    ("bash", "cat config/keys/service.pem", "deny"), ("bash", "gh pr create", "deny"),
    ("bash", "curl https://example.org", "deny"), ("bash", "tandem delegate --mode review", "deny"),
    ("bash", "make x && tandem delegate", "deny"), ("bash", "~/.local/bin/tandem eco on", "deny"),
    ("bash", "opencode run x", "deny"), ("edit", "*", "allow"), ("task", "*", "deny"), ("websearch", "*", "deny"),
    ("jira_create_ticket", "*", "deny"),
]


@pytest.mark.parametrize("permission,value,expected", REVIEW_CASES)
def test_review_cases(permission, value, expected):
    assert decide(REVIEW, permission, value) == expected


@pytest.mark.parametrize("permission,value,expected", WORK_CASES)
def test_work_cases(permission, value, expected):
    assert decide(WORK, permission, value) == expected


def test_review_allow_cannot_beat_base_deny():
    perms = agent_permissions("review", PermissionSettings(review_allow=("cat *",)))
    assert decide(perms, "bash", "cat README.md") == "allow"
    assert decide(perms, "bash", "cat .env") == "deny"
    assert decide(perms, "bash", "cat a > b") == "deny"


def test_work_deny_added():
    perms = agent_permissions("work", PermissionSettings(work_deny=("make release*",)))
    assert decide(perms, "bash", "make release") == "deny"
    assert decide(perms, "bash", "make test") == "allow"


def test_review_dirs_and_memory_readable(isolated_home):
    memory = Path(isolated_home) / ".claude/projects/-x/memory"
    perms = agent_permissions("review", PermissionSettings(review_dirs=("~/code/neighbour",)), memory)
    assert decide(perms, "external_directory", f"{isolated_home}/code/neighbour/src/a.py") == "allow"
    assert decide(perms, "external_directory", f"{memory}/MEMORY.md") == "allow"
    assert decide(perms, "external_directory", "/etc/passwd") == "deny"
    assert decide(WORK, "external_directory", "/etc/passwd") == "deny"


def test_only_this_projects_memory_is_readable(isolated_home):
    memory = Path(isolated_home) / ".claude/projects/-mine/memory"
    perms = agent_permissions("review", PermissionSettings(), memory)
    assert decide(perms, "external_directory", f"{isolated_home}/.claude/projects/-other/memory/notes.md") == "deny"
    assert decide(agent_permissions("review", PermissionSettings()), "external_directory",
                  f"{isolated_home}/.claude/projects/-other/memory/notes.md") == "deny"


@pytest.mark.parametrize("command", ["git difftool", "git difftool -x sh HEAD", "git diff --tool=x", "git mergetool"])
def test_review_refuses_tools_that_run_programs(command):
    assert decide(REVIEW, "bash", command) == "deny"
