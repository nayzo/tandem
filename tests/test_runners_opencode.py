import pytest
from pathlib import Path

from tandem import runner
from tandem.catalog import ModelInfo
from tandem.config import load_config
from tandem.runners import get
from tandem.runners.base import Action, Started, StepFinished, Text, Tokens
from tandem.selection import Choice

PRO = ModelInfo("vendor-6.2-pro", "pro", (6, 2), 2.0, 10.0, True, 900000)
OC = get("opencode")


def request(tmp_path, **kw):
    values = dict(mode="review", project_dir=tmp_path, brief="b", title="T", profile="review",
                  choice=Choice(PRO.id, "high", "selector", PRO), config=load_config(None), attachments=[],
                  session=None, timeout=60)
    values.update(kw)
    return runner.RunRequest(**values)


def test_name():
    assert OC.name == "OpenCode"


def test_step_finish_gives_tokens():
    event = {"type": "step_finish", "part": {"tokens": {"input": 10, "output": 2, "reasoning": 1, "cache": {"read": 5}}}}
    assert OC.parse(event) == [StepFinished(), Tokens(10, 2, 1, 5)]


def test_tool_use_gives_action():
    part = {"tool": "read", "state": {"status": "completed", "input": {"filePath": "/repo/a.py"}}}
    assert OC.parse({"type": "tool_use", "part": part}) == [Action(runner.describe_tool(part))]


def test_text_gives_text_and_session():
    updates = OC.parse({"type": "text", "sessionID": "ses_1", "part": {"text": "hi"}})
    assert updates == [Started("ses_1"), Text("hi")]


def test_unknown_event_is_ignored():
    assert OC.parse({"type": "something"}) is None


def test_command_unchanged(tmp_path):
    run_dir = tmp_path / "run"
    req = request(tmp_path, attachments=[Path("/x/a.md")], session="ses_9")
    cmd = OC.command(req, run_dir)
    assert cmd[1:] == ["run", "--agent", "tandem-review", "--model", "tandem/vendor-6.2-pro", "--format", "json",
                       "--dir", str(tmp_path), "--title", "tandem: T", "--session", "ses_9", "--file", "/x/a.md",
                       "--file", str(run_dir / "brief.md"), "--", "Follow the instructions in the attached brief.md."]
    assert OC.stdin(req, run_dir) is None
    assert OC.env(req, run_dir)["OPENCODE_DISABLE_PROJECT_CONFIG"] == "1"


@pytest.mark.parametrize("tokens", [{"total": 1000, "input": 1}, {"output": 5}, {"input": 3, "cache": {"read": 1}}])
def test_partial_step_usage_is_not_a_measurement(tokens):
    from tandem.runners.base import Tokens as T
    updates = OC.parse({"type": "step_finish", "sessionID": "s", "part": {"tokens": tokens}})
    assert not any(isinstance(update, T) for update in updates)
