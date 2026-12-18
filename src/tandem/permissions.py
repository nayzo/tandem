"""Permissions of the two delegate agents, in OpenCode's format.

OpenCode semantics (verified on real runs): `*` matches anything, including `/` and spaces, and the LAST matching rule
wins. `review` denies every shell command except a list of read commands, then denies dangerous patterns again so that
they win over the allowed prefixes. `work` allows the shell, then denies everything that would commit, publish, reach
the network, run inline code, read secrets or start a nested delegation. The developer's config can add rules, never
remove a base one: additions are placed so that the base denies still come last.
"""

from __future__ import annotations

import re
from pathlib import Path

from tandem.config import PermissionSettings

SECRET_PATTERNS = (
    "*.env*", "*.pem*", "*.key*", "*.p12*", "*.pfx*", "*auth.json*", "*.auth0*", "*.ssh*", "*.aws*",
    "*credentials*", "*id_rsa*", "*id_ed25519*", "*secrets*",
)

READ_RULES = {
    "*": "allow",
    "*.env": "deny", "*.env.*": "deny", "*.env.example": "allow", "*.env.dist": "allow",
    "*.pem": "deny", "*.key": "deny", "*.p12": "deny", "*.pfx": "deny",
    "**/.auth0/**": "deny", "**/auth.json": "deny", "**/.ssh/**": "deny", "**/.aws/**": "deny",
    "**/.credentials.json": "deny", "**/credentials": "deny", "**/credentials.*": "deny",
    "**/id_rsa*": "deny", "**/id_ed25519*": "deny", "*.secrets.*": "deny",
}

REVIEW_ALLOW = (
    "git status*", "git diff*", "git log*", "git show*", "git blame*", "git ls-files*", "git grep*", "git rev-parse*",
    "git merge-base*", "git describe*", "git shortlog*", "gh pr view*", "gh pr diff*", "gh pr list*", "gh pr checks*",
    "git branch", "git branch --show-current", "git branch -a", "git branch -r", "git branch -vv", "git branch --list",
)

REVIEW_DENY = (
    "*>*", "*--output*", "*--no-index*", "*--ext-diff*", "*-O*", "*--open-files-in-pager*", "*--web*", "*-D*",
    "*--delete*", "*--force*", "*difftool*", "*mergetool*", "*--tool*", *SECRET_PATTERNS,
)

WORK_DENY = (
    "*git*commit*", "*git*push*", "*git*reset*", "*git*rebase*", "*git*checkout*", "*git*switch*", "*git*clean*",
    "*git*stash*", "*git*worktree*", "*git*tag *", "*git*merge *", "*git*cherry-pick*", "*git*revert*", "*git*am *",
    "*git*update-ref*", "*git*config*", "*git*remote*", "*git*filter-branch*", "*git*replace*", "*git*notes*",
    "*git*branch*-d*", "*git*branch*-D*", "*git*branch*-m*", "*git*branch*-M*", "*git*branch*-f*",
    "*git*branch*--delete*", "*git*branch*--move*", "*git*branch*--force*", "*git -C*", "*git -c *",
    "*git*--git-dir*", "*git*--work-tree*", "*gh *", "*rm -r*", "*rm -fr*", "*rm -Rf*", "*rm -f /*", "*sudo*",
    "*curl *", "*wget *", "*ssh *", "*scp *", "*rsync *", "*aws *", "*gcloud *", "*az *", "*kubectl*", "*helm *",
    "*terraform *", "*docker rm*", "*docker volume*", "*docker system*", "*docker compose down*", "*bash -c*",
    "*sh -c*", "*zsh -c*", "*eval *", "*python* -c*", "*perl -e*", "*ruby -e*", "*php -r*", "*node -e*",
    "tandem *", "* tandem *", "*/bin/tandem*", "*opencode*", *SECRET_PATTERNS,
)

COMMON_TOOLS = {
    "glob": "allow", "grep": "allow", "list": "allow", "todowrite": "allow", "skill": "allow",
    "task": "deny", "webfetch": "deny", "websearch": "deny", "question": "deny",
}


def _dir_rules(directories: tuple[str, ...], memory_dir: Path | None) -> dict[str, str]:
    """Outside the project: the user's review_dirs and this project's memory only, never another project's."""
    rules = {"*": "deny"}
    if memory_dir is not None:
        rules[f"{memory_dir}/*"] = "allow"
    for directory in directories:
        base = str(Path(directory).expanduser()).rstrip("/")
        rules[f"{base}/*"] = "allow"
        rules[f"{base}/**"] = "allow"
    return rules


def agent_permissions(mode: str, settings: PermissionSettings, memory_dir: Path | None = None) -> dict:
    if mode == "review":
        bash = {"*": "deny"}
        bash.update({pattern: "allow" for pattern in (*REVIEW_ALLOW, *settings.review_allow)})
        bash.update({pattern: "deny" for pattern in REVIEW_DENY})
        return {"*": "deny", "read": dict(READ_RULES), **COMMON_TOOLS, "edit": "deny",
                "external_directory": _dir_rules(settings.review_dirs, memory_dir), "bash": bash}
    if mode == "work":
        bash = {"*": "allow"}
        bash.update({pattern: "deny" for pattern in (*settings.work_deny, *WORK_DENY)})
        return {"*": "deny", "read": dict(READ_RULES), **COMMON_TOOLS, "edit": "allow",
                "external_directory": "deny", "bash": bash}
    raise ValueError(f"unknown mode {mode!r}")


def _glob(pattern: str) -> re.Pattern[str]:
    return re.compile("^" + re.escape(pattern).replace(r"\*\*", ".*").replace(r"\*", ".*").replace(r"\?", ".") + "$", re.S)


def decide(permissions: dict, permission: str, value: str) -> str:
    """Evaluate a permission the way OpenCode does: rules in order, the last match wins."""
    action = "(none)"
    for key, rule in permissions.items():
        if key == "*" and isinstance(rule, str):
            action = rule
        elif key == permission:
            if isinstance(rule, str):
                action = rule
            else:
                for pattern, result in rule.items():
                    if _glob(pattern).match(value):
                        action = result
    return action
