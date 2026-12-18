import json
import os
import subprocess
import time
from pathlib import Path

import pytest

from tandem import budget, catalog, cli, paths
from tandem.catalog import Catalog, ModelInfo

FAKES = Path(__file__).parent / "fakes"
SENTINEL = "sk-sentinel-delegate-0000"
PRO = ModelInfo("vendor-6.2-pro", "pro", (6, 2), 2.0, 10.0, True, 900000)


@pytest.fixture
def setup(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", f"{FAKES}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_OPENCODE", "ok")
    monkeypatch.setenv("TANDEM_TEST_KEY", SENTINEL)
    cfg = paths.config_dir() / "config.toml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text('max_parallel = 1\n[provider]\npreset = "litellm"\nbase_url = "https://gateway.example.test"\n'
                   'key_env = "TANDEM_TEST_KEY"\n[profiles.review]\nfamily = "pro"\n[profiles.code]\nfamily = "pro"\n')
    monkeypatch.setattr(catalog, "load_catalog", lambda config, refresh=False: Catalog({PRO.id: PRO}, time.time()))
    from tandem import delegate
    monkeypatch.setattr(delegate, "load_catalog", lambda config, refresh=False: Catalog({PRO.id: PRO}, time.time()))
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    brief = tmp_path / "brief.md"
    brief.write_text("Check things")
    return repo, brief


def test_review_ok_prints_run_dir_and_result(setup, capsys):
    repo, brief = setup
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith("RUN_DIR=") and out[-1].startswith("RESULT=")
    run_dir = Path(out[0].removeprefix("RUN_DIR="))
    for name in ("meta.json", "live.log", "brief.md", "events.jsonl", "result.md"):
        assert SENTINEL not in (run_dir / name).read_text()
    assert budget.running() == []


def test_work_mode_requires_linked_worktree(setup, capsys):
    repo, brief = setup
    assert cli.main(["delegate", "--mode", "work", "--dir", str(repo), "--brief-file", str(brief)]) == 2
    assert "linked git worktree" in capsys.readouterr().err


def test_session_resume_other_dir_refused(setup, tmp_path, capsys):
    repo, brief = setup
    cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)])
    other = tmp_path / "other"
    other.mkdir()
    subprocess.run(["git", "init", "-q", str(other)], check=True)
    code = cli.main(["delegate", "--mode", "review", "--dir", str(other), "--brief-file", str(brief), "--session", "ses_fake"])
    assert code == 2 and "resume it there" in capsys.readouterr().err


def test_max_parallel_refused(setup, capsys):
    repo, brief = setup
    budget.reserve(os.getppid(), 0, 0.0)
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)]) == 2
    assert "max_parallel" in capsys.readouterr().err
    budget.release(os.getppid())


def test_unreachable_exit_3(setup, monkeypatch, capsys):
    repo, brief = setup
    from tandem import delegate

    def down(config, refresh=False):
        raise catalog.ProviderUnreachable("the provider is unreachable (timed out). Is your VPN on?")

    monkeypatch.setattr(delegate, "load_catalog", down)
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)]) == 3
    err = capsys.readouterr().err
    assert "VPN" in err and SENTINEL not in err


def test_failed_run_exit_1(setup, monkeypatch):
    repo, brief = setup
    monkeypatch.setenv("FAKE_OPENCODE", "error")
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)]) == 1


def test_concurrent_admission_lets_only_one_pass(setup, tmp_path):
    """Two real processes started together with max_parallel = 1: exactly one runs."""
    import sys
    repo, brief = setup
    from tandem import catalog as catalog_mod
    from tandem.config import load_config
    config = load_config(None)
    catalog_mod._save(Catalog({PRO.id: PRO}, time.time()), catalog_mod._identity(config))
    env = {**os.environ, "FAKE_OPENCODE": "big"}
    cmd = [sys.executable, "-m", "tandem", "delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)]
    procs = [subprocess.Popen(cmd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for _ in range(2)]
    codes = sorted(p.wait(timeout=60) for p in procs)
    assert codes == [0, 2]
