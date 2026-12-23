---
name: tandem
description: Delegate a bounded, token-heavy task to another model through tandem (OpenCode or Codex CLI) while Claude stays the orchestrator. Use it by default, on your own initiative, when a task mostly means reading a lot (exploring an unfamiliar area of a codebase, reviewing a pull request or a large diff, auditing a module, digging through logs, comparing options, getting an independent second opinion) or writing mechanical code in a dedicated git worktree (tests, repetitive refactors). Also use it when the user says "delegate", "ask the other model", "tandem". Do not use it for decisions, for tasks Claude can finish in a few reads, for anything touching production, secrets or personal data, or for final commits. Reserved to Claude Code; a delegate must never use this skill.
---

# Delegating with tandem (Claude stays the orchestrator)

**Reserved to Claude Code.** A delegate running in OpenCode must not use this skill.

Claude decides, writes the brief, reviews and has the last word. The delegate reads, analyses or does a bounded task and
returns a report. It never commits, never writes in the main checkout, never edits Claude's memory.

## Profiles: pick by task, not by model

Run `tandem config show --profiles` once per session to see the profiles, what each is for, and the model and effort
each resolves to today. Defaults:

- `explore`: map code, find where something is done, summarize logs. Cheap and fast.
- `code`: mechanical code in a worktree (`--mode work`).
- `review`: pull request review, audit, cross-review. Default of `--mode review`.
- `critical`: second opinion where a wrong answer is expensive (architecture, security, hard bug). Slow and expensive:
  never by default, only when the stakes justify it.

Pass `--profile`, not `--model`. Use `--model` or `--effort` only when the user asks; tandem refuses values outside
the developer's allowlists.

## The two modes

- `review`: read-only. Native read, glob, grep and list tools (secrets refused), shell limited to read-only git and
  `gh pr` commands, no web, no sub-agents, no unknown tool.
- `work`: edits, only in a linked git worktree (tandem refuses the main checkout). Shell allowed for the work (tests,
  build, `git add`, `git diff`), never commit, push, reset, network, inline code, secrets or a nested delegation. This
  is not a sandbox: a project script can do anything. The real guarantee is Claude reviewing the whole diff.
- A profile with `runner = "codex"` runs in Codex's OS sandbox instead: no writes at all in review, writes only in the
  worktree in work mode, no network, and no `git add` (its changes stay unstaged, review them the same way). Codex
  can read any file of the user: do not use it where local files hold secrets the provider must not see.

## Default behaviour

The developer sets `delegation.mode`. `proactive` (the default): delegate on your own every task this skill fits, and
cross-review a change once before its pull request. `on-demand`: delegate only when the user asks or in economy mode.
`off`: never on your own initiative, economy mode included; the user can still ask. An explicit request always wins:
"with tandem" delegates, "without tandem" stops delegation for that request, economy mode included.

## When to delegate

Delegate when the task is bounded, checkable, and would cost Claude a lot of reading: review of a large diff, audit,
mapping of unfamiliar code (including a neighbouring repository, with absolute paths), an independent second opinion,
tests or mechanical refactors in a worktree. Up to `max_parallel` delegations can run at once when sub-tasks are
independent; each report must still be read by Claude, so keep reports short and targeted.

Do not delegate: a decision, a task of two or three targeted reads, production systems, secrets, personal data, the
final wording of a commit or a pull request.

## Economy mode

When a line `[tandem] ECONOMY MODE ON` is added to the user's message, Claude's own quota is running low: delegate
everything that can be, medium reads and first drafts included; verify only the findings that change a decision;
cross-review lightly (read the delegate's report, check the decisive points); keep answers short. Budgets and profiles
do not change. Decisions, verdicts, commits and anything touching production stay with Claude.

## Cross-review (important topics)

1. Two independent analyses in parallel: start the delegate in the background, analyse yourself meanwhile, and do not
   read its report before finishing yours. Do not leak your conclusions into the brief.
2. Compare: what both found is solid; what one found is checked in the code; on a disagreement, send precise
   counter-arguments in the same session (`--session <id>` from `meta.json`). One or two rounds at most.
3. Claude's verdict for the user: agreements, disagreements and how they were settled, what each found alone. Claude
   changes its mind when the delegate brings better evidence.

## Announce every delegation

Before starting, write one visible line:

> **Delegating** (profile <p>, <model>, effort <e>, mode <m>): <task in one sentence>. Why: <reason>. Live: `tail -f <RUN_DIR>/live.log`

`RUN_DIR` is the first output line: read it with the Read tool on the background task's output file, not with a shell
pipeline. Read `result.md`, `live.log` and `meta.json` the same way. When it ends, tell the user: status and duration,
the main actions (from `live.log`), what Claude keeps from the report, what it verified, what it discards.

## Write the brief

The delegate sees nothing of the conversation. It receives the project's `AGENTS.md`/`CLAUDE.md`, Claude's memory index
for the project, the optional shared and personal project context, and the brief. Write the brief in the scratchpad:

```markdown
# <short title>

## Goal
<what we want to know or obtain>

## Context from the conversation
<decisions already made, hypotheses ruled out, what the user said that matters>

## Scope
<files, directories, pull requests, commits; ABSOLUTE paths outside the current project; what is out of scope>

## Constraints
<project rules that matter here, what must not be proposed>

## Expected
<exact format, level of detail, evidence required (file:line)>
```

Attach with `--attach` the specific memory notes, spec or log extract it needs (mandatory in `work` mode for anything
outside the worktree).

## Run

Always in the background, so Claude keeps working:

```bash
tandem delegate --mode review --dir <project or worktree root> --brief-file <scratchpad>/brief.md \
  --title "<short title>" [--profile explore|code|review|critical] [--attach <file>]... [--session <id>]
```

To review a branch or commit rather than the working tree, add `--ref <sha>` (resolve it once with `git rev-parse`):
tandem reviews a temporary worktree of that commit and removes it afterwards, so the user can keep working. A
follow-up in the same session passes the same `--ref`.

Exit codes: 0 ok, 1 failed (error, timeout, stalled, interrupted, budget), 2 usage or configuration, 3 provider
unreachable: tell the user (the message carries their hint, such as a VPN) and continue the task in Claude meanwhile.
If the daily budget is reached, tell the user; pass `--over-budget` only if they ask.

`work` mode: let tandem create the worktree with `--mode work --dir <repository> --new-worktree <branch>`
(`--base <ref>` to start elsewhere than HEAD); it prints `WORKTREE=<path> HEAD=<sha>` and keeps it. If the project
prescribes its own worktree tool (its CLAUDE.md or AGENTS.md), create it that way and pass `--dir <worktree>`. Then
review everything: `git status --short --untracked-files=all`, `git diff HEAD`, every untracked file, and check that `HEAD`
did not move. Run the project's checks before any commit. Claude makes the commit, following the project's rules.
`tandem worktree clean` later removes the worktrees tandem created once merged and clean, never one with changes.

## Use the result

1. Read `result.md` (and `meta.json` for status, tokens, estimated cost).
2. Verify at least the findings that change a decision (open the cited file:line). Never present a delegate's claim
   as verified without checking it.
3. "To remember" section: for each proposed fact, Claude decides; if it is durable, verified and new, Claude writes it
   to its memory in the usual format.

Status `stalled`: run once more, saying so. `timeout`, `error`, `budget` or two stalls in a row: tell the user with the
cause from `live.log` or `stderr.log`, then continue in Claude or retry with a narrower brief.
