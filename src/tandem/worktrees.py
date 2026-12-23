"""Git worktrees tandem creates for a delegation: a temporary snapshot for a review, a new branch for work.

Every worktree tandem creates is recorded with a token written in its git admin folder, so that tandem removes only
the worktrees it made (a path reused by another worktree has no token), and `tandem worktree clean` only once it is
sure nothing of the user's would be lost.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

from tandem import paths
from tandem.fileio import atomic_write, locked

# Never run the repository's hooks or fsmonitor on a checkout tandem makes: a review must not execute project code.
GIT = ["git", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false"]
TOKEN_FILE = "tandem-id"
TEMPLATE_TIMEOUT = 300


class WorktreeError(Exception):
    pass


def parse_template(text: str) -> list[str]:
    """The argv of a user's worktree command, placeholders still in place. Raises ValueError when unusable."""
    try:
        argv = shlex.split(text)
    except ValueError as exc:
        raise ValueError(f"cannot read the command ({exc})") from None
    if not argv:
        raise ValueError("the command is empty")
    if not any("{branch}" in arg for arg in argv):
        raise ValueError("the command must contain {branch}")
    if "{branch}" in argv[0] or "{base}" in argv[0]:
        raise ValueError("the program itself cannot be a placeholder")
    return argv


def _git(repo: Path, *args: str, timeout: int = 60) -> subprocess.CompletedProcess:
    try:
        return subprocess.run([*GIT, "-C", str(repo), *args], capture_output=True, text=True, timeout=timeout,
                              check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(args, 1, "", f"git did not run ({type(exc).__name__})")


def _out(repo: Path, *args: str) -> str | None:
    done = _git(repo, *args)
    return done.stdout.strip() if done.returncode == 0 else None


def repo_root(path: Path) -> Path:
    top = _out(path, "rev-parse", "--show-toplevel") if path.is_dir() else None
    if not top:
        raise WorktreeError(f"{path} is not inside a git repository")
    return Path(top).resolve()


def resolve_commit(repo: Path, ref: str) -> str:
    sha = _out(repo, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{ref}^{{commit}}")
    if not sha:
        raise WorktreeError(f"unknown ref {ref!r} in {repo}")
    return sha


def check_branch(repo: Path, branch: str) -> None:
    if branch.startswith("-") or _out(repo, "check-ref-format", "--branch", branch) is None:
        raise WorktreeError(f"{branch!r} is not a valid branch name")
    if _out(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"):
        raise WorktreeError(f"branch {branch!r} already exists")


def review_path(run_name: str) -> Path:
    return paths.state_dir() / "worktrees" / run_name


def work_path(repo: Path, branch: str) -> Path:
    return repo.parent / f"{repo.name}-{branch.replace('/', '-')}"


# --- record ------------------------------------------------------------------------------------------------------

def _record_file() -> Path:
    return paths.state_dir() / "worktrees.json"


def records() -> list[dict[str, Any]]:
    try:
        data = json.loads(_record_file().read_text())
    except (FileNotFoundError, ValueError):
        return []
    return [r for r in data if isinstance(r, dict) and "path" in r] if isinstance(data, list) else []


def _update(change) -> None:
    with locked(_record_file()):
        items = change(records())
        atomic_write(_record_file(), json.dumps(items, indent=1))


def _admin_dir(path: Path) -> Path | None:
    try:
        text = (path / ".git").read_text().strip()
    except OSError:
        return None
    if not text.startswith("gitdir: "):
        return None
    admin = Path(text.removeprefix("gitdir: "))
    return admin if admin.is_absolute() else (path / admin).resolve()


def _stamp_and_record(repo: Path, path: Path, kind: str, **extra: Any) -> None:
    admin = _admin_dir(path)
    if admin is None:
        raise WorktreeError(f"{path} is not a linked worktree")
    token = uuid.uuid4().hex
    (admin / TOKEN_FILE).write_text(token)
    entry = {"path": str(path), "repo": str(repo), "kind": kind, "token": token, "owner_pid": os.getpid(),
             "created_at": time.time(), **extra}
    _update(lambda items: [*[r for r in items if r["path"] != str(path)], entry])


def is_ours(record: dict[str, Any]) -> bool:
    """The recorded worktree is still the one tandem made: listed by its repository and carrying our token."""
    path = Path(record["path"])
    listed = _out(Path(record["repo"]), "worktree", "list", "--porcelain") or ""
    if f"worktree {path}" not in listed.splitlines():
        return False
    admin = _admin_dir(path)
    try:
        return admin is not None and (admin / TOKEN_FILE).read_text().strip() == record.get("token")
    except OSError:
        return False


def forget(path: Path) -> None:
    _update(lambda items: [r for r in items if r["path"] != str(path)])


# --- create ------------------------------------------------------------------------------------------------------

def _private_dir(path: Path) -> None:
    """A folder only the user can read: a snapshot of a private repository must not become readable by others."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or path.stat().st_uid != os.getuid():
        raise WorktreeError(f"{path} is not a private folder of yours: review worktrees are not created there")
    os.chmod(path, 0o700)


def add_detached(repo: Path, commit: str, path: Path) -> Path:
    """A snapshot of `commit` for a review, recorded as kind `review`."""
    _private_dir(path.parent)
    done = _git(repo, "worktree", "add", "--detach", str(path), commit, timeout=300)
    if done.returncode != 0:
        raise WorktreeError(f"could not create the review worktree (git exit {done.returncode})")
    path = path.resolve()
    _stamp_and_record(repo, path, "review", commit=commit)
    return path


def _find_branch(repo: Path, branch: str) -> Path | None:
    current: Path | None = None
    for line in (_out(repo, "worktree", "list", "--porcelain") or "").splitlines():
        if line.startswith("worktree "):
            current = Path(line.removeprefix("worktree "))
        elif line == f"branch refs/heads/{branch}" and current is not None:
            return current
    return None


def add_branch(repo: Path, branch: str, base: str, create: str) -> Path:
    """A new branch `branch` at commit `base` in a new worktree, through git or the user's command; recorded as `work`.

    A worktree the user's command made but that is not what was asked (another commit, another repository) is left in
    place and not recorded.
    """
    check_branch(repo, branch)
    if create == "git":
        path = work_path(repo, branch)
        if path.exists():
            raise WorktreeError(f"{path} already exists")
        done = _git(repo, "worktree", "add", "-b", branch, str(path), base, timeout=300)
        if done.returncode != 0:
            raise WorktreeError(f"could not create the worktree (git exit {done.returncode})")
    else:
        argv = [arg.replace("{branch}", branch).replace("{base}", base) for arg in parse_template(create)]
        log = paths.state_dir() / "worktrees" / "last-create.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(log, "w") as out:
                os.chmod(log, 0o600)
                code = subprocess.run(argv, cwd=repo, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                      timeout=TEMPLATE_TIMEOUT, check=False).returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise WorktreeError(f"the worktree command did not run ({type(exc).__name__}), see {log}") from None
        if code != 0:
            raise WorktreeError(f"the worktree command failed (exit {code}), see {log}")
        found = _find_branch(repo, branch)
        if found is None:
            raise WorktreeError(f"the worktree command did not create a worktree for {branch}, see {log}")
        path = found
        head = _out(path, "rev-parse", "HEAD")
        common = _out(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
        if head != base or common != _out(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"):
            raise WorktreeError(f"the worktree command made {path}, not at {base[:12]} of this repository: "
                                "left in place, not recorded")
    path = path.resolve()
    _stamp_and_record(repo, path, "work", branch=branch, commit=base)
    return path


# --- remove ------------------------------------------------------------------------------------------------------

def _snapshot_intact(record: dict[str, Any]) -> bool:
    """A review snapshot nobody changed: still detached at its commit, nothing modified or added."""
    path = Path(record["path"])
    if _git(path, "symbolic-ref", "-q", "HEAD").returncode == 0:
        return False
    if _out(path, "rev-parse", "HEAD") != record.get("commit"):
        return False
    status = _git(path, "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none")
    return status.returncode == 0 and not status.stdout.strip()


def remove(path: Path) -> bool:
    """Remove a worktree tandem recorded. Never raises; False when it stays (not ours, or git refused).

    Only a review snapshot is forced (nobody writes in it); a work worktree with changes makes git refuse.
    """
    try:
        record = next((r for r in records() if r["path"] == str(path)), None)
        if record is None or not is_ours(record):
            return False
        if record["kind"] == "review" and not _snapshot_intact(record):
            return False  # someone worked in it: never forced away
        args = ["worktree", "remove", *(["--force"] if record["kind"] == "review" else []), str(path)]
        if _git(Path(record["repo"]), *args).returncode != 0:
            return False
        forget(path)
        return True
    except Exception:  # noqa: BLE001
        return False


# --- clean -------------------------------------------------------------------------------------------------------

def _alive(pid: Any) -> bool:
    if not isinstance(pid, int) or pid == os.getpid():
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OverflowError):
        return True
    return True


def _default_target(repo: Path) -> tuple[str, str] | None:
    """(ref to compare with, name to show) of the default branch, the remote one first: merged locally but not pushed
    does not count. None when unknown."""
    names = ["main", "master"]
    head = _out(repo, "symbolic-ref", "--short", "-q", "refs/remotes/origin/HEAD")
    if head:
        names.insert(0, head.removeprefix("origin/"))
    for prefix in ("refs/remotes/origin/", "refs/heads/"):
        for name in names:
            if _out(repo, "rev-parse", "--verify", "--quiet", f"{prefix}{name}"):
                return f"{prefix}{name}", name
    return None


def _work_verdict(record: dict[str, Any]) -> str | None:
    """None when the work worktree can go, else why it stays."""
    path, repo, branch = Path(record["path"]), Path(record["repo"]), record.get("branch", "")
    if _out(path, "symbolic-ref", "--short", "-q", "HEAD") != branch:
        return f"not on branch {branch}"
    status = _git(path, "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none")
    if status.returncode != 0 or status.stdout.strip():
        return "uncommitted changes"
    target = _default_target(repo)
    if target is None:
        return "default branch unknown"
    if _git(repo, "merge-base", "--is-ancestor", f"refs/heads/{branch}", target[0]).returncode != 0:
        return f"branch not merged into {target[1]}"
    return None


def clean(dry_run: bool) -> list[tuple[str, str]]:
    """Remove the recorded worktrees that can go; say why the others stay. Never touches an unrecorded worktree."""
    outcomes: list[tuple[str, str]] = []
    for record in records():
        path = Path(record["path"])
        if not path.exists():
            if not dry_run:
                forget(path)
            outcomes.append((str(path), "forgotten: no longer exists"))
            continue
        if not is_ours(record):
            outcomes.append((str(path), "kept: not the worktree tandem created"))
            continue
        if _alive(record.get("owner_pid")):
            outcomes.append((str(path), "kept: run in progress"))
            continue
        if record["kind"] == "work":
            reason = _work_verdict(record)
        else:
            reason = None if _snapshot_intact(record) else "changed since the review"
        if reason is not None:
            outcomes.append((str(path), f"kept: {reason}"))
            continue
        if dry_run:
            outcomes.append((str(path), "would remove"))
            continue
        if not remove(path):
            outcomes.append((str(path), "kept: git refused to remove it"))
            continue
        outcome = "removed"
        if record["kind"] == "work" and _git(Path(record["repo"]), "branch", "-d", record["branch"]).returncode != 0:
            outcome = f"removed, branch {record['branch']} kept (git branch -d refused)"
        outcomes.append((str(path), outcome))
    return outcomes


def list_lines() -> list[str]:
    lines = []
    for record in records():
        what = record.get("branch") or f"{str(record.get('commit', ''))[:12]}"
        state = "" if Path(record["path"]).exists() else " (gone)"
        lines.append(f"{record['kind']:<6} {what:<24} {record['path']}{state}")
    return lines
