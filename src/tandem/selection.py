"""Which model and effort a delegation uses.

Order of candidates: the `--model` flag, the profile's pinned model, its family selector, then its fallbacks. Every
candidate must exist in the catalog, be allowed by the developer's allow/deny lists and stay under the profile's
`max_price` (output price per million tokens). A selector follows the newest version of its family, but only adopts a
newer version that is not more expensive (input and output) than the one it resolved to before; a pricier one is only
proposed. What each profile last resolved to is kept in `<state dir>/resolved.json`.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass

from tandem import paths
from tandem.catalog import Catalog, ModelInfo
from tandem.config import EFFORT_ORDER, Config, ConfigError, Profile


class SelectionError(Exception):
    pass


@dataclass(frozen=True)
class Choice:
    model: str
    effort: str
    rule: str
    info: ModelInfo
    notes: tuple[str, ...] = ()


def _resolved_file():
    return paths.state_dir() / "resolved.json"


def _resolved() -> dict[str, dict]:
    """profile -> {model, input, output, provider}: the last model a selector used and its prices then."""
    try:
        data = json.loads(_resolved_file().read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)}


def _remember(profile: str, info: ModelInfo, provider: str) -> None:
    data = _resolved()
    entry = {"model": info.id, "input": info.input_price, "output": info.output_price, "provider": provider}
    if data.get(profile) == entry:
        return
    data[profile] = entry
    path = _resolved_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".resolved.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True))
    tmp.replace(path)


def _not_pricier(new: ModelInfo, old: ModelInfo) -> bool:
    pairs = ((new.input_price, old.input_price), (new.output_price, old.output_price))
    if any(n is None or o is None for n, o in pairs):
        return all(n is None and o is None for n, o in pairs)
    return all(n <= o for n, o in pairs)


def ratio(new: ModelInfo, old: ModelInfo) -> str:
    if new.output_price and old.output_price:
        return f"{new.output_price / old.output_price:.1f}x"
    return "unknown"


def _eligible(config: Config, profile: Profile, info: ModelInfo) -> str | None:
    """None when the model can be used, else why not."""
    if not config.is_allowed(info.id):
        return "not allowed by [models] allow/deny"
    if profile.max_price is not None:
        if info.output_price is None and info.id not in config.allow:
            return "price unknown and not explicitly allowed, while the profile sets max_price"
        if info.output_price is not None and info.output_price > profile.max_price:
            return f"output price {info.output_price:g} above max_price {profile.max_price:g}"
    return None


def _from_family(config: Config, profile: Profile, catalog: Catalog, family: str, previous: dict | None,
                 notes: list[str]) -> ModelInfo | None:
    """Newest eligible member, but never pricier than what this selector used before (`previous`)."""
    members = [m for m in catalog.family(family) if _eligible(config, profile, m) is None]
    if not members or not previous:
        return members[0] if members else None
    reference = ModelInfo(previous.get("model", "?"), family, None, previous.get("input"), previous.get("output"), None, None)
    affordable = [m for m in members if m.id == reference.id or _not_pricier(m, reference)]
    if affordable and affordable[0].id != members[0].id:
        newest = members[0]
        notes.append(f"kept {affordable[0].id}: {newest.id} is newer but costs {ratio(newest, reference)} "
                     f"(adopt it with `model = \"{newest.id}\"`)")
    if not affordable:
        notes.append(f"family {family}: every available model costs more than {reference.id} did, not adopted by itself")
        return None
    return affordable[0]


def _resolve_entry(config, profile, catalog, entry, notes) -> ModelInfo | None:
    if entry in catalog.models:
        info = catalog.models[entry]
        reason = _eligible(config, profile, info)
        if reason:
            notes.append(f"skipped {entry}: {reason}")
            return None
        return info
    return _from_family(config, profile, catalog, entry, None, notes)


def _effort(config: Config, wanted: str, info: ModelInfo, notes: list[str]) -> str:
    if info.reasoning is False:
        if wanted != "none":
            notes.append(f"{info.id} does not reason: effort {wanted} not sent")
        return "none"
    if info.efforts is None or wanted in info.efforts:
        return wanted
    lower = [e for e in EFFORT_ORDER[: EFFORT_ORDER.index(wanted)] if e in info.efforts and e in config.efforts]
    if not lower:
        raise SelectionError(f"{info.id} accepts none of the efforts up to {wanted} (accepted: {', '.join(info.efforts)})")
    notes.append(f"{info.id} refuses effort {wanted}: used {lower[-1]}")
    return lower[-1]


def is_subscription(config: Config, profile) -> bool:
    """A Codex profile on a ChatGPT subscription: no catalog, no price, tokens only."""
    return profile.runner == "codex" and config.codex.auth == "chatgpt"


def subscription_choice(config: Config, profile_name: str, flag_model: str | None = None,
                        flag_effort: str | None = None) -> Choice:
    profile = config.profiles[profile_name]
    try:
        if flag_effort:
            config.check_flag_effort(flag_effort)
        if flag_model:
            config.check_flag_model(flag_model)
        elif profile.model:
            config.check_flag_model(profile.model)
    except ConfigError as exc:
        raise SelectionError(str(exc)) from None
    model = flag_model or profile.model
    info = ModelInfo(model, None, None, None, None, None, None)
    return Choice(model, flag_effort or profile.effort, "subscription", info)


def choose(config: Config, profile_name: str, catalog: Catalog, flag_model: str | None = None,
           flag_effort: str | None = None, remember: bool = True) -> Choice:
    profile = config.profiles.get(profile_name)
    if profile is None:
        raise SelectionError(f"unknown profile {profile_name!r} (profiles: {', '.join(config.profiles)})")
    try:
        if flag_effort:
            config.check_flag_effort(flag_effort)
        if flag_model:
            config.check_flag_model(flag_model)
    except ConfigError as exc:
        raise SelectionError(str(exc)) from None
    wanted_effort = flag_effort or profile.effort
    notes: list[str] = []

    def done(info: ModelInfo, rule: str) -> Choice:
        if rule == "selector" and remember:
            _remember(profile_name, info, config.provider.base_url)
        return Choice(info.id, _effort(config, wanted_effort, info, notes), rule, info, tuple(notes))

    if flag_model:
        info = catalog.models.get(flag_model)
        if info is None:
            raise SelectionError(f"model {flag_model!r} is not offered by the provider (see `tandem doctor`)")
        reason = _eligible(config, profile, info)
        if reason:
            raise SelectionError(f"model {flag_model!r} refused for profile {profile_name!r}: {reason}")
        return done(info, "flag")

    if not (profile.model or profile.family or profile.fallback):
        raise SelectionError(f"profile {profile_name!r} has no model yet: run `tandem init` or set one in your config")

    if profile.model:
        info = catalog.models.get(profile.model)
        if info is None:
            if profile.on_missing == "fail":
                raise SelectionError(f"pinned model {profile.model!r} of profile {profile_name!r} is no longer offered by the provider")
            notes.append(f"pinned model {profile.model} is no longer offered: using a fallback")
        else:
            reason = _eligible(config, profile, info)
            if reason is None:
                return done(info, "pinned")
            notes.append(f"pinned model {profile.model} skipped: {reason}")

    if profile.family:
        previous = _resolved().get(profile_name)
        if previous and previous.get("provider") != config.provider.base_url:
            previous = None  # another provider: its prices say nothing here
        info = _from_family(config, profile, catalog, profile.family, previous, notes)
        if info is not None:
            return done(info, "selector")
        notes.append(f"no eligible model in family {profile.family}")

    for entry in profile.fallback:
        info = _resolve_entry(config, profile, catalog, entry, notes)
        if info is not None:
            return done(info, "fallback")

    detail = "; ".join(notes) or "no candidate"
    raise SelectionError(f"profile {profile_name!r}: no eligible model ({detail})")


def proposals(config: Config, catalog: Catalog) -> list[str]:
    """Human lines about models worth a look: pricier new versions, new families, pinned models gone."""
    lines: list[str] = []
    current: dict[str, ModelInfo] = {}
    for name, profile in config.profiles.items():
        if profile.model and profile.model not in catalog.models:
            lines.append(f"profile {name}: pinned model {profile.model} is no longer offered")
        try:
            current[name] = choose(config, name, catalog, remember=False).info
        except SelectionError:
            continue
    for name, info in current.items():
        if info.family is None:
            continue
        for newer in catalog.family(info.family):
            if (newer.version or ()) <= (info.version or ()):
                break
            if not _not_pricier(newer, info):
                lines.append(f"{newer.id} available, {ratio(newer, info)} the price of {info.id} (profile {name}): "
                             f"adopt it with `model = \"{newer.id}\"` in [profiles.{name}]")
    used = {info.family for info in current.values()}
    reference = current.get("review") or (max(current.values(), key=lambda m: m.output_price or 0) if current else None)
    for family in sorted({m.family for m in catalog.models.values() if m.family and m.family not in used}):
        newest = catalog.family(family)[0]
        if reference is None:
            lines.append(f"{newest.id} available (family {family})")
            continue
        cheaper = newest.output_price is not None and reference.output_price is not None and newest.output_price < reference.output_price
        target = "explore" if cheaper else "critical"
        lines.append(f"{newest.id} available, {ratio(newest, reference)} the price of {reference.id}: candidate for profile {target}")
    return lines
