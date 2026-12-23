import os
import subprocess
import threading
from pathlib import Path

import pytest

from tandem import worktrees

GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.test"]


def git(repo, *args):
    return subprocess.run([*GIT, "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "my repo"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    (path / "README").write_text("one\n")
    git(path, "add", "README")
    git(path, "commit", "-q", "-m", "one")
    return path


def script(tmp_path, name, body):
    path = tmp_path / name
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return path


def test_parse_template_rules():
    assert worktrees.parse_template("wt create {branch}") == ["wt", "create", "{branch}"]
    for bad in ("", "wt create", "{branch} x", "wt 'unclosed {branch}"):
        with pytest.raises(ValueError):
            worktrees.parse_template(bad)


def test_repo_root_and_commit(repo, tmp_path):
    assert worktrees.repo_root(repo / ".") == repo.resolve()
    assert worktrees.resolve_commit(repo, "HEAD") == git(repo, "rev-parse", "HEAD")
    with pytest.raises(worktrees.WorktreeError, match="unknown ref"):
        worktrees.resolve_commit(repo, "nope")
    outside = tmp_path / "plain"
    outside.mkdir()
    with pytest.raises(worktrees.WorktreeError, match="not inside a git repository"):
        worktrees.repo_root(outside)


def test_add_detached_records_and_remove(repo):
    commit = worktrees.resolve_commit(repo, "HEAD")
    path = worktrees.add_detached(repo, commit, worktrees.review_path("run-1"))
    assert (path / "README").read_text() == "one\n"
    record = worktrees.records()[0]
    assert record["kind"] == "review" and record["commit"] == commit and record["owner_pid"] == os.getpid()
    assert len(record["token"]) == 32
    assert worktrees.remove(path) is True
    assert not path.exists() and worktrees.records() == []


def test_parallel_records_are_all_kept(repo):
    commit = worktrees.resolve_commit(repo, "HEAD")
    threads = [threading.Thread(target=worktrees.add_detached, args=(repo, commit, worktrees.review_path(f"r{i}")))
               for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(worktrees.records()) == 4


def test_add_branch_git(repo):
    base = worktrees.resolve_commit(repo, "HEAD")
    path = worktrees.add_branch(repo, "feat/x", base, "git")
    assert path == repo.parent / "my repo-feat-x"
    assert git(path, "rev-parse", "--abbrev-ref", "HEAD") == "feat/x"
    assert worktrees.records()[0]["branch"] == "feat/x" and worktrees.records()[0]["kind"] == "work"


def test_add_branch_refuses_existing_and_bad_names(repo):
    git(repo, "branch", "taken")
    base = worktrees.resolve_commit(repo, "HEAD")
    with pytest.raises(worktrees.WorktreeError, match="already exists"):
        worktrees.add_branch(repo, "taken", base, "git")
    with pytest.raises(worktrees.WorktreeError, match="not a valid branch name"):
        worktrees.add_branch(repo, "bad..name", base, "git")


def test_template_runs_without_shell(repo, tmp_path):
    argv = tmp_path / "argv"
    tool = script(tmp_path, "mk", f'printf "%s\\n" "$@" > "{argv}"\n'
                                  f'exec git worktree add -q -b "$2" "{tmp_path}/custom" "$3"\n')
    base = worktrees.resolve_commit(repo, "HEAD")
    path = worktrees.add_branch(repo, "a;b", base, f"{tool} create {{branch}} {{base}}")
    assert argv.read_text().splitlines() == ["create", "a;b", base]
    assert path == (tmp_path / "custom").resolve()
    assert worktrees.records()[0]["path"] == str(path)


def test_template_that_creates_nothing(repo, tmp_path):
    tool = script(tmp_path, "noop", "echo secret-output; exit 0\n")
    base = worktrees.resolve_commit(repo, "HEAD")
    with pytest.raises(worktrees.WorktreeError, match="did not create") as exc:
        worktrees.add_branch(repo, "z", base, f"{tool} {{branch}}")
    assert "secret-output" not in str(exc.value)
    assert worktrees.records() == []


def test_template_on_wrong_commit_is_not_recorded(repo, tmp_path):
    first = worktrees.resolve_commit(repo, "HEAD")
    (repo / "README").write_text("two\n")
    git(repo, "commit", "-q", "-am", "two")
    tool = script(tmp_path, "mk", f'exec git worktree add -q -b "$1" "{tmp_path}/w" HEAD\n')
    with pytest.raises(worktrees.WorktreeError, match="not at"):
        worktrees.add_branch(repo, "y", first, f"{tool} {{branch}}")
    assert worktrees.records() == [] and (tmp_path / "w").exists()


def test_remove_refuses_a_reused_path(repo):
    commit = worktrees.resolve_commit(repo, "HEAD")
    path = worktrees.add_detached(repo, commit, worktrees.review_path("run-2"))
    git(repo, "worktree", "remove", "--force", str(path))
    git(repo, "worktree", "add", "-q", "--detach", str(path), "HEAD")
    assert worktrees.remove(path) is False
    assert path.exists()


def test_checkout_does_not_run_repo_hooks(repo, tmp_path):
    marker = tmp_path / "hook-ran"
    hook = repo / ".git" / "hooks" / "post-checkout"
    hook.write_text(f"#!/bin/sh\ntouch '{marker}'\n")
    hook.chmod(0o755)
    worktrees.add_detached(repo, worktrees.resolve_commit(repo, "HEAD"), worktrees.review_path("run-3"))
    worktrees.add_branch(repo, "feat/h", worktrees.resolve_commit(repo, "HEAD"), "git")
    assert not marker.exists()
