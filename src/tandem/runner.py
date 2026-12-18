"""Run one delegation through `opencode run` and record it.

Output: a run directory with brief.md, events.jsonl, live.log, stderr.log, result.md and meta.json. Progress lines are
printed on stdout as they happen; the caller prints RUN_DIR= before and RESULT= after.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from tandem import budget, paths
from tandem.config import Config
from tandem.opencode_config import AGENTS, PROVIDER_ID, run_env
from tandem.prompts import preamble
from tandem.selection import Choice

STARTUP_TIMEOUT_S = 120  # no recognized OpenCode event in this delay: the stream never started
STOP_GRACE_S = 10
# Read-only git in review mode: no optional index refresh, no fsmonitor or hook program started by git.
REVIEW_GIT_ENV = {
    "GIT_OPTIONAL_LOCKS": "0", "GIT_CONFIG_COUNT": "2",
    "GIT_CONFIG_KEY_0": "core.fsmonitor", "GIT_CONFIG_VALUE_0": "false",
    "GIT_CONFIG_KEY_1": "core.hooksPath", "GIT_CONFIG_VALUE_1": "/dev/null",
}
EVENT_TYPES = {"step_start", "step_finish", "tool_use", "text", "error"}


class _Stalled(Exception):
    pass


class _TimedOut(Exception):
    pass


class _OverCap(Exception):
    pass


@dataclass
class RunRequest:
    mode: str
    project_dir: Path
    brief: str
    title: str
    profile: str
    choice: Choice
    config: Config
    attachments: list[Path]
    session: str | None
    timeout: int
    project_context: str = ""
    max_tokens: int | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class RunResult:
    status: str
    run_dir: Path
    session_id: str | None
    tokens: dict[str, int]
    cost: float | None
    duration_s: int


def short(value: object, limit: int = 140) -> str:
    text = " ".join(str(value).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def describe_tool(part: dict) -> str:
    state = part.get("state", {}) or {}
    data = state.get("input", {}) or {}
    target = (data.get("command") or data.get("filePath") or data.get("path") or data.get("pattern")
              or data.get("url") or data.get("name") or state.get("title") or "")
    status = state.get("status", "")
    suffix = "" if status in ("completed", "") else f" [{status}]"
    if status == "error":
        suffix = f" [error: {short(state.get('error', ''), 80)}]"
    return f"{part.get('tool', '?')}: {short(target)}{suffix}"


def new_run_dir(title: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40] or "task"
    run_dir = paths.runs_dir() / f"{stamp}-{slug}-{os.getpid()}"
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def _stop(proc: subprocess.Popen | None) -> None:
    """Stop OpenCode and every process of its group, children included."""
    if proc is None:
        return
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=STOP_GRACE_S)
        except subprocess.TimeoutExpired:
            pass


def _copy_redacted(source, target, clean) -> None:
    """Drain OpenCode's stderr continuously (an unread pipe could block it), redacted."""
    try:
        for line in source:
            target.write(clean(line))
            target.flush()
    except (OSError, ValueError):
        pass


def prompt_of(req: RunRequest) -> str:
    parts = [preamble(req.mode, req.config.report_language)]
    if req.project_context:
        parts.append("# Project context\n\n" + req.project_context)
    parts.append("# Brief from Claude\n\n" + req.brief)
    return "\n".join(parts)


