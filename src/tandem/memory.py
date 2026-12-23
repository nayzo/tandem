"""Health of Claude's project memory: the index Claude Code loads every session and tandem attaches to every delegation.

Claude Code reads only the start of `MEMORY.md`, so a long index costs tokens everywhere and its tail can be dropped
without notice. Notes cost nothing until opened, but a note the index no longer names is never found again.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from difflib import SequenceMatcher
from pathlib import Path

from tandem.config import MemorySettings

LINK = re.compile(r"\]\(([^)\s]+\.md)\)")
WIKI = re.compile(r"\[\[([^\]\n]+)\]\]")
DATE = re.compile(r"\b(20\d\d-[01]\d-[0-3]\d)\b")
FIELD = re.compile(r"^(\s*)(description|type|modified)\s*:\s*(.*)$")
CODE = re.compile(r"```.*?```|`[^`\n]*`", re.S)
REPEAT_MIN = 40  # shorter lines are too common to mean a copied rule
REPEAT_RATIO = 0.9


@dataclass
class Report:
    index: Path
    lines: int
    size: int
    notes: int
    missing: list[str] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)
    large: list[tuple[str, int]] = field(default_factory=list)
    long: list[tuple[str, int]] = field(default_factory=list)
    broken_links: list[tuple[str, str]] = field(default_factory=list)
    stale: list[tuple[str, str]] = field(default_factory=list)
    similar: list[tuple[str, str]] = field(default_factory=list)
    repeated: list[tuple[str, str]] = field(default_factory=list)
    unreadable: list[tuple[str, str]] = field(default_factory=list)


def _kb(size: int) -> int:
    return (size + 1023) // 1024


def _front(text: str) -> tuple[dict[str, str], str]:
    """Frontmatter fields we use (description, type) and the body; tolerant of notes without frontmatter."""
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end < 0:
        return {}, text
    lines = text[3:end].splitlines()
    fields: dict[str, str] = {}
    for i, line in enumerate(lines):
        match = FIELD.match(line)
        if not match:
            continue
        indent, key, value = match.groups()
        value = re.sub(r"\s+#.*$", "", value).strip() if not value.lstrip().startswith(('"', "'")) else value.strip()
        if value in (">", ">-", "|", "|-", ""):  # a folded or literal block: the indented lines that follow
            block = []
            for nxt in lines[i + 1:]:
                if nxt.strip() and len(nxt) - len(nxt.lstrip()) > len(indent):
                    block.append(nxt.strip())
                else:
                    break
            value = " ".join(block)
        fields.setdefault(key, value.strip('"\''))
    return fields, text[end + 4:]


def _valid_dates(text: str) -> list[str]:
    found = []
    for value in DATE.findall(text):
        try:
            date.fromisoformat(value)
        except ValueError:
            continue
        found.append(value)
    return found


MAX_NOTE = 1_000_000  # bytes: a larger note is reported, not read


def _read(note: Path) -> tuple[str | None, str | None]:
    """The note's text, and a problem to report: unreadable or oversized files are skipped, never fatal."""
    try:
        with note.open("rb") as handle:
            raw = handle.read(MAX_NOTE + 1)
    except OSError as exc:
        return None, exc.strerror or "unreadable"
    if len(raw) > MAX_NOTE:
        return None, f"larger than {MAX_NOTE} bytes, not read"
    try:
        return raw.decode("utf-8"), None
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace"), "not UTF-8, read with replacement characters"


