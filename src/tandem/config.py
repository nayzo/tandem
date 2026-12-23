"""Configuration in layers, from lowest to highest priority:

1. built-in defaults (defaults.toml);
2. the repository's optional `.tandem/` directory: context only, any setting found there is ignored and reported;
3. the user config, `<config dir>/config.toml`, plus secrets from the environment or `<config dir>/.env`;
4. the user's per-project overlay, `<config dir>/projects/<project>.toml` and `.md`: it may only narrow limits;
5. flags of one delegation, checked against the allowlists by the caller.
"""

from __future__ import annotations

import fnmatch
import math
import os
import re
import subprocess
import tomllib
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from tandem import paths

EFFORT_ORDER = ("none", "minimal", "low", "medium", "high", "xhigh", "max")
PRESETS = ("litellm", "openrouter", "openai", "ollama", "custom", "none")
ON_MISSING = ("fallback", "fail")
DELEGATION_MODES = ("off", "on-demand", "proactive")  # weakest first: an overlay may only move left
REPLACE_MARKER = "<!-- replace -->"
NO_MODEL = "(no model allowed)"
RUNNERS = ("opencode", "codex")
CODEX_AUTH = ("api", "chatgpt")


class ConfigError(Exception):
    """An invalid value in a config file or a flag outside what the developer allowed."""


@dataclass(frozen=True)
class Provider:
    preset: str
    base_url: str
    key_env: str | None
    unreachable_hint: str | None

    @property
    def id(self) -> str:
        return "tandem"


@dataclass(frozen=True)
class Profile:
    name: str
    description: str
    model: str | None
    family: str | None
    pick: str
    effort: str
    timeout: int
    max_price: float | None
    max_tokens: int | None
    fallback: tuple[str, ...]
    on_missing: str
    runner: str = "opencode"


@dataclass(frozen=True)
class CodexSettings:
    auth: str = "api"
    binary: str = "codex"


@dataclass(frozen=True)
class PermissionSettings:
    review_allow: tuple[str, ...] = ()
    review_dirs: tuple[str, ...] = ()
    work_deny: tuple[str, ...] = ()


@dataclass(frozen=True)
class EcoSettings:
    five_hour: float = 75.0
    weekly: float = 85.0
    min_reset_minutes: int = 30
    max_age_hours: int = 6


@dataclass(frozen=True)
class MemorySettings:
    index_lines: int = 150  # Claude Code loads only the start of MEMORY.md: past this, warn
    index_kb: int = 20
    note_kb: int = 12
    note_lines: int = 40  # a note longer than this usually mixes several facts or keeps history
    stale_days: int = 30  # a project note whose latest date is older than this may be out of date
    similar: float = 0.75  # description similarity from which two notes may say the same thing


@dataclass(frozen=True)
class Config:
    provider: Provider
    profiles: dict[str, Profile]
    allow: tuple[str, ...]
    deny: tuple[str, ...]
    efforts: tuple[str, ...]
    daily_budget: float | None
    daily_token_budget: int | None
    hard_daily_budget: bool
    max_parallel: int
    catalog_ttl_hours: int
    report_language: str
    family_pattern: str
    permissions: PermissionSettings
    eco: EcoSettings
    memory: MemorySettings = field(default_factory=MemorySettings)
    always_attach: tuple[str, ...] = ()
    codex: CodexSettings = field(default_factory=CodexSettings)
    sources: dict[str, str] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    project: str | None = None
    delegation_mode: str = "proactive"
    worktree_create: str = "git"

    def is_allowed(self, model: str) -> bool:
        return (not self.allow or model in self.allow) and model not in self.deny

    def check_flag_model(self, model: str) -> None:
        if not self.is_allowed(model):
            raise ConfigError(f"model {model!r} is not allowed by your config ([models] allow/deny)")

    def check_flag_effort(self, effort: str) -> None:
        if effort not in self.efforts:
            raise ConfigError(f"effort {effort!r} is not allowed by your config ([models] efforts)")

    def api_key(self) -> str | None:
        """The provider key from the environment. Never log or store what this returns."""
        return os.environ.get(self.provider.key_env) if self.provider.key_env else None


def user_config_file() -> Path:
    return paths.config_dir() / "config.toml"


def config_dir_projects() -> Path:
    return paths.config_dir() / "projects"


