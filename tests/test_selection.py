import time

import pytest

from tandem import paths
from tandem.catalog import Catalog, ModelInfo
from tandem.config import load_config
from tandem.selection import SelectionError, choose, proposals


def model(id_, family, version, price_in, price_out, efforts=None, reasoning=True):
    return ModelInfo(id_, family, version, price_in, price_out, reasoning, 900000, efforts)


def catalog(*models):
    return Catalog({m.id: m for m in models}, time.time())


LITE = model("vendor-6-lite", "lite", (6,), 0.1, 0.5)
PRO_62 = model("vendor-6.2-pro", "pro", (6, 2), 2.0, 10.0)
PRO_63_SAME = model("vendor-6.3-pro", "pro", (6, 3), 2.0, 10.0)
PRO_63_PRICIER = model("vendor-6.3-pro", "pro", (6, 3), 3.0, 12.0)
ULTRA = model("vendor-6.3-ultra", "ultra", (6, 3), 8.0, 40.0)


def config(text):
    path = paths.config_dir() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return load_config(None)


def test_selector_picks_newest_same_price():
    cfg = config('[profiles.review]\nfamily = "pro"\n')
    choose(cfg, "review", catalog(PRO_62))
    choice = choose(cfg, "review", catalog(PRO_62, PRO_63_SAME))
    assert (choice.model, choice.rule) == ("vendor-6.3-pro", "selector")


def test_selector_keeps_previous_when_newer_is_pricier_and_proposes_it():
    cfg = config('[profiles.review]\nfamily = "pro"\n')
    choose(cfg, "review", catalog(PRO_62))
    cat = catalog(PRO_62, PRO_63_PRICIER)
    choice = choose(cfg, "review", cat)
    assert choice.model == "vendor-6.2-pro"
    assert any("vendor-6.3-pro" in note for note in choice.notes)
    assert any("vendor-6.3-pro" in line and "review" in line for line in proposals(cfg, cat))


def test_first_resolution_of_a_selector_takes_newest():
    cfg = config('[profiles.review]\nfamily = "pro"\n')
    assert choose(cfg, "review", catalog(PRO_62, PRO_63_PRICIER)).model == "vendor-6.3-pro"


def test_pinned_model_used_as_is():
    cfg = config('[profiles.review]\nmodel = "vendor-6.2-pro"\nfamily = "pro"\n')
    choice = choose(cfg, "review", catalog(PRO_62, PRO_63_SAME))
    assert (choice.model, choice.rule) == ("vendor-6.2-pro", "pinned")


def test_pinned_missing_fails_when_on_missing_fail():
    cfg = config('[profiles.review]\nmodel = "vendor-6.2-pro"\non_missing = "fail"\nfallback = ["lite"]\n')
    with pytest.raises(SelectionError, match="vendor-6.2-pro"):
        choose(cfg, "review", catalog(LITE))


def test_pinned_missing_falls_back_with_note():
    cfg = config('[profiles.review]\nmodel = "vendor-6.2-pro"\nfallback = ["lite"]\n')
    choice = choose(cfg, "review", catalog(LITE))
    assert (choice.model, choice.rule) == ("vendor-6-lite", "fallback")
    assert any("vendor-6.2-pro" in note for note in choice.notes)


def test_flag_model_must_be_allowed():
    cfg = config('[models]\nallow = ["vendor-6.2-pro"]\n[profiles.review]\nfamily = "pro"\n')
    with pytest.raises(SelectionError):
        choose(cfg, "review", catalog(PRO_62, ULTRA), flag_model="vendor-6.3-ultra")
    assert choose(cfg, "review", catalog(PRO_62), flag_model="vendor-6.2-pro").rule == "flag"


def test_max_price_excludes_candidate():
    cfg = config('[profiles.critical]\nfamily = "ultra"\nmax_price = 20.0\nfallback = ["pro"]\n')
    choice = choose(cfg, "critical", catalog(PRO_62, ULTRA))
    assert choice.model == "vendor-6.2-pro"


def test_nothing_eligible_raises():
    cfg = config('[profiles.critical]\nfamily = "ultra"\nmax_price = 20.0\n')
    with pytest.raises(SelectionError, match="critical"):
        choose(cfg, "critical", catalog(ULTRA))


