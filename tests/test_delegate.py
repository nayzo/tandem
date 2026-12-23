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
    monkeypatch.setattr(delegate, "cached_catalog", lambda config: Catalog({PRO.id: PRO}, time.time()))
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


def use_codex(monkeypatch, extra=""):
    cfg = paths.config_dir() / "config.toml"
    cfg.write_text(cfg.read_text().replace("[profiles.review]\n", "[profiles.review]\nrunner = \"codex\"\n") + extra)
    monkeypatch.setenv("FAKE_CODEX_MODE", "ok")


def run_dir_of(out: str) -> Path:
    return Path(out.splitlines()[0].removeprefix("RUN_DIR="))


def test_codex_review_ok(setup, monkeypatch, capsys):
    repo, brief = setup
    use_codex(monkeypatch)
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)]) == 0
    run_dir = run_dir_of(capsys.readouterr().out)
    meta = json.loads((run_dir / "meta.json").read_text())
    assert meta["runner"] == "codex" and meta["session_id"] == "th_fake" and meta["status"] == "ok"
    assert "All good." in (run_dir / "result.md").read_text()
    assert "shell: git diff [exit 0]" in (run_dir / "live.log").read_text()


def test_codex_leak_is_redacted(setup, monkeypatch, capsys):
    repo, brief = setup
    use_codex(monkeypatch)
    monkeypatch.setenv("FAKE_CODEX_MODE", "leak")
    cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)])
    out = capsys.readouterr().out
    assert SENTINEL not in out
    run_dir = run_dir_of(out)
    for name in ("meta.json", "live.log", "brief.md", "events.jsonl", "result.md", "stderr.log"):
        assert SENTINEL not in (run_dir / name).read_text()


def test_codex_missing_binary_is_usage_error(setup, monkeypatch, capsys):
    repo, brief = setup
    use_codex(monkeypatch, '[runners.codex]\nbinary = "codex-not-installed"\n')
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)]) == 2
    err = capsys.readouterr().err
    assert "codex-not-installed" in err and "runners.codex" in err


def test_session_of_other_runner_refused(setup, monkeypatch, capsys):
    repo, brief = setup
    cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)])
    use_codex(monkeypatch)
    code = cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief), "--session", "ses_fake"])
    assert code == 2 and "opencode" in capsys.readouterr().err


def test_codex_over_cap_reported_after_run(setup, monkeypatch, capsys):
    repo, brief = setup
    use_codex(monkeypatch)
    cfg = paths.config_dir() / "config.toml"
    cfg.write_text(cfg.read_text().replace('runner = "codex"\n', 'runner = "codex"\nmax_tokens = 10000\n'))
    monkeypatch.setenv("FAKE_CODEX_MODE", "big")
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)]) == 1
    run_dir = run_dir_of(capsys.readouterr().out)
    assert json.loads((run_dir / "meta.json").read_text())["status"] == "budget"
    assert "All good." in (run_dir / "result.md").read_text()


def test_subscription_delegate_needs_no_provider(setup, monkeypatch, capsys):
    repo, brief = setup
    use_codex(monkeypatch, '[runners.codex]\nauth = "chatgpt"\n')
    cfg = paths.config_dir() / "config.toml"
    cfg.write_text(cfg.read_text().replace('runner = "codex"\nfamily = "pro"\n', 'runner = "codex"\nmodel = "gpt-x"\n'))
    from tandem import delegate

    def unreachable(config, refresh=False):
        raise AssertionError("no catalog for a subscription")
    monkeypatch.setattr(delegate, "load_catalog", unreachable)
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)]) == 0
    meta = json.loads((run_dir_of(capsys.readouterr().out) / "meta.json").read_text())
    assert meta["billing"] == "subscription" and meta["cost"] is None and meta["model"] == "gpt-x"


def test_key_in_brief_and_title_is_redacted(setup, capsys):
    repo, brief = setup
    brief.write_text("use key " + SENTINEL)
    cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief), "--title", "t " + SENTINEL])
    run_dir = run_dir_of(capsys.readouterr().out)
    for name in ("meta.json", "brief.md", "live.log"):
        assert SENTINEL not in (run_dir / name).read_text()


