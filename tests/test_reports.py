import json
import time
from datetime import datetime

from tandem import cli, paths, reports
from tandem.catalog import Catalog, ModelInfo

PRO = ModelInfo("vendor-6.2-pro", "pro", (6, 2), 2.0, 10.0, True, 900000)


def run(model, profile, cost, tokens=1000, day=None):
    stamp = (day or datetime.now()).strftime("%Y%m%d-%H%M%S")
    path = paths.runs_dir() / f"{stamp}-t-{len(list(paths.runs_dir().glob('*'))) if paths.runs_dir().exists() else 0}"
    path.mkdir(parents=True)
    path.joinpath("meta.json").write_text(json.dumps({"model": model, "profile": profile, "cost": cost, "status": "ok",
                                                      "tokens": {"input": tokens}, "title": "x"}))


def cfg(text):
    path = paths.config_dir() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_cost_month_totals_by_model(capsys):
    run("vendor-6.2-pro", "review", 1.25)
    run("vendor-6.2-pro", "review", 0.75)
    run("vendor-6-lite", "explore", None)
    assert cli.main(["cost", "--month"]) == 0
    out = capsys.readouterr().out
    assert "estimated cost this month: 2.0000" in out
    assert "1 run(s) with unknown price" in out
    assert "vendor-6.2-pro" in out and "2 runs" in out


def test_config_show_marks_sources(capsys, tmp_path):
    cfg('[budget]\ndaily = 3.0\n')
    assert cli.main(["config", "show", "--dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "budget.daily = 3.0  [user]" in out
    assert "profiles.review.effort = 'high'  [default]" in out


def test_profiles_output_has_resolved_models(monkeypatch, capsys, tmp_path):
    cfg('[profiles.review]\nfamily = "pro"\n')
    monkeypatch.setattr(reports, "load_catalog", lambda config: Catalog({PRO.id: PRO}, time.time()))
    assert cli.main(["config", "show", "--profiles", "--dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "review: Review a pull request" in out and "-> vendor-6.2-pro, effort high" in out


def test_runs_lists_today(capsys):
    run("vendor-6.2-pro", "review", 0.5)
    assert cli.main(["runs", "--today"]) == 0
    assert "vendor-6.2-pro" in capsys.readouterr().out


def test_cost_report_shows_subscription(capsys):
    run("vendor-6.2-pro", "review", 1.0)
    run("gpt-x", "code", None, tokens=4000)
    last = sorted(paths.runs_dir().glob("*"))[-1] / "meta.json"
    meta = json.loads(last.read_text())
    meta["billing"] = "subscription"
    last.write_text(json.dumps(meta))
    assert cli.main(["cost"]) == 0
    out = capsys.readouterr().out
    assert "subscription" in out and "unknown price" not in out
    assert cli.main(["runs"]) == 0
    assert "subscription" in capsys.readouterr().out


def test_prune_keeps_meta_and_drops_traces(capsys):
    from datetime import timedelta
    run("m", "review", 0.1, day=datetime.now() - timedelta(days=40))
    run("m", "review", 0.1)
    for path in paths.runs_dir().iterdir():
        (path / "events.jsonl").write_text("{}")
        (path / "brief.md").write_text("brief")
    assert cli.main(["runs", "--prune", "30"]) == 0
    old, new = sorted(paths.runs_dir().iterdir())
    assert [p.name for p in old.iterdir()] == ["meta.json"]
    assert (new / "events.jsonl").exists()
    assert "1 run" in capsys.readouterr().out


def test_prune_never_follows_links_nor_touches_unfinished_runs(tmp_path):
    from datetime import timedelta
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "precious.txt").write_text("keep")
    paths.runs_dir().mkdir(parents=True, exist_ok=True)
    old = (datetime.now() - timedelta(days=40)).strftime("%Y%m%d-%H%M%S")
    (paths.runs_dir() / f"{old}-1-aaaaaa").symlink_to(outside)
    unfinished = paths.runs_dir() / f"{old}-2-bbbbbb"
    unfinished.mkdir()
    (unfinished / "brief.md").write_text("brief")
    stray = paths.runs_dir() / "00000000-notes"
    stray.mkdir()
    (stray / "x.txt").write_text("x")
    assert cli.main(["runs", "--prune", "30"]) == 0
    assert (outside / "precious.txt").exists()
    assert (unfinished / "brief.md").exists() and (stray / "x.txt").exists()


def test_config_show_prints_every_section_value(capsys):
    cfg('[provider]\npreset = "none"\n[runners.codex]\nauth = "chatgpt"\n')
    assert cli.main(["config", "show"]) == 0
    out = capsys.readouterr().out
    assert "memory.note_kb = 12" in out and "context.always_attach = ()" in out and "runners.codex.auth = 'chatgpt'" in out


def test_profiles_on_subscription_resolve_without_catalog(capsys):
    cfg('[provider]\npreset = "none"\n[runners.codex]\nauth = "chatgpt"\n'
        '[profiles.review]\nrunner = "codex"\nmodel = "gpt-5.2"\neffort = "high"\n')
    assert cli.main(["config", "show", "--profiles"]) == 0
    out = capsys.readouterr().out
    assert "gpt-5.2, effort high (codex, ChatGPT subscription)" in out  # the other profiles still use the catalog


def test_cost_counts_the_assumed_amount_of_interrupted_runs(capsys):
    import json
    from tandem import paths
    from datetime import datetime
    run = paths.runs_dir() / (datetime.now().strftime("%Y%m%d-%H%M%S") + "-1-abcdef")
    run.mkdir(parents=True)
    (run / "meta.json").write_text(json.dumps({"status": "interrupted", "model": "m", "profile": "review", "tokens": {},
                                               "cost": None, "unmetered": True, "assumed_tokens": 500, "assumed_cost": 1.5}))
    assert cli.main(["cost"]) == 0
    out = capsys.readouterr().out
    assert "1.5000" in out and "500" in out
