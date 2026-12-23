import json
import os
import time
from datetime import datetime

import pytest

from tandem import budget, paths
from tandem.budget import BudgetExceeded, check, estimate_cost, reserve, release, reserved, spent_today
from tandem.catalog import ModelInfo
from tandem.config import load_config
from tandem.selection import Choice

PRO = ModelInfo("vendor-6.2-pro", "pro", (6, 2), 2.0, 10.0, True, 900000)
UNPRICED = ModelInfo("vendor-7-pro", "pro", (7,), None, None, True, 900000)


def config(text):
    path = paths.config_dir() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return load_config(None)


def past_run(tokens, cost, when=None):
    stamp = (when or datetime.now()).strftime("%Y%m%d-%H%M%S")
    run = paths.runs_dir() / f"{stamp}-task-{len(list(paths.runs_dir().glob('*'))) if paths.runs_dir().exists() else 0}"
    run.mkdir(parents=True)
    (run / "meta.json").write_text(json.dumps({"tokens": tokens, "cost": cost}))


def test_estimate_cost_counts_reasoning_as_output():
    tokens = {"input": 1_000_000, "cache_read": 0, "output": 100_000, "reasoning": 100_000}
    assert estimate_cost(tokens, PRO) == pytest.approx(2.0 + 2.0)


def test_cached_tokens_use_cache_price_when_known():
    cached = ModelInfo("vendor-6.2-pro", "pro", (6, 2), 2.0, 10.0, True, 900000, None, 0.2)
    assert estimate_cost({"cache_read": 1_000_000}, cached) == pytest.approx(0.2)
    assert estimate_cost({"cache_read": 1_000_000}, PRO) == pytest.approx(2.0)


def test_cache_writes_use_catalog_price_or_input_price():
    from dataclasses import replace
    assert estimate_cost({"cache_write": 1_000_000}, PRO) == pytest.approx(2.0)
    assert estimate_cost({"cache_write": 1_000_000}, replace(PRO, cache_write_price=2.5)) == pytest.approx(2.5)


def test_unmetered_run_includes_measured_cost_and_assumption():
    past_run({"input": 100}, 0.2)
    run = next(paths.runs_dir().iterdir())
    meta = json.loads((run / "meta.json").read_text())
    meta.update(unmetered=True, assumed_tokens=1000, assumed_cost=1.0)
    (run / "meta.json").write_text(json.dumps(meta))
    assert spent_today() == (1100, 1.2, False)


def test_unmetered_run_with_known_assumption_and_no_measured_tokens_is_not_unknown():
    past_run({}, None)
    run = next(paths.runs_dir().iterdir())
    meta = json.loads((run / "meta.json").read_text())
    meta.update(unmetered=True, assumed_tokens=1000, assumed_cost=1.0)
    (run / "meta.json").write_text(json.dumps(meta))
    assert spent_today() == (1000, 1.0, False)


def test_unknown_price_returns_none():
    assert estimate_cost({"input": 10, "output": 10}, UNPRICED) is None


def test_spent_today_ignores_older_runs():
    past_run({"input": 100, "output": 50, "reasoning": 0}, 1.5)
    past_run({"input": 999, "output": 999, "reasoning": 0}, 9.0, when=datetime(2020, 1, 1))
    assert spent_today() == (150, 1.5, False)


def test_reservation_of_running_delegation_counts():
    reserve(os.getpid(), 1000, 0.5)
    assert reserved() == (1000, 0.5)
    release(os.getpid())
    assert reserved() == (0, 0.0)


def test_dead_reservation_ignored_and_removed():
    paths.current_dir().mkdir(parents=True)
    dead = paths.current_dir() / "999999.json"
    dead.write_text(json.dumps({"pid": 999999, "reserved_tokens": 5000, "reserved_cost": 3.0}))
    assert reserved() == (0, 0.0)
    assert not dead.exists()


def test_second_delegation_sees_first_reservation():
    cfg = config('[budget]\ndaily = 2.0\n[profiles.review]\nfamily = "pro"\nmax_tokens = 100000\n')
    choice = Choice(PRO.id, "high", "selector", PRO)
    check(cfg, cfg.profiles["review"], choice, over_budget=False)  # worst case 1.0
    other = os.getppid()  # another live delegation
    reserve(other, 100000, 1.0)
    past_run({"input": 0, "output": 50000, "reasoning": 0}, 0.5)
    with pytest.raises(BudgetExceeded):
        check(cfg, cfg.profiles["review"], choice, over_budget=False)
    release(other)