def test_resume_refused_after_provider_change(setup, monkeypatch, capsys):
    repo, brief = setup
    use_codex(monkeypatch)
    cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)])
    cfg = paths.config_dir() / "config.toml"
    cfg.write_text(cfg.read_text().replace("gateway.example.test", "other.example.test"))
    code = cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief), "--session", "th_fake"])
    assert code == 2 and "provider" in capsys.readouterr().err


def test_subscription_refused_without_chatgpt_login(setup, monkeypatch, capsys):
    repo, brief = setup
    use_codex(monkeypatch, '[runners.codex]\nauth = "chatgpt"\n')
    cfg = paths.config_dir() / "config.toml"
    cfg.write_text(cfg.read_text().replace('runner = "codex"\nfamily = "pro"\n', 'runner = "codex"\nmodel = "gpt-x"\n'))
    monkeypatch.setenv("FAKE_CODEX_LOGIN", "apikey")
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)]) == 2
    assert "ChatGPT" in capsys.readouterr().err


def test_codex_run_without_usage_counts_the_worst_case(setup, monkeypatch, capsys):
    repo, brief = setup
    use_codex(monkeypatch)
    cfg = paths.config_dir() / "config.toml"
    cfg.write_text(cfg.read_text().replace('runner = "codex"\n', 'runner = "codex"\nmax_tokens = 10000\ntimeout = 1\n'))
    monkeypatch.setenv("FAKE_CODEX_MODE", "nousage")
    cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)])
    meta = json.loads((run_dir_of(capsys.readouterr().out) / "meta.json").read_text())
    assert meta["status"] == "timeout" and meta["unmetered"] is True
    assert budget.spent_today()[0] >= 10000


def test_work_deny_noted_for_codex_work_only(setup):
    from tandem import delegate
    from tandem.config import load_config
    cfg_file = paths.config_dir() / "config.toml"
    cfg_file.write_text(cfg_file.read_text() + '[permissions]\nwork_deny = ["make deploy*"]\n')
    cfg = load_config(None)
    assert any("work_deny" in n for n in delegate.runner_notes(cfg, "codex", "work"))
    assert delegate.runner_notes(cfg, "codex", "review") == []
    assert delegate.runner_notes(cfg, "opencode", "work") == []


def test_always_attach_reaches_the_run(setup, capsys, tmp_path):
    repo, brief = setup
    rules = tmp_path / "rules.md"
    rules.write_text("personal rules")
    cfg = paths.config_dir() / "config.toml"
    cfg.write_text(f'[context]\nalways_attach = ["{rules}"]\n' + cfg.read_text())
    cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)])
    meta = json.loads((run_dir_of(capsys.readouterr().out) / "meta.json").read_text())
    assert str(rules.resolve()) in meta["attachments"]


def test_key_never_in_run_dir_name(setup, capsys):
    repo, brief = setup
    cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief), "--title", "t " + SENTINEL])
    run_dir = run_dir_of(capsys.readouterr().out)
    assert SENTINEL.lower() not in str(run_dir).lower() and (run_dir.stat().st_mode & 0o777) == 0o700


def test_runner_gets_only_the_provider_key_from_the_env_file(setup, monkeypatch, capsys):
    repo, brief = setup
    from tandem import config as cfg_mod
    monkeypatch.setenv("UNRELATED_SECRET", "zzz")
    monkeypatch.setattr(cfg_mod, "ENV_FILE_NAMES", {"UNRELATED_SECRET", "TANDEM_TEST_KEY"})
    trace = repo.parent / "env.txt"
    monkeypatch.setenv("FAKE_OPENCODE_ENV_DUMP", str(trace))
    cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)])
    seen = trace.read_text()
    assert "UNRELATED_SECRET" not in seen and "TANDEM_TEST_KEY" in seen


