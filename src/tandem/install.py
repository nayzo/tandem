"""`tandem init` and `tandem uninstall`.

init writes the user config (only when absent, unless --force), links the Claude skill and, with --hooks, registers
the status line and two hooks in `~/.claude/settings.json` after a backup. Everything it changes outside the config is
recorded in `<state dir>/installed.json`, so uninstall removes exactly that and nothing else.
"""

from __future__ import annotations

import functools
import json
import re
import os
import shlex
import shutil
import sys
import time
from importlib import resources
from pathlib import Path

from tandem import fileio, paths
from tandem.catalog import Catalog, ProviderAuthError, ProviderUnreachable, fetch_catalog
from tandem.config import PRESETS, ConfigError, Provider, check_base_url, load_config, user_config_file
from tandem.detect import describe_lines, detect

PRESET_DEFAULTS = {
    "litellm": ("", "LITELLM_API_KEY"),
    "openrouter": ("https://openrouter.ai/api", "OPENROUTER_API_KEY"),
    "openai": ("https://api.openai.com", "OPENAI_API_KEY"),
    "ollama": ("http://localhost:11434", ""),
    "custom": ("", ""),
    "none": ("", ""),  # no API provider: Codex with a ChatGPT subscription only
}
PROFILE_ORDER = ("explore", "code", "review", "critical")
TAG = "tandem hook"
HOOK_NAMES = ("statusline", "session-start", "prompt-submit")


def _words(command: str) -> list[str]:
    try:
        return shlex.split(command)
    except ValueError:
        return []


def _first_word(command: str) -> tuple[str, str]:
    """The program of a shell command as written, and the rest kept byte for byte."""
    command = command.lstrip()
    if command[:1] in ("'", '"'):
        end = command.find(command[0], 1)
        if end > 0:
            return command[: end + 1], command[end + 1:]
    parts = command.split(None, 1)
    return (parts[0], command[len(parts[0]):]) if parts else ("", "")


def _python_form(words: list[str]) -> list[str] | None:
    """For `python [-P] -m tandem hook NAME ...`, the words after the program; None for another shape."""
    rest = words[1:]
    if rest[:1] == ["-P"]:
        rest = rest[1:]
    return rest if rest[:2] == ["-m", "tandem"] else None


def is_tandem(command: str) -> bool:
    """A settings command installed by tandem: the package's `python -m tandem hook` or the plugin's bin/tandem."""
    words = _words(command)
    if not words:
        return False
    if words[0].endswith("/bin/tandem"):
        return len(words) > 2 and words[1] == "hook" and words[2] in HOOK_NAMES
    rest = _python_form(words)
    return rest is not None and len(rest) > 3 and rest[2] == "hook" and rest[3] in HOOK_NAMES


def claude_dir() -> Path:
    return paths.claude_dir()


LEGACY_SKILL_SUFFIX = "tandem/assets/skill"  # where 0.2.x linked the skill from


def skill_source() -> Path:
    """Shared by the wheel and the plugin (plugin.json points at assets/skills)."""
    return Path(str(resources.files("tandem").joinpath("assets/skills/tandem")))


def _is_tandem_skill(link: Path, record: dict | None = None) -> bool:
    """The link points at tandem's skill: this copy, the copy recorded by init, or a 0.2.x copy (even gone)."""
    if not link.is_symlink():
        return False
    raw = os.path.join(os.path.dirname(link), os.readlink(link))
    resolved = Path(os.path.normpath(raw))
    if link.resolve() == skill_source().resolve():
        return True
    recorded = (record or {}).get("skill_target")
    if recorded:
        return resolved == Path(recorded) or link.resolve() == Path(recorded).resolve()
    return resolved.as_posix().rstrip("/").endswith("/" + LEGACY_SKILL_SUFFIX)


def plugin_root() -> Path | None:
    """The plugin folder when tandem runs as the Claude Code plugin (set by bin/tandem or by Claude Code)."""
    for name in ("TANDEM_PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT"):
        value = os.environ.get(name)
        if value and (Path(value) / "bin" / "tandem").is_file():
            return Path(value)
    return None