def _norm(line: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", line.lower()).strip()


def _rule_lines(rules: list[Path]) -> list[tuple[str, str]]:
    found = []
    for path in rules:
        try:
            text = path.read_text(errors="replace")
        except OSError:
            continue
        found += [(path.name, n) for n in map(_norm, text.splitlines()) if len(n) >= REPEAT_MIN]
    return found


def check(index: Path, settings: MemorySettings, rules: list[Path] | None = None, today: date | None = None,
          deep: bool = True) -> Report:
    """Every check; `deep=False` (tandem doctor) skips the pairwise comparisons, which grow with the square of the notes."""
    text = index.read_text(errors="replace")
    folder = index.parent
    linked = [m for m in LINK.findall(text) if "://" not in m and not m.startswith("/")]
    notes = sorted(p for p in folder.glob("*.md") if p.name != index.name)
    report = Report(index, len(text.splitlines()), len(text.encode()), len(notes))
    report.missing = [name for name in dict.fromkeys(linked) if not (folder / name).is_file()]
    named = {Path(name).name for name in linked}
    report.orphans = [p.name for p in notes if p.name not in named]
    names = {p.stem for p in notes}
    cutoff = (today or date.today()) - timedelta(days=settings.stale_days)
    rule_lines = _rule_lines(rules or []) if deep else []
    described: list[tuple[str, str]] = []
    for note in notes:
        text, problem = _read(note)
        if problem:
            report.unreadable.append((note.name, problem))
        if text is None:
            continue
        if len(text.encode()) > settings.note_kb * 1024:
            report.large.append((note.name, _kb(len(text.encode()))))
        fields, body = _front(text)
        if len(text.splitlines()) > settings.note_lines:
            report.long.append((note.name, len(text.splitlines())))
        for target in dict.fromkeys(WIKI.findall(CODE.sub("", body))):
            name = re.split(r"[|#]", target, maxsplit=1)[0].strip()
            if name and name not in names:
                report.broken_links.append((note.name, name))
        if fields.get("type") == "project":
            stated = _valid_dates(fields.get("modified", ""))
            dates = stated or _valid_dates(text)
            if dates and date.fromisoformat(max(dates)) < cutoff:
                report.stale.append((note.name, max(dates)))
        if fields.get("description"):
            described.append((note.name, fields["description"].lower()))
        for source in dict.fromkeys(
                source for line in map(_norm, body.splitlines()) if len(line) >= REPEAT_MIN
                for source, rule in rule_lines
                if SequenceMatcher(None, line, rule).quick_ratio() >= REPEAT_RATIO
                and SequenceMatcher(None, line, rule).ratio() >= REPEAT_RATIO):
            report.repeated.append((note.name, source))
    for i, (first, a) in enumerate(described if deep else []):
        for second, b in described[i + 1:]:
            matcher = SequenceMatcher(None, a, b)
            if matcher.real_quick_ratio() >= settings.similar and matcher.ratio() >= settings.similar:
                report.similar.append((first, second))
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
    found += [f"{name} has {n} lines (limit {settings.note_lines}): keep the current state, drop the history"
              for name, n in report.long]
    found += [f"{name} could not be read fully: {why}" for name, why in report.unreadable]
    found += [f"{name} links [[{target}]], which is not a note of this memory" for name, target in report.broken_links]
    found += [f"{name} is a project note last dated {when}: check it is still current" for name, when in report.stale]
    found += [f"{first} and {second} have close descriptions: they may say the same thing"
              for first, second in report.similar]
    found += [f"{name} repeats lines of {source}: keep only what is specific to the note"
              for name, source in report.repeated]
    return found


def rule_files(project_dir: Path) -> list[Path]:
    """The rule files a note should not repeat: the project's CLAUDE.md and AGENTS.md, and the user's CLAUDE.md."""
    from tandem import paths
    from tandem.config import main_checkout
    root = main_checkout(project_dir)
    return [p for p in (root / "CLAUDE.md", root / "AGENTS.md", paths.claude_dir() / "CLAUDE.md") if p.is_file()]


def audit(project_dir: Path, settings: MemorySettings) -> int:
    """`tandem memory audit`: every mechanical check, for the project's memory and against its CLAUDE.md files."""
    from tandem.context import claude_memory_index
    index = claude_memory_index(project_dir)
    if index is None:
        print(f"no Claude memory for {project_dir}")
        return 0
    report = check(index, settings, rules=rule_files(project_dir))
    print(f"{index}: {report.lines} lines, {_kb(report.size)} KB, {report.notes} notes")
    found = warnings(report, settings)
    for warning in found:
        print(f"  WARNING {warning}")
    if not found:
        print("  no problem found by the mechanical checks; contradictions and outdated facts need /tandem:memory")
    return 0