def test_resume_refused_with_another_key_of_the_same_provider(setup, monkeypatch, capsys):
    repo, brief = setup
    cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)])
    monkeypatch.setenv("TANDEM_TEST_KEY", "sk-another-account-1111")
    code = cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief), "--session", "ses_fake"])
    err = capsys.readouterr().err
    assert code == 2 and "account" in err and "sk-another" not in err


def test_resume_with_the_same_key_works(setup, capsys):
    repo, brief = setup
    cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)])
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief), "--session", "ses_fake"]) == 0


def test_account_is_a_short_fingerprint_never_the_key(setup, capsys):
    repo, brief = setup
    cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)])
    meta = json.loads((run_dir_of(capsys.readouterr().out) / "meta.json").read_text())
    assert meta["account"].startswith("key:") and len(meta["account"]) == 16 and SENTINEL not in meta["account"]


def test_resume_of_a_run_without_account_is_refused(setup, capsys):
    repo, brief = setup
    cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)])
    meta_file = run_dir_of(capsys.readouterr().out) / "meta.json"
    meta = json.loads(meta_file.read_text())
    meta.pop("account")
    meta_file.write_text(json.dumps(meta))
    code = cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief), "--session", "ses_fake"])
    assert code == 2 and "0.4" in capsys.readouterr().err


def test_dry_run_shows_everything_and_runs_nothing(setup, capsys):
    repo, brief = setup
    (repo / "AGENTS.md").write_text("rules")
    code = cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief), "--dry-run"])
    out = capsys.readouterr().out
    assert code == 0 and "RUN_DIR" not in out
    for word in ("vendor-6.2-pro", "gateway.example.test", "AGENTS.md", "review", "opencode", "read-only"):
        assert word in out
    assert SENTINEL not in out
    assert not paths.runs_dir().exists() or not any(paths.runs_dir().iterdir())
    assert budget.running() == []


def test_end_to_end_status_line_dry_run_delegate_history_prune_uninstall(setup, monkeypatch, capsys, tmp_path):
    """One user's day: status line, a dry run, a delegation, its resume, history, costs, prune, uninstall."""
    import io
    from tandem import hooks
    repo, brief = setup
    claude = tmp_path / "claude"
    claude.mkdir()
    (claude / "settings.json").write_text('{"statusLine": {"type": "command", "command": "echo mine"}}')
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude))
    assert cli.main(["init", "--yes", "--statusline"]) == 0
    assert "tandem" in json.loads((claude / "settings.json").read_text())["statusLine"]["command"]
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief), "--dry-run"]) == 0
    assert "dry run" in capsys.readouterr().out
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief), "--title", "day"]) == 0
    run_dir = run_dir_of(capsys.readouterr().out)
    session = json.loads((run_dir / "meta.json").read_text())["session_id"]
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief), "--session", session]) == 0
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    hooks.statusline([])
    assert "⇄ idle, 2 today" in capsys.readouterr().out
    assert cli.main(["runs"]) == 0 and "day" in capsys.readouterr().out
    assert cli.main(["cost"]) == 0 and "vendor-6.2-pro" in capsys.readouterr().out
    import time as _time
    _time.sleep(1.1)  # prune keeps runs of the current second
    assert cli.main(["runs", "--prune", "0"]) == 0
    assert (run_dir / "meta.json").exists() and not (run_dir / "brief.md").exists()
    assert cli.main(["uninstall"]) == 0
    assert json.loads((claude / "settings.json").read_text())["statusLine"]["command"] == "echo mine"


def test_dry_run_never_fetches_nor_remembers(setup, monkeypatch, capsys):
    from tandem import delegate, selection
    repo, brief = setup
    monkeypatch.setattr(delegate, "load_catalog", lambda *a, **k: pytest.fail("dry run fetched the catalog"))
    calls = []
    real = delegate.choose
    monkeypatch.setattr(delegate, "choose", lambda *a, **k: calls.append(k.get("remember")) or real(*a, **k))
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief), "--dry-run"]) == 0
    assert calls == [False]


