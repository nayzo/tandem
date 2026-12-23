"""Command-line entry point. Each subcommand registers itself in COMMANDS through `command`."""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable

from tandem import __version__, paths

Handler = Callable[[argparse.Namespace], int]
Configure = Callable[[argparse.ArgumentParser], None]
COMMANDS: dict[str, tuple[str, Configure, Handler]] = {}


def command(name: str, help_text: str, configure: Configure) -> Callable[[Handler], Handler]:
    def register(handler: Handler) -> Handler:
        COMMANDS[name] = (help_text, configure, handler)
        return handler

    return register


def _load_commands() -> None:
    # Imported for their registration side effect; kept here so `tandem --version` stays fast.
    from tandem import commands  # noqa: F401


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tandem",
        description="Claude Code orchestrates, other models do bounded work through OpenCode or Codex CLI, within "
                    "budgets you set.",
        epilog="Start with `tandem doctor`. Each command has its own --help. Docs: https://github.com/nayzo/tandem",
    )
    parser.add_argument("--version", action="store_true", help="print the version and exit")
    sub = parser.add_subparsers(dest="command")
    for name, (help_text, configure, handler) in sorted(COMMANDS.items()):
        sub_parser = sub.add_parser(name, help=help_text, description=help_text)
        configure(sub_parser)
        sub_parser.set_defaults(handler=handler)
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--version"]:
        print(f"tandem {__version__}")
        return 0
    paths.secure_state_dir()
    _load_commands()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "handler", None):
        parser.print_help(sys.stdout)
        return 2
    try:
        return int(args.handler(args))
    except KeyboardInterrupt:
        print("tandem: interrupted", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001 - one fixed line, never a traceback that could carry a secret
        if os.environ.get("TANDEM_DEBUG"):
            raise
        print(f"tandem: internal error ({type(exc).__name__}). Run again with TANDEM_DEBUG=1 to see the details, and "
              "report it if it persists.", file=sys.stderr)
        return 1