def test_unknown_prices_pass_max_price_only_if_allowlisted():
    unpriced = model("vendor-7-pro", "pro", (7,), None, None)
    cfg = config('[profiles.review]\nfamily = "pro"\nmax_price = 15.0\n')
    with pytest.raises(SelectionError):
        choose(cfg, "review", catalog(unpriced))
    cfg = config('[models]\nallow = ["vendor-7-pro"]\n[profiles.review]\nfamily = "pro"\nmax_price = 15.0\n')
    assert choose(cfg, "review", catalog(unpriced)).model == "vendor-7-pro"


def test_unsupported_effort_downgraded_with_note():
    probed = model("vendor-6.2-pro", "pro", (6, 2), 2.0, 10.0, efforts=("low", "medium", "high"))
    cfg = config('[profiles.critical]\nfamily = "pro"\n')
    choice = choose(cfg, "critical", catalog(probed))
    assert choice.effort == "high"
    assert any("xhigh" in note for note in choice.notes)


def test_flag_effort_must_be_allowed():
    cfg = config('[models]\nefforts = ["low", "medium", "high"]\n[profiles.review]\nfamily = "pro"\n[profiles.critical]\neffort = "high"\n')
    with pytest.raises(SelectionError):
        choose(cfg, "review", catalog(PRO_62), flag_effort="xhigh")


def test_profile_without_model_explains_init():
    cfg = config("")
    with pytest.raises(SelectionError, match="tandem init"):
        choose(cfg, "review", catalog(PRO_62))


def test_new_family_proposed():
    cfg = config('[profiles.review]\nfamily = "pro"\n[profiles.explore]\nfamily = "lite"\n')
    lines = proposals(cfg, catalog(LITE, PRO_62, ULTRA))
    assert any("vendor-6.3-ultra" in line and "4.0x" in line for line in lines)


def test_removed_model_never_replaced_by_pricier_version_by_itself():
    cfg = config('[profiles.review]\nfamily = "pro"\nfallback = ["lite"]\n')
    choose(cfg, "review", catalog(PRO_62))
    choice = choose(cfg, "review", catalog(LITE, PRO_63_PRICIER))
    assert choice.model == "vendor-6-lite" and choice.rule == "fallback"


def test_flag_model_respects_max_price():
    cfg = config('[profiles.review]\nfamily = "pro"\nmax_price = 20.0\n')
    with pytest.raises(SelectionError, match="max_price"):
        choose(cfg, "review", catalog(PRO_62, ULTRA), flag_model="vendor-6.3-ultra")


def test_reference_from_another_provider_ignored():
    cfg = config('[provider]\nbase_url = "https://a.example.test"\n[profiles.review]\nfamily = "pro"\n')
    choose(cfg, "review", catalog(PRO_62))
    cfg = config('[provider]\nbase_url = "https://b.example.test"\n[profiles.review]\nfamily = "pro"\n')
    assert choose(cfg, "review", catalog(PRO_62, PRO_63_PRICIER)).model == "vendor-6.3-pro"


SUBSCRIPTION = '[runners.codex]\nauth = "chatgpt"\n[profiles.code]\nrunner = "codex"\nmodel = "gpt-x"\neffort = "high"\n'


def test_subscription_choice_has_no_price():
    path = paths.config_dir() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(SUBSCRIPTION)
    from tandem.selection import is_subscription, subscription_choice
    cfg = load_config(None)
    assert is_subscription(cfg, cfg.profiles["code"]) and not is_subscription(cfg, cfg.profiles["review"])
    choice = subscription_choice(cfg, "code")
    assert (choice.model, choice.effort, choice.rule) == ("gpt-x", "high", "subscription")
    assert choice.info.input_price is None and choice.info.output_price is None


def test_subscription_choice_checks_flags():
    path = paths.config_dir() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(SUBSCRIPTION + '[models]\nallow = ["gpt-x"]\nefforts = ["low", "medium", "high"]\n[profiles.critical]\neffort = "high"\n')
    from tandem.selection import subscription_choice
    cfg = load_config(None)
    assert subscription_choice(cfg, "code", flag_effort="low").effort == "low"
    with pytest.raises(SelectionError):
        subscription_choice(cfg, "code", flag_model="gpt-y")
    with pytest.raises(SelectionError):
        subscription_choice(cfg, "code", flag_effort="max")