def test_dry_run_without_cache_says_so(setup, monkeypatch, capsys):
    from tandem import delegate
    repo, brief = setup
    monkeypatch.setattr(delegate, "cached_catalog", lambda config: None)
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief), "--dry-run"]) == 2
    assert "models sync" in capsys.readouterr().err


def test_dry_run_hides_credentials_in_the_provider_url(setup, capsys):
    repo, brief = setup
    cfg = paths.config_dir() / "config.toml"
    cfg.write_text(cfg.read_text().replace("https://gateway.example.test", "https://user:pw-secret@gateway.example.test"))
    cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief), "--dry-run"])
    assert "pw-secret" not in capsys.readouterr().out


def test_resume_refused_when_the_chatgpt_account_is_unknown(setup, monkeypatch, capsys):
    from tandem import delegate, runner
    repo, brief = setup
    cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)])
    meta_file = run_dir_of(capsys.readouterr().out) / "meta.json"
    meta = json.loads(meta_file.read_text())
    meta["account"] = "chatgpt:unknown"
    meta_file.write_text(json.dumps(meta))
    monkeypatch.setattr(runner, "account_identity", lambda config, subscription: "chatgpt:unknown")
    code = cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief), "--session", "ses_fake"])
    assert code == 2 and "account" in capsys.readouterr().err


def _bounded_review(monkeypatch):
    cfg = paths.config_dir() / "config.toml"
    cfg.write_text(cfg.read_text().replace('[profiles.review]\nfamily = "pro"\n',
                                           '[profiles.review]\nfamily = "pro"\nmax_tokens = 1000\n'))


def _spent_once_gone(monkeypatch) -> int:
    monkeypatch.setattr(budget, "_alive", lambda pid: False)
    budget.running()  # reconciles the dead process's reservation into a record
    return budget.spent_today()[0]


def test_a_record_that_cannot_be_written_keeps_the_reservation(setup, monkeypatch, capsys):
    """Spend must never vanish: without meta.json the reservation stays, and counts once the process is gone."""
    repo, brief = setup
    _bounded_review(monkeypatch)
    real = Path.write_text

    def full_disk(self, *args, **kwargs):
        if self.name == "meta.json":
            raise OSError(28, "No space left on device")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", full_disk)
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)]) == 1
    monkeypatch.setattr(Path, "write_text", real)
    assert [entry["reserved_tokens"] for entry in budget.running(reconcile=False)] == [1000]
    assert _spent_once_gone(monkeypatch) == 1000


def test_a_run_that_raises_keeps_the_reservation(setup, monkeypatch, capsys):
    """An exception out of the runner does not prove nothing was spent (a full disk can fail its last log line)."""
    repo, brief = setup
    _bounded_review(monkeypatch)
    from tandem import runner as runner_module

    def broken(*args, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(runner_module, "run", broken)
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)]) == 1
    assert _spent_once_gone(monkeypatch) == 1000


def test_a_global_opencode_config_that_touches_tandems_agents_refuses_the_run(setup, capsys):
    """OpenCode merges the global config into tandem's agents: one V2 field there makes it drop tandem's V1 rules."""
    repo, brief = setup
    config_dir = Path(os.environ["HOME"]) / ".config" / "opencode"
    config_dir.mkdir(parents=True)
    (config_dir / "opencode.jsonc").write_text(
        '{\n  // mine\n  "agents": {"tandem-review": {"permissions": [{"action": "shell", "resource": "*", "effect": "allow"}]}},\n}\n')
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)]) == 2
    err = capsys.readouterr().err
    assert "tandem-review" in err and "opencode.jsonc" in err
    assert budget.running(reconcile=False) == []


def test_an_opencode_older_than_the_supported_one_refuses_the_run(setup, monkeypatch, capsys):
    repo, brief = setup
    monkeypatch.setenv("FAKE_OPENCODE_VERSION", "1.10.0")
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)]) == 2
    assert "1.19" in capsys.readouterr().err


# --- review on a ref, in a temporary worktree -------------------------------------------------------------------

