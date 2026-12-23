"""Git worktrees tandem creates for a delegation: a temporary snapshot for a review, a new branch for work.

Every worktree tandem creates is recorded, so that `tandem worktree clean` removes only those, and only once it is sure
nothing of the user's would be lost.
"""

from __future__ import annotations

import shlex

PLACEHOLDERS = ("{branch}", "{base}")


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