def _read_toml(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except FileNotFoundError:
        return {}
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc


def _leaves(data: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in data.items():
        dotted = f"{prefix}{key}"
        if isinstance(value, dict):
            out.update(_leaves(value, dotted + "."))
        else:
            out[dotted] = value
    return out


def _merge(base: dict[str, Any], top: dict[str, Any], sources: dict[str, str], label: str, prefix: str = "") -> None:
    for key, value in top.items():
        dotted = f"{prefix}{key}"
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _merge(base[key], value, sources, label, dotted + ".")
        elif isinstance(value, dict):
            base[key] = {}
            _merge(base[key], value, sources, label, dotted + ".")
        else:
            base[key] = value
            sources[dotted] = label


ENV_FILE_NAMES: set[str] = set()  # variables tandem loaded from its .env: runners get only the provider key among them


def _strings(section: dict, dotted: str) -> tuple[str, ...]:
    """A list of strings from the config; a bare string would otherwise become one rule per character."""
    value = section.get(dotted.rsplit(".", 1)[1], [])
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f"{dotted} must be a list of strings")
    return tuple(value)


def load_env_file() -> None:
    """Load `<config dir>/.env` into the process environment, without overriding variables already set."""
    env_file = paths.config_dir() / ".env"
    try:
        lines = env_file.read_text().splitlines()
    except FileNotFoundError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        name, value = name.removeprefix("export ").strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if name and name not in os.environ:
            os.environ[name] = value
            ENV_FILE_NAMES.add(name)


def _git(path: Path, *args: str) -> str:
    try:
        return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, timeout=10, check=False).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def main_checkout(path: Path) -> Path:
    """The main working tree of the repository containing `path` (the path itself outside git)."""
    for line in _git(path, "worktree", "list", "--porcelain").splitlines():
        if line.startswith("worktree "):
            return Path(line.removeprefix("worktree "))
    return path


def project_name(project_dir: Path) -> str:
    root = main_checkout(project_dir.resolve())
    mapping = _read_toml(user_config_file()).get("projects", {})
    for mapped_path, name in mapping.items():
        if Path(mapped_path).expanduser().resolve() == root.resolve():
            return str(name)
    return root.name


# File names that hold secrets. The same globs refuse shell commands naming them (permissions) and the repository files
# tandem reads itself before any runner permission applies (repo_file).
SECRET_PATTERNS = (
    "*.env*", "*.pem*", "*.key*", "*.p12*", "*.pfx*", "*auth.json*", "*.auth0*", "*.ssh*", "*.aws*",
    "*credentials*", "*id_rsa*", "*id_ed25519*", "*secrets*",
)


def _amount(dotted: str, value: Any) -> float | None:
    """A money limit: finite and not negative, or a budget comparison means nothing."""
    if value is None:
        return None
    try:
        amount = float(value)
    except (TypeError, ValueError):
        raise ConfigError(f"{dotted} must be a number") from None
    if not math.isfinite(amount) or amount < 0:
        raise ConfigError(f"{dotted} must be a finite number, 0 or more")
    return amount


def _positive(profile: str, value: Any) -> int | None:
    if value is None:
        return None
    if int(value) <= 0:
        raise ConfigError(f"profiles.{profile}.max_tokens must be above 0")
    return int(value)


def check_base_url(url: str) -> str:
    """A provider URL never holds credentials: it is shown in errors, doctor and run records."""
    if "@" in urlsplit(url).netloc:
        raise ConfigError("provider.base_url must not hold a user or password: put the key in the variable named by key_env")
    return url


def looks_secret(path: Path) -> bool:
    text = str(path).lower()
    return any(fnmatch.fnmatchcase(text, pattern) for pattern in SECRET_PATTERNS)


def repo_file(path: Path, project_dir: Path, snapshot: bool = False) -> tuple[Path | None, str | None]:
    """A file provided by the repository, resolved, only if its real target stays inside the repository.

    tandem reads these files itself, before OpenCode's permissions apply: a link to a file elsewhere on the machine
    (a key, a .env) must never end up in a prompt. A linked worktree may point into its main checkout, except a review
    snapshot: its files must be those of its commit.
    """
    if not path.is_file():
        return None, None
    target = path.resolve()
    roots = {project_dir.resolve()} if snapshot else {project_dir.resolve(), main_checkout(project_dir).resolve()}
    if not any(target.is_relative_to(root) for root in roots):
        return None, f"ignored {path.name}: it points outside the repository ({target})"
    if any(".git" in target.relative_to(root).parts for root in roots if target.is_relative_to(root)):
        return None, f"ignored {path.name}: it points into .git"
    inside = min(target.relative_to(root) for root in roots if target.is_relative_to(root))  # from the deepest root
    if looks_secret(inside):  # the path inside the repository: the repository's own name must not count
        return None, f"ignored {path.name}: its target looks like a secret"
    return target, None


