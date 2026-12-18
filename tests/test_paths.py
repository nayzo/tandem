from pathlib import Path

from tandem import paths


def test_config_dir_respects_xdg(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert paths.config_dir() == tmp_path / "tandem"


def test_state_dir_default_under_home(monkeypatch, tmp_path):
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    assert paths.state_dir() == tmp_path / ".local/state/tandem"


def test_runs_and_current_under_state(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert paths.runs_dir() == tmp_path / "tandem/runs"
    assert paths.current_dir() == tmp_path / "tandem/current"
    assert paths.catalog_file() == tmp_path / "tandem/catalog.json"
