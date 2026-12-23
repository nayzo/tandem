import json
from pathlib import Path

import pytest

from tandem import runner
from tandem.catalog import ModelInfo
from tandem.config import load_config, user_config_file
from tandem.runners import get
from tandem.runners.base import Action, Failure, Started, Text, Tokens
from tandem.selection import Choice

PRO = ModelInfo("vendor-6.2-pro", "pro", (6, 2), 2.0, 10.0, True, 900000)
CX = get("codex")
SENTINEL = "sk-sentinel-codex-0000"


def config(text=""):
    path = user_config_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('[provider]\npreset = "litellm"\nbase_url = "https://gateway.example.test"\nkey_env = "TANDEM_TEST_KEY"\n'
                    + text)
    return load_config(None)


def request(tmp_path, cfg=None, **kw):
    values = dict(mode="review", project_dir=tmp_path, brief="Check a.py", title="T", profile="review",
                  choice=Choice(PRO.id, "high", "selector", PRO), config=cfg or config(), attachments=[],
                  session=None, timeout=60, runner="codex")
    values.update(kw)
    return runner.RunRequest(**values)


def flag_values(cmd, flag):
    return [cmd[i + 1] for i, item in enumerate(cmd) if item == flag]


def test_review_uses_read_only_sandbox(tmp_path):
    cmd = CX.command(request(tmp_path), tmp_path)
    assert cmd[1] == "exec" and cmd[-1] == "-"
    assert flag_values(cmd, "--sandbox") == ["read-only"]
    for flag in ("--json", "--ignore-user-config", "--ignore-rules", "--skip-git-repo-check"):
        assert flag in cmd
    assert flag_values(cmd, "--cd") == [str(tmp_path)] and flag_values(cmd, "--model") == [PRO.id]
    overrides = flag_values(cmd, "-c")
    for value in ('approval_policy="never"', 'web_search="disabled"', "sandbox_workspace_write.network_access=false",
                  'model_reasoning_effort="high"'):
        assert value in overrides


def test_work_uses_workspace_write(tmp_path):
    assert flag_values(CX.command(request(tmp_path, mode="work"), tmp_path), "--sandbox") == ["workspace-write"]


def test_effort_none_omits_reasoning_override(tmp_path):
    req = request(tmp_path, choice=Choice(PRO.id, "none", "selector", PRO))
    assert not any(v.startswith("model_reasoning_effort") for v in flag_values(CX.command(req, tmp_path), "-c"))


def test_api_auth_sets_provider_overrides_without_key(tmp_path, monkeypatch):
    monkeypatch.setenv("TANDEM_TEST_KEY", SENTINEL)
    req = request(tmp_path)
    cmd = CX.command(req, tmp_path)
    overrides = flag_values(cmd, "-c")
    assert 'model_provider="tandem"' in overrides
    assert 'model_providers.tandem.base_url="https://gateway.example.test/v1"' in overrides
    assert 'model_providers.tandem.env_key="TANDEM_TEST_KEY"' in overrides
    assert not any(SENTINEL in part for part in cmd)
    assert SENTINEL not in json.dumps(CX.env(req, tmp_path))


def test_chatgpt_auth_has_no_provider_overrides(tmp_path):
    cfg = config('[runners.codex]\nauth = "chatgpt"\n')
    overrides = flag_values(CX.command(request(tmp_path, cfg=cfg), tmp_path), "-c")
    assert not any(v.startswith("model_provider") for v in overrides)


def test_resume_inserts_session(tmp_path):
    cmd = CX.command(request(tmp_path, session="th_1"), tmp_path)
    # exec options go before the subcommand: `codex exec resume` refuses --cd and --sandbox after it
    assert cmd[1] == "exec" and cmd[-3:] == ["resume", "th_1", "-"]
    assert cmd.index("--sandbox") < cmd.index("resume")


def test_stdin_has_brief_and_lists_attachments(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "brief.md").write_text("THE BRIEF")
    text = CX.stdin(request(tmp_path, attachments=[Path("/x/notes.md")]), run_dir)
    assert text.startswith("THE BRIEF") and "/x/notes.md" in text