MAX_CONTEXT_FILE = 1_000_000  # bytes: a larger context file is left out with a warning (a cut could split a key)


def _read_text(path: Path, warnings: list[str]) -> str:
    """A context file as text: unreadable is a warning, non-UTF-8 is read with replacement characters, past
    MAX_CONTEXT_FILE bytes it is left out (never read whole, never cut: the key filter needs whole text)."""
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_CONTEXT_FILE + 1)
    except OSError as exc:
        warnings.append(f"ignored {path.name}: {exc.strerror or 'unreadable'}")
        return ""
    if len(raw) > MAX_CONTEXT_FILE:
        warnings.append(f"ignored {path.name}: larger than {MAX_CONTEXT_FILE} bytes")
        return ""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        warnings.append(f"{path.name} is not UTF-8: read with replacement characters")
        return raw.decode("utf-8", errors="replace")


def project_context(project_dir: Path, snapshot: bool = False) -> tuple[str, list[str]]:
    """Context text for the delegate: the repository's `.tandem/context.md`, then the user's overlay."""
    warnings: list[str] = []
    parts: list[str] = []
    repo_context, warning = repo_file(project_dir / ".tandem" / "context.md", project_dir, snapshot)
    if warning:
        warnings.append(warning)
    if repo_context is not None:
        parts.append(_read_text(repo_context, warnings))
    overlay = config_dir_projects() / f"{project_name(project_dir)}.md"
    if overlay.is_file():
        text = _read_text(overlay, warnings)
        if text.lstrip().startswith(REPLACE_MARKER):
            parts = [text.lstrip().removeprefix(REPLACE_MARKER).lstrip("\n")]
        else:
            parts.append(text)
    return "\n\n".join(part.strip() for part in parts if part.strip()), warnings


def _repo_settings_warnings(project_dir: Path) -> list[str]:
    warnings = []
    tandem_dir = project_dir / ".tandem"
    if not tandem_dir.is_dir():
        return warnings
    for path in sorted(tandem_dir.glob("*.toml")):
        try:
            keys = _leaves(_read_toml(path))
        except ConfigError as exc:
            warnings.append(f"ignored unreadable {exc}")
            continue
        for key in sorted(keys):
            warnings.append(f"ignored setting {key} in .tandem/{path.name}: a repository can only share context")
    return warnings


# Keys of the per-project overlay and how they combine with the user config: only ever narrowing.
LIST_KEYS = ("models.allow", "models.deny", "models.efforts", "permissions.review_allow", "permissions.review_dirs",
             "permissions.work_deny", "context.always_attach")


def _check_lists(layer: dict[str, Any]) -> None:
    """Every list of a config layer, checked before any merge: merging would split a string into characters."""
    for dotted, value in _leaves(layer).items():
        is_list_key = dotted in LIST_KEYS or (dotted.startswith("profiles.") and dotted.endswith(".fallback"))
        if is_list_key and (not isinstance(value, list) or not all(isinstance(item, str) for item in value)):
            raise ConfigError(f"{dotted} must be a list of strings")


