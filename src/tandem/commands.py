"""Subcommands, registered in the CLI. Each handler imports its module lazily to keep startup fast."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from tandem.cli import command


def _delegate_configure(parser: argparse.ArgumentParser) -> None:
    from tandem import delegate
    delegate.configure(parser)


@command("delegate", "run one delegation through OpenCode or Codex (prints RUN_DIR= then RESULT=)", _delegate_configure)
def _delegate(args: argparse.Namespace) -> int:
    from tandem import delegate
    return delegate.handle(args)


def _memory_configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("action", choices=("audit",))
    parser.add_argument("--dir", type=Path, default=Path.cwd(), help="project (default: current directory)")


@command("memory", "memory audit: mechanical checks of Claude's memory for a project", _memory_configure)
def _memory(args: argparse.Namespace) -> int:
    from tandem import memory
    from tandem.config import load_config
    project_dir = args.dir.expanduser().resolve()
    return memory.audit(project_dir, load_config(project_dir).memory)


def _worktree_configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("action", choices=("list", "clean"))
    parser.add_argument("--dry-run", action="store_true", help="with clean: say what would go, change nothing")


@command("worktree", "worktrees tandem created: list, or clean those that can go (never one with your work)",
         _worktree_configure)
def _worktree(args: argparse.Namespace) -> int:
    from tandem import worktrees
    if args.action == "list":
        lines = worktrees.list_lines()
        print("\n".join(lines) if lines else "no worktree created by tandem")
        return 0
    outcomes = worktrees.clean(args.dry_run)
    for path, outcome in outcomes:
        print(f"{outcome:<40} {path}")
    if not outcomes:
        print("no worktree created by tandem")
    return 0


def _eco_configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("action", nargs="?", choices=("status", "on", "off", "auto"), default="status")
    parser.add_argument("hours", nargs="?", type=float, help="with `on`: how long (default 5)")


@command("eco", "economy mode: status, on [hours], off (until the 5-hour reset), auto", _eco_configure)
def _eco(args: argparse.Namespace) -> int:
    from tandem import eco
    from tandem.config import load_config

    settings = load_config(None).eco
    if args.action == "on":
        print(f"economy mode forced until {eco.when(eco.force(args.hours))}")
    elif args.action == "off":
        print(f"economy mode off until {eco.when(eco.suspend(settings))}")
    elif args.action == "auto":
        eco.auto()
        print("economy mode automatic")
    state = eco.state(settings)
    if args.action == "status":
        detail = f" ({state.why}) until {eco.when(state.until)}" if state.until else ""
        print(f"economy mode {'on' if state.active else 'off'}: {state.source}{detail}")
    return 0


def _hook_configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("name", choices=("statusline", "session-start", "prompt-submit"))
    parser.add_argument("rest", nargs=argparse.REMAINDER)


@command("hook", "entry point of the Claude Code hooks installed by `tandem init --hooks`", _hook_configure)
def _hook(args: argparse.Namespace) -> int:
    from tandem.hooks import HOOKS
    return HOOKS[args.name](args.rest)


def _doctor_configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--probe", metavar="MODEL", help="also find which efforts MODEL accepts (a few tiny requests)")


@command("doctor", "check the runners, the provider, the catalog and what each profile resolves to", _doctor_configure)
def _doctor(args: argparse.Namespace) -> int:
    from tandem import doctor
    from tandem.config import load_config
    return doctor.run(load_config(Path.cwd()), args.probe, Path.cwd())


def _models_configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("action", choices=("sync",))


@command("models", "models sync: refresh the provider catalog now and list proposals", _models_configure)
def _models(args: argparse.Namespace) -> int:
    from tandem.catalog import ProviderAuthError, ProviderUnreachable, load_catalog
    from tandem.config import load_config
    from tandem.selection import proposals

    config = load_config(None)
    try:
        catalog = load_catalog(config, refresh=True)
    except ProviderAuthError as exc:
        print(f"tandem: {exc}")
        return 2
    except ProviderUnreachable as exc:
        print(f"tandem: {exc}")
        return 3
    print(f"{len(catalog.models)} chat models" + (" (refresh failed, cached copy)" if catalog.stale else ""))
    for line in proposals(config, catalog):
        print(f"  {line}")
    return 0


def _init_configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--preset", help="litellm, openrouter, openai, ollama, custom, or none (Codex with ChatGPT only)")
    parser.add_argument("--base-url", help="provider URL without /v1")
    parser.add_argument("--key-env", help="name of the environment variable holding the key ('' for none)")
    parser.add_argument("--unreachable-hint", help="shown when the provider cannot be reached, e.g. 'Is your VPN on?'")
    parser.add_argument("--review-family", help="model family for the review profile")
    parser.add_argument("--language", default="en", help="language of the delegates' reports (default en)")
    parser.add_argument("--hooks", action="store_true", help="also install the status line and economy hooks")
    parser.add_argument("--statusline", action="store_true", help="install only the status line (what the plugin cannot)")
    parser.add_argument("--force", action="store_true", help="rewrite an existing config")
    parser.add_argument("--yes", action="store_true", help="non-interactive: take the flags and defaults")
    parser.add_argument("--codex-profiles", help="profiles to run with Codex: comma list or all")
    parser.add_argument("--codex-auth", choices=("api", "chatgpt"), help="Codex through your provider or your ChatGPT subscription")
    parser.add_argument("--codex-model", help="model of the Codex profiles (required with chatgpt)")
    parser.add_argument("--worktree-create", help="how work worktrees are created: git (default) or your command, "
                                                  "e.g. 'wt create {branch}'; also changes an existing config")


@command("init", "write your config from the provider's catalog and link the Claude skill", _init_configure)
def _init(args: argparse.Namespace) -> int:
    from tandem import install
    return install.init(args.preset, args.base_url, args.key_env, args.language, args.hooks, args.force,
                        interactive=not args.yes, review_family=args.review_family, hint=args.unreachable_hint,
                        codex_profiles=args.codex_profiles, codex_auth=args.codex_auth, codex_model=args.codex_model, statusline=args.statusline,
                        worktree_create=args.worktree_create)


@command("uninstall", "remove the skill link and hooks that init installed (config and history are kept)", lambda p: None)
def _uninstall(args: argparse.Namespace) -> int:
    from tandem import install
    return install.uninstall()


def _runs_configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--today", action="store_true")
    parser.add_argument("--last", type=int, default=20, help="how many (default 20, 0 for all)")
    parser.add_argument("--prune", type=int, metavar="DAYS",
                        help="delete briefs, logs and reports of runs older than DAYS (their cost record is kept)")


@command("runs", "list past delegations", _runs_configure)
def _runs(args: argparse.Namespace) -> int:
    from tandem import reports
    if args.prune is not None:
        return reports.prune(args.prune)
    return reports.runs(args.today, args.last)


def _cost_configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--month", action="store_true", help="this month instead of today")


@command("cost", "estimated cost by model and profile (today, or --month)", _cost_configure)
def _cost(args: argparse.Namespace) -> int:
    from tandem import reports
    return reports.cost(args.month)


def _config_configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("action", choices=("show", "set", "unset"))
    parser.add_argument("key", nargs="?", help="set/unset: dotted key, e.g. profiles.code.runner")
    parser.add_argument("value", nargs="?", help="set: the value (TOML literal or plain text)")
    parser.add_argument("--profiles", action="store_true", help="only the profiles, their task and resolved model")
    parser.add_argument("--dir", type=Path, default=None, help="project whose overlay to apply (default: current directory)")


@command("config", "config show [--profiles] | set KEY VALUE | unset KEY: read or change your config", _config_configure)
def _config(args: argparse.Namespace) -> int:
    from tandem import reports
    from tandem.config import ConfigError, load_config
    if args.action in ("set", "unset"):
        from tandem import configure
        if not args.key or (args.action == "set" and args.value is None):
            print(f"tandem: config {args.action} needs a key" + (" and a value" if args.action == "set" else ""), file=sys.stderr)
            return 2
        value = configure.UNSET if args.action == "unset" else configure.parse_value(args.value)
        try:
            configure.apply([(args.key, value)])
        except ConfigError as exc:
            print(f"tandem: {exc}", file=sys.stderr)
            return 2
        print(f"{args.key} {'removed' if args.action == 'unset' else 'set'} in your config")
        return 0
    try:
        config = load_config((args.dir or Path.cwd()).resolve())
    except ConfigError as exc:
        print(f"tandem: {exc}")
        return 2
    return reports.config_show(config, args.profiles)


@command("configure", "change profiles and Codex settings interactively (your config file, validated)", lambda p: None)
def _configure(args: argparse.Namespace) -> int:
    from tandem import configure
    return configure.interactive()
