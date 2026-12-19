"""`tandem delegate`: checks, model choice, budget reservation, then the run.

Exit codes: 0 ok, 1 failed (error, timeout, stalled, interrupted, budget), 2 usage, 3 provider unreachable.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from tandem import budget, paths, runner
from tandem.http import HttpError
from tandem.catalog import ProviderAuthError, ProviderUnreachable, load_catalog
from tandem.config import ConfigError, load_config, project_context
from tandem.context import attachments, is_linked_worktree
from tandem.detect import chatgpt_login
from tandem.runners import get as get_adapter
from tandem.selection import SelectionError, choose, is_subscription, subscription_choice

OK, FAILED, USAGE, UNREACHABLE = 0, 1, 2, 3
DEFAULT_PROFILE = {"review": "review", "work": "code"}


class UsageError(Exception):
    pass


def configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--mode", choices=("review", "work"), required=True)
    parser.add_argument("--dir", required=True, type=Path, help="project root, or a linked worktree for work mode")
    parser.add_argument("--brief-file", required=True, type=Path)
    parser.add_argument("--profile", help="explore, code, review, critical or one of yours (default: review / code)")
    parser.add_argument("--model", help="a model id offered by the provider and allowed by your config")
    parser.add_argument("--effort", help="an effort allowed by your config")
    parser.add_argument("--attach", action="append", default=[], type=Path, help="file to attach (repeatable)")
    parser.add_argument("--session", help="resume an earlier delegation (session id from its meta.json)")
    parser.add_argument("--timeout", type=int, help="seconds (default: the profile's)")
    parser.add_argument("--title", help="short title for the run")
    parser.add_argument("--over-budget", action="store_true", help="run even if the daily budget is reached (unless hard)")


def _err(message: str) -> None:
    print(f"tandem: {message}", file=sys.stderr)


def session_origin(session: str) -> dict | None:
    runs = paths.runs_dir()
    if not runs.is_dir():
        return None
    for meta_file in sorted(runs.glob("*/meta.json"), reverse=True):
        try:
            meta = json.loads(meta_file.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if meta.get("session_id") == session:
            return meta
    return None


def _check_runner(config, runner: str) -> None:
    if get_adapter(runner).binary(config) is None:
        name = config.codex.binary if runner == "codex" else runner
        hint = " (or set [runners.codex] binary)" if runner == "codex" else ""
        raise UsageError(f"{name} not found on PATH: install it{hint}, then run `tandem doctor`")


def runner_notes(config, runner: str, mode: str) -> list[str]:
    if runner == "codex" and mode == "work" and config.permissions.work_deny:
        return ["your work_deny rules apply to OpenCode only: this Codex run relies on its sandbox"]
    return []


def _check_usage(args: argparse.Namespace, project_dir: Path, runner: str = "opencode", provider: str | None = None) -> None:
    if not project_dir.is_dir():
        raise UsageError(f"--dir {project_dir} is not a directory")
    if not args.brief_file.is_file():
        raise UsageError(f"--brief-file {args.brief_file} not found")
    if args.mode == "work" and not is_linked_worktree(project_dir):
        raise UsageError("work mode only runs in a linked git worktree (`git worktree add`), never in the main checkout")
    missing = [str(p) for p in args.attach if not p.is_file()]
    if missing:
        raise UsageError(f"attachment(s) not found: {', '.join(missing)}")
    if args.session:
        origin = session_origin(args.session)
        if origin is None:
            raise UsageError(f"session {args.session} not found in tandem's runs")
        if Path(origin.get("dir", "")).resolve() != project_dir or origin.get("mode") != args.mode:
            raise UsageError(f"session {args.session} belongs to {origin.get('mode')} mode in {origin.get('dir')}: resume it there")
        if origin.get("provider") and origin.get("provider") != provider:
            raise UsageError(f"session {args.session} was held by another provider ({origin.get('provider')}): "
                             "start a new delegation rather than send its history elsewhere")
        if origin.get("runner", "opencode") != runner:
            raise UsageError(f"session {args.session} was started with {origin.get('runner', 'opencode')}, "
                             f"this profile runs {runner}: use a profile with the same runner")


def handle(args: argparse.Namespace) -> int:
    project_dir = args.dir.expanduser().resolve()
    title = args.title or args.brief_file.stem
    try:
        config = load_config(project_dir)
        profile_name = args.profile or DEFAULT_PROFILE[args.mode]
        if profile_name not in config.profiles:
            raise UsageError(f"unknown profile {profile_name!r} (profiles: {', '.join(config.profiles)})")
        runner_name = config.profiles[profile_name].runner
        subscription = is_subscription(config, config.profiles[profile_name])
        provider = "chatgpt-subscription" if subscription else config.provider.base_url
        _check_usage(args, project_dir, runner_name, provider)
        _check_runner(config, runner_name)
        if subscription and not chatgpt_login(get_adapter("codex").binary(config)):
            raise UsageError("this profile uses your ChatGPT subscription but Codex is not logged in with ChatGPT: "
                             "run `codex login`")
        files, file_warnings = attachments(project_dir, list(args.attach), config.always_attach)
        profile = config.profiles[profile_name]
        catalog = None
        if is_subscription(config, profile):
            choice = subscription_choice(config, profile_name, flag_model=args.model, flag_effort=args.effort)
        else:
            catalog = load_catalog(config)
            choice = choose(config, profile_name, catalog, flag_model=args.model, flag_effort=args.effort)
        context, context_warnings = project_context(project_dir)
        warnings = [*config.warnings, *file_warnings, *context_warnings, *runner_notes(config, runner_name, args.mode)]
        if catalog is not None and catalog.stale:
            warnings.append("the model catalog could not be refreshed: using the cached one")
        # Admission is atomic: two delegations started together cannot both pass max_parallel or the budget.
        with budget.admission_lock():
            if len(budget.running()) >= config.max_parallel:
                raise UsageError(f"{config.max_parallel} delegations already running (max_parallel): wait for one to finish")
            warnings += budget.check(config, profile, choice, over_budget=args.over_budget)
            run_dir = runner.new_run_dir(title)
            worst_tokens, worst_cost = budget.worst_case(profile, choice.info)
            budget.reserve(os.getpid(), worst_tokens, worst_cost,
                           {"run_dir": str(run_dir), "mode": args.mode, "profile": profile_name, "model": choice.model,
                            "effort": choice.effort, "runner": runner_name, "started": time.time()})
    except (UsageError, ConfigError, SelectionError, ProviderAuthError) as exc:
        _err(str(exc))
        return USAGE
    except budget.BudgetExceeded as exc:
        _err(str(exc))
        return FAILED
    except ProviderUnreachable as exc:
        _err(str(exc))
        return UNREACHABLE
    except HttpError as exc:
        _err(f"the provider answered with an error ({exc.status}): try again later or run `tandem doctor`")
        return UNREACHABLE

    print(f"RUN_DIR={run_dir}", flush=True)
    try:
        result = runner.run(runner.RunRequest(
            mode=args.mode, project_dir=project_dir, brief=args.brief_file.read_text(), title=title,
            profile=profile_name, choice=choice, config=config, attachments=files, session=args.session,
            timeout=args.timeout or profile.timeout, project_context=context, max_tokens=profile.max_tokens,
            warnings=warnings, runner=runner_name,
        ), run_dir)
    finally:
        budget.release(os.getpid())
    print(f"RESULT={run_dir / 'result.md'}", flush=True)
    return OK if result.status == "ok" else FAILED