def _narrow(user: dict[str, Any], overlay: dict[str, Any], warnings: list[str], sources: dict[str, str]) -> None:
    def lower(section: dict, key: str, dotted: str, value: Any) -> None:
        current = section.get(key)
        if current is None or value <= current:
            section[key] = value
            sources[dotted] = "project-user"
        else:
            warnings.append(f"project overlay cannot raise {dotted} ({value} > {current}), kept {current}")

    for key, value in _leaves(overlay).items():
        parts = key.split(".")
        if key in ("budget.daily", "budget.daily_tokens"):
            lower(user.setdefault("budget", {}), parts[1], key, value)
        elif key == "budget.hard":
            if value:
                user.setdefault("budget", {})["hard"] = True
                sources[key] = "project-user"
        elif key == "max_parallel":
            lower(user, "max_parallel", key, value)
        elif key == "delegation.mode":
            current = user.setdefault("delegation", {}).get("mode", "proactive")
            if value in DELEGATION_MODES and current in DELEGATION_MODES and \
                    DELEGATION_MODES.index(value) <= DELEGATION_MODES.index(current):
                user["delegation"]["mode"] = value
                sources[key] = "project-user"
            else:
                warnings.append(f"project overlay cannot raise {key} ({value} over {current}), kept {current}")
        elif key == "worktree.create":
            warnings.append(f"project overlay cannot set {key} (a project must not choose a command to run), ignored")
        elif key == "models.allow":
            current = user.setdefault("models", {}).get("allow") or []
            narrowed = [m for m in value if not current or m in current]
            # An empty intersection means "no model", never "no restriction".
            user["models"]["allow"] = narrowed or [NO_MODEL]
            if not narrowed:
                warnings.append("project overlay: models.allow shares no model with your config, no model is allowed")
            sources[key] = "project-user"
        elif key in ("models.deny", "permissions.work_deny"):
            section, name = parts
            user.setdefault(section, {})[name] = list(dict.fromkeys([*user.get(section, {}).get(name, []), *value]))
            sources[key] = "project-user"
        elif key == "models.efforts":
            current = user.setdefault("models", {}).get("efforts") or list(EFFORT_ORDER)
            user["models"]["efforts"] = [e for e in value if e in current]
            sources[key] = "project-user"
        elif len(parts) == 3 and parts[0] == "profiles":
            profile = user.setdefault("profiles", {}).setdefault(parts[1], {})
            if parts[2] in ("max_price", "max_tokens", "timeout"):
                lower(profile, parts[2], key, value)
            elif parts[2] == "effort":
                current = profile.get("effort")
                if current is None or EFFORT_ORDER.index(value) <= EFFORT_ORDER.index(current):
                    profile["effort"] = value
                    sources[key] = "project-user"
                else:
                    warnings.append(f"project overlay cannot raise {key} ({value} > {current})")
            elif parts[2] == "runner":
                warnings.append(f"project overlay cannot change {key} (choose the runner in your config), ignored")
            elif parts[2] in ("model", "family", "pick", "fallback", "on_missing", "description"):
                # Still bounded by the allowlist and max_price at selection time.
                profile[parts[2]] = value
                sources[key] = "project-user"
            else:
                warnings.append(f"project overlay: unknown key {key} ignored")
        else:
            warnings.append(f"project overlay cannot set {key} (it may only narrow limits), ignored")


def _profile(name: str, data: dict[str, Any], efforts: tuple[str, ...], codex: CodexSettings) -> Profile:
    runner = str(data.get("runner", "opencode"))
    if runner not in RUNNERS:
        raise ConfigError(f"profile {name}: runner must be one of {', '.join(RUNNERS)}")
    if runner == "codex" and codex.auth == "chatgpt" and not data.get("model"):
        raise ConfigError(f"profile {name}: with [runners.codex] auth = \"chatgpt\" there is no catalog, pin a model")
    effort = str(data.get("effort", "high"))
    if effort not in EFFORT_ORDER:
        raise ConfigError(f"profile {name}: unknown effort {effort!r}")
    if effort not in efforts:
        raise ConfigError(f"profile {name}: effort {effort!r} is not in [models] efforts")
    on_missing = str(data.get("on_missing", "fallback"))
    if on_missing not in ON_MISSING:
        raise ConfigError(f"profile {name}: on_missing must be one of {', '.join(ON_MISSING)}")
    pick = str(data.get("pick", "latest"))
    if pick != "latest":
        raise ConfigError(f"profile {name}: pick must be 'latest'")
    try:
        return Profile(
            name=name,
            description=str(data.get("description", "")),
            model=data.get("model") or None,
            family=data.get("family") or None,
            pick=pick,
            effort=effort,
            timeout=int(data.get("timeout", 2400)),
            max_price=_amount(f"profiles.{name}.max_price", data.get("max_price")),
            max_tokens=_positive(name, data.get("max_tokens")),
            fallback=_strings(data, f"profiles.{name}.fallback"),
            on_missing=on_missing,
            runner=runner,
        )
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"profile {name}: {exc}") from exc


