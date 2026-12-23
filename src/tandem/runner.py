"""Run one delegation through a runner adapter (OpenCode or Codex) and record it.

Output: a run directory with brief.md, events.jsonl, live.log, stderr.log, result.md and meta.json. Progress lines are
printed on stdout as they happen; the caller prints RUN_DIR= before and RESULT= after.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from tandem import budget, paths
from tandem import config as config_module
from tandem.config import Config
from tandem.prompts import preamble
from tandem.runners import get as get_adapter
from tandem.runners.base import Action, Failure, Started, StepFinished, StepStarted, Text, Tokens, Unmeasured
from tandem.selection import Choice

STARTUP_TIMEOUT_S = 120  # no recognized event in this delay: the stream never started
STOP_GRACE_S = 10
GUARD = Path(__file__).with_name("guard.py")
# Bounds on what the runner sends back: memory, disk and the report stay bounded whatever it prints.
MAX_LINE = 16_000_000  # characters in one event line; a longer line is skipped, never held whole
MAX_ANSWER = 1_000_000  # characters of answer kept for result.md (the most recent text wins)
MAX_EVENTS = 200_000_000  # characters written to events.jsonl
MAX_STDERR = 10_000_000  # characters written to stderr.log; the pipe keeps draining past it
# Read-only git in review mode: no optional index refresh, no fsmonitor or hook program started by git.
REVIEW_GIT_ENV = {
    "GIT_OPTIONAL_LOCKS": "0", "GIT_CONFIG_COUNT": "2",
    "GIT_CONFIG_KEY_0": "core.fsmonitor", "GIT_CONFIG_VALUE_0": "false",
    "GIT_CONFIG_KEY_1": "core.hooksPath", "GIT_CONFIG_VALUE_1": "/dev/null",
}

class _Stalled(Exception):
    pass


class _TimedOut(Exception):
    pass


class _Unmetered(Exception):
    """A capped run reported a step without usage: max_tokens can no longer be enforced."""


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
    runner: str = "opencode"
    account: str | None = None  # the identity checked before the run; recomputed when absent
    repo_dir: Path | None = None  # a review of a ref: the repository, while project_dir is its temporary snapshot
    ref: str | None = None
    commit: str | None = None
    branch: str | None = None  # a work worktree tandem created on this new branch


@dataclass
class RunResult:
    status: str
    run_dir: Path
    session_id: str | None
    tokens: dict[str, int]
    cost: float | None
    duration_s: int
    recorded: bool = False  # meta.json written: the spend is counted from it, the reservation can go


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


def new_run_dir(title: str = "") -> Path:
    """A private directory named by time and process only: a title may carry anything, the name never does."""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    paths.runs_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    run_dir = paths.runs_dir() / f"{stamp}-{os.getpid()}-{secrets.token_hex(3)}"
    run_dir.mkdir(mode=0o700)
    return run_dir


def runner_env(req: RunRequest) -> dict[str, str]:
    """The environment minus what tandem loaded from its .env, except the provider key the runner needs. A Codex run
    on a ChatGPT subscription never gets the provider key, even one exported by the shell."""
    subscription = req.runner == "codex" and req.config.codex.auth == "chatgpt"
    key = req.config.provider.key_env
    keep = None if subscription else key
    drop = config_module.ENV_FILE_NAMES | ({key} if subscription and key else set())
    return {name: value for name, value in os.environ.items() if name not in drop or name == keep}


def _stop(proc: subprocess.Popen | None) -> None:
    """Stop the runner and every process of its group, children included."""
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
    """Drain the runner's stderr continuously (an unread pipe could block it), redacted. A failing log file never stops
    the drain: the line is dropped, the pipe keeps emptying."""
    written = 0
    try:
        while line := source.readline(65536):  # pieces: one endless line is never held whole
            if written > MAX_STDERR:
                continue
            try:
                # Redacted before the cap cuts anything: the limit applies to what is already clean.
                text = clean(line)
                written += len(text)
                target.write(text if written <= MAX_STDERR else f"\n[tandem: stderr over {MAX_STDERR} characters, rest not recorded]\n")
                target.flush()
            except (OSError, ValueError):
                pass
    except (OSError, ValueError):
        pass


def account_identity(config: Config, subscription: bool) -> str:
    """A short, non-reversible fingerprint of the account a session lives in: a resume must stay in it."""
    if subscription:
        auth = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser() / "auth.json"
        try:
            account = str(json.loads(auth.read_text()).get("tokens", {}).get("account_id") or "")
        except (OSError, ValueError, AttributeError):
            account = ""
        return "chatgpt:" + (hashlib.sha256(account.encode()).hexdigest()[:8] if account else "unknown")
    key = config.api_key() or ""
    return "key:" + (hashlib.sha256(key.encode()).hexdigest()[:12] if key else "none")


def provider_identity(config: Config, choice: Choice) -> str:
    """Where a session's history lives: a resume must go back to the same place."""
    return "chatgpt-subscription" if choice.rule == "subscription" else config.provider.base_url


