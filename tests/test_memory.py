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


def note(name, description, body, kind="feedback", modified="2026-12-01"):
    return (f"---\nname: {name}\ndescription: \"{description}\"\nmetadata:\n  type: {kind}\n  modified: {modified}\n---\n\n"
            + body)


def test_broken_wiki_links(tmp_path):
    index = make(tmp_path, "- [A](a.md) : h\n- [B](b.md) : h\n",
                 {"a.md": note("a", "A", "See [[b]] and [[gone]]."), "b.md": note("b", "B", "x")})
    report = memory.check(index, MemorySettings())
    assert report.broken_links == [("a.md", "gone")]
    assert any("[[gone]]" in w for w in memory.warnings(report, MemorySettings()))


def test_stale_project_notes(tmp_path):
    from datetime import date
    index = make(tmp_path, "- [P](p.md) : h\n- [F](f.md) : h\n- [N](n.md) : h\n",
                 {"p.md": note("p", "P", "State on 2026-10-01: open.", kind="project", modified="2026-10-02"),
                  "f.md": note("f", "F", "Said on 2026-01-01.", kind="feedback", modified="2026-01-01"),
                  "n.md": note("n", "N", "Decided 2026-12-10.", kind="project", modified="2026-12-10")})
    report = memory.check(index, MemorySettings(), today=date(2026, 12, 18))
    assert report.stale == [("p.md", "2026-10-02")]  # feedback notes never go stale, recent projects neither


def test_similar_descriptions_flag_duplicates(tmp_path):
    index = make(tmp_path, "- [A](a.md) : h\n- [B](b.md) : h\n- [C](c.md) : h\n",
                 {"a.md": note("a", "Read before opening a PR or declaring it reviewed", "x"),
                  "b.md": note("b", "Read before opening a PR or declaring an implementation reviewed", "y"),
                  "c.md": note("c", "Payment provider integration evidence", "z")})
    report = memory.check(index, MemorySettings())
    assert report.similar == [("a.md", "b.md")]


def test_lines_repeated_from_rules(tmp_path):
    rule = "Never run git add -A or git add . in a worktree: add explicit paths and check git status."
    rules = tmp_path / "CLAUDE.md"
    rules.write_text("# Rules\n\n- " + rule + "\n")
    index = make(tmp_path, "- [A](a.md) : h\n", {"a.md": note("a", "A", rule.replace("Never", "never") + "\n\nOwn detail.")})
    report = memory.check(index, MemorySettings(), rules=[rules])
    assert report.repeated == [("a.md", "CLAUDE.md")]


def test_long_notes_in_lines(tmp_path):
    index = make(tmp_path, "- [A](a.md) : h\n", {"a.md": note("a", "A", "line\n" * 50)})
    report = memory.check(index, MemorySettings(note_lines=40))
    assert report.long == [("a.md", 58)]


def test_audit_command_prints_every_check(tmp_path, monkeypatch, capsys):
    from tandem import cli
    import subprocess
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    import re as _re
    folder = tmp_path / "claude" / "projects" / _re.sub(r"[^A-Za-z0-9]", "-", str(repo.resolve())) / "memory"
    folder.mkdir(parents=True)
    (folder / "MEMORY.md").write_text("- [A](a.md) : h\n")
    (folder / "a.md").write_text(note("a", "A", "See [[nowhere]]."))
    assert cli.main(["memory", "audit", "--dir", str(repo)]) == 0
    out = capsys.readouterr().out
    assert "[[nowhere]]" in out and "1 notes" in out


def test_audit_command_without_memory(tmp_path, capsys):
    from tandem import cli
    assert cli.main(["memory", "audit", "--dir", str(tmp_path)]) == 0
    assert "no Claude memory" in capsys.readouterr().out


def test_invalid_dates_and_unreadable_notes_never_stop_the_audit(tmp_path):
    index = make(tmp_path, "- [P](p.md) : h\n- [L](locked.md) : h\n",
                 {"p.md": note("p", "P", "Typo 2026-12-32, real date 2026-01-05.", kind="project", modified="x"),
                  "locked.md": "secret"})
    (tmp_path / "memory" / "locked.md").chmod(0)
    (tmp_path / "memory" / "dangling.md").symlink_to(tmp_path / "nowhere.md")
    try:
        report = memory.check(index, MemorySettings())
    finally:
        (tmp_path / "memory" / "locked.md").chmod(0o600)
    assert ("p.md", "2026-01-05") in report.stale
    assert {name for name, _ in report.unreadable} == {"locked.md", "dangling.md"}


def test_link_forms_and_code_are_not_broken_links(tmp_path):
    body = "See [[b|the B note]], [[b#why]] and `[[example]]`.\n\n```\n[[also-example]]\n```\n"
    index = make(tmp_path, "- [A](a.md) : h\n- [B](b.md) : h\n", {"a.md": note("a", "A", body), "b.md": note("b", "B", "x")})
    assert memory.check(index, MemorySettings()).broken_links == []


def test_frontmatter_variants(tmp_path):
    head = "---\nname: p\ndescription: >-\n  Folded description\n  on two lines\nmetadata:\n  type: project # tracked\n---\n\n"
    index = make(tmp_path, "- [P](p.md) : h\n", {"p.md": head + "State on 2026-01-01."})
    from datetime import date
    report = memory.check(index, MemorySettings(), today=date(2026, 12, 18))
    assert report.stale == [("p.md", "2026-01-01")]
    assert memory._front((tmp_path / "memory" / "p.md").read_text())[0]["description"] == "Folded description on two lines"


def test_quick_check_skips_pairwise_comparisons(tmp_path):
    index = make(tmp_path, "- [A](a.md) : h\n- [B](b.md) : h\n",
                 {"a.md": note("a", "Same words here", "x"), "b.md": note("b", "Same words here", "y")})
    assert memory.check(index, MemorySettings(), deep=False).similar == []
    assert memory.check(index, MemorySettings()).similar == [("a.md", "b.md")]


def test_memory_command_backs_up_safely():
    text = (Path(__file__).parent.parent / "commands" / "memory.md").read_text()
    assert '"' in text.split("tar czf", 1)[1].split("\n", 1)[0] and "%H%M%S" in text and "--attach" in text


def test_an_oversized_note_is_reported_not_read(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "MAX_NOTE", 1000)
    index = make(tmp_path, "- [B](big.md) : h\n", {"big.md": note("big", "B", "x" * 5000, kind="project")})
    report = memory.check(index, MemorySettings())
    assert any(name == "big.md" and "larger than" in why for name, why in report.unreadable)
