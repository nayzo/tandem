# Security

tandem lowers risk; it does not remove it. Read this before relying on it.

```mermaid
flowchart LR
    subgraph review[review mode]
        R1[any checkout] --> R2[read files, grep,<br/>read-only git and gh pr]
        R2 -. denied .-> R3[edits, web, sub-agents,<br/>secrets, other tools]
    end
    subgraph work[work mode]
        W1[linked git worktree only] --> W2[edit, run tests,<br/>git add]
        W2 -. denied .-> W3[commit, push, reset, network,<br/>secrets, nested delegation]
    end
    review --> REP[report to Claude]
    work --> DIFF[Claude reviews the whole diff<br/>and commits]
```

## What is enforced

- **Per-run OpenCode config.** Every delegation gets `OPENCODE_CONFIG_CONTENT` with tandem's agents and
  `OPENCODE_DISABLE_PROJECT_CONFIG=1`. Without the second variable, a repository's own `opencode.json` could add
  permission rules to tandem's agents (verified on OpenCode 1.19). Your global OpenCode config is still merged:
  `tandem doctor` warns when it sets anything on `tandem-review` or `tandem-work`.
- **Review mode** denies every tool not listed (including future MCP tools), edits, the web and sub-agents. The shell
  is limited to read-only `git` and `gh pr` commands, with redirections, output options and secret-looking paths
  denied after the allowed prefixes. File reads refuse `.env`, keys and credential files. Git runs with
  `GIT_OPTIONAL_LOCKS=0`, fsmonitor off and hooks off, so `git status` does not rewrite the index.
- **Files tandem reads itself** (`.tandem/context.md`, `AGENTS.md`, `CLAUDE.md`) are used only when their real target
  stays in the repository: they reach the prompt before OpenCode's permissions apply. Files you pass with `--attach`
  are your explicit choice.
- **Admission is atomic**: a lock makes "check `max_parallel` and the budget, then reserve" one step across processes.
- **Work mode** runs only in a linked git worktree, never the main checkout. It denies commit, push, reset, rebase,
  checkout, stash, git config, `git -C`, inline interpreters (`bash -c`, `python -c`...), `gh`, network clients, cloud
  CLIs, secret-looking paths, `opencode` and `tandem` (no nested delegation).
- **Your rules can only add restrictions** on top of the base ones; a repository cannot change them at all.
- **Keys** are read from the environment variable you name and passed to OpenCode as `{env:VAR}`. Everything tandem
  writes or prints from a run (events, stderr, live log, report) is filtered for the key value before it is written.

## What is not enforced

- **Work mode is not a sandbox.** A project script (`make`, a test runner, a package script) can do anything your user
  can. The guarantee is Claude, and you, reviewing the whole diff before any commit.
- **Git configuration of the repository still applies** in review mode: a `diff.external` driver or a `textconv`
  filter configured by you or by the repository's `.git/config` runs when the delegate diffs. Review mode on a
  repository you do not trust is not safe.
- **Shell rules are patterns.** They catch the usual and the known tricks, not every possible spelling.
- **Budgets are estimates.** Catalog prices times the tokens OpenCode reports; the token cap is checked between steps,
  so one step can overshoot. A delegation counts on the day it started, even if it ends after midnight. Your
  provider's invoice is the truth.
- **What a delegate reads goes to your provider.** Do not delegate on code or data your provider must not see.

## Reporting

Open a private security advisory on the GitHub repository.
