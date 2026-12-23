import json
import time
import tomllib
from importlib import resources
from pathlib import Path

import pytest

from tandem import catalog, http, paths
from tandem.catalog import ProviderUnreachable, fetch_catalog, load_catalog, parse_family
from tandem.config import load_config

FIXTURES = Path(__file__).parent / "fixtures"
# Read from the packaged defaults, not load_config: this runs at collection, before HOME is isolated.
PATTERN = tomllib.loads(resources.files("tandem").joinpath("defaults.toml").read_text())["family_pattern"]
SECRET = "sk-test-sentinel-0123456789"


def write_user_config(text):
    path = paths.config_dir() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def litellm_config(monkeypatch):
    monkeypatch.setenv("TANDEM_TEST_KEY", SECRET)
    write_user_config('[provider]\npreset = "litellm"\nbase_url = "https://gateway.example.test"\nkey_env = "TANDEM_TEST_KEY"\nunreachable_hint = "Is your VPN on?"\n')
    return load_config(None)


def fake_get(responses):
    def get_json(url, key, timeout=15):
        for suffix, payload in responses.items():
            if url.endswith(suffix):
                if isinstance(payload, Exception):
                    raise payload
                return json.loads((FIXTURES / payload).read_text())
        raise AssertionError(f"unexpected url {url}")
    return get_json


def test_parse_family_versioned_ids():
    assert parse_family("vendor-6.2-pro", PATTERN) == ("pro", (6, 2))
    assert parse_family("vendor-6-lite", PATTERN) == ("lite", (6,))
    assert parse_family("embed-small", PATTERN) == (None, None)
    assert parse_family("acme/acme-4.1-fast", PATTERN) == ("fast", (4, 1))


def test_litellm_prices_per_million(monkeypatch):
    cfg = litellm_config(monkeypatch)
    monkeypatch.setattr(http, "get_json", fake_get({"/v1/models": "litellm_models.json", "/model/info": "litellm_model_info.json"}))
    cat = fetch_catalog(cfg.provider, cfg.family_pattern, cfg.api_key())
    pro = cat.models["vendor-6.2-pro"]
    assert (pro.input_price, pro.output_price) == pytest.approx((2.0, 10.0))
    assert pro.family == "pro" and pro.version == (6, 2) and pro.reasoning is True
    assert pro.cache_price == pytest.approx(0.2)


def test_catalog_preserves_cache_write_price(monkeypatch):
    cfg = litellm_config(monkeypatch)
    def get_json(url, key, timeout=15):
        if url.endswith("/v1/models"):
            return {"data": [{"id": "vendor-6.2-pro"}]}
        return {"data": [{"model_name": "vendor-6.2-pro", "model_info": {
            "input_cost_per_token": 2e-6, "output_cost_per_token": 10e-6,
            "cache_creation_input_token_cost": 2.5e-6}}]}
    monkeypatch.setattr(http, "get_json", get_json)
    assert load_catalog(cfg).models["vendor-6.2-pro"].cache_write_price == pytest.approx(2.5)
    assert load_catalog(cfg).models["vendor-6.2-pro"].cache_write_price == pytest.approx(2.5)


def test_non_chat_models_dropped(monkeypatch):
    cfg = litellm_config(monkeypatch)
    monkeypatch.setattr(http, "get_json", fake_get({"/v1/models": "litellm_models.json", "/model/info": "litellm_model_info.json"}))
    cat = fetch_catalog(cfg.provider, cfg.family_pattern, cfg.api_key())
    assert sorted(cat.models) == ["vendor-6-lite", "vendor-6.1-mid", "vendor-6.2-pro", "vendor-6.3-ultra"]


def test_openrouter_prices_and_filter(monkeypatch):
    write_user_config('[provider]\npreset = "openrouter"\nbase_url = "https://router.example.test/api"\n')
    cfg = load_config(None)
    monkeypatch.setattr(http, "get_json", fake_get({"/v1/models": "openrouter_models.json"}))
    cat = fetch_catalog(cfg.provider, cfg.family_pattern, None)
    assert list(cat.models) == ["acme/acme-4.1-fast"]
    assert cat.models["acme/acme-4.1-fast"].output_price == pytest.approx(1.2)


