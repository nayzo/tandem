"""`tandem delegate`: checks, model choice, budget reservation, then the run.

Exit codes: 0 ok, 1 failed (error, timeout, stalled, interrupted, budget), 2 usage, 3 provider unreachable.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

from tandem import budget, paths, runner, worktrees
from tandem import config as config_module
from tandem.http import HttpError
from tandem.catalog import ProviderAuthError, ProviderUnreachable, cached_catalog, load_catalog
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
    parser.add_argument("--new-worktree", metavar="BRANCH",
                        help="work mode: create this new branch in a new worktree (git, or your [worktree] create "
                             "command), run there and keep it; --dir is the repository")
    parser.add_argument("--base", help="with --new-worktree: the commit to start from (default HEAD)")
    parser.add_argument("--ref", help="review mode: review this branch, tag or commit in a temporary worktree, "
                                      "so your checkout and the review never affect each other")
    parser.add_argument("--timeout", type=int, help="seconds (default: the profile's)")
    parser.add_argument("--title", help="short title for the run")
    parser.add_argument("--over-budget", action="store_true", help="run even if the daily budget is reached (unless hard)")
    parser.add_argument("--dry-run", action="store_true",
                        help="show provider, model, files sent, permissions and budget, then stop without running")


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


def _check_runner(config, runner: str, project_dir: Path | None = None) -> None:
    if get_adapter(runner).binary(config) is None:
        name = config.codex.binary if runner == "codex" else runner
        hint = " (or set [runners.codex] binary)" if runner == "codex" else ""
        raise UsageError(f"{name} not found on PATH: install it{hint}, then run `tandem doctor`")
    if runner == "opencode":
        # The read-only and worktree-only rules hold only on a supported OpenCode, and only if nothing else
        # configures tandem's agents: checked before any brief leaves the machine.
        from tandem.doctor import MIN_OPENCODE, opencode_version
        from tandem.opencode_config import agent_overrides
        version = opencode_version()
        needed = ".".join(map(str, MIN_OPENCODE))
        if version is None or version[:2] < MIN_OPENCODE:
            found = "an unknown version" if version is None else ".".join(map(str, version))
            raise UsageError(f"OpenCode {needed} or later is needed (found {found}: `opencode --version` must succeed "
                             "within 10 s): update it, then run `tandem doctor`")
        # The environment and directory the runner gets: variables from tandem's .env never reach it.
        env = {name: value for name, value in os.environ.items() if name not in config_module.ENV_FILE_NAMES}
        overrides = agent_overrides(env, project_dir)
        if overrides:
            raise UsageError("your OpenCode config sets tandem's agents, which could drop their permissions: remove "
                             + "; ".join(overrides))


def runner_notes(config, runner: str, mode: str) -> list[str]:
    if runner == "codex" and mode == "work" and config.permissions.work_deny:
        return ["your work_deny rules apply to OpenCode only: this Codex run relies on its sandbox"]
    return []


def _check_usage(args: argparse.Namespace, project_dir: Path, runner: str = "opencode", provider: str | None = None,
                 account: str | None = None, commit: str | None = None) -> None:
    if not project_dir.is_dir():
        raise UsageError(f"--dir {project_dir} is not a directory")
    if not args.brief_file.is_file():
        raise UsageError(f"--brief-file {args.brief_file} not found")
    if args.mode == "work" and not (args.dry_run and args.new_worktree) and not is_linked_worktree(project_dir):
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
        if commit is None and origin.get("commit"):
            raise UsageError(f"session {args.session} reviewed commit {str(origin['commit'])[:12]}: resume it with "
                             f"--ref {origin['commit']}")
        if commit is not None and origin.get("commit") != commit:
            raise UsageError(f"session {args.session} reviewed another commit ({str(origin.get('commit'))[:12]}): "
                             "start a new delegation for this one")
        if origin.get("provider") and origin.get("provider") != provider:
            raise UsageError(f"session {args.session} was held by another provider ({_no_userinfo(origin.get('provider'))}): "
                             "start a new delegation rather than send its history elsewhere")
        if origin.get("account") is None:
            raise UsageError(f"session {args.session} was started before tandem 0.4, which did not record its account: "
                             "start a new delegation")
        if account is not None and account.endswith(":unknown"):
            raise UsageError("cannot tell which ChatGPT account Codex is logged in with: start a new delegation rather "
                             "than resume a session that may belong to another account")
        if origin.get("account") != account:
            raise UsageError(f"session {args.session} belongs to another account of this provider: start a new "
                             "delegation rather than send its history to another account")
        if origin.get("runner", "opencode") != runner:
            raise UsageError(f"session {args.session} was started with {origin.get('runner', 'opencode')}, "
                             f"this profile runs {runner}: use a profile with the same runner")


def _new_worktree_plan(args: argparse.Namespace, project_dir: Path, config) -> tuple[Path, str, str] | None:
    """For --new-worktree: (repository, branch, base sha), every input checked before anything is created."""
    if args.base is not None and args.new_worktree is None:
        raise UsageError("--base goes with --new-worktree")
    if args.new_worktree is None:
        return None
    if args.mode != "work":
        raise UsageError("--new-worktree works in work mode only (review mode: --ref)")
    if args.ref is not None:
        raise UsageError("--ref works in review mode only (work mode: --new-worktree)")
    if args.session:
        raise UsageError("--new-worktree starts a new delegation: to resume one, pass its worktree with --dir")
    if not args.brief_file.is_file():
        raise UsageError(f"--brief-file {args.brief_file} not found")
    missing = [str(p) for p in args.attach if not p.is_file()]
    if missing:
        raise UsageError(f"attachment(s) not found: {', '.join(missing)}")
    if args.base is not None and config.worktree_create != "git" and \
            not any("{base}" in arg for arg in worktrees.parse_template(config.worktree_create)):
        raise UsageError("your [worktree] create command has no {base}: it cannot start from --base")
    try:
        repo = worktrees.repo_root(project_dir)
        base = worktrees.resolve_commit(repo, args.base or "HEAD")
        worktrees.check_branch(repo, args.new_worktree)
    except worktrees.WorktreeError as exc:
        raise UsageError(str(exc)) from None
    return repo, args.new_worktree, base


def _resolve_ref(args: argparse.Namespace, project_dir: Path) -> tuple[Path | None, str | None]:
    """For --ref: the repository and the commit, resolved once before anything is created."""
    if args.ref is None:
        return None, None
    if args.mode != "review":
        raise UsageError("--ref works in review mode only (work mode: --new-worktree)")
    try:
        repo = worktrees.repo_root(project_dir)
        return repo, worktrees.resolve_commit(repo, args.ref)
    except worktrees.WorktreeError as exc:
        raise UsageError(str(exc)) from None


def _snapshot_path(args: argparse.Namespace, run_dir: Path) -> Path:
    """Where the review snapshot goes. A resumed session gets its first snapshot's path back: OpenCode ties a session
    to the folder it ran in and cannot resume it from another one."""
    previous = _first_snapshot(args.session) if args.session else None
    if previous is not None and previous.parent == worktrees.review_path("x").parent and not previous.exists():
        return previous
    return worktrees.review_path(run_dir.name)


def _first_snapshot(session: str) -> Path | None:
    """The snapshot path of the session's first run (later resumes may have failed elsewhere)."""
    runs = paths.runs_dir()
    for meta_file in sorted(runs.glob("*/meta.json")) if runs.is_dir() else []:
        try:
            meta = json.loads(meta_file.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if meta.get("session_id") == session and meta.get("worktree"):
            return Path(meta["worktree"])
    return None


def _kept(created: Path | None) -> None:
    if created is not None:
        _err(f"the worktree {created} was created and is kept (`tandem worktree clean` removes it once merged)")


def _no_userinfo(url: str) -> str:
    """The provider URL without any user:password part."""
    from urllib.parse import urlsplit, urlunsplit
    parts = urlsplit(url or "")
    return urlunsplit(parts._replace(netloc=parts.netloc.rsplit("@", 1)[-1], query="", fragment=""))


def _size(path: Path) -> str:
    try:
        return f"{(path.stat().st_size + 1023) // 1024} KB"
    except OSError:
        return "?"


def _dry_run(args, config, profile, profile_name, choice, runner_name, subscription, files, context, project_dir,
             warnings) -> int:
    """What a delegation would do, without running it, reserving budget or writing a run folder."""
    from tandem.context import claude_memory_dir
    provider = "ChatGPT subscription (codex login)" if subscription else _no_userinfo(config.provider.base_url)
    key = "" if subscription or not config.provider.key_env else f", key from ${config.provider.key_env}"
    print(f"mode      {args.mode} (profile {profile_name})")
    print(f"runner    {runner_name}")
    print(f"provider  {provider}{key}")
    print(f"model     {choice.model}, effort {choice.effort}")
    worst_tokens, worst_cost = budget.worst_case(profile, choice.info)
    limit = f"{worst_tokens} tokens" if worst_tokens else "no max_tokens"
    if worst_cost is not None:
        limit += f", up to ${worst_cost:.2f}"
    print(f"limits    {limit}, timeout {args.timeout or profile.timeout}s")
    print("sent      the brief " + f"({_size(args.brief_file)})")
    for path in files:
        print(f"          {path} ({_size(path)})")
    if context:
        print(f"          project context ({len(context.encode()) // 1024 + 1} KB)")
    if args.mode == "review" and runner_name == "codex":
        print("access    read-only, Codex sandbox: it can read any of your files, no network, no writes")
    elif args.mode == "review":
        dirs = ", ".join(config.permissions.review_dirs) or "none"
        extra = ", ".join(config.permissions.review_allow)
        shell = "read-only git and gh" + (f", plus your review_allow: {extra}" if extra else "")
        print(f"access    read-only: {project_dir}, this project's memory ({claude_memory_dir(project_dir)}), "
              f"review_dirs: {dirs}; shell: {shell}")
    elif runner_name == "codex":
        print(f"access    writes in the worktree {project_dir} only (Codex sandbox, no network); it can read any of "
              "your files")
    else:
        print(f"access    edits in the worktree {project_dir}; commit, push, network commands and secret files are "
              "denied by rules, not a sandbox: review the diff")
    try:
        found = budget.check(config, profile, choice, over_budget=args.over_budget, reconcile=False)
        print("budget    " + ("; ".join(found) if found else "within today's budget"))
    except budget.BudgetExceeded as exc:
        print(f"budget    would be refused: {exc}")
    for warning in warnings:
        print(f"warning   {warning}")
    print("dry run: nothing was sent, reserved or written")
    return OK


def handle(args: argparse.Namespace) -> int:
    project_dir = args.dir.expanduser().resolve()
    title = args.title or args.brief_file.stem
    created = None
    try:
        config = load_config(project_dir)
        plan = _new_worktree_plan(args, project_dir, config)
        if plan is not None and (args.profile or DEFAULT_PROFILE[args.mode]) not in config.profiles:
            raise UsageError(f"unknown profile {args.profile!r} (profiles: {', '.join(config.profiles)})")
        if plan is not None and not args.dry_run:
            _check_runner(config, config.profiles[args.profile or DEFAULT_PROFILE[args.mode]].runner, project_dir)
            try:
                created = project_dir = worktrees.add_branch(*plan, config.worktree_create)
            except worktrees.WorktreeError as exc:
                _err(str(exc))
                return FAILED
            config = load_config(project_dir)
        profile_name = args.profile or DEFAULT_PROFILE[args.mode]
        if profile_name not in config.profiles:
            raise UsageError(f"unknown profile {profile_name!r} (profiles: {', '.join(config.profiles)})")
        runner_name = config.profiles[profile_name].runner
        subscription = is_subscription(config, config.profiles[profile_name])
        provider = "chatgpt-subscription" if subscription else config.provider.base_url
        account = runner.account_identity(config, subscription)
        ref_repo, ref_commit = _resolve_ref(args, project_dir)
        _check_usage(args, ref_repo or project_dir, runner_name, provider, account, ref_commit)
        try:
            brief = args.brief_file.read_text()
        except (OSError, UnicodeDecodeError) as exc:
            raise UsageError(f"cannot read --brief-file {args.brief_file} ({type(exc).__name__}): it must be UTF-8 text") from None
        _check_runner(config, runner_name, project_dir)
        if subscription and not chatgpt_login(get_adapter("codex").binary(config)):
            raise UsageError("this profile uses your ChatGPT subscription but Codex is not logged in with ChatGPT: "
                             "run `codex login`")
        files, file_warnings = attachments(project_dir, list(args.attach), config.always_attach)
        profile = config.profiles[profile_name]
        catalog = None
        if is_subscription(config, profile):
            choice = subscription_choice(config, profile_name, flag_model=args.model, flag_effort=args.effort)
        elif args.dry_run:
            # A dry run sends nothing and writes nothing: the catalog on disk only, and no remembered choice.
            catalog = cached_catalog(config)
            if catalog is None:
                raise UsageError("no model catalog on disk yet: run `tandem models sync` once, then the dry run")
            choice = choose(config, profile_name, catalog, flag_model=args.model, flag_effort=args.effort,
                            remember=False)
        else:
            catalog = load_catalog(config)
            choice = choose(config, profile_name, catalog, flag_model=args.model, flag_effort=args.effort)
        context, context_warnings = project_context(project_dir)
        base_warnings = [*config.warnings, *runner_notes(config, runner_name, args.mode)]
        if catalog is not None and catalog.stale:
            base_warnings.append("the model catalog could not be refreshed: using the cached one")
        warnings = [*base_warnings, *file_warnings, *context_warnings]
        if args.dry_run:
            if plan is not None:
                print(f"would create worktree {plan[1]} from {args.base or 'HEAD'} ({plan[2][:12]})")
            if ref_commit is not None:
                print(f"would review {args.ref} at {ref_commit[:12]} in a temporary worktree "
                      "(rule files read from that commit)")
            return _dry_run(args, config, profile, profile_name, choice, runner_name, subscription, files, context,
                            project_dir, warnings)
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
        _kept(created)
        return USAGE
    except budget.BudgetExceeded as exc:
        _err(str(exc))
        _kept(created)
        return FAILED
    except ProviderUnreachable as exc:
        _err(str(exc))
        _kept(created)
        return UNREACHABLE
    except HttpError as exc:
        _err(f"the provider answered with an error ({exc.status}): try again later or run `tandem doctor`")
        _kept(created)
        return UNREACHABLE

    result = None
    started = False
    snapshot = None
    try:
        print(f"RUN_DIR={run_dir}", flush=True)
        if created is not None:
            print(f"WORKTREE={created} HEAD={plan[2]}", flush=True)
        if ref_commit is not None:
            try:
                snapshot = worktrees.add_detached(ref_repo, ref_commit, _snapshot_path(args, run_dir))
                files, file_warnings = attachments(snapshot, list(args.attach), config.always_attach, snapshot=True)
                context, context_warnings = project_context(snapshot, snapshot=True)
                warnings = [*base_warnings, *file_warnings, *context_warnings]
                # The runner starts in the snapshot: check OpenCode's config as it will be read from there.
                _check_runner(config, runner_name, snapshot)
            except worktrees.WorktreeError as exc:
                _err(str(exc))
                return FAILED
            except UsageError as exc:
                _err(str(exc))
                return USAGE
            brief = (f"You are reviewing `{args.ref}` at commit {ref_commit}, checked out in a temporary worktree "
                     f"(your working directory).\n\n{brief}")
        started = True
        result = runner.run(runner.RunRequest(
            mode=args.mode, project_dir=snapshot or project_dir, brief=brief, title=title,
            profile=profile_name, choice=choice, config=config, attachments=files, session=args.session,
            timeout=args.timeout or profile.timeout, project_context=context, max_tokens=profile.max_tokens,
            warnings=warnings, runner=runner_name, account=account,
            repo_dir=ref_repo, ref=args.ref, commit=ref_commit, branch=args.new_worktree,
        ), run_dir)
    finally:
        if snapshot is not None and not worktrees.remove(snapshot):
            _err(f"could not remove the review worktree {snapshot}: run `tandem worktree clean`")
        # Without its record the run's spend would be counted nowhere: the reservation stays, and counts as spend
        # once this process is gone. An exception out of the runner proves nothing was spent, so it keeps it too.
        # Before the runner started, nothing was sent: the reservation goes.
        if not started or (result is not None and result.recorded):
            budget.release(os.getpid())
            if not started:
                shutil.rmtree(run_dir, ignore_errors=True)  # nothing ran: no half run folder left behind
        else:
            _err("the run's record could not be written: its reservation stays counted for today")
    print(f"RESULT={run_dir / 'result.md'}", flush=True)
    return OK if result.status == "ok" else FAILED
