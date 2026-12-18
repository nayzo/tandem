"""`tandem init` and `tandem uninstall`.

init writes the user config (only when absent, unless --force), links the Claude skill and, with --hooks, registers
the status line and two hooks in `~/.claude/settings.json` after a backup. Everything it changes outside the config is
recorded in `<state dir>/installed.json`, so uninstall removes exactly that and nothing else.
"""

from __future__ import annotations

import json
import re
import os
import shlex
import shutil
import sys
import time
from importlib import resources
from pathlib import Path

from tandem import paths
from tandem.catalog import Catalog, ProviderAuthError, ProviderUnreachable, fetch_catalog
from tandem.config import PRESETS, Provider, load_config, user_config_file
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
_TANDEM_COMMAND = re.compile(r"(tandem|bin/tandem')\s+hook\s")


def is_tandem(command: str) -> bool:
    """A settings command installed by tandem, the plugin's quoted path included."""
    return bool(_TANDEM_COMMAND.search(command))


def claude_dir() -> Path:
    return Path.home() / ".claude"


LEGACY_SKILL_DIRS = ("assets/skill",)  # where 0.2.x linked the skill from


def skill_source() -> Path:
    """Shared by the wheel and the plugin (plugin.json points at assets/skills)."""
    return Path(str(resources.files("tandem").joinpath("assets/skills/tandem")))


def _is_tandem_skill(target: Path) -> bool:
    resolved = target.resolve()
    return resolved == skill_source().resolve() or any(resolved.as_posix().endswith("/" + d) for d in LEGACY_SKILL_DIRS)


def plugin_root() -> Path | None:
    """The plugin folder when tandem runs as the Claude Code plugin (set by bin/tandem or by Claude Code)."""
    for name in ("TANDEM_PLUGIN_ROOT", "CLAUDE_PLUGIN_ROOT"):
        value = os.environ.get(name)
        if value and (Path(value) / "bin" / "tandem").is_file():
            return Path(value)
    return None


def hook_command(name: str, wrap: str | None = None) -> str:
    root = plugin_root()
    program = f"{shlex.quote(str(root / 'bin' / 'tandem'))}" if root else f"{shlex.quote(sys.executable)} -m tandem"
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


def config_text(provider: Provider, profiles: dict[str, dict], language: str, codex_auth: str | None = None) -> str:
    lines = [
        "# tandem configuration. Every key: docs/configuration.md. Secrets stay in the environment or in .env next",
        "# to this file, never here.",
        f'report_language = "{language}"',
        "",
        "[provider]",
        f'preset = "{provider.preset}"',
        f'base_url = "{provider.base_url}"',
        f'key_env = "{provider.key_env or ""}"',
    ]
    if provider.unreachable_hint:
        lines.append(f'unreachable_hint = "{provider.unreachable_hint}"')
    lines += ["", "[budget]", "# daily = 5.0          # estimated cost per day, in the provider's currency",
              "# daily_tokens = 2000000", "hard = false", ""]
    if codex_auth:
        lines += ["[runners.codex]", f'auth = "{codex_auth}"', ""]
    for name in PROFILE_ORDER:
        values = profiles.get(name, {})
        lines.append(f"[profiles.{name}]")
        for key, value in values.items():
            lines.append(f'{key} = "{value}"')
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
    path.write_text(json.dumps(record, indent=1))


def link_skill(record: dict) -> str:
    target = claude_dir() / "skills" / "tandem"
    source = skill_source()
    if target.is_symlink() and target.resolve() == source.resolve():
        record["skill_link"] = str(target)
        return f"skill already linked: {target}"
    if target.exists() or target.is_symlink():
        return f"skipped the skill: {target} already exists and is not tandem's"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.symlink_to(source, target_is_directory=True)
    record["skill_link"] = str(target)
    return f"skill linked: {target} -> {source}"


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
    backup = settings_file.with_name(f"settings.json.bak.{time.strftime('%Y%m%d-%H%M%S')}")
    shutil.copy2(settings_file, backup)
    return [f"backup: {backup}"]


def _write_settings(settings_file: Path, settings: dict) -> None:
    settings_file.parent.mkdir(parents=True, exist_ok=True)
    settings_file.write_text(json.dumps(settings, indent=2) + "\n")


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


def install_statusline(record: dict) -> list[str]:
    settings_file, settings, messages = _load_settings()
    if settings is None:
        return messages
    messages = _backup(settings_file)
    messages += _set_statusline(settings, record)
    _write_settings(settings_file, settings)
    return messages


def refresh_statusline(root: Path) -> bool:
    """Point tandem's status line at this plugin version: the plugin folder changes with every update."""
    settings_file, settings, _ = _load_settings()
    if not settings:
        return False
    status = settings.get("statusLine") or {}
    command = str(status.get("command", ""))
    if not is_tandem(command):
        return False
    try:
        first = shlex.split(command)[0]
    except (ValueError, IndexError):
        return False
    current = str(root / "bin" / "tandem")
    if not first.endswith("/bin/tandem") or first == current:
        return False
    head = command.split(" hook ", 1)
    if len(head) != 2:
        return False
    _backup(settings_file)
    status["command"] = f"{shlex.quote(current)} hook {head[1]}"
    _write_settings(settings_file, settings)
    return True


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
    if link and Path(link).is_symlink() and _is_tandem_skill(Path(link)):
        found.append(f"skill link {link}")
    _, settings, _ = _load_settings()
    hooks = (settings or {}).get("hooks") if isinstance((settings or {}).get("hooks"), dict) else {}
    for added in (record.get("hooks") or {}).get("added", []):
        if any(h.get("command") == added["command"] for e in hooks.get(added["event"], []) for h in e.get("hooks", [])):
            found.append(f"{added['event']} hook")
    return found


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
    for event, name in (("SessionStart", "session-start"), ("UserPromptSubmit", "prompt-submit")):
        entries = hooks.setdefault(event, [])
        command = hook_command(name)
        if not any(is_tandem(h.get("command", "")) for e in entries for h in e.get("hooks", [])):
            entries.append({"hooks": [{"type": "command", "command": command}]})
            changes["added"].append({"event": event, "command": command})
            messages.append(f"{event} hook installed")
    _write_settings(settings_file, settings)
    return messages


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


def init(preset: str | None, base_url: str | None, key_env: str | None, language: str, hooks: bool,
         force: bool, interactive: bool, review_family: str | None = None, hint: str | None = None,
         codex_profiles: str | None = None, codex_auth: str | None = None, codex_model: str | None = None,
         statusline: bool = False) -> int:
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
        config_file.write_text(config_text(provider, profiles, language, codex))
        print(f"config written: {config_file}")
        for name, values in profiles.items():
            print(f"  {name}: {', '.join(f'{k} {v}' for k, v in values.items())}")
        for note in notes:
            print(f"  note: {note}")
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
    print("next: `tandem doctor`, then ask Claude to delegate something")
    return 0


def uninstall() -> int:
    record = _record()
    link = record.get("skill_link")
    if link and Path(link).is_symlink():
        if _is_tandem_skill(Path(link)):
            Path(link).unlink()
            print(f"removed {link}")
        else:
            print(f"kept {link}: it no longer points to tandem's skill")
    changes = record.get("hooks")
    settings_file = claude_dir() / "settings.json"
    if changes and settings_file.exists():
        settings = json.loads(settings_file.read_text())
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
        settings_file.write_text(json.dumps(settings, indent=2) + "\n")
    (paths.state_dir() / "installed.json").unlink(missing_ok=True)
    print(f"kept your config ({user_config_file()}) and run history ({paths.runs_dir()}): delete them by hand if you want")
    return 0
