"""Health of Claude's project memory: the index Claude Code loads every session and tandem attaches to every delegation.

Claude Code reads only the start of `MEMORY.md`, so a long index costs tokens everywhere and its tail can be dropped
without notice. Notes cost nothing until opened, but a note the index no longer names is never found again.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from tandem.config import MemorySettings

LINK = re.compile(r"\]\(([^)\s]+\.md)\)")


@dataclass
class Report:
    index: Path
    lines: int
    size: int
    notes: int
    missing: list[str] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)
    large: list[tuple[str, int]] = field(default_factory=list)


def _kb(size: int) -> int:
    return (size + 1023) // 1024


def check(index: Path, settings: MemorySettings) -> Report:
    text = index.read_text(errors="replace")
    folder = index.parent
    linked = [m for m in LINK.findall(text) if "://" not in m and not m.startswith("/")]
    notes = sorted(p for p in folder.glob("*.md") if p.name != index.name)
    report = Report(index, len(text.splitlines()), len(text.encode()), len(notes))
    report.missing = [name for name in dict.fromkeys(linked) if not (folder / name).is_file()]
    named = {Path(name).name for name in linked}
    report.orphans = [p.name for p in notes if p.name not in named]
    for note in notes:
        size = note.stat().st_size
        if size > settings.note_kb * 1024:
            report.large.append((note.name, _kb(size)))
    return report


def warnings(report: Report, settings: MemorySettings) -> list[str]:
    found = []
    if report.lines > settings.index_lines:
        found.append(f"index has {report.lines} lines (limit {settings.index_lines}): Claude Code may drop its end, "
                     "merge or shorten entries")
    if report.size > settings.index_kb * 1024:
        found.append(f"index weighs {_kb(report.size)} KB (limit {settings.index_kb} KB): it is loaded every session "
                     "and attached to every delegation")
    found += [f"index names {name}, which does not exist" for name in report.missing]
    found += [f"{name} is not in the index: Claude will not find it" for name in report.orphans]
    found += [f"{name} weighs {kb} KB (limit {settings.note_kb} KB): consider splitting it" for name, kb in report.large]
    return found