def test_cache_used_when_fresh(monkeypatch):
    cfg = litellm_config(monkeypatch)
    monkeypatch.setattr(http, "get_json", fake_get({"/v1/models": "litellm_models.json", "/model/info": "litellm_model_info.json"}))
    load_catalog(cfg)
    monkeypatch.setattr(http, "get_json", fake_get({"/v1/models": AssertionError("should not fetch")}))
    assert not load_catalog(cfg).stale


def test_stale_cache_returned_when_fetch_fails(monkeypatch):
    cfg = litellm_config(monkeypatch)
    monkeypatch.setattr(http, "get_json", fake_get({"/v1/models": "litellm_models.json", "/model/info": "litellm_model_info.json"}))
    load_catalog(cfg)
    data = json.loads(paths.catalog_file().read_text())
    data["fetched_at"] = time.time() - 48 * 3600
    paths.catalog_file().write_text(json.dumps(data))
    monkeypatch.setattr(http, "get_json", fake_get({"/v1/models": http.Unreachable("timed out")}))
    cat = load_catalog(cfg)
    assert cat.stale and "vendor-6.2-pro" in cat.models


def test_unreachable_without_cache_raises_with_hint_and_no_key(monkeypatch):
    cfg = litellm_config(monkeypatch)
    monkeypatch.setattr(http, "get_json", fake_get({"/v1/models": http.Unreachable("connection refused")}))
    with pytest.raises(ProviderUnreachable) as excinfo:
        load_catalog(cfg)
    assert "Is your VPN on?" in str(excinfo.value)
    assert SECRET not in str(excinfo.value)


def test_missing_key_env_is_reported_without_value(monkeypatch):
    write_user_config('[provider]\npreset = "litellm"\nbase_url = "https://gateway.example.test"\nkey_env = "TANDEM_ABSENT_KEY"\n')
    monkeypatch.delenv("TANDEM_ABSENT_KEY", raising=False)
    cfg = load_config(None)
    with pytest.raises(catalog.ProviderAuthError, match="TANDEM_ABSENT_KEY"):
        load_catalog(cfg)


def test_cache_of_another_provider_not_used(monkeypatch):
    cfg = litellm_config(monkeypatch)
    monkeypatch.setattr(http, "get_json", fake_get({"/v1/models": "litellm_models.json", "/model/info": "litellm_model_info.json"}))
    load_catalog(cfg)
    write_user_config('[provider]\npreset = "openrouter"\nbase_url = "https://router.example.test/api"\n')
    other = load_config(None)
    monkeypatch.setattr(http, "get_json", fake_get({"/v1/models": "openrouter_models.json"}))
    assert list(load_catalog(other).models) == ["acme/acme-4.1-fast"]


def test_litellm_metadata_forbidden_is_optional(monkeypatch):
    cfg = litellm_config(monkeypatch)
    monkeypatch.setattr(http, "get_json", fake_get({"/v1/models": "litellm_models.json", "/model/info": http.HttpError(403, "admin only")}))
    assert "vendor-6.2-pro" in fetch_catalog(cfg.provider, cfg.family_pattern, cfg.api_key()).models


@pytest.mark.parametrize("value", [-0.000002, float("inf"), float("nan"), "-1", "inf"])
def test_a_negative_or_infinite_price_is_read_as_unknown(value):
    """A negative cost would lower the day's spend; an infinite or NaN one breaks every budget comparison."""
    assert catalog._per_million(value) is None


def test_a_cache_written_before_0_4_5_drops_its_invalid_prices(monkeypatch):
    """An older tandem cached prices without checking them: they are checked again when the cache is read."""
    cfg = litellm_config(monkeypatch)
    monkeypatch.setattr(http, "get_json", fake_get({"/v1/models": "litellm_models.json", "/model/info": "litellm_model_info.json"}))
    load_catalog(cfg)
    data = json.loads(paths.catalog_file().read_text())
    for model in data["models"]:
        model.update(input_price=-1.0, output_price=float("nan"), cache_price=float("inf"))
    paths.catalog_file().write_text(json.dumps(data))
    for model in load_catalog(cfg).models.values():
        assert model.input_price is None and model.output_price is None and model.cache_price is None