LAUNCHER = """#!/bin/sh
# Written by tandem for Claude Code's status line.
# It runs the installed plugin version, and once the plugin is gone (removed with /plugin, which gives tandem no
# chance to clean up) the user's own status line that tandem wrapped.
target={target}
[ -x "$target" ] && exec "$target" "$@"
[ "$1" = hook ] && [ "$2" = statusline ] && [ "$3" = --wrap ] && [ -n "$4" ] && exec sh -c "$4"
exit 0
"""


def launcher_path() -> Path:
    """The status line's program at a fixed path: the plugin folder changes with every version."""
    return paths.state_dir() / "bin" / "tandem"


LAUNCHER_MARK = "# Written by tandem for Claude Code's status line."


def _launcher_is_ours() -> bool:
    """Absent, or a regular file tandem wrote: anything else at that path is never replaced nor removed."""
    launcher = launcher_path()
    if launcher.is_symlink():
        return False
    try:
        return LAUNCHER_MARK in launcher.read_text().splitlines()[:2]
    except FileNotFoundError:
        return True
    except (OSError, UnicodeDecodeError):
        return False


def _write_launcher(root: Path) -> bool:
    """Point the launcher at this plugin version; True when it changed."""
    launcher = launcher_path()
    content = LAUNCHER.format(target=shlex.quote(str(root / "bin" / "tandem")))
    if not _launcher_is_ours():
        return False
    try:
        if launcher.read_text() == content:
            return False
    except OSError:
        pass
    launcher.parent.mkdir(parents=True, exist_ok=True)
    fileio.atomic_write(launcher, content)
    launcher.chmod(0o755)
    return True


def hook_command(name: str, wrap: str | None = None) -> str:
    root = plugin_root()
    if root and name == "statusline" and _launcher_is_ours():
        _write_launcher(root)
        program = shlex.quote(str(launcher_path()))
    elif root:
        program = shlex.quote(str(root / "bin" / "tandem"))
    else:
        # -P: never import a `tandem` from the directory the hook runs in (the user's project).
        program = f"{shlex.quote(sys.executable)} -P -m tandem"
    command = f"{program} hook {name}"
    return command + (f" --wrap {shlex.quote(wrap)}" if wrap else "")


def rank_families(catalog: Catalog) -> list[str]:
    """Families of reasoning-capable models, cheapest first (newest member's output price); unknown prices last."""
    newest = {}
    for info in catalog.models.values():
        if info.family and info.reasoning is not False:
            current = newest.get(info.family)
            if current is None or (info.version or ()) > (current.version or ()):
                newest[info.family] = info
    return sorted(newest, key=lambda f: (newest[f].output_price is None, newest[f].output_price or 0, f))


def propose_profiles(catalog: Catalog, review_family: str | None = None) -> tuple[dict[str, dict], list[str]]:
    notes: list[str] = []
    families = rank_families(catalog)
    if not families:
        if not catalog.models:
            return {}, ["the provider lists no chat model: set the profiles by hand"]
        first = sorted(catalog.models)[0]
        notes.append(f"no versioned model families found: every profile pinned to {first}, edit them")
        return {name: {"model": first} for name in PROFILE_ORDER}, notes
    if any(catalog.family(f)[0].output_price is None for f in families):
        notes.append("some prices are unknown: set [budget] daily_tokens and check the profiles")
    review = review_family if review_family in families else families[-2] if len(families) >= 3 else families[-1]
    chosen = {
        "explore": families[0],
        "code": families[-3] if len(families) >= 3 else families[0],
        "review": review,
        "critical": families[-1],
    }
    return {name: {"family": family} for name, family in chosen.items()}, notes


def _toml(value: object) -> str:
    """A TOML basic string: a JSON string literal is one, quotes and backslashes escaped."""
    return json.dumps(str(value), ensure_ascii=False)


def config_text(provider: Provider, profiles: dict[str, dict], language: str, codex_auth: str | None = None) -> str:
    lines = [
        "# tandem configuration. Every key: docs/configuration.md. Secrets stay in the environment or in .env next",
        "# to this file, never here.",
        f"report_language = {_toml(language)}",
        "",
        "[provider]",
        f"preset = {_toml(provider.preset)}",
        f"base_url = {_toml(provider.base_url)}",
        f"key_env = {_toml(provider.key_env or '')}",
    ]
    if provider.unreachable_hint:
        lines.append(f"unreachable_hint = {_toml(provider.unreachable_hint)}")
    lines += ["", "[budget]", "# daily = 5.0          # estimated cost per day, in the provider's currency",
              "# daily_tokens = 2000000", "hard = false", ""]
    if codex_auth:
        lines += ["[runners.codex]", f"auth = {_toml(codex_auth)}", ""]
    for name in PROFILE_ORDER:
        values = profiles.get(name, {})
        lines.append(f"[profiles.{name}]")
        for key, value in values.items():
            lines.append(f"{key} = {_toml(value)}")
        lines.append("")
    return "\n".join(lines)


