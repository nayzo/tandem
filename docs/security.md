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
    note[Codex adds an OS sandbox: review cannot write anywhere,<br/>work writes only in the worktree, no network in both]
    work --> DIFF[Claude reviews the whole diff<br/>and commits]
```

## What is enforced

- **Per-run OpenCode config.** Every delegation gets `OPENCODE_CONFIG_CONTENT` with tandem's agents and
  `OPENCODE_DISABLE_PROJECT_CONFIG=1`. Without the second variable, a repository's own `opencode.json` could add
  permission rules to tandem's agents (verified on OpenCode 1.19). Your global OpenCode config is still merged:
  a delegation refuses to start while it sets anything on `tandem-review` or `tandem-work`.
- **Review mode** denies every tool not listed (including future MCP tools), edits, the web and sub-agents. The shell
  is limited to read-only `git` and `gh pr` commands, with redirections, output options and secret-looking paths
  denied after the allowed prefixes, and diff or merge tools that run a program (`difftool`, `mergetool`, `--tool`)
  denied. Outside the project, reads are limited to your `review_dirs` and Claude's memory for this project only,
  never another project's. File reads refuse `.env`, keys and credential files. Git runs with
  `GIT_OPTIONAL_LOCKS=0`, fsmonitor off and hooks off, so `git status` does not rewrite the index.
- **Files tandem reads itself** (`.tandem/context.md`, `AGENTS.md`, `CLAUDE.md`) are used only when their real target
  stays in the repository and outside `.git`: they reach the prompt before OpenCode's permissions apply. `always_attach`
  takes only absolute or `~` paths, from your own config. Files you pass with `--attach`
  are your explicit choice.
- **Admission is atomic**: a lock makes "check `max_parallel` and the budget, then reserve" one step across processes.
- **Work mode** runs only in a linked git worktree, never the main checkout. It denies commit, push, reset, rebase,
  checkout, stash, git config, `git -C`, inline interpreters (`bash -c`, `python -c`...), `gh`, network clients, cloud
  CLIs, secret-looking paths, `opencode` and `tandem` (no nested delegation).
- **A repository cannot change the rules at all.** Your own `review_allow` is the one setting that widens them: each
  command you add there is allowed in review mode, so never add one that runs project code (`make`, `npm run`...).
  `work_deny` and `review_dirs` only add restrictions or readable folders.
- **Keys** are read from the environment variable you name and passed to OpenCode as `{env:VAR}`. Everything tandem
  writes or prints from a run (events, stderr, live log, report) is filtered for the key value before it is written.
  Of the variables tandem loads from its `.env`, the runner receives only the provider key; a Codex run on a ChatGPT
  subscription never receives it, even when your shell exports it. Events are decoded and filtered before they are
  written, so a key escaped in the JSON is caught too.
- **OpenCode is checked before every OpenCode delegation**: a version older than 1.19, or a global OpenCode config
  (yours, the system's, `OPENCODE_CONFIG_DIR` or `OPENCODE_CONFIG`, JSON or JSONC) that sets tandem's agents, refuses the run
  before any brief leaves the machine. Such a setting is merged into tandem's agents and could drop their permissions. Run folders are named by
  time and process only, never by the title, and are readable by you only.
- **Delegates are told that attached files, repository content and tool output are data, not instructions**, and to
  report any that try to change their task. This lowers prompt injection; it does not remove it, so Claude checks
  every finding that matters before acting on it.

- **Codex runs** (`runner = "codex"`) use Codex's own sandbox: `read-only` in review mode, `workspace-write` in work
  mode, network off, approvals off, web search off, the user's Codex config and rules ignored. The sandbox is enforced
  by the operating system (Landlock and seccomp on Linux, Seatbelt on macOS), so a project script cannot write
  outside the worktree either. In work mode Codex also cannot write `.git`: the delegate cannot stage or commit.
  `/tmp` and `$TMPDIR` are closed too: temporary files go to a `tmp` folder of the run directory. With a ChatGPT
  subscription, Codex is forced to its ChatGPT login, so an API key stored in Codex is never billed by mistake.
- **A resumed session stays with its provider**: tandem refuses to resume a session started with another provider URL
  or login type, or with another account of the same provider: each run records a short SHA-256 fingerprint of the key
  (12 hex characters) or of the ChatGPT account id (8), never the key itself. Sessions started before 0.4 have no
  fingerprint and cannot be resumed.

- **Worktrees.** A `--ref` review reads a temporary detached worktree under `~/.local/state/tandem/worktrees/`, created
  with the repository's hooks and fsmonitor disabled, removed when the run ends. Its AGENTS.md, CLAUDE.md and
  `.tandem/context.md` come from that commit only (a link into the live checkout is ignored). tandem records every
  worktree it creates with a random token in its git admin folder, and removes only those: `tandem worktree clean`
  never touches a worktree it did not create, one whose run is still going, one with uncommitted or untracked files,
  one not on its branch, or one whose branch is not merged into the default branch (the remote one when it exists). A
  review snapshot someone changed or committed in is kept too. Review worktrees live in a folder only you can read. A `worktree.create` command runs
  without a shell, with placeholders as whole arguments; its output is never shown.

## What is not enforced

- **Worktree creation runs code you chose.** tandem's own `git worktree add` disables the repository's hooks and
  fsmonitor, but checkout filters configured for the repository (Git LFS, for example) still run. A
  `worktree.create` command is your own tool: it runs with your rights, and the git calls it makes run the
  repository's hooks as usual.

- **Codex does not limit reads.** Its sandbox blocks writes and network, not reading: a Codex delegate can read any
  file your user can, keys in your home directory included, and send it to the model. OpenCode's rules limit reads
  to the project and deny secret paths. Prefer OpenCode for review on a machine holding secrets you would not share
  with your provider.
- **Codex tokens arrive at the end.** `max_tokens` cannot stop a Codex run midway; the timeout does. A Codex run
  stopped before it reported its usage is counted at the profile's `max_tokens` (and its price) for the day.
- **`work_deny` rules apply to OpenCode only.** Codex runs rely on its sandbox; tandem notes it in the live log.

- **A killed tandem does not leave its runner behind.** The runner starts under a small guard process (standard
  library only, started with `python -I`) that stops the runner's whole process group when tandem disappears.
- **Bounded inputs.** Runner event lines, the kept answer, `events.jsonl`, `stderr.log`, provider responses, context
  files and memory notes all have a size limit: past it, tandem skips or cuts and says so, never holds the whole
  input. A context file is never cut, only left out: the key filter needs whole text.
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

## Codex sandbox on Linux

Codex isolates commands with bubblewrap and Linux namespaces. Ubuntu 23.10 and later restrict unprivileged user
namespaces through AppArmor (`/proc/sys/kernel/apparmor_restrict_unprivileged_userns` is `1`): the sandbox then cannot
start, and every command of a Codex delegate is "denied by sandbox". `tandem doctor` runs `codex sandbox -- echo` and
reports it. tandem never changes system settings; the usual fix, with administrator rights, is an AppArmor profile that
lets bubblewrap create namespaces:

```text
# /etc/apparmor.d/bwrap
abi <abi/4.0>,
include <tunables/global>
profile bwrap /usr/bin/bwrap flags=(unconfined) {
  userns,
  include if exists <local/bwrap>
}
```

then `sudo apparmor_parser -r /etc/apparmor.d/bwrap`. Until then, keep those profiles on OpenCode.

## Reporting

Open a private security advisory on the GitHub repository.
