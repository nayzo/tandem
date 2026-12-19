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