def test_over_budget_flag_refused_when_hard():
    cfg = config('[budget]\ndaily = 1.0\n[profiles.review]\nfamily = "pro"\nmax_tokens = 200000\n')
    choice = Choice(PRO.id, "high", "selector", PRO)
    warnings = check(cfg, cfg.profiles["review"], choice, over_budget=True)
    assert any("over" in w for w in warnings)
    cfg = config('[budget]\ndaily = 1.0\nhard = true\n[profiles.review]\nfamily = "pro"\nmax_tokens = 200000\n')
    with pytest.raises(BudgetExceeded, match="hard"):
        check(cfg, cfg.profiles["review"], choice, over_budget=True)


def test_token_budget_used_when_prices_unknown():
    cfg = config('[budget]\ndaily = 1.0\ndaily_tokens = 150000\n[models]\nallow = ["vendor-7-pro"]\n[profiles.review]\nfamily = "pro"\nmax_tokens = 100000\n')
    choice = Choice(UNPRICED.id, "high", "selector", UNPRICED)
    warnings = check(cfg, cfg.profiles["review"], choice, over_budget=False)
    assert any("unknown" in w for w in warnings)
    past_run({"input": 60000, "output": 0, "reasoning": 0}, None)
    with pytest.raises(BudgetExceeded, match="tokens"):
        check(cfg, cfg.profiles["review"], choice, over_budget=False)


def test_spent_today_ignores_subscription_for_unknown_flag():
    past_run({"input": 500}, None)
    run = next(paths.runs_dir().glob("*"))
    (run / "meta.json").write_text(json.dumps({"tokens": {"input": 500}, "cost": None, "billing": "subscription"}))
    assert spent_today() == (500, 0.0, False)


def test_check_no_price_warning_for_subscription():
    cfg = config('[budget]\ndaily = 5.0\n[profiles.code]\nmax_tokens = 1000\n')
    choice = Choice(UNPRICED.id, "high", "subscription", UNPRICED)
    warnings = check(cfg, cfg.profiles["code"], choice, over_budget=False)
    assert not any("price" in w for w in warnings)


def test_killed_delegation_keeps_its_reserved_cost(monkeypatch):
    import json
    from tandem import budget, paths
    run_dir = paths.runs_dir() / "20991231-000000-999-abcdef"
    run_dir.mkdir(parents=True)
    budget.reserve(424242, 5000, 1.25, {"run_dir": str(run_dir), "model": "m", "profile": "review"})
    monkeypatch.setattr(budget, "_alive", lambda pid: False)
    assert budget.running() == []
    meta = json.loads((run_dir / "meta.json").read_text())
    assert meta["status"] == "interrupted" and meta["unmetered"] is True
    assert meta["assumed_tokens"] == 5000 and meta["assumed_cost"] == 1.25


def test_release_waits_for_the_admission_lock():
    import threading, time as _time
    from tandem import budget
    budget.reserve(1, 10, 0.1)
    done = []
    with budget.admission_lock():
        worker = threading.Thread(target=lambda: (budget.release(1), done.append(True)))
        worker.start()
        _time.sleep(0.2)
        assert not done  # a delegation that ends cannot vanish between the spend and the reservation reads
    worker.join(2)
    assert done


def test_a_run_that_dies_between_the_two_reads_is_counted_once(monkeypatch):
    from tandem import budget, paths
    from tandem.config import load_config
    run_dir = paths.runs_dir() / "20991231-000001-998-abcdef"
    run_dir.mkdir(parents=True)
    budget.reserve(434343, 100, 2.0, {"run_dir": str(run_dir)})
    alive = {"v": True}
    monkeypatch.setattr(budget, "_alive", lambda pid: alive["v"])
    real_spent = budget.spent_today

    def spent_then_die():
        result = real_spent()
        alive["v"] = False  # dies right after the spend was read
        return result

    monkeypatch.setattr(budget, "spent_today", spent_then_die)
    entries = budget.running()
    tokens, cost = budget.reserved(entries=entries)
    assert (tokens, cost) == (100, 2.0)


def test_a_finished_run_waiting_for_release_is_not_counted_twice():
    import json
    from tandem import budget, paths
    run_dir = paths.runs_dir() / "20991231-000002-997-abcdef"
    run_dir.mkdir(parents=True)
    (run_dir / "meta.json").write_text(json.dumps({"status": "ok", "cost": 2.0}))
    budget.reserve(os.getppid(), 100, 2.0, {"run_dir": str(run_dir)})
    assert budget.reserved(counted={str(run_dir)}) == (0, 0.0)


def test_reconcile_keeps_the_reservation_when_it_cannot_write(monkeypatch):
    from tandem import budget, paths
    run_dir = paths.runs_dir() / "20991231-000003-996-abcdef"
    run_dir.mkdir(parents=True)
    budget.reserve(454545, 10, 1.0, {"run_dir": str(run_dir)})
    monkeypatch.setattr(budget, "_alive", lambda pid: False)
    monkeypatch.setattr(budget.fileio, "atomic_write", lambda *a, **k: (_ for _ in ()).throw(OSError("full")))
    budget.running()
    assert (paths.current_dir() / "454545.json").exists()


