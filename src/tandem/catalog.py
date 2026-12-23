"""What the provider offers today: model ids, families, prices (per million tokens), reasoning support.

The catalog is cached in the state directory and refreshed when older than `catalog_ttl_hours`. When a refresh fails,
the previous cache is returned and marked stale, so a short outage of the provider's metadata never blocks work.
"""

from __future__ import annotations

import json
import math
import os
import re
import time
from dataclasses import asdict, dataclass
from typing import Any

from tandem import http, paths
from tandem.config import Config, Provider

NON_CHAT = re.compile(r"embed|whisper|tts|transcri|realtime|image|dall-e|moderation|rerank|^all-proxy-models$|\*", re.I)
CHAT_MODES = {"chat", "responses", "completion", None}


class ProviderUnreachable(Exception):
    pass


class ProviderAuthError(Exception):
    pass


@dataclass(frozen=True)
class ModelInfo:
    id: str
    family: str | None
    version: tuple[int, ...] | None
    input_price: float | None
    output_price: float | None
    reasoning: bool | None
    context: int | None
    efforts: tuple[str, ...] | None = None
    cache_price: float | None = None  # per million cached input tokens; None: billed as input
    cache_write_price: float | None = None


@dataclass(frozen=True)
class Catalog:
    models: dict[str, ModelInfo]
    fetched_at: float
    stale: bool = False

    def family(self, family: str) -> list[ModelInfo]:
        """Models of a family, newest version first."""
        members = [m for m in self.models.values() if m.family == family]
        return sorted(members, key=lambda m: m.version or (), reverse=True)


def parse_family(model_id: str, pattern: str) -> tuple[str | None, tuple[int, ...] | None]:
    name = model_id.rsplit("/", 1)[-1]
    match = re.match(pattern, name)
    if not match:
        return None, None
    return match.group("family"), tuple(int(part) for part in match.group("version").split("."))


def _price(value: Any) -> float | None:
    """A price already per million tokens, or None when it is missing, negative, infinite or NaN."""
    try:
        price = None if value is None else float(value)
    except (TypeError, ValueError):
        return None
    return None if price is None or not math.isfinite(price) or price < 0 else price


def _per_million(value: Any) -> float | None:
    """A price per million tokens, or None when unknown. A negative, infinite or NaN price is read as unknown: it
    would lower the day's spend or break every budget comparison."""
    try:
        price = None if value is None else float(value) * 1_000_000
    except (TypeError, ValueError):
        return None
    return None if price is None or not math.isfinite(price) or price < 0 else round(price, 6)


def unreachable_message(provider: Provider, reason: str) -> str:
    hint = f" {provider.unreachable_hint}" if provider.unreachable_hint else ""
    return f"the provider at {provider.base_url or '(no base_url)'} is unreachable ({reason}).{hint}"


def _get(provider: Provider, path: str, key: str | None) -> Any:
    try:
        return http.get_json(provider.base_url + path, key)
    except http.Unreachable as exc:
        raise ProviderUnreachable(unreachable_message(provider, str(exc))) from None
    except http.HttpError as exc:
        if exc.status in (401, 403):
            raise ProviderAuthError(f"the provider refused the key ({exc.status}); check {provider.key_env or 'your key'}") from None
        raise


