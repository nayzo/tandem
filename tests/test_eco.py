import io
import json
import time

from tandem import cli, eco, hooks, paths
from tandem.config import EcoSettings

S = EcoSettings()


def rate(five=None, five_reset=None, week=None, week_reset=None, age=0):
    data = {}
    if five is not None:
        data["five_hour"] = {"used_percentage": five, "resets_at": five_reset}
    if week is not None:
        data["seven_day"] = {"used_percentage": week, "resets_at": week_reset}
    eco.record_rate(data)
    if age:
        path = paths.state_dir() / "claude-rate.json"
        stored = json.loads(path.read_text())
        stored["at"] -= age
        path.write_text(json.dumps(stored))


def test_forced_expires():
    eco.force(1)
    assert eco.state(S).source == "forced"
    (paths.state_dir() / "eco-until").write_text(str(time.time() - 1))
    assert eco.state(S).source == "off"


def test_suspended_until_five_hour_reset():
    reset = time.time() + 3 * 3600
    rate(five=90, five_reset=reset)
    assert eco.state(S).active
    assert abs(eco.suspend(S) - reset) < 1
    state = eco.state(S)
    assert (state.active, state.source) == (False, "suspended")


def test_auto_from_five_hour():
    rate(five=80, five_reset=time.time() + 2 * 3600)
    state = eco.state(S)
    assert state.active and state.source == "auto" and "5-hour" in state.why


def test_five_hour_ignored_near_reset_but_weekly_applies():
    rate(five=95, five_reset=time.time() + 10 * 60)
    assert not eco.state(S).active
    rate(five=95, five_reset=time.time() + 10 * 60, week=90, week_reset=time.time() + 86400)
    assert "weekly" in eco.state(S).why


def test_stale_rate_ignored():
    rate(five=99, five_reset=time.time() + 4 * 3600, age=7 * 3600)
    assert not eco.state(S).active


def test_eco_command_cycle(capsys):
    assert cli.main(["eco", "on", "2"]) == 0
    assert "forced" in capsys.readouterr().out
    assert cli.main(["eco", "auto"]) == 0
    assert eco.state(S).source == "off"


def test_prompt_submit_silent_when_off(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    hooks.prompt_submit()
    assert capsys.readouterr().out == ""
    eco.force(1)
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    hooks.prompt_submit()
    assert "ECONOMY MODE ON" in capsys.readouterr().out


def test_statusline_wraps_user_line_and_records_rate(monkeypatch, capsys):
    payload = {"rate_limits": {"five_hour": {"used_percentage": 42, "resets_at": time.time() + 3600}}}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    hooks.statusline(["--wrap", "echo my own line"])
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "my own line"
    assert "5h" in out[1] and "⇄ idle" in out[1]
    assert (paths.state_dir() / "claude-rate.json").is_file()


def _past_run(cost, tokens=1000, billing="api"):
    from datetime import datetime
    run = paths.runs_dir() / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}-t-{len(list(paths.runs_dir().glob('*'))) if paths.runs_dir().exists() else 0}"
    run.mkdir(parents=True)
    (run / "meta.json").write_text(json.dumps({"cost": cost, "tokens": {"input": tokens}, "billing": billing}))


def _config(text):
    path = paths.config_dir() / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _plain(text):
    import re
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def test_statusline_shows_cost_today(monkeypatch):
    monkeypatch.setattr(hooks, "provider_reachable", lambda url: None)
    _past_run(0.25)
    _past_run(0.17)
    assert "$0.42 today" in _plain(hooks.statusline_text({}))


def test_statusline_cost_against_budget_turns_yellow_then_red(monkeypatch):
    monkeypatch.setattr(hooks, "provider_reachable", lambda url: None)
    _config("[budget]\ndaily = 0.50\n")
    _past_run(0.42)
    text = hooks.statusline_text({})
    assert "$0.42/0.50 today" in _plain(text) and hooks.YELLOW + "$0.42" in text
    _past_run(0.10)
    assert hooks.RED + "$0.52" in hooks.statusline_text({})


def test_statusline_token_budget(monkeypatch):
    monkeypatch.setattr(hooks, "provider_reachable", lambda url: None)
    _config("[budget]\ndaily_tokens = 10000\n")
    _past_run(None, tokens=9500, billing="subscription")
    assert "9.5k/10k tok" in _plain(hooks.statusline_text({}))


def test_statusline_no_cost_part_without_runs(monkeypatch):
    monkeypatch.setattr(hooks, "provider_reachable", lambda url: None)
    assert "today" in _plain(hooks.statusline_text({})) and "$" not in _plain(hooks.statusline_text({}))


def _strip(text):
    import re
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def test_running_delegations_show_model_and_effort(monkeypatch):
    from tandem import budget
    import os
    monkeypatch.setattr(budget, "_alive", lambda pid: True)
    assert hooks.running_text([]) == "idle"
    one = {"pid": 1, "model": "gpt-5.2-pro", "effort": "xhigh", "runner": "opencode", "started": 100}
    assert _strip(hooks.running_text([one])) == "gpt-5.2-pro·xhigh (1)"
    two = {"pid": 2, "model": "gpt-5.2", "effort": "high", "runner": "opencode", "started": 50}
    assert _strip(hooks.running_text([one, two])) == "gpt-5.2·high (2)"  # the longest-running first, then how many run in all
    codex = {"pid": 3, "model": "?", "effort": "high", "runner": "codex", "started": 10}
    assert _strip(hooks.running_text([codex])) == "codex·high (1)"
    old = {"pid": 4, "model": "openrouter/anthropic/some-model", "started": 5}  # reservations of older versions
    assert _strip(hooks.running_text([old])) == "some-model (1)"


def test_slow_efforts_are_highlighted():
    entry = {"pid": 1, "model": "gpt-5.2-pro", "effort": "max", "started": 1}
    assert hooks.YELLOW in hooks.running_text([entry])
    assert hooks.YELLOW not in hooks.running_text([{**entry, "effort": "high"}])