def load_config(project_dir: Path | None, *, user_text: str | None = None) -> Config:
    load_env_file()
    sources: dict[str, str] = {}
    defaults = tomllib.loads(resources.files("tandem").joinpath("defaults.toml").read_text())
    for key in _leaves(defaults):
        sources[key] = "default"
    data: dict[str, Any] = {}
    _merge(data, defaults, {}, "default")
    if user_text is None:
        user = _read_toml(user_config_file())
    else:
        try:
            user = tomllib.loads(user_text)
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"{user_config_file()}: {exc}") from exc
    user.pop("projects", None)
    _merge(data, user, sources, "user")

    warnings: list[str] = []
    project = None
    if project_dir is not None:
        project = project_name(project_dir)
        warnings += _repo_settings_warnings(project_dir)
        overlay = _read_toml(config_dir_projects() / f"{project}.toml")
        _check_lists(data)
        _check_lists(overlay)
        _narrow(data, overlay, warnings, sources)

    provider = data.get("provider", {})
    if provider.get("preset", "custom") not in PRESETS:
        raise ConfigError(f"provider.preset must be one of {', '.join(PRESETS)}")
    models = data.get("models", {})
    efforts = tuple(EFFORT_ORDER if models.get("efforts") is None else models["efforts"])
    if not efforts:
        raise ConfigError("[models] efforts is empty: no effort allowed (check your project overlay)")
    unknown = [e for e in efforts if e not in EFFORT_ORDER]
    if unknown:
        raise ConfigError(f"[models] efforts: unknown value(s) {', '.join(unknown)}")
    budget = data.get("budget", {})
    perms = data.get("permissions", {})
    eco = data.get("eco", {})
    pattern = str(data.get("family_pattern"))
    try:
        compiled = re.compile(pattern)
    except re.error as exc:
        raise ConfigError(f"family_pattern: {exc}") from exc
    if not {"family", "version"} <= set(compiled.groupindex):
        raise ConfigError("family_pattern needs the named groups 'family' and 'version'")

    runners = data.get("runners", {}).get("codex", {})
    codex = CodexSettings(
        auth=str(runners.get("auth", "api")),
        binary=str(runners.get("binary", "codex")),
    )
    mem = data.get("memory", {})
    context = data.get("context", {})
    if codex.auth not in CODEX_AUTH:
        raise ConfigError(f"runners.codex.auth must be one of {', '.join(CODEX_AUTH)}")
    delegation_mode = str(data.get("delegation", {}).get("mode", "proactive"))
    if delegation_mode not in DELEGATION_MODES:
        raise ConfigError(f"delegation.mode must be one of {', '.join(DELEGATION_MODES)}")
    worktree_create = str(data.get("worktree", {}).get("create", "git"))
    if worktree_create != "git":
        from tandem.worktrees import parse_template
        try:
            parse_template(worktree_create)
        except ValueError as exc:
            raise ConfigError(f"worktree.create: {exc}") from None

    base_url = check_base_url(str(provider.get("base_url", "")).rstrip("/"))
    try:
        return Config(
            provider=Provider(
                preset=str(provider.get("preset", "custom")),
                base_url=base_url,
                key_env=provider.get("key_env") or None,
                unreachable_hint=provider.get("unreachable_hint") or None,
            ),
            profiles={name: _profile(name, values, efforts, codex) for name, values in data.get("profiles", {}).items()},
            allow=_strings(models, "models.allow"),
            deny=_strings(models, "models.deny"),
            efforts=efforts,
            daily_budget=_amount("budget.daily", budget.get("daily")),
            daily_token_budget=int(budget["daily_tokens"]) if budget.get("daily_tokens") is not None else None,
            hard_daily_budget=bool(budget.get("hard", False)),
            max_parallel=int(data.get("max_parallel", 4)),
            catalog_ttl_hours=int(data.get("catalog_ttl_hours", 24)),
            report_language=str(data.get("report_language", "en")),
            family_pattern=pattern,
            permissions=PermissionSettings(
                review_allow=_strings(perms, "permissions.review_allow"),
                review_dirs=_strings(perms, "permissions.review_dirs"),
                work_deny=_strings(perms, "permissions.work_deny"),
            ),
            eco=EcoSettings(
                five_hour=float(eco.get("five_hour", 75.0)),
                weekly=float(eco.get("weekly", 85.0)),
                min_reset_minutes=int(eco.get("min_reset_minutes", 30)),
                max_age_hours=int(eco.get("max_age_hours", 6)),
            ),
            memory=MemorySettings(
                index_lines=int(mem.get("index_lines", 150)),
                index_kb=int(mem.get("index_kb", 20)),
                note_kb=int(mem.get("note_kb", 12)),
                note_lines=int(mem.get("note_lines", 40)),
                stale_days=int(mem.get("stale_days", 30)),
                similar=float(mem.get("similar", 0.75)),
            ),
            always_attach=_strings(context, "context.always_attach"),
            codex=codex,
            sources=sources,
            warnings=tuple(warnings),
            project=project,
            delegation_mode=delegation_mode,
            worktree_create=worktree_create,
        )
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"invalid value in your config: {exc}") from None
