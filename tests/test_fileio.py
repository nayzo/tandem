import os
import threading

from tandem import fileio


def test_atomic_write_keeps_mode_and_leaves_no_temp(tmp_path):
    folder = tmp_path / "claude"
    folder.mkdir()
    path = folder / "settings.json"
    path.write_text("old")
    path.chmod(0o600)
    fileio.atomic_write(path, "new")
    assert path.read_text() == "new" and (path.stat().st_mode & 0o777) == 0o600
    assert [p.name for p in folder.iterdir()] == ["settings.json"]


def test_updates_under_lock_lose_nothing(tmp_path):
    path = tmp_path / "counter"
    path.write_text("0")

    def bump():
        for _ in range(50):
            with fileio.locked(path):
                fileio.atomic_write(path, str(int(path.read_text()) + 1))

    threads = [threading.Thread(target=bump) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert path.read_text() == "200"
    assert not any(p.name.startswith(".") and p.suffix == ".tmp" for p in tmp_path.iterdir())


def test_two_backups_in_the_same_second_do_not_collide(tmp_path, monkeypatch):
    from tandem import install
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))
    settings = tmp_path / "settings.json"
    settings.write_text("{}")
    first = install._backup(settings)
    settings.write_text('{"a": 1}')
    second = install._backup(settings)
    assert first != second and len(list(tmp_path.glob("settings.json.bak.*"))) == 2


def test_atomic_write_through_a_symlink_keeps_the_link(tmp_path):
    target = tmp_path / "dotfiles" / "settings.json"
    target.parent.mkdir()
    target.write_text("old")
    link = tmp_path / "settings.json"
    link.symlink_to(target)
    fileio.atomic_write(link, "new")
    assert link.is_symlink() and target.read_text() == "new"


def test_locked_is_reentrant_in_one_process(tmp_path):
    path = tmp_path / "f"
    with fileio.locked(path):
        with fileio.locked(path):
            fileio.atomic_write(path, "x")
    assert path.read_text() == "x"


def test_two_settings_transactions_lose_nothing(tmp_path, monkeypatch):
    import json
    from tandem import install
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path))

    @install._transaction
    def add(key):
        settings_file, settings, _ = install._load_settings()
        settings[key] = True
        install._write_settings(settings_file, settings)

    threads = [threading.Thread(target=add, args=(f"k{i}",)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(json.loads((tmp_path / "settings.json").read_text())) == 8
