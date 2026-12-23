"""What a delegate receives besides the brief: the project's own agent rules and Claude's memory index."""

from __future__ import annotations

import re
from pathlib import Path

from tandem import paths
from tandem.config import _git, main_checkout, repo_file


def is_linked_worktree(path: Path) -> bool:
    git_dir = _git(path, "rev-parse", "--path-format=absolute", "--git-dir")
    common = _git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return bool(git_dir) and bool(common) and git_dir != common


def claude_memory_dir(project_dir: Path) -> Path:
    """Claude Code keys project memory on the main checkout path, every non-alphanumeric character as '-'."""
    slug = re.sub(r"[^A-Za-z0-9]", "-", str(main_checkout(project_dir)))
    return paths.claude_dir() / "projects" / slug / "memory"


def claude_memory_index(project_dir: Path) -> Path | None:
    candidate = claude_memory_dir(project_dir) / "MEMORY.md"
    return candidate if candidate.is_file() else None


def attachments(project_dir: Path, extra: list[Path], always: tuple[str, ...] = (),
                snapshot: bool = False) -> tuple[list[Path], list[str]]:
    """AGENTS.md, CLAUDE.md when it is a distinct file, Claude's memory index, `always_attach`, then the caller's files.

    The project config of OpenCode is disabled for safety, so tandem attaches these rule files itself. Repository files
    are attached only when their real target stays in the repository (a linked worktree may point into its main
    checkout). Files passed with --attach are the caller's explicit choice.
    """
    found: list[Path] = []
    warnings: list[str] = []
    for name in ("AGENTS.md", "CLAUDE.md"):
        target, warning = repo_file(project_dir / name, project_dir, snapshot)
        if warning:
            warnings.append(warning)
        if target is not None and target not in found:
            found.append(target)
    memory = claude_memory_index(project_dir)
    if memory is not None:
        found.append(memory)
    for name in always:
        path = Path(name).expanduser()
        if not path.is_absolute():
            warnings.append(f"context.always_attach: {name} must be an absolute or ~ path, not attached")
        elif path.is_file():
            if path.resolve() not in found:
                found.append(path.resolve())
        else:
            warnings.append(f"context.always_attach: {name} not found, not attached")
    for path in extra:
        resolved = path.resolve()
        if resolved not in found:
            found.append(resolved)
    return found, warnings
