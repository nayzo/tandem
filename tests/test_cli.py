import os

from tandem import __version__, cli


def test_version_flag_prints_version(capsys):
    assert cli.main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == f"tandem {__version__}"


def test_no_command_prints_help_and_returns_2(capsys):
    assert cli.main([]) == 2
    assert "usage: tandem" in capsys.readouterr().out


def test_unexpected_error_is_one_clean_line(monkeypatch, capsys):
    from tandem import cli
    import argparse

    def boom(args):
        raise RuntimeError("boom sk-hidden-0000")

    real = cli.build_parser

    def parser():
        p = real()
        sub = next(a for a in p._actions if isinstance(a, argparse._SubParsersAction))
        sub.add_parser("boom").set_defaults(handler=boom)
        return p

    monkeypatch.setattr(cli, "build_parser", parser)
    monkeypatch.delenv("TANDEM_DEBUG", raising=False)
    assert cli.main(["boom"]) == 1
    err = capsys.readouterr().err
    assert "internal error" in err and "RuntimeError" in err and "sk-hidden" not in err and "Traceback" not in err


def test_state_folder_is_made_private(capsys):
    from tandem import paths
    state = paths.state_dir()
    state.mkdir(parents=True, exist_ok=True)
    state.chmod(0o755)
    old = os.umask(0o022)
    try:
        cli.main(["runs"])
    finally:
        os.umask(old)
    assert state.stat().st_mode & 0o777 == 0o700


def test_making_the_state_private_never_creates_it():
    from tandem import paths
    assert not paths.state_dir().exists()
    paths.secure_state_dir()
    assert not paths.state_dir().exists()
