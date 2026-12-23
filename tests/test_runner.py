import json
from pathlib import Path

import pytest

from tandem import runner
from tandem.catalog import ModelInfo
from tandem.config import load_config
from tandem.selection import Choice

PRO = ModelInfo("vendor-6.2-pro", "pro", (6, 2), 2.0, 10.0, True, 900000)
FAKES = Path(__file__).parent / "fakes"


@pytest.fixture
def fake(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", f"{FAKES}:{__import__('os').environ['PATH']}")
    args = tmp_path / "args.json"
    monkeypatch.setenv("FAKE_OPENCODE_ARGS", str(args))
    return args


def request(tmp_path, **kw):
    defaults = dict(mode="review", project_dir=tmp_path, brief="Check a.py", title="Check A", profile="review",
                    choice=Choice(PRO.id, "high", "selector", PRO), config=load_config(None), attachments=[],
                    session=None, timeout=60)
    defaults.update(kw)
    return runner.RunRequest(**defaults)


def test_ok_run_records_everything(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCODE", "ok")
    run_dir = runner.new_run_dir("Check A")
    result = runner.run(request(tmp_path, project_context="Use pytest."), run_dir)
    assert result.status == "ok" and result.session_id == "ses_fake"
    assert result.tokens == {"input": 1000, "output": 200, "reasoning": 100, "cache_read": 50, "cache_write": 0}
    assert result.cost == pytest.approx((1050 * 2.0 + 300 * 10.0) / 1e6)
    assert "All good." in (run_dir / "result.md").read_text()
    meta = json.loads((run_dir / "meta.json").read_text())
    assert meta["status"] == "ok" and meta["model"] == "vendor-6.2-pro"
    live = (run_dir / "live.log").read_text()
    assert "read: /repo/a.py" in live and "delegate finished: ok" in live
    sent = json.loads(fake.read_text())
    assert sent["disable"] == "1"
    assert sent["argv"][:4] == ["run", "--agent", "tandem-review", "--model"]
    brief = (run_dir / "brief.md").read_text()
    assert "Use pytest." in brief and "Check a.py" in brief
    assert sent["argv"][sent["argv"].index("--file") + 1] == str(run_dir / "brief.md")


def test_session_and_attachments_passed(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCODE", "ok")
    note = tmp_path / "note.md"
    note.write_text("x")
    runner.run(request(tmp_path, session="ses_prev", attachments=[note]), runner.new_run_dir("t"))
    argv = json.loads(fake.read_text())["argv"]
    assert argv[argv.index("--session") + 1] == "ses_prev"
    assert str(note) in argv


def test_failure_reported(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCODE", "error")
    run_dir = runner.new_run_dir("t")
    assert runner.run(request(tmp_path), run_dir).status == "error"
    assert "boom" in (run_dir / "live.log").read_text()


def test_stalled_when_no_event(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCODE", "silent")
    monkeypatch.setattr(runner, "STARTUP_TIMEOUT_S", 1)
    monkeypatch.setattr(runner, "STOP_GRACE_S", 2)
    assert runner.run(request(tmp_path), runner.new_run_dir("t")).status == "stalled"


def test_token_cap_stops_run(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCODE", "big")
    run_dir = runner.new_run_dir("t")
    result = runner.run(request(tmp_path, max_tokens=2000), run_dir)
    assert result.status == "budget"
    assert json.loads((run_dir / "meta.json").read_text())["status"] == "budget"


def test_key_never_written_even_if_opencode_prints_it(fake, tmp_path, monkeypatch, capsys):
    from tandem import paths
    secret = "sk-sentinel-runner-9999"
    monkeypatch.setenv("TANDEM_TEST_KEY", secret)
    monkeypatch.setenv("FAKE_OPENCODE", "leak")
    cfg = paths.config_dir() / "config.toml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text('[provider]\nbase_url = "https://gateway.example.test"\nkey_env = "TANDEM_TEST_KEY"\n')
    run_dir = runner.new_run_dir("t")
    runner.run(request(tmp_path, config=load_config(None)), run_dir)
    for path in run_dir.iterdir():
        assert secret not in path.read_text(), path.name
    assert secret not in capsys.readouterr().out
    assert "***" in (run_dir / "stderr.log").read_text()


def test_no_part_of_the_key_survives_the_cuts_of_the_live_log(fake, tmp_path, monkeypatch, capsys):
    from tandem import paths
    secret = "sk-sentinel-cut-" + "0123456789abcdef" * 3
    monkeypatch.setenv("TANDEM_TEST_KEY", secret)
    monkeypatch.setenv("FAKE_OPENCODE", "leak-cut")
    cfg = paths.config_dir() / "config.toml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text('[provider]\nbase_url = "https://gateway.example.test"\nkey_env = "TANDEM_TEST_KEY"\n')
    run_dir = runner.new_run_dir("t")
    runner.run(request(tmp_path, config=load_config(None)), run_dir)
    prefix = secret[:14]
    for path in run_dir.iterdir():
        assert prefix not in path.read_text(), path.name
    assert prefix not in capsys.readouterr().out


def test_a_key_escaped_in_the_json_is_masked_once_decoded(fake, tmp_path, monkeypatch, capsys):
    from tandem import paths
    secret = "sk-sentinel-escaped-4242"
    monkeypatch.setenv("TANDEM_TEST_KEY", secret)
    monkeypatch.setenv("FAKE_OPENCODE", "leak-escaped")
    cfg = paths.config_dir() / "config.toml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text('[provider]\nbase_url = "https://gateway.example.test"\nkey_env = "TANDEM_TEST_KEY"\n')
    run_dir = runner.new_run_dir("t")
    runner.run(request(tmp_path, config=load_config(None)), run_dir)
    for path in run_dir.iterdir():
        assert secret not in path.read_text(), path.name
    assert secret not in capsys.readouterr().out
    for line in (run_dir / "events.jsonl").read_text().splitlines():
        assert secret not in json.dumps(json.loads(line), ensure_ascii=False), "a decoded event holds the key"


def test_review_runs_with_read_only_git_env(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCODE", "ok")
    seen = {}
    real = runner.subprocess.Popen

    def spy(cmd, **kw):
        seen.update(kw.get("env") or {})  # git calls made while building the config carry no env
        return real(cmd, **kw)

    monkeypatch.setattr(runner.subprocess, "Popen", spy)
    runner.run(request(tmp_path), runner.new_run_dir("t"))
    assert seen["GIT_OPTIONAL_LOCKS"] == "0" and seen["GIT_CONFIG_VALUE_0"] == "false"


def test_codex_on_subscription_never_gets_the_api_key(tmp_path, monkeypatch):
    import dataclasses
    from tandem import config as cfg_mod
    cfg = load_config(None)
    cfg = dataclasses.replace(cfg, provider=dataclasses.replace(cfg.provider, key_env="TANDEM_T_API"),
                              codex=dataclasses.replace(cfg.codex, auth="chatgpt"))
    monkeypatch.setenv("TANDEM_T_API", "k")
    monkeypatch.setattr(cfg_mod, "ENV_FILE_NAMES", {"TANDEM_T_API"})
    assert "TANDEM_T_API" not in runner.runner_env(request(tmp_path, config=cfg, runner="codex"))
    assert "TANDEM_T_API" in runner.runner_env(request(tmp_path, config=cfg, runner="opencode"))


def test_codex_on_subscription_never_gets_a_key_exported_by_the_shell(tmp_path, monkeypatch):
    import dataclasses
    from tandem import config as cfg_mod
    cfg = load_config(None)
    cfg = dataclasses.replace(cfg, provider=dataclasses.replace(cfg.provider, key_env="TANDEM_T_API"),
                              codex=dataclasses.replace(cfg.codex, auth="chatgpt"))
    monkeypatch.setenv("TANDEM_T_API", "k")
    monkeypatch.setattr(cfg_mod, "ENV_FILE_NAMES", set())
    assert "TANDEM_T_API" not in runner.runner_env(request(tmp_path, config=cfg, runner="codex"))


def test_invalid_utf8_on_stderr_never_stops_the_drain(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCODE", "bad-stderr")
    run_dir = runner.new_run_dir("t")
    result = runner.run(request(tmp_path, timeout=10), run_dir)
    assert result.status == "ok"
    assert "broken" in (run_dir / "stderr.log").read_text()


def test_a_line_that_is_not_json_is_never_written_raw(fake, tmp_path, monkeypatch):
    """A truncated line may hold an escaped key that no filter recognises: only a fixed marker is kept."""
    secret = "sk-test-sentinel-trunc-0123456789"
    monkeypatch.setenv("FAKE_OPENCODE", "leak-truncated")
    monkeypatch.setenv("TANDEM_TEST_KEY", secret)
    from tandem import paths
    cfg = paths.config_dir() / "config.toml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text('[provider]\nbase_url = "https://gateway.example.test"\nkey_env = "TANDEM_TEST_KEY"\n')
    run_dir = runner.new_run_dir("t")
    runner.run(request(tmp_path, config=load_config(None)), run_dir)
    events = (run_dir / "events.jsonl").read_text()
    assert "\\u" not in events and secret not in events
    assert "not JSON" in events


def test_oversized_runner_output_stays_bounded(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCODE", "huge-line")
    monkeypatch.setattr(runner, "MAX_LINE", 40_000)
    monkeypatch.setattr(runner, "MAX_ANSWER", 20_000)
    run_dir = runner.new_run_dir("t")
    result = runner.run(request(tmp_path), run_dir)
    assert result.status == "ok"
    events = (run_dir / "events.jsonl").read_text()
    assert "z" * 40_001 not in events and "longer than" in events
    answer = (run_dir / "result.md").read_text()
    assert len(answer) < 25_000 and "cut" in answer
    assert "All good." in answer
    meta = json.loads((run_dir / "meta.json").read_text())
    assert meta.get("unmetered") is True  # a skipped line may have carried usage: the worst case is counted


def test_stderr_log_stays_bounded(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCODE", "bad-stderr")
    monkeypatch.setattr(runner, "MAX_STDERR", 5_000)
    run_dir = runner.new_run_dir("t")
    result = runner.run(request(tmp_path), run_dir)
    assert result.status == "ok"
    assert (run_dir / "stderr.log").stat().st_size < 7_000


@pytest.mark.parametrize("wait", [False, True])
@pytest.mark.parametrize("measured_first", [False, True])
def test_open_step_counts_worst_case(fake, tmp_path, monkeypatch, wait, measured_first):
    events = []
    if measured_first:
        events += [{"type": "step_start"}, {"type": "step_finish", "part": {"tokens": {"input": 10, "output": 0}}}]
    events += [{"type": "step_start"}, {"type": "text", "part": {"text": "partial"}}]
    monkeypatch.setenv("FAKE_OPENCODE", "scripted")
    monkeypatch.setenv("FAKE_OPENCODE_EVENTS", json.dumps(events))
    if wait:
        monkeypatch.setenv("FAKE_OPENCODE_WAIT", "1")
    run_dir = runner.new_run_dir()
    result = runner.run(request(tmp_path, timeout=1 if wait else 10, max_tokens=1000), run_dir)
    meta = json.loads((run_dir / "meta.json").read_text())
    assert result.status == ("timeout" if wait else "ok")
    assert meta["unmetered"] is True and meta["assumed_tokens"] == 1000
    assert meta["assumed_cost"] == pytest.approx(0.01)
    assert meta["tokens"]["input"] == (10 if measured_first else 0)


@pytest.mark.parametrize("payload", [None, {}, {"input": None}, {"input": -1}, {"output": 1.5},
                                    {"input": "12"}, {"input": True}, {"cache": {"read": -1}},
                                    {"input": 10, "output": -1}])
def test_invalid_opencode_usage_counts_worst_case(fake, tmp_path, monkeypatch, payload):
    events = [{"type": "step_start"}, {"type": "step_finish", "part": {"tokens": payload}},
              {"type": "text", "part": {"text": "answer"}}]
    monkeypatch.setenv("FAKE_OPENCODE", "scripted")
    monkeypatch.setenv("FAKE_OPENCODE_EVENTS", json.dumps(events))
    run_dir = runner.new_run_dir()
    runner.run(request(tmp_path, max_tokens=1000), run_dir)
    meta = json.loads((run_dir / "meta.json").read_text())
    assert meta["unmetered"] is True and meta["assumed_tokens"] == 1000
    assert sum(meta["tokens"].values()) == 0


def test_completed_zero_usage_is_measured(fake, tmp_path, monkeypatch):
    events = [{"type": "step_start"}, {"type": "step_finish", "part": {"tokens": {"input": 0, "output": 0}}},
              {"type": "text", "part": {"text": "answer"}}]
    monkeypatch.setenv("FAKE_OPENCODE", "scripted")
    monkeypatch.setenv("FAKE_OPENCODE_EVENTS", json.dumps(events))
    run_dir = runner.new_run_dir()
    runner.run(request(tmp_path, max_tokens=1000), run_dir)
    assert not json.loads((run_dir / "meta.json").read_text()).get("unmetered", False)


def test_cache_write_is_counted_in_run_and_budget(fake, tmp_path, monkeypatch):
    from tandem import budget
    events = [{"type": "step_start"}, {"type": "step_finish", "part": {"tokens": {
        "total": 180, "input": 100, "output": 20, "reasoning": 10, "cache": {"read": 20, "write": 30}}}},
        {"type": "text", "part": {"text": "answer"}}]
    monkeypatch.setenv("FAKE_OPENCODE", "scripted")
    monkeypatch.setenv("FAKE_OPENCODE_EVENTS", json.dumps(events))
    run_dir = runner.new_run_dir()
    result = runner.run(request(tmp_path, max_tokens=1000), run_dir)
    meta = json.loads((run_dir / "meta.json").read_text())
    assert meta["tokens"]["cache_write"] == 30
    assert budget.total_tokens(meta["tokens"]) == 180
    assert result.cost == pytest.approx((150 * 2 + 30 * 10) / 1_000_000)
    assert budget.spent_today()[0] == 180


def test_cache_writes_trigger_token_cap(fake, tmp_path, monkeypatch):
    events = [{"type": "step_start"}, {"type": "step_finish", "part": {"tokens": {"cache": {"write": 101}}}}]
    monkeypatch.setenv("FAKE_OPENCODE", "scripted")
    monkeypatch.setenv("FAKE_OPENCODE_EVENTS", json.dumps(events))
    assert runner.run(request(tmp_path, max_tokens=100), runner.new_run_dir()).status == "budget"


def test_invalid_step_after_measured_step_counts_both(fake, tmp_path, monkeypatch):
    from tandem import budget
    events = [{"type": "step_start"}, {"type": "step_finish", "part": {"tokens": {"input": 10, "output": 0}}},
              {"type": "step_start"}, {"type": "step_finish", "part": {"tokens": {}}},
              {"type": "text", "part": {"text": "answer"}}]
    monkeypatch.setenv("FAKE_OPENCODE", "scripted")
    monkeypatch.setenv("FAKE_OPENCODE_EVENTS", json.dumps(events))
    run_dir = runner.new_run_dir()
    runner.run(request(tmp_path, max_tokens=1000), run_dir)
    meta = json.loads((run_dir / "meta.json").read_text())
    assert meta["unmetered"] and meta["tokens"]["input"] == 10
    assert budget.spent_today() == (1010, pytest.approx(0.01002), False)


@pytest.mark.parametrize("usage", [None, {}, {"input_tokens": 10, "cached_input_tokens": 11}])
def test_invalid_codex_usage_counts_worst_case(fake, tmp_path, monkeypatch, usage):
    events = [{"type": "thread.started", "thread_id": "test"},
              {"type": "item.completed", "item": {"type": "agent_message", "text": "answer"}},
              {"type": "turn.completed", "usage": usage}]
    monkeypatch.setenv("FAKE_CODEX_MODE", "scripted")
    monkeypatch.setenv("FAKE_CODEX_EVENTS", json.dumps(events))
    run_dir = runner.new_run_dir()
    result = runner.run(request(tmp_path, runner="codex", max_tokens=1000), run_dir)
    meta = json.loads((run_dir / "meta.json").read_text())
    assert result.status == "budget" and meta["unmetered"] and meta["assumed_tokens"] == 1000


def test_an_opencode_error_before_any_step_counts_nothing(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCODE", "event-error")
    run_dir = runner.new_run_dir("t")
    result = runner.run(request(tmp_path, max_tokens=2000), run_dir)
    assert result.status == "error"
    assert not json.loads((run_dir / "meta.json").read_text()).get("unmetered")


def test_a_capped_run_stops_at_the_first_unmeasured_step(fake, tmp_path, monkeypatch):
    monkeypatch.setenv("FAKE_OPENCODE", "unmeasured-steps")
    run_dir = runner.new_run_dir("t")
    result = runner.run(request(tmp_path, max_tokens=1000), run_dir)
    meta = json.loads((run_dir / "meta.json").read_text())
    assert result.status == "budget" and meta["unmetered"] is True and meta["assumed_tokens"] == 1000
