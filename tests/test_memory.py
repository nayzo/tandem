from pathlib import Path

from tandem import memory
from tandem.config import MemorySettings


def make(tmp_path, index: str, notes: dict[str, str]) -> Path:
    folder = tmp_path / "memory"
    folder.mkdir()
    (folder / "MEMORY.md").write_text(index)
    for name, text in notes.items():
        (folder / name).write_text(text)
    return folder / "MEMORY.md"


def test_healthy_memory_has_no_warning(tmp_path):
    index = make(tmp_path, "- [A](a.md) : hook\n", {"a.md": "fact"})
    report = memory.check(index, MemorySettings())
    assert (report.lines, report.notes) == (1, 1)
    assert memory.warnings(report, MemorySettings()) == []


def test_long_index_warns(tmp_path):
    index = make(tmp_path, "".join(f"- [N{i}](n{i}.md) : hook\n" for i in range(5)),
                 {f"n{i}.md": "x" for i in range(5)})
    found = memory.warnings(memory.check(index, MemorySettings(index_lines=3)), MemorySettings(index_lines=3))
    assert any("5 lines" in w for w in found)


def test_heavy_index_warns(tmp_path):
    index = make(tmp_path, "- [A](a.md) : " + "x" * 3000 + "\n", {"a.md": "fact"})
    settings = MemorySettings(index_kb=2)
    assert any("KB" in w for w in memory.warnings(memory.check(index, settings), settings))


def test_missing_and_orphan_notes(tmp_path):
    index = make(tmp_path, "- [A](a.md) : hook\n- [Gone](gone.md) : hook\n", {"a.md": "x", "lost.md": "y"})
    report = memory.check(index, MemorySettings())
    assert report.missing == ["gone.md"] and report.orphans == ["lost.md"]
    found = memory.warnings(report, MemorySettings())
    assert any("gone.md" in w for w in found) and any("lost.md" in w for w in found)


def test_large_note_warns(tmp_path):
    index = make(tmp_path, "- [A](a.md) : hook\n", {"a.md": "x" * 3000})
    settings = MemorySettings(note_kb=2)
    assert memory.check(index, settings).large == [("a.md", 3)]