def test_running_without_reconcile_touches_nothing(monkeypatch):
    from tandem import budget, paths
    budget.reserve(464646, 10, 1.0, {})
    monkeypatch.setattr(budget, "_alive", lambda pid: False)
    assert budget.running(reconcile=False) == []
    assert (paths.current_dir() / "464646.json").exists()


def test_check_counts_a_run_whose_report_appears_between_the_two_reads(monkeypatch):
    import json
    from tandem import budget, paths
    from tandem.config import load_config
    from tandem.catalog import ModelInfo
    from tandem.selection import Choice
    cfg = paths.config_dir() / "config.toml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text('[provider]\npreset = "none"\n[budget]\ndaily = 2.5\n[profiles.review]\nmax_tokens = 1000\n')
    config = load_config(None)
    info = ModelInfo("m", "pro", (1,), 1.0, 1000.0, True, 1000)
    choice = Choice("m", "high", "family", info, ())
    run_dir = paths.runs_dir() / f"{datetime.now():%Y%m%d}-000004-995-abcdef"  # started today
    run_dir.mkdir(parents=True)
    budget.reserve(os.getppid(), 1000, 2.0, {"run_dir": str(run_dir)})
    real = budget._spent

    def spent_then_report(prefix):
        result = real(prefix)
        (run_dir / "meta.json").write_text(json.dumps({"status": "ok", "cost": 2.0}))
        return result

    monkeypatch.setattr(budget, "_spent", spent_then_report)
    with pytest.raises(budget.BudgetExceeded):
        budget.check(config, config.profiles["review"], choice, over_budget=False)  # 2 held + 1 worst case > 2.5


def test_a_dead_run_whose_record_cannot_be_written_stays_counted(monkeypatch):
    from tandem import budget, paths
    run_dir = paths.runs_dir() / "20991231-000005-994-abcdef"
    run_dir.mkdir(parents=True)
    budget.reserve(474747, 10, 1.0, {"run_dir": str(run_dir)})
    monkeypatch.setattr(budget, "_alive", lambda pid: False)
    monkeypatch.setattr(budget.fileio, "atomic_write", lambda *a, **k: (_ for _ in ()).throw(OSError("full")))
    assert budget.reserved() == (10, 1.0)


def test_a_hard_budget_refuses_a_profile_without_max_tokens():
    """Without max_tokens the reservation is zero: a hard budget could only notice the spend once it is done."""
    cfg = config('[budget]\ndaily = 5.0\nhard = true\n[profiles.review]\nfamily = "pro"\n')
    choice = Choice(PRO.id, "high", "selector", PRO)
    with pytest.raises(BudgetExceeded, match="max_tokens"):
        check(cfg, cfg.profiles["review"], choice, over_budget=False)
    soft = config('[budget]\ndaily = 5.0\n[profiles.review]\nfamily = "pro"\n')
    assert any("max_tokens" in w for w in check(soft, soft.profiles["review"], choice, over_budget=False))


def test_a_reservation_started_yesterday_does_not_count_today():
    cfg = config('[budget]\ndaily = 2.0\n[profiles.review]\nfamily = "pro"\nmax_tokens = 100000\n')
    choice = Choice(PRO.id, "high", "selector", PRO)  # worst case 1.0
    other = os.getppid()  # a live delegation started before midnight
    yesterday = time.time() - 86400
    reserve(other, 100000, 1.5, {"started": yesterday})
    try:
        check(cfg, cfg.profiles["review"], choice, over_budget=False)  # 1.0 today: under 2.0
        assert len(budget.running()) == 1  # still counted for max_parallel
        reserve(other, 100000, 1.5, {"started": time.time()})
        with pytest.raises(BudgetExceeded):
            check(cfg, cfg.profiles["review"], choice, over_budget=False)
    finally:
        release(other)


def test_a_reservation_counts_on_its_run_folder_day():
    other = os.getppid()
    yesterday = datetime.fromtimestamp(time.time() - 86400).strftime("%Y%m%d-%H%M%S")
    reserve(other, 1000, 0.5, {"started": time.time(), "run_dir": str(paths.runs_dir() / f"{yesterday}-1-abc")})
    try:
        assert reserved(day=datetime.now().strftime("%Y%m%d-")) == (0, 0.0)
    finally:
        release(other)


def test_worst_case_uses_the_highest_known_price():
    info = ModelInfo("m", "pro", (1,), 1.0, 2.0, True, 1000, None, 0.5, 6.0)
    assert budget.worst_case_cost(1_000_000, info) == pytest.approx(6.0)