def run(req: RunRequest, run_dir: Path) -> RunResult:
    prompt = prompt_of(req)
    (run_dir / "brief.md").write_text(prompt)
    opencode = shutil.which("opencode") or "opencode"
    cmd = [opencode, "run", "--agent", AGENTS[req.mode], "--model", f"{PROVIDER_ID}/{req.choice.model}",
           "--format", "json", "--dir", str(req.project_dir), "--title", f"tandem: {req.title}"]
    if req.session:
        cmd += ["--session", req.session]
    for path in req.attachments:
        cmd += ["--file", str(path)]
    # The prompt travels as an attached file: a long brief would pass the per-argument limit of the OS.
    cmd += ["--file", str(run_dir / "brief.md"), "--", "Follow the instructions in the attached brief.md."]
    env = {**os.environ, **run_env(req.config, req.choice, req.mode)}
    if req.mode == "review":
        env.update(REVIEW_GIT_ENV)
    secret = req.config.api_key()

    def clean(text: str) -> str:
        """Nothing written or printed by tandem may contain the provider key, whatever OpenCode outputs."""
        return text.replace(secret, "***") if secret else text

    meta: dict = {
        "mode": req.mode, "profile": req.profile, "model": req.choice.model, "effort": req.choice.effort,
        "rule": req.choice.rule, "notes": list(req.choice.notes), "dir": str(req.project_dir), "title": req.title,
        "attachments": [str(p) for p in req.attachments], "started_at": run_dir.name[:15],
        "price_input": req.choice.info.input_price, "price_output": req.choice.info.output_price,
        "max_tokens": req.max_tokens,
    }
    tokens = {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0}
    texts: list[str] = []
    session_id = req.session
    status = "error"
    started = time.monotonic()
    proc: subprocess.Popen | None = None
    seen_event = False
    live = events = stderr_log = None

    def log(line: str) -> None:
        stamped = clean(f"[{datetime.now().strftime('%H:%M:%S')}] {line}")
        if live is not None and not live.closed:
            live.write(stamped + "\n")
        print(stamped, flush=True)

    def on_alarm(*_: object) -> None:
        raise _TimedOut if seen_event else _Stalled

    def on_term(*_: object) -> None:
        raise KeyboardInterrupt

    previous_alarm = signal.signal(signal.SIGALRM, on_alarm)
    previous_term = signal.signal(signal.SIGTERM, on_term)
    try:
        live = (run_dir / "live.log").open("w", buffering=1)
        events = (run_dir / "events.jsonl").open("w", buffering=1)
        stderr_log = (run_dir / "stderr.log").open("w")
        signal.alarm(max(1, min(STARTUP_TIMEOUT_S, req.timeout)))
        log(f"delegate starting ({req.choice.model}, effort {req.choice.effort}, profile {req.profile}, mode {req.mode}): {req.title}")
        for note in [*req.choice.notes, *req.warnings]:
            log(f"note: {note}")
        for path in req.attachments:
            log(f"attached: {path}")
        # stdin closed: `opencode run` also reads piped stdin.
        proc = subprocess.Popen(cmd, cwd=req.project_dir, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, start_new_session=True)
        drain = threading.Thread(target=_copy_redacted, args=(proc.stderr, stderr_log, clean), daemon=True)
        drain.start()
        status = "ok"
        assert proc.stdout is not None
        for raw in proc.stdout:
            raw = raw.strip()
            if not raw:
                continue
            events.write(clean(raw) + "\n")
            try:
                event = json.loads(raw)
            except json.JSONDecodeError:
                continue
            kind = event.get("type") if isinstance(event, dict) else None
            if kind not in EVENT_TYPES:
                continue
            if not seen_event:
                seen_event = True  # the stream started: from the startup watchdog to the overall timeout
                signal.alarm(max(1, req.timeout - round(time.monotonic() - started)))
            session_id = event.get("sessionID") or session_id
            part = event.get("part", {}) or {}
            if kind == "tool_use":
                log(describe_tool(part))
            elif kind == "text" and part.get("text"):
                texts.append(clean(part["text"]))
                log("answer: " + short(part["text"], 100))
            elif kind == "step_finish":
                step = part.get("tokens", {}) or {}
                tokens["input"] += int(step.get("input", 0) or 0)
                tokens["output"] += int(step.get("output", 0) or 0)
                tokens["reasoning"] += int(step.get("reasoning", 0) or 0)
                tokens["cache_read"] += int((step.get("cache", {}) or {}).get("read", 0) or 0)
                if req.max_tokens is not None and budget.total_tokens(tokens) > req.max_tokens:
                    raise _OverCap
            elif kind == "error":
                log("OpenCode error: " + short(event.get("error", event), 200))
                status = "error"
        proc.wait()
        drain.join(timeout=5)
        if proc.returncode != 0 and status == "ok":
            status = "error"
            stderr_log.flush()
            log(f"OpenCode failed (code {proc.returncode}): {short((run_dir / 'stderr.log').read_text(), 300)}")
        if status == "ok" and not texts:
            status = "error"
            log("OpenCode returned no answer (see stderr.log)")
    except _Stalled:
        status = "stalled"
        log(f"STOPPED: no answer from the provider in {STARTUP_TIMEOUT_S}s (transient hang, run again)")
    except _TimedOut:
        status = "timeout"
        log(f"STOPPED: timeout of {req.timeout}s reached")
    except _OverCap:
        status = "budget"
        log(f"STOPPED: {budget.total_tokens(tokens)} tokens used, above max_tokens {req.max_tokens} (partial report kept)")
    except KeyboardInterrupt:
        status = "interrupted"
        log("STOPPED: interrupted")
    except Exception as exc:  # noqa: BLE001 - every failure must still leave a readable run
        status = "error"
        log(f"STOPPED: unexpected error ({type(exc).__name__}: {short(exc, 200)})")
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous_alarm)
        signal.signal(signal.SIGTERM, previous_term)
        _stop(proc)
        duration = round(time.monotonic() - started)
        cost = budget.estimate_cost(tokens, req.choice.info)
        try:
            (run_dir / "result.md").write_text("\n\n".join(texts).strip() + "\n")
            meta.update({"status": status, "session_id": session_id, "duration_s": duration, "tokens": tokens,
                         "cost": cost})
            (run_dir / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))
        except OSError as exc:
            status = "error"
            log(f"cannot write the report: {exc}")
        cost_text = "unknown" if cost is None else f"{cost:.4f}"
        log(f"delegate finished: {status}, {duration}s, tokens in {tokens['input']} (+{tokens['cache_read']} cached), "
            f"out {tokens['output']} (+{tokens['reasoning']} reasoning), estimated cost {cost_text}")
        log(f"OpenCode session: {session_id}")
        for handle in (live, events, stderr_log):
            if handle is not None and not handle.closed:
                handle.close()
    return RunResult(status, run_dir, session_id, tokens, cost, duration)
