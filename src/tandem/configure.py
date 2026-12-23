"""Change the user config from the command line: `tandem config set|unset` and the interactive `tandem configure`.

Edits are line based so comments and layout survive. Every change is validated by loading the config; an invalid
result is never left on disk.
"""

from __future__ import annotations

import re
import tomllib
from typing import Any

from tandem.config import EFFORT_ORDER, RUNNERS, ConfigError, load_config, user_config_file
from tandem.detect import Environment, describe_lines, detect

UNSET = object()
TOP = {"report_language", "max_parallel", "catalog_ttl_hours", "family_pattern"}
SECTIONS = {
    "provider": {"preset", "base_url", "key_env", "unreachable_hint"},
    "models": {"allow", "deny", "efforts"},
    "budget": {"daily", "daily_tokens", "hard"},
    "runners.codex": {"auth", "binary"},
    "permissions": {"review_allow", "review_dirs", "work_deny"},
    "eco": {"five_hour", "weekly", "min_reset_minutes", "max_age_hours"},
    "context": {"always_attach"},
    "delegation": {"mode"},
    "worktree": {"create"},
    "memory": {"index_lines", "index_kb", "note_kb", "note_lines", "stale_days", "similar"},
}
PROFILE_KEYS = ("runner", "model", "family", "effort", "max_tokens", "timeout", "max_price", "fallback", "on_missing",
                "description")
HEADER = re.compile(r"^\s*\[([^\[\]]+)\]\s*(#.*)?$")


def parse_value(raw: str) -> Any:
    try:
        return tomllib.loads(f"v = {raw}")["v"]
    except tomllib.TOMLDecodeError:
        return raw


def toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(toml_value(v) for v in value) + "]"
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _split(dotted: str) -> tuple[str | None, str]:
    section, _, key = dotted.rpartition(".")
    return section or None, key


def check_key(dotted: str) -> None:
    section, key = _split(dotted)
    if section is None and key in TOP:
        return
    if section in SECTIONS and key in SECTIONS[section]:
        return
    if section and section.startswith("profiles.") and section.count(".") == 1 and key in PROFILE_KEYS:
        return
    raise ConfigError(f"{dotted} is not a setting tandem knows (see docs/configuration.md)")


def _section_bounds(lines: list[str], section: str | None) -> tuple[int, int] | None:
    """[start, end) of the section's body; for None, the top-level keys before the first header."""
    if section is None:
        end = next((i for i, line in enumerate(lines) if HEADER.match(line)), len(lines))
        return 0, end
    for i, line in enumerate(lines):
        match = HEADER.match(line)
        if match and match.group(1).strip() == section:
            end = next((j for j in range(i + 1, len(lines)) if HEADER.match(lines[j])), len(lines))
            return i + 1, end
    return None


def _key_line(lines: list[str], start: int, end: int, key: str) -> int | None:
    pattern = re.compile(rf"^\s*{re.escape(key)}\s*=")
    return next((i for i in range(start, end) if pattern.match(lines[i])), None)


def set_key(text: str, dotted: str, value: Any) -> str:
    section, key = _split(dotted)
    lines = text.splitlines()
    entry = f"{key} = {toml_value(value)}"
    bounds = _section_bounds(lines, section)
    if bounds is None:
        while lines and not lines[-1].strip():
            lines.pop()
        lines += ["", f"[{section}]", entry]
        return "\n".join(lines) + "\n"
    start, end = bounds
    found = _key_line(lines, start, end, key)
    if found is not None:
        lines[found] = entry
    else:
        insert = end
        while insert > start and not lines[insert - 1].strip():
            insert -= 1
        lines.insert(insert, entry)
    return "\n".join(lines) + "\n"


def unset_key(text: str, dotted: str) -> str:
    section, key = _split(dotted)
    lines = text.splitlines()
    bounds = _section_bounds(lines, section)
    if bounds is not None:
        found = _key_line(lines, *bounds, key)
        if found is not None:
            del lines[found]
    return "\n".join(lines) + "\n"


def apply(changes: list[tuple[str, Any]]) -> None:
    """Apply (key, value or UNSET) changes to the user config; restore it and raise ConfigError if invalid."""
    for dotted, _ in changes:
        check_key(dotted)
    from tandem import fileio
    path = user_config_file()
    with fileio.locked(path):  # two sessions changing the config at once must not lose either change
        before = path.read_text() if path.exists() else ""
        text = before
        for dotted, value in changes:
            text = unset_key(text, dotted) if value is UNSET else set_key(text, dotted, value)
        fileio.atomic_write(path, text)
        try:
            load_config(None)
        except (ConfigError, tomllib.TOMLDecodeError, ValueError, TypeError) as exc:
            fileio.atomic_write(path, before)
            raise ConfigError(str(exc)) from None


def _choose(question: str, choices: list[str], current: str | None) -> str:
    shown = f" ({', '.join(choices)})" if choices else ""
    default = f" [{current}]" if current not in (None, "") else ""
    return input(f"{question}{shown}{default}: ").strip()


def interactive() -> int:
    config = load_config(None)
    for line in describe_lines(detect(config)):
        print(line)
    while True:
        config = load_config(None)
        for name, profile in config.profiles.items():
            print(f"  {name:<9} runner {profile.runner}, {profile.model or profile.family or '-'}, effort {profile.effort}")
        target = _choose("profile to change, or codex, eco (quota thresholds), budget, delegation, worktree; "
                         "empty to finish", [], None)
        if not target:
            return 0
        if target == "codex":
            section, keys, current = "runners.codex", ["auth", "binary"], config.codex.__dict__
        elif target == "eco":
            section, keys, current = "eco", sorted(SECTIONS["eco"]), config.eco.__dict__
        elif target == "budget":
            section, keys = "budget", ["daily", "daily_tokens", "hard"]
            current = {"daily": config.daily_budget, "daily_tokens": config.daily_token_budget,
                       "hard": config.hard_daily_budget}
        elif target == "delegation":
            section, keys, current = "delegation", ["mode"], {"mode": config.delegation_mode}
        elif target == "worktree":
            section, keys, current = "worktree", ["create"], {"create": config.worktree_create}
        elif target in config.profiles:
            section, keys, current = f"profiles.{target}", list(PROFILE_KEYS), config.profiles[target].__dict__
        else:
            print(f"unknown: {target}")
            continue
        while True:
            key = _choose(f"setting of {target}, empty to go back", keys, None)
            if not key:
                break
            if key not in keys:
                print(f"unknown setting: {key}")
                continue
            options = {"runner": list(RUNNERS), "effort": [e for e in EFFORT_ORDER if e in config.efforts],
                       "auth": ["api", "chatgpt"],
                       "on_missing": ["fallback", "fail"],
                       "mode": ["proactive", "on-demand", "off"]}.get(key, [])
            shown = current.get(key)
            raw = _choose(f"{key}", options, None if shown is None else str(shown))
            if not raw:
                continue
            try:
                apply([(f"{section}.{key}", UNSET if raw == "-" else parse_value(raw))])
                print(f"saved {section}.{key}")
                config = load_config(None)
            except ConfigError as exc:
                print(f"not saved: {exc}")
