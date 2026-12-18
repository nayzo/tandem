from tandem import __version__, cli


def test_version_flag_prints_version(capsys):
    assert cli.main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == f"tandem {__version__}"


def test_no_command_prints_help_and_returns_2(capsys):
    assert cli.main([]) == 2
    assert "usage: tandem" in capsys.readouterr().out