def fetch_catalog(provider: Provider, family_pattern: str, key: str | None) -> Catalog:
    if not provider.base_url:
        raise ProviderUnreachable("no provider configured: run `tandem init`")
    entries: dict[str, dict[str, Any]] = {}
    if provider.preset == "ollama":
        for model in _get(provider, "/api/tags", key).get("models", []):
            entries[model["name"]] = {"input": 0.0, "output": 0.0, "mode": "chat"}
    else:
        for model in _get(provider, "/v1/models", key).get("data", []):
            pricing = model.get("pricing") or {}
            params = model.get("supported_parameters")
            entries[model["id"]] = {
                "input": _per_million(pricing.get("prompt")),
                "output": _per_million(pricing.get("completion")),
                "cache": _per_million(pricing.get("input_cache_read")),
                "cache_write": _per_million(pricing.get("input_cache_write")),
                "context": model.get("context_length"),
                "reasoning": ("reasoning" in params) if isinstance(params, list) else None,
            }
    if provider.preset == "litellm":
        try:
            info = _get(provider, "/model/info", key).get("data", [])
        except (http.HttpError, ProviderAuthError):
            info = []  # metadata is optional: a gateway may hide it or restrict it to admins
        for item in info:
            name, meta = item.get("model_name"), item.get("model_info") or {}
            if name in entries:
                entries[name].update({
                    "input": _per_million(meta.get("input_cost_per_token")),
                    "output": _per_million(meta.get("output_cost_per_token")),
                    "cache": _per_million(meta.get("cache_read_input_token_cost")),
                    "cache_write": _per_million(meta.get("cache_creation_input_token_cost")),
                    "context": meta.get("max_input_tokens"),
                    "reasoning": meta.get("supports_reasoning"),
                    "mode": meta.get("mode"),
                })

    probes = _read_json(paths.state_dir() / "probes.json")
    models = {}
    for model_id, entry in entries.items():
        if NON_CHAT.search(model_id) or entry.get("mode") not in CHAT_MODES:
            continue
        family, version = parse_family(model_id, family_pattern)
        accepted = probes.get(model_id)
        models[model_id] = ModelInfo(
            id=model_id,
            family=family,
            version=version,
            input_price=entry.get("input"),
            output_price=entry.get("output"),
            reasoning=entry.get("reasoning"),
            context=entry.get("context"),
            efforts=tuple(e for e, ok in accepted.items() if ok) if accepted else None,
            cache_price=entry.get("cache"),
            cache_write_price=entry.get("cache_write"),
        )
    return Catalog(models=models, fetched_at=time.time())


def _read_json(path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _identity(config: Config) -> str:
    """A cache is only valid for the provider and the family pattern it was built with."""
    return f"{config.provider.preset}|{config.provider.base_url}|{config.family_pattern}"


def _save(catalog: Catalog, identity: str) -> None:
    path = paths.catalog_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"identity": identity, "fetched_at": catalog.fetched_at, "models": [asdict(m) for m in catalog.models.values()]}
    tmp = path.with_name(f".catalog.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, indent=1))
    tmp.replace(path)


def invalidate() -> None:
    paths.catalog_file().unlink(missing_ok=True)


def _load_cached(identity: str) -> Catalog | None:
    data = _read_json(paths.catalog_file())
    if "models" not in data or data.get("identity") != identity:
        return None
    models = {}
    for m in data["models"]:
        m["version"] = tuple(m["version"]) if m.get("version") else None
        m["efforts"] = tuple(m["efforts"]) if m.get("efforts") else None
        for price in ("input_price", "output_price", "cache_price", "cache_write_price"):
            m[price] = _price(m.get(price))  # a cache from an older tandem was written without this check
        models[m["id"]] = ModelInfo(**m)
    return Catalog(models=models, fetched_at=float(data.get("fetched_at", 0)))


def cached_catalog(config: Config) -> Catalog | None:
    """The catalog on disk, fresh or not, without any network call (for a dry run)."""
    return _load_cached(_identity(config))


def load_catalog(config: Config, refresh: bool = False) -> Catalog:
    if config.provider.key_env and not config.api_key():
        raise ProviderAuthError(f"the environment variable {config.provider.key_env} is not set (see `tandem doctor`)")
    cached = _load_cached(_identity(config))
    fresh = cached is not None and time.time() - cached.fetched_at < config.catalog_ttl_hours * 3600
    if cached is not None and fresh and not refresh:
        return cached
    try:
        catalog = fetch_catalog(config.provider, config.family_pattern, config.api_key())
    except (ProviderUnreachable, http.HttpError):
        if cached is None:
            raise
        return Catalog(models=cached.models, fetched_at=cached.fetched_at, stale=True)
    _save(catalog, _identity(config))
    return catalog