def _record() -> dict:
    try:
        return json.loads((paths.state_dir() / "installed.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_record(record: dict) -> None:
    path = paths.state_dir() / "installed.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    fileio.atomic_write(path, json.dumps(record, indent=1))


def link_skill(record: dict) -> str:
    target = claude_dir() / "skills" / "tandem"
    source = skill_source()
    record["skill_target"] = str(source.resolve())
    if target.is_symlink() and target.resolve() == source.resolve():
        record["skill_link"] = str(target)
        return f"skill already linked: {target}"
    if target.is_symlink() and _is_tandem_skill(target, {k: v for k, v in _record().items() if k == "skill_target"}):
        target.unlink()  # an older tandem's link, possibly dangling after an upgrade
    if target.exists() or target.is_symlink():
        return f"skipped the skill: {target} already exists and is not tandem's"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(source, target_is_directory=True)
    record["skill_link"] = str(target)
    return f"skill linked: {target} -> {source}"


def _transaction(func):
    """Load, back up and write settings.json (and installed.json) under one lock: two changes at once lose nothing."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        with fileio.locked(claude_dir() / "settings.json"):
            return func(*args, **kwargs)
    return wrapper


def _load_settings() -> tuple[Path, dict | None, list[str]]:
    settings_file = claude_dir() / "settings.json"
    try:
        return settings_file, json.loads(settings_file.read_text()), []
    except FileNotFoundError:
        return settings_file, {}, []
    except json.JSONDecodeError:
        return settings_file, None, [f"skipped: {settings_file} is not valid JSON"]


def _backup(settings_file: Path) -> list[str]:
    if not settings_file.exists():
        return []
    stamp = time.strftime('%Y%m%d-%H%M%S')
    backup = settings_file.with_name(f"settings.json.bak.{stamp}")
    count = 1
    while backup.exists():  # two changes in the same second keep both backups
        count += 1
        backup = settings_file.with_name(f"settings.json.bak.{stamp}-{count}")
    shutil.copy2(settings_file, backup)
    return [f"backup: {backup}"]


def _write_settings(settings_file: Path, settings: dict) -> None:
    fileio.atomic_write(settings_file, json.dumps(settings, indent=2) + "\n")


def _set_statusline(settings: dict, record: dict) -> list[str]:
    changes = record.setdefault("hooks", {"statusline": None, "added": []})
    status = settings.get("statusLine") or {}
    if is_tandem(str(status.get("command", ""))):
        return []
    user_command = status.get("command") if status.get("type") == "command" else None
    changes["statusline"] = {"previous": status or None}
    line = {"type": "command", "command": hook_command("statusline", user_command)}
    if isinstance(status.get("refreshInterval"), int):
        line["refreshInterval"] = status["refreshInterval"]
    settings["statusLine"] = line
    return ["status line installed" + (" (your own line is kept above it)" if user_command else "")]


@_transaction
def install_statusline(record: dict) -> list[str]:
    settings_file, settings, messages = _load_settings()
    if settings is None:
        return messages
    root = plugin_root()
    if root is not None and is_tandem(str((settings.get("statusLine") or {}).get("command", ""))):
        return ["status line updated to this plugin version"] if refresh_statusline(root) else ["status line already set"]
    messages = _backup(settings_file)
    messages += _set_statusline(settings, record)
    _write_settings(settings_file, settings)
    return messages


@_transaction
def refresh_statusline(root: Path) -> bool:
    """Point tandem's status line at this plugin version, through the launcher: the plugin folder changes with every update."""
    settings_file, settings, _ = _load_settings()
    if not settings:
        return False
    status = settings.get("statusLine") or {}
    command = str(status.get("command", ""))
    if not is_tandem(command):
        return False
    first, rest = _first_word(command)
    program = (_words(first) or [""])[0]
    if not program.endswith("/bin/tandem") or not _launcher_is_ours():
        return False
    changed = _write_launcher(root)
    launcher = str(launcher_path())
    if program == launcher:
        return changed
    _backup(settings_file)
    status["command"] = shlex.quote(launcher) + rest
    _write_settings(settings_file, settings)
    return True


def _hardened(command: str) -> str | None:
    """`python -m tandem hook` installed by 0.2.x, with -P added; None when nothing to change."""
    words = _words(command)
    if not is_tandem(command) or words[0].endswith("/bin/tandem") or words[1:2] == ["-P"]:
        return None
    first, rest = _first_word(command)
    return f"{first} -P{rest}"


@_transaction
def harden_commands() -> bool:
    """Add -P to tandem's package-mode commands written by older versions (status line and hooks)."""
    settings_file, settings, _ = _load_settings()
    if not settings:
        return False
    targets = []
    if isinstance(settings.get("statusLine"), dict):
        targets.append(settings["statusLine"])
    hooks = settings.get("hooks") if isinstance(settings.get("hooks"), dict) else {}
    for entries in hooks.values():
        for entry in entries if isinstance(entries, list) else []:
            targets += [h for h in entry.get("hooks", []) if isinstance(h, dict)]
    changed = False
    for target in targets:
        new = _hardened(str(target.get("command", "")))
        if new:
            if not changed:
                _backup(settings_file)
            target["command"] = new
            changed = True
    if changed:
        _write_settings(settings_file, settings)
        record = _record()
        for added in (record.get("hooks") or {}).get("added", []):
            added["command"] = _hardened(added["command"]) or added["command"]
        if record:
            _save_record(record)
    return changed


def plugin_installed() -> bool:
    """Running as the plugin, or the plugin is installed in Claude Code."""
    if plugin_root() is not None:
        return True
    try:
        data = json.loads((claude_dir() / "plugins" / "installed_plugins.json").read_text())
    except (OSError, ValueError):
        return False
    plugins = data.get("plugins") if isinstance(data, dict) else None
    return isinstance(plugins, dict) and any(str(k).startswith("tandem@") for k in plugins)


def init_leftovers() -> list[str]:
    """What `tandem init` installed that the plugin now provides: the skill link and the two hooks."""
    record = _record()
    found = []
    link = record.get("skill_link")
    if link and _is_tandem_skill(Path(link), record):
        found.append(f"skill link {link}")
    _, settings, _ = _load_settings()
    hooks = (settings or {}).get("hooks") if isinstance((settings or {}).get("hooks"), dict) else {}
    for added in (record.get("hooks") or {}).get("added", []):
        if any(h.get("command") == added["command"] for e in hooks.get(added["event"], []) for h in e.get("hooks", [])):
            found.append(f"{added['event']} hook")
    return found


HOOK_TIMEOUTS = {"SessionStart": 10, "UserPromptSubmit": 5}  # same values as the plugin's hooks/hooks.json


@_transaction
def install_hooks(record: dict, statusline: bool = True) -> list[str]:
    """The status line (unless statusline=False) and the two economy hooks; never in plugin mode (the plugin has them)."""
    settings_file, settings, messages = _load_settings()
    if settings is None:
        return messages
    messages = _backup(settings_file)
    changes = record.setdefault("hooks", {"statusline": None, "added": []})
    if statusline:
        messages += _set_statusline(settings, record)
    hooks = settings.setdefault("hooks", {})
    # Short timeouts (seconds): a stuck hook (a held lock, a slow disk) never delays the session for long.
    for event, name, timeout in (("SessionStart", "session-start", HOOK_TIMEOUTS["SessionStart"]),
                                 ("UserPromptSubmit", "prompt-submit", HOOK_TIMEOUTS["UserPromptSubmit"])):
        entries = hooks.setdefault(event, [])
        command = hook_command(name)
        if not any(is_tandem(h.get("command", "")) for e in entries for h in e.get("hooks", [])):
            entries.append({"hooks": [{"type": "command", "command": command, "timeout": timeout}]})
            changes["added"].append({"event": event, "command": command})
            messages.append(f"{event} hook installed")
    _write_settings(settings_file, settings)
    return messages


def _offer_wt() -> str | None:
    """A `wt` on PATH may be a worktree tool: offer it, shown by path only (never run before the user agrees)."""
    import shutil
    found = shutil.which("wt")
    if found is None:
        return None
    print(f"found {found}: if it is your worktree tool, tandem can use it to create work worktrees")
    answer = _ask("use it, as `wt create {branch}`? (y/N)", "n")
    return "wt create {branch}" if answer.lower().startswith("y") else None


def _ask(question: str, default: str = "") -> str:
    answer = input(f"{question}{f' [{default}]' if default else ''}: ").strip()
    return answer or default


def _codex_setup(profiles: dict[str, dict], interactive: bool, provider_less: bool, codex_profiles: str | None,
                 codex_auth: str | None, codex_model: str | None) -> str | None:
    """Ask (or take from flags) which profiles run with Codex and how it authenticates; edits `profiles` in place.

    Returns the Codex auth to write, or None when no profile uses Codex. Raises ValueError on an impossible choice.
    """
    env = detect(load_config(None))
    for line in describe_lines(env):
        print(line)
    if env.codex is None and not provider_less:
        return None
    default = "all" if provider_less or env.opencode is None else ""
    if provider_less:
        codex_profiles = "all"  # without a provider, a profile left on OpenCode could never run
    elif interactive:
        codex_profiles = _ask("profiles to run with Codex (comma list, all, or empty for none)", codex_profiles or default)
    chosen = PROFILE_ORDER if (codex_profiles or default) == "all" else tuple(
        n.strip() for n in (codex_profiles if codex_profiles is not None else default).split(",") if n.strip())
    unknown = [n for n in chosen if n not in PROFILE_ORDER]
    if unknown:
        raise ValueError(f"unknown profile(s) for Codex: {', '.join(unknown)}")
    if not chosen:
        return None
    if provider_less:
        codex_auth = "chatgpt"
    elif interactive:
        codex_auth = _ask("Codex auth: api (your provider) or chatgpt (your subscription)", codex_auth or "api")
    codex_auth = codex_auth or "api"
    if codex_auth not in ("api", "chatgpt"):
        raise ValueError("--codex-auth must be api or chatgpt")
    if codex_auth == "chatgpt":
        if interactive and not codex_model:
            codex_model = _ask("model id for the Codex profiles (one your ChatGPT plan offers)", "")
        if not codex_model:
            raise ValueError("a ChatGPT subscription has no catalog: give the model with --codex-model")
    for name in chosen:
        values = profiles.setdefault(name, {})
        values["runner"] = "codex"
        if codex_auth == "chatgpt":
            values.pop("family", None)
            values["model"] = codex_model
    if env.codex is not None and env.codex_sandbox is False:
        print("note: Codex's sandbox does not start here, see docs/security.md before using those profiles")
    return codex_auth


@_transaction
def init(preset: str | None, base_url: str | None, key_env: str | None, language: str, hooks: bool,
         force: bool, interactive: bool, review_family: str | None = None, hint: str | None = None,
         codex_profiles: str | None = None, codex_auth: str | None = None, codex_model: str | None = None,
         statusline: bool = False, worktree_create: str | None = None) -> int:
    record = _record()
    config_file = user_config_file()
    if config_file.exists() and not force:
        print(f"config kept: {config_file} (use --force to rewrite it)")
    else:
        if interactive:
            preset = _ask(f"provider preset ({', '.join(PRESETS)})", preset or "litellm")
        if preset not in PRESETS:
            print(f"tandem: unknown preset {preset!r}", file=sys.stderr)
            return 2
        provider_less = preset == "none"
        if provider_less:
            provider = Provider("none", "", None, None)
            profiles, notes = {name: {} for name in PROFILE_ORDER}, []
        else:
            default_url, default_key = PRESET_DEFAULTS[preset]
            if interactive:
                base_url = _ask("provider base URL (without /v1)", base_url or default_url)
                key_env = _ask("environment variable holding the key (empty for none)", key_env if key_env is not None else default_key)
                hint = _ask("hint shown when the provider is unreachable (optional)", hint or "") or None
            base_url = (base_url or default_url).rstrip("/").removesuffix("/v1")
            key_env = default_key if key_env is None else key_env
            if not base_url:
                print("tandem: --base-url is required for this preset", file=sys.stderr)
                return 2
            try:
                check_base_url(base_url)
            except ConfigError as exc:
                print(f"tandem: {exc}", file=sys.stderr)
                return 2
            provider = Provider(preset, base_url, key_env or None, hint)
            key = None
            if key_env:
                import os
                from tandem.config import load_env_file
                load_env_file()
                key = os.environ.get(key_env)
                if not key:
                    print(f"tandem: set {key_env} in your environment or in {paths.config_dir() / '.env'} first", file=sys.stderr)
                    return 2
            try:
                catalog = fetch_catalog(provider, load_config(None).family_pattern, key)
            except (ProviderUnreachable, ProviderAuthError) as exc:
                print(f"tandem: {exc}", file=sys.stderr)
                return 3 if isinstance(exc, ProviderUnreachable) else 2
            families = rank_families(catalog)
            if interactive and families:
                print("model families, cheapest first: " + ", ".join(families))
                review_family = _ask("family for the review profile", families[-2] if len(families) >= 3 else families[-1])
            profiles, notes = propose_profiles(catalog, review_family)
        try:
            codex = _codex_setup(profiles, interactive, provider_less, codex_profiles, codex_auth, codex_model)
        except ValueError as exc:
            print(f"tandem: {exc}", file=sys.stderr)
            return 2
        config_file.parent.mkdir(parents=True, exist_ok=True)
        fileio.atomic_write(config_file, config_text(provider, profiles, language, codex))
        print(f"config written: {config_file}")
        for name, values in profiles.items():
            print(f"  {name}: {', '.join(f'{k} {v}' for k, v in values.items())}")
        for note in notes:
            print(f"  note: {note}")
        if worktree_create is None and interactive:
            worktree_create = _offer_wt()
    if worktree_create is not None:
        from tandem import configure
        try:
            configure.apply([("worktree.create", worktree_create)])
        except ConfigError as exc:
            print(f"tandem: {exc}", file=sys.stderr)
            return 2
        print(f"worktree create: {worktree_create}")
    if plugin_root() is not None:
        print("plugin mode: the skill and the hooks come from the Claude Code plugin")
        if hooks or statusline:
            for message in install_statusline(record):
                print(message)
    else:
        print(link_skill(record))
        if hooks:
            for message in install_hooks(record):
                print(message)
        elif statusline:
            for message in install_statusline(record):
                print(message)
    _save_record(record)
    print("delegation: proactive, Claude delegates on its own when a task is worth it; each delegated task sends the "
          "code it needs to your provider. Change it: `tandem config set delegation.mode on-demand` (or off)")
    print("next: `tandem doctor`, then ask Claude to delegate something")
    return 0


@_transaction
def uninstall() -> int:
    record = _record()
    changes = record.get("hooks")
    settings_file, settings, problems = _load_settings()
    if changes and settings is None:
        print(f"tandem: {problems[0]}: fix it, then run uninstall again (nothing was changed)", file=sys.stderr)
        return 1
    link = record.get("skill_link")
    if link and Path(link).is_symlink():
        if _is_tandem_skill(Path(link), record):
            Path(link).unlink()
            print(f"removed {link}")
        else:
            print(f"kept {link}: it no longer points to tandem's skill")
    if changes and settings_file.exists():
        _backup(settings_file)
        if changes.get("statusline") is not None and is_tandem(str((settings.get("statusLine") or {}).get("command", ""))):
            previous = changes["statusline"].get("previous")
            if previous:
                settings["statusLine"] = previous
            else:
                settings.pop("statusLine", None)
            print("status line restored")
        hooks = settings.get("hooks") if isinstance(settings.get("hooks"), dict) else {}
        for added in changes.get("added", []):
            entries = hooks.get(added["event"])
            if not entries:
                continue
            for entry in entries:
                entry["hooks"] = [h for h in entry.get("hooks", []) if h.get("command") != added["command"]]
            remaining = [e for e in entries if e.get("hooks")]
            if remaining:
                hooks[added["event"]] = remaining
            else:
                del hooks[added["event"]]
            print(f"{added['event']} hook removed")
        if settings.get("hooks") == {}:
            del settings["hooks"]
        _write_settings(settings_file, settings)
    current = str((settings or {}).get("statusLine", {}).get("command", "")) if isinstance(settings, dict) else ""
    if not current.startswith(shlex.quote(str(launcher_path()))) and _launcher_is_ours():
        launcher_path().unlink(missing_ok=True)
    (paths.state_dir() / "installed.json").unlink(missing_ok=True)
    print(f"kept your config ({user_config_file()}) and run history ({paths.runs_dir()}): delete them by hand if you want")
    return 0