from tandem import runner as runner_module, worktrees  # noqa: E402

GITC = ["git", "-c", "user.name=t", "-c", "user.email=t@example.test"]


def _commit(repo, text):
    (repo / "README").write_text(text + "\n")
    subprocess.run([*GITC, "-C", str(repo), "add", "README"], check=True)
    subprocess.run([*GITC, "-C", str(repo), "commit", "-q", "-m", text], check=True)
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True,
                          text=True).stdout.strip()


def _run_dir(out):
    return Path(next(l for l in out.splitlines() if l.startswith("RUN_DIR=")).removeprefix("RUN_DIR="))


def _ref_args(repo, brief, *extra):
    return ["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief), *extra]


def test_review_on_ref_reads_the_snapshot(setup, capsys, monkeypatch):
    repo, brief = setup
    first = _commit(repo, "one")
    _commit(repo, "two")
    (repo / "README").write_text("uncommitted\n")
    monkeypatch.setenv("FAKE_OPENCODE", "pwd")
    assert cli.main(_ref_args(repo, brief, "--ref", first)) == 0
    run_dir = _run_dir(capsys.readouterr().out)
    result = (run_dir / "result.md").read_text()
    meta = json.loads((run_dir / "meta.json").read_text())
    assert "README=one" in result
    assert meta["dir"] == str(repo.resolve()) and meta["ref"] == first and meta["commit"] == first
    assert f"cwd={meta['worktree']}" in result and meta["worktree"] != meta["dir"]
    assert not Path(meta["worktree"]).exists() and worktrees.records() == []
    assert budget.running() == []


def test_ref_rule_files_come_from_the_snapshot(setup, capsys, monkeypatch, tmp_path):
    repo, brief = setup
    (repo / "AGENTS.md").write_text("rules at commit\n")
    subprocess.run([*GITC, "-C", str(repo), "add", "AGENTS.md"], check=True)
    sha = _commit(repo, "one")
    (repo / "AGENTS.md").write_text("live rules\n")
    assert cli.main(_ref_args(repo, brief, "--ref", sha)) == 0
    run_dir = _run_dir(capsys.readouterr().out)
    sent = (run_dir / "brief.md").read_text() + "".join(
        p.read_text() for p in run_dir.iterdir() if p.is_file() and p.suffix == ".md")
    meta = json.loads((run_dir / "meta.json").read_text())
    assert not any(a == str(repo / "AGENTS.md") for a in meta["attachments"])
    assert any(a.endswith("AGENTS.md") and a.startswith(meta["worktree"]) for a in meta["attachments"])
    assert "live rules" not in sent


def test_ref_unknown_or_outside_git_is_usage_error(setup, capsys, tmp_path):
    repo, brief = setup
    _commit(repo, "one")
    assert cli.main(_ref_args(repo, brief, "--ref", "nope")) == 2
    plain = tmp_path / "plain dir"
    plain.mkdir()
    assert cli.main(_ref_args(plain, brief, "--ref", "HEAD")) == 2
    assert budget.running() == [] and worktrees.records() == []


def test_ref_refused_in_work_mode(setup, capsys):
    repo, brief = setup
    _commit(repo, "one")
    assert cli.main(["delegate", "--mode", "work", "--dir", str(repo), "--brief-file", str(brief), "--ref", "HEAD"]) == 2


def test_ref_worktree_removed_when_runner_raises(setup, capsys, monkeypatch):
    repo, brief = setup
    _commit(repo, "one")

    def boom(*a, **k):
        raise RuntimeError("runner exploded")
    monkeypatch.setattr(runner_module, "run", boom)
    assert cli.main(_ref_args(repo, brief, "--ref", "HEAD")) == 1
    assert worktrees.records() == []
    assert not any((paths.state_dir() / "worktrees").glob("*-*"))


def test_ref_creation_failure_releases_reservation(setup, capsys, monkeypatch):
    repo, brief = setup
    _commit(repo, "one")

    def fail(*a, **k):
        raise worktrees.WorktreeError("could not create the review worktree (git exit 128)")
    monkeypatch.setattr(worktrees, "add_detached", fail)
    assert cli.main(_ref_args(repo, brief, "--ref", "HEAD")) == 1
    captured = capsys.readouterr()
    assert "could not create" in captured.err
    assert budget.running() == [] and not _run_dir(captured.out).exists()


def test_ref_session_resume_same_commit(setup, capsys, monkeypatch, tmp_path):
    repo, brief = setup
    sha = _commit(repo, "one")
    assert cli.main(_ref_args(repo, brief, "--ref", sha)) == 0
    first = json.loads((_run_dir(capsys.readouterr().out) / "meta.json").read_text())
    args_file = tmp_path / "args.json"
    monkeypatch.setenv("FAKE_OPENCODE_ARGS", str(args_file))
    assert cli.main(_ref_args(repo, brief, "--ref", sha, "--session", first["session_id"])) == 0
    second = json.loads((_run_dir(capsys.readouterr().out) / "meta.json").read_text())
    argv = json.loads(args_file.read_text())["argv"]
    assert argv[argv.index("--session") + 1] == first["session_id"]
    assert argv[argv.index("--dir") + 1] == second["worktree"]
    _commit(repo, "two")
    assert cli.main(_ref_args(repo, brief, "--ref", "HEAD", "--session", first["session_id"])) == 2
    assert "another commit" in capsys.readouterr().err


def test_ref_dry_run_creates_nothing(setup, capsys):
    repo, brief = setup
    sha = _commit(repo, "one")
    assert cli.main(_ref_args(repo, brief, "--ref", "HEAD", "--dry-run")) == 0
    assert f"would review HEAD at {sha[:12]}" in capsys.readouterr().out
    assert worktrees.records() == []


def test_ref_guard_runs_in_the_snapshot(setup, capsys, monkeypatch):
    repo, brief = setup
    _commit(repo, "one")
    from tandem import delegate
    seen = []
    real = delegate._check_runner
    monkeypatch.setattr(delegate, "_check_runner", lambda c, r, d=None: (seen.append(d), real(c, r, d))[1])
    assert cli.main(_ref_args(repo, brief, "--ref", "HEAD")) == 0
    meta = json.loads((_run_dir(capsys.readouterr().out) / "meta.json").read_text())
    assert Path(meta["worktree"]) in seen


# --- work mode in a new worktree ---------------------------------------------------------------------------------

def _work_args(repo, brief, *extra):
    return ["delegate", "--mode", "work", "--dir", str(repo), "--brief-file", str(brief), *extra]


def _worktree_line(out):
    line = next(l for l in out.splitlines() if l.startswith("WORKTREE="))
    path, head = line.split(" HEAD=")
    return Path(path.removeprefix("WORKTREE=")), head


def test_new_worktree_created_and_kept(setup, capsys):
    repo, brief = setup
    sha = _commit(repo, "one")
    assert cli.main(_work_args(repo, brief, "--new-worktree", "feat/t")) == 0
    out = capsys.readouterr().out
    path, head = _worktree_line(out)
    assert path.exists() and head == sha and path == repo.parent / "repo-feat-t"
    meta = json.loads((_run_dir(out) / "meta.json").read_text())
    assert meta["dir"] == str(path) and meta["branch"] == "feat/t"
    assert worktrees.records()[0]["kind"] == "work"


def test_new_worktree_with_base(setup, capsys):
    repo, brief = setup
    first = _commit(repo, "one")
    _commit(repo, "two")
    assert cli.main(_work_args(repo, brief, "--new-worktree", "feat/b", "--base", first)) == 0
    path, head = _worktree_line(capsys.readouterr().out)
    assert head == first and (path / "README").read_text() == "one\n"


def test_new_worktree_invalid_combinations(setup, capsys):
    repo, brief = setup
    _commit(repo, "one")
    review = ["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)]
    assert cli.main([*review, "--new-worktree", "x"]) == 2
    assert cli.main(_work_args(repo, brief, "--base", "HEAD")) == 2
    assert cli.main(_work_args(repo, brief, "--new-worktree", "x", "--session", "ses_1")) == 2
    subprocess.run(["git", "-C", str(repo), "branch", "taken"], check=True)
    assert cli.main(_work_args(repo, brief, "--new-worktree", "taken")) == 2
    assert worktrees.records() == [] and budget.running() == []


def test_new_worktree_template_without_base_refuses_explicit_base(setup, capsys):
    repo, brief = setup
    _commit(repo, "one")
    cfg = paths.config_dir() / "config.toml"
    cfg.write_text(cfg.read_text().replace("max_parallel = 1\n", 'max_parallel = 1\n[worktree]\ncreate = "wt create {branch}"\n', 1))
    assert cli.main(_work_args(repo, brief, "--new-worktree", "feat/w", "--base", "HEAD")) == 2
    assert "{base}" in capsys.readouterr().err


def test_new_worktree_failed_creation_is_exit_1(setup, capsys, tmp_path):
    repo, brief = setup
    _commit(repo, "one")
    tool = tmp_path / "noop"
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(0o755)
    cfg = paths.config_dir() / "config.toml"
    cfg.write_text(cfg.read_text().replace("max_parallel = 1\n", f'max_parallel = 1\n[worktree]\ncreate = "{tool} {{branch}}"\n', 1))
    assert cli.main(_work_args(repo, brief, "--new-worktree", "feat/n")) == 1
    assert "did not create" in capsys.readouterr().err
    assert budget.running() == []


def test_new_worktree_dry_run_creates_nothing(setup, capsys):
    repo, brief = setup
    _commit(repo, "one")
    assert cli.main(_work_args(repo, brief, "--new-worktree", "feat/d", "--dry-run")) == 0
    assert "would create worktree feat/d from HEAD" in capsys.readouterr().out
    assert worktrees.records() == []


def test_unreadable_brief_reserves_nothing(setup, capsys):
    repo, brief = setup
    brief.write_bytes(b"\xff\xfe not utf-8")
    assert cli.main(["delegate", "--mode", "review", "--dir", str(repo), "--brief-file", str(brief)]) == 2
    assert "brief" in capsys.readouterr().err
    assert budget.running() == []
    assert not paths.runs_dir().exists() or not any(paths.runs_dir().iterdir())


def test_new_worktree_never_created_on_invalid_input(setup, capsys, tmp_path):
    repo, brief = setup
    _commit(repo, "one")
    assert cli.main(_work_args(repo, brief, "--new-worktree", "feat/r", "--ref", "HEAD")) == 2
    assert cli.main(_work_args(repo, brief, "--new-worktree", "feat/p", "--profile", "nope")) == 2
    assert worktrees.records() == []
    assert subprocess.run(["git", "-C", str(repo), "branch", "--list", "feat/*"], capture_output=True,
                          text=True).stdout.strip() == ""


def test_ref_session_resume_requires_ref(setup, capsys):
    repo, brief = setup
    sha = _commit(repo, "one")
    assert cli.main(_ref_args(repo, brief, "--ref", sha)) == 0
    session = json.loads((_run_dir(capsys.readouterr().out) / "meta.json").read_text())["session_id"]
    assert cli.main(_ref_args(repo, brief, "--session", session)) == 2
    assert "--ref" in capsys.readouterr().err


def test_ref_resume_recreates_the_first_snapshot_path(setup, capsys):
    repo, brief = setup
    sha = _commit(repo, "one")
    assert cli.main(_ref_args(repo, brief, "--ref", sha)) == 0
    first = json.loads((_run_dir(capsys.readouterr().out) / "meta.json").read_text())
    for _ in range(2):  # a later resume must not move it, even after another resume
        assert cli.main(_ref_args(repo, brief, "--ref", sha, "--session", first["session_id"])) == 0
        again = json.loads((_run_dir(capsys.readouterr().out) / "meta.json").read_text())
        assert again["worktree"] == first["worktree"]
