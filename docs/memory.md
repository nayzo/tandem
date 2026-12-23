# Shared memory

Claude Code keeps a memory per project: an index, `MEMORY.md`, loaded in every session, and one note per fact.
tandem shares it one way. The delegate reads it; only Claude writes it.

```mermaid
flowchart LR
    M[(Claude's memory<br/>MEMORY.md + notes)] -->|index attached to every delegation| D[delegate]
    M -.->|notes: read on demand in review,<br/>--attach in work| D
    A[always_attach<br/>e.g. your global CLAUDE.md] --> D
    D -->|report section<br/>To remember| C[Claude]
    C -->|checks, keeps what is new and true| M
```

- Every delegation gets the project's `AGENTS.md`, its `CLAUDE.md` when it is a separate file, and the memory index,
  found from a linked worktree too. Add files you always want sent, such as your personal rules, with
  `[context] always_attach`.
- In review mode the delegate may open the notes the index names. In work mode it stays in its worktree: Claude
  attaches the notes it needs with `--attach`.
- Every report ends with "To remember": durable facts the delegate learned. Claude verifies them and writes only those
  worth keeping. A delegate never edits the memory.

## Auditing it

`tandem memory audit`, run in a project, checks its memory without any model (`tandem doctor` runs the quick part):

- an index too long or too heavy (Claude Code loads only its start, and it travels with every delegation);
- notes it names that are gone, notes it no longer names, broken `[[links]]`;
- project notes whose latest date is old, notes with close descriptions;
- lines copied from the project's `CLAUDE.md` or `AGENTS.md` or your own `CLAUDE.md`;
- long notes, unreadable notes.

Limits are in `[memory]` (see [configuration.md](configuration.md)).

`/tandem:memory` goes further: a delegate reads every note and proposes merges, contradictions to settle, stale facts
and cuts; Claude checks them and applies only what you approve, after a backup. The index stays fast with one short
line per note saying when to read it; a few headings by topic help, sub-folders do not.