def _feed(pipe, text: str) -> None:
    """Write the prompt to the runner's stdin from a thread, so a full stdout pipe cannot block both sides."""
    try:
        pipe.write(text)
        pipe.close()
    except (OSError, ValueError):
        pass


def _cleaned(value: object, clean) -> object:
    if isinstance(value, str):
        return clean(value)
    if isinstance(value, dict):
        return {_cleaned(key, clean): _cleaned(item, clean) for key, item in value.items()}
    if isinstance(value, list):
        return [_cleaned(item, clean) for item in value]
    return value


def prompt_of(req: RunRequest) -> str:
    parts = [preamble(req.mode, req.config.report_language)]
    if req.project_context:
        parts.append("# Project context\n\n" + req.project_context)
    parts.append("# Brief from Claude\n\n" + req.brief)
    return "\n".join(parts)


def run(req: RunRequest, run_dir: Path) -> RunResult:
    secret = req.config.api_key()

    def clean(text: str) -> str:
        """Nothing written or printed by tandem may contain the provider key: brief, title, runner output alike."""
        return text.replace(secret, "***") if secret else text

    req.title = clean(req.title)
    (run_dir / "brief.md").write_text(clean(prompt_of(req)))
    adapter = get_adapter(req.runner)
    cmd = adapter.command(req, run_dir)
    if sys.executable:  # stops the runner's whole group if tandem dies without its own cleanup
        cmd = [sys.executable, "-I", str(GUARD), str(os.getpid()), "--", *cmd]
    stdin_text = adapter.stdin(req, run_dir)
    env = {**runner_env(req), **adapter.env(req, run_dir)}
    if req.mode == "review":
        env.update(REVIEW_GIT_ENV)

    meta: dict = {
        "mode": req.mode, "runner": req.runner, "profile": req.profile, "model": req.choice.model, "effort": req.choice.effort,
        "rule": req.choice.rule, "notes": list(req.choice.notes), "dir": str(req.repo_dir or req.project_dir), "title": req.title,
        "attachments": [str(p) for p in req.attachments], "started_at": run_dir.name[:15],
        "price_input": req.choice.info.input_price, "price_output": req.choice.info.output_price,
        "max_tokens": req.max_tokens,
        "billing": "subscription" if req.choice.rule == "subscription" else "api",
        "provider": provider_identity(req.config, req.choice),
        "account": req.account or account_identity(req.config, req.choice.rule == "subscription"),
    }
    if req.branch is not None:
        meta["branch"] = req.branch
    if req.ref is not None:
        meta.update({"ref": req.ref, "commit": req.commit, "worktree": str(req.project_dir)})
    metered = False
    unmeasured = False
    open_steps = 0
    recorded = False
    tokens = {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cache_write": 0}
    texts: list[str] = []
    answer_cut = False
    skipped_line = False
    events_written = 0
    session_id = req.session
    status = "error"
    started = time.monotonic()
    proc: subprocess.Popen | None = None
    seen_event = False
    live = events = stderr_log = None

    def log(line: str) -> None:
        # Never raises: a full disk or a closed stdout must not stop the run from finishing and returning its record.
        stamped = clean(f"[{datetime.now().strftime('%H:%M:%S')}] {line}")
        try:
            if live is not None and not live.closed:
                live.write(stamped + "\n")
        except (OSError, ValueError):
            pass
        try:
            print(stamped, flush=True)
        except (OSError, ValueError):
            pass

    def record(event_line: str) -> None:
        nonlocal events_written
        if events_written > MAX_EVENTS:
            return
        events_written += len(event_line)
        if events_written > MAX_EVENTS:
            event_line = json.dumps({"tandem": f"events.jsonl reached {MAX_EVENTS} characters: later events not recorded"})
        events.write(event_line + "\n")

    def keep_answer(text: str) -> None:
        # Cut after redaction: a key cut in half would no longer match the filter.
        nonlocal answer_cut
        if len(text) > MAX_ANSWER:
            text, answer_cut = text[:MAX_ANSWER], True
        texts.append(text)
        while len(texts) > 1 and sum(map(len, texts)) > MAX_ANSWER:
            texts.pop(0)
            answer_cut = True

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
        proc = subprocess.Popen(cmd, cwd=req.project_dir, env=env,
                                stdin=subprocess.DEVNULL if stdin_text is None else subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                                errors="replace", start_new_session=True)
        drain = threading.Thread(target=_copy_redacted, args=(proc.stderr, stderr_log, clean), daemon=True)
        drain.start()
        if stdin_text is not None:
            threading.Thread(target=_feed, args=(proc.stdin, stdin_text), daemon=True).start()
        status = "ok"
        assert proc.stdout is not None
        while True:
            raw = proc.stdout.readline(MAX_LINE + 1)
            if not raw:
                break
            if len(raw) > MAX_LINE and not raw.endswith("\n"):
                skipped_line = True
                while (rest := proc.stdout.readline(MAX_LINE)) and not rest.endswith("\n"):
                    pass  # the rest of the line is read and dropped, a piece at a time
                record(json.dumps({"tandem": f"line from the runner longer than {MAX_LINE} characters, not recorded"}))
                continue
            # Redacted before anything shortens it: a key cut in half no longer matches and its start would leak.
            raw = clean(raw.strip())
            if not raw:
                continue
            try:
                # Decoded and cleaned before it is written: a key written with JSON escapes only appears once decoded.
                event = _cleaned(json.loads(raw), clean)
            except json.JSONDecodeError:
                # Never written raw: a cut line may hold an escaped key that no filter recognises.
                record(json.dumps({"tandem": "line from the runner that is not JSON, not recorded", "length": len(raw)}))
                continue
            record(json.dumps(event, ensure_ascii=False))
            updates = adapter.parse(event) if isinstance(event, dict) else None
            if updates is None:
                continue
            if not seen_event:
                seen_event = True  # the stream started: from the startup watchdog to the overall timeout
                signal.alarm(max(1, req.timeout - round(time.monotonic() - started)))
            for update in updates:
                if isinstance(update, Started):
                    session_id = update.session_id
                elif isinstance(update, Action):
                    log(update.line)
                elif isinstance(update, Text) and update.text:
                    keep_answer(clean(update.text))
                    log("answer: " + short(update.text, 100))
                elif isinstance(update, StepStarted):
                    open_steps += 1
                elif isinstance(update, StepFinished):
                    open_steps = max(0, open_steps - 1)
                elif isinstance(update, Unmeasured):
                    unmeasured = True
                    if req.max_tokens is not None:
                        raise _Unmetered
                elif isinstance(update, Tokens):
                    metered = True
                    tokens["input"] += update.input
                    tokens["output"] += update.output
                    tokens["reasoning"] += update.reasoning
                    tokens["cache_read"] += update.cache_read
                    tokens["cache_write"] += update.cache_write
                    if req.max_tokens is not None and budget.total_tokens(tokens) > req.max_tokens:
                        raise _OverCap
                elif isinstance(update, Failure):
                    log(update.message)
                    status = "error"
        proc.wait()
        drain.join(timeout=5)
        if proc.returncode != 0 and status == "ok":
            status = "error"
            stderr_log.flush()
            log(f"{adapter.name} failed (code {proc.returncode}): {short((run_dir / 'stderr.log').read_text(), 300)}")
        if status == "ok" and not texts:
            status = "error"
            log(f"{adapter.name} returned no answer (see stderr.log)")
    except _Stalled:
        status = "stalled"
        log(f"STOPPED: no answer from the provider in {STARTUP_TIMEOUT_S}s (transient hang, run again)")
    except _TimedOut:
        status = "timeout"
        log(f"STOPPED: timeout of {req.timeout}s reached")
    except _Unmetered:
        status = "budget"
        log(f"STOPPED: the runner reported a step without usage, max_tokens {req.max_tokens} cannot be enforced "
            "(partial report kept)")
    except _OverCap:
        status = "budget"
        log(f"STOPPED: {budget.total_tokens(tokens)} tokens used, above max_tokens {req.max_tokens} (partial report kept)")
    except KeyboardInterrupt:
        status = "interrupted"
        log("STOPPED: interrupted")
    except Exception as exc:  # noqa: BLE001 - every failure must still leave a readable run
        status = "error"
        log(f"STOPPED: unexpected error ({type(exc).__name__}: {short(clean(str(exc)), 200)})")
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous_alarm)
        signal.signal(signal.SIGTERM, previous_term)
        _stop(proc)
        duration = round(time.monotonic() - started)
        cost = budget.estimate_cost(tokens, req.choice.info)
        try:
            cut_note = f"[tandem: answer over {MAX_ANSWER} characters, part of it was cut]\n\n" if answer_cut else ""
            (run_dir / "result.md").write_text(cut_note + "\n\n".join(texts).strip() + "\n")
            meta.update({"status": status, "session_id": session_id, "duration_s": duration, "tokens": tokens,
                         "cost": cost})
            if skipped_line:
                # A skipped line may have carried usage: the measured total can be short, count the worst case.
                meta["unmetered"] = True
                meta["assumed_tokens"] = req.max_tokens
                meta["assumed_cost"] = budget.worst_case_cost(req.max_tokens, req.choice.info)
                log("a runner line was too long to read: the profile's max_tokens is counted for today")
            elif unmeasured or open_steps or (adapter.usage_at_end and seen_event and not metered):
                # A missing measurement can follow valid steps: preserve those and count the worst case too.
                meta["unmetered"] = True
                meta["assumed_tokens"] = req.max_tokens
                meta["assumed_cost"] = budget.worst_case_cost(req.max_tokens, req.choice.info)
                log("usage not reported by the runner: the profile's max_tokens is counted for today")
            (run_dir / "meta.json").write_text(clean(json.dumps(meta, indent=2, ensure_ascii=False)))
            recorded = True
        except OSError as exc:
            status = "error"
            log(f"cannot write the report: {exc}")
        cost_text = "unknown" if cost is None else f"{cost:.4f}"
        log(f"delegate finished: {status}, {duration}s, tokens in {tokens['input']} (+{tokens['cache_read']} cache read, "
            f"+{tokens['cache_write']} cache write), "
            f"out {tokens['output']} (+{tokens['reasoning']} reasoning), estimated cost {cost_text}")
        log(f"{adapter.name} session: {session_id}")
        for handle in (live, events, stderr_log):
            if handle is not None and not handle.closed:
                handle.close()
    return RunResult(status, run_dir, session_id, tokens, cost, duration, recorded)
