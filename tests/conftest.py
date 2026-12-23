import pytest


@pytest.fixture(autouse=True)
def isolated_home(monkeypatch, tmp_path):
    """Every test runs with its own HOME and XDG dirs: nothing touches the developer's machine."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for var in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME", "OPENCODE_CONFIG_CONTENT", "OPENCODE_CONFIG", "OPENCODE_CONFIG_DIR", "OPENCODE_DISABLE_PROJECT_CONFIG",
                "CLAUDE_CONFIG_DIR", "CLAUDE_PLUGIN_ROOT", "TANDEM_PLUGIN_ROOT", "TANDEM_PYTHON"):
        monkeypatch.delenv(var, raising=False)
    return home