def test_parse_thread_started():
    assert CX.parse({"type": "thread.started", "thread_id": "th_1"}) == [Started("th_1")]


def test_parse_usage_tokens():
    event = {"type": "turn.completed", "usage": {"input_tokens": 1050, "cached_input_tokens": 50, "output_tokens": 200}}
    assert CX.parse(event) == [Tokens(1000, 200, 0, 50)]


@pytest.mark.parametrize("usage", [None, {}, {"input_tokens": None}, {"input_tokens": -1},
                                    {"output_tokens": 0.5}, {"input_tokens": 10, "cached_input_tokens": 11},
                                    {"cached_input_tokens": 3}, {"input_tokens": 500}, {"output_tokens": 5}])
def test_invalid_usage_is_not_reported_as_tokens(usage):
    updates = CX.parse({"type": "turn.completed", "usage": usage})
    assert not any(isinstance(update, Tokens) for update in updates)


def test_zero_usage_is_a_measurement():
    assert CX.parse({"type": "turn.completed", "usage": {"input_tokens": 0, "output_tokens": 0}}) == [Tokens(0, 0, 0, 0)]


def test_parse_agent_message():
    assert CX.parse({"type": "item.completed", "item": {"type": "agent_message", "text": "hi"}}) == [Text("hi")]


def test_parse_command_action():
    item = {"type": "command_execution", "command": "git diff", "exit_code": 1}
    assert CX.parse({"type": "item.completed", "item": item}) == [Action("shell: git diff [exit 1]")]


def test_parse_unknown_is_none_and_reasoning_is_empty():
    assert CX.parse({"type": "mystery"}) is None
    assert CX.parse({"type": "item.completed", "item": {"type": "reasoning", "text": "..."}}) == []


def test_turn_failed_is_a_failure():
    [failure] = CX.parse({"type": "turn.failed", "error": {"message": "unexpected status 404: /v1/responses"}})
    assert isinstance(failure, Failure) and "404" in failure.message


def test_subagents_disabled(tmp_path):
    assert "--no-subagents" in CX.command(request(tmp_path), tmp_path)


def test_resume_keeps_the_thread_subagent_choice(tmp_path):
    # Codex refuses --no-subagents on resume: the thread keeps the choice made at its start
    assert "--no-subagents" not in CX.command(request(tmp_path, session="th_1"), tmp_path)


def test_command_denied_by_sandbox_is_visible():
    item = {"type": "command_execution", "command": "git status", "exit_code": 1,
            "aggregated_output": "Command denied by sandbox"}
    assert CX.parse({"type": "item.completed", "item": item}) == [Action("shell: git status [denied by the sandbox]")]


def test_binary_is_absolute(tmp_path, monkeypatch):
    tool = tmp_path / "bin" / "codex"
    tool.parent.mkdir()
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    monkeypatch.chdir(tmp_path)
    cfg = config('[runners.codex]\nbinary = "./bin/codex"\n')
    assert CX.binary(cfg) == str(tool)


def test_work_confines_temp_files_to_the_run(tmp_path):
    run_dir = tmp_path / "run"
    req = request(tmp_path, mode="work")
    cmd = CX.command(req, run_dir)
    overrides = flag_values(cmd, "-c")
    assert "sandbox_workspace_write.exclude_slash_tmp=true" in overrides
    assert "sandbox_workspace_write.exclude_tmpdir_env_var=true" in overrides
    assert flag_values(cmd, "--add-dir") == [str(run_dir / "tmp")]
    assert CX.env(req, run_dir)["TMPDIR"] == str(run_dir / "tmp")


def test_chatgpt_auth_forces_chatgpt_login(tmp_path):
    cfg = config('[runners.codex]\nauth = "chatgpt"\n')
    assert 'forced_login_method="chatgpt"' in flag_values(CX.command(request(tmp_path, cfg=cfg), tmp_path), "-c")


def test_no_wire_api_any_more(tmp_path):
    assert not any("wire_api" in v for v in flag_values(CX.command(request(tmp_path), tmp_path), "-c"))


def test_transient_error_is_not_a_failure():
    assert CX.parse({"type": "error", "message": "stream disconnected, retrying"}) == [
        Action("warning: stream disconnected, retrying")]
