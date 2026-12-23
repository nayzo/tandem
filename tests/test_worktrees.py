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


# --- clean -------------------------------------------------------------------------------------------------------

from tandem import cli  # noqa: E402


def _base(repo):
    return worktrees.resolve_commit(repo, "HEAD")


def test_clean_removes_review_and_merged_clean_work(repo):
    review = worktrees.add_detached(repo, _base(repo), worktrees.review_path("r"))
    work = worktrees.add_branch(repo, "feat/m", _base(repo), "git")
    (work / ".gitignore").write_text("*.log\n")
    git(work, "add", ".gitignore")
    git(work, "commit", "-q", "-m", "ignore logs")
    (work / "ignored.log").write_text("x")  # ignored files do not block
    git(repo, "merge", "-q", "--ff-only", "feat/m")
    assert sorted(o for _, o in worktrees.clean(False)) == ["removed", "removed"]
    assert not review.exists() and not work.exists()
    assert git(repo, "branch", "--list", "feat/m") == "" and worktrees.records() == []


def test_clean_keeps_untracked(repo):
    path = worktrees.add_branch(repo, "feat/u", _base(repo), "git")
    (path / "new.txt").write_text("x")
    assert worktrees.clean(False) == [(str(path), "kept: uncommitted changes")]
    assert path.exists()


def test_clean_keeps_unmerged(repo):
    path = worktrees.add_branch(repo, "feat/n", _base(repo), "git")
    (path / "README").write_text("changed\n")
    git(path, "commit", "-q", "-am", "work")
    assert worktrees.clean(False) == [(str(path), "kept: branch not merged into main")]


def test_clean_keeps_other_branch_checked_out(repo):
    path = worktrees.add_branch(repo, "feat/o", _base(repo), "git")
    git(path, "checkout", "-q", "--detach")
    assert worktrees.clean(False) == [(str(path), "kept: not on branch feat/o")]


def test_clean_keeps_a_running_review(repo):
    path = worktrees.add_detached(repo, _base(repo), worktrees.review_path("live"))
    worktrees._update(lambda items: [{**r, "owner_pid": os.getppid()} for r in items])
    assert worktrees.clean(False) == [(str(path), "kept: run in progress")]


def test_clean_ignores_unrecorded_and_forgets_vanished(repo, tmp_path):
    manual = tmp_path / "manual"
    git(repo, "worktree", "add", "-q", "--detach", str(manual), "HEAD")
    gone = worktrees.add_detached(repo, _base(repo), worktrees.review_path("gone"))
    git(repo, "worktree", "remove", "--force", str(gone))
    assert worktrees.clean(False) == [(str(gone), "forgotten: no longer exists")]
    assert manual.exists() and worktrees.records() == []


def test_clean_dry_run_changes_nothing(repo):
    path = worktrees.add_detached(repo, _base(repo), worktrees.review_path("d"))
    assert worktrees.clean(True) == [(str(path), "would remove")]
    assert path.exists() and len(worktrees.records()) == 1


def test_cli_worktree_list_and_clean(repo, capsys):
    path = worktrees.add_detached(repo, _base(repo), worktrees.review_path("c"))
    assert cli.main(["worktree", "list"]) == 0
    assert str(path) in capsys.readouterr().out
    assert cli.main(["worktree", "clean", "--dry-run"]) == 0
    assert "would remove" in capsys.readouterr().out
    assert cli.main(["worktree", "clean"]) == 0
    assert not path.exists()


def test_clean_keeps_a_work_worktree_whose_run_is_alive(repo):
    path = worktrees.add_branch(repo, "feat/live", _base(repo), "git")  # tip merged and clean, but still in use
    worktrees._update(lambda items: [{**r, "owner_pid": os.getppid()} for r in items])
    assert worktrees.clean(False) == [(str(path), "kept: run in progress")]


# --- fixes after the final review --------------------------------------------------------------------------------

def test_modified_review_snapshot_is_kept(repo):
    path = worktrees.add_detached(repo, _base(repo), worktrees.review_path("touched"))
    (path / "mine.txt").write_text("user work")
    assert worktrees.remove(path) is False and path.exists()
    assert worktrees.clean(False) == [(str(path), "kept: changed since the review")]


def test_review_snapshot_with_new_commit_is_kept(repo):
    path = worktrees.add_detached(repo, _base(repo), worktrees.review_path("committed"))
    (path / "README").write_text("edited\n")
    git(path, "commit", "-q", "-am", "edit in snapshot")
    assert worktrees.clean(False) == [(str(path), "kept: changed since the review")]


def test_review_root_is_private(repo):
    worktrees.add_detached(repo, _base(repo), worktrees.review_path("p"))
    assert (worktrees.review_path("p").parent.stat().st_mode & 0o777) == 0o700


def test_clean_prefers_remote_default_without_origin_head(repo, tmp_path):
    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    git(repo, "remote", "add", "origin", str(remote))
    git(repo, "push", "-q", "origin", "main")  # origin/main exists, origin/HEAD is not set
    path = worktrees.add_branch(repo, "feat/local", _base(repo), "git")
    (path / "README").write_text("local only\n")
    git(path, "commit", "-q", "-am", "local")
    git(repo, "merge", "-q", "--ff-only", "feat/local")  # merged locally, not pushed
    assert worktrees.clean(False) == [(str(path), "kept: branch not merged into main")]
