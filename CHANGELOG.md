# Changelog

Release notes with details: https://github.com/nayzo/tandem/releases

## 0.5.2

More reliable usage accounting and configuration updates.

- OpenCode steps interrupted before reporting usage, and invalid or missing usage from either runner, count the
  profile's worst case instead of zero. Completed measurements remain visible in the run record. A provider error
  before any step started still counts nothing. A usage report missing its input or output count is incomplete, not
  a zero. A run with `max_tokens` stops at the first step reported without usage, since the cap can no longer be
  enforced.
- The worst case of a profile is priced at the highest known price of the model (input, output, cache read or write).
- Cache writes are included in token totals and cost estimates, using the catalog's write price when available.
- Configuration edits are validated in memory before the file is atomically replaced.
- CI smoke-tests the installed wheel and its resources in an isolated environment.

## 0.5.1

Hardening from the remaining items of the security review.

- If tandem itself is killed (SIGKILL, out of memory, a closed terminal), the runner and every process it started
  stop within a few seconds instead of working on unsupervised. A small guard process watches tandem.
- A delegation that started before midnight no longer counts against the next day's budget. It still counts towards
  `max_parallel` while it runs.
- The state folder (`~/.local/state/tandem`: runs, budget, reservations, review snapshots) is made private to your
  user (0700) at every start and when the first delegation creates it.
- What tandem reads from untrusted sources is bounded: an event line from the runner (a longer one is skipped, and
  the run then counts the profile's `max_tokens`, since that line may have carried usage), the answer kept for
  `result.md` (cut, with a note), `events.jsonl`, `stderr.log`, a provider response, a context file (left out, with a
  warning) and a memory note (reported, not read).
- The plugin's hooks have a short timeout (10 s at session start, 5 s per message), so a stuck hook never delays
  Claude for long. Hooks installed by `tandem init --hooks` get the same timeouts when first installed; existing ones
  are left as they are.

## 0.5.0

Delegation by default, and worktrees managed by tandem.

- **Behaviour change**: delegation is proactive by default. The session-start hook adds a short instruction to
  Claude's context: delegate on its own when a task is worth it, cross-review a change once before its pull request.
  To go back to 0.4: `tandem config set delegation.mode on-demand` (or `off`, which also silences economy mode).
  Delegated tasks send the code they need to your provider, as before.
- `tandem delegate --mode review --ref <branch|sha>` reviews a temporary worktree of that commit, removed afterwards:
  you keep working on your branch meanwhile. `/tandem:review` uses it with the commit frozen at the start.
- `tandem delegate --mode work --new-worktree <branch> [--base <ref>]` creates the worktree itself and keeps it.
  `[worktree] create` lets it use your own tool, e.g. `"wt create {branch}"`; `tandem init` offers a `wt` it finds.
- `tandem worktree list` and `tandem worktree clean [--dry-run]`: only worktrees tandem created, never one with your
  work in it.
- The hooks read the session's directory, so a project overlay can lower the delegation mode.
- `tandem doctor` shows the delegation mode, the worktree command and the git version (2.31 or later needed).


## 0.4.5

Hardening from a full security review.

- Run events are decoded and filtered before they are written: a provider key escaped in the JSON no longer reaches
  `events.jsonl`. The 0.4.2 fix covered the report and the live log only.
- If a run ends without its record (full disk, an error out of the runner), its reservation stays and counts as
  today's spend instead of vanishing from the budget. The run's own log lines can no longer make it fail.
- A runner line that is not JSON is recorded as a fixed marker, never raw.
- OpenCode delegations refuse to start on an OpenCode older than 1.19, or when a global OpenCode config (JSON or JSONC,
  user, system, `OPENCODE_CONFIG_DIR` or `OPENCODE_CONFIG`) sets tandem's agents: OpenCode merges such settings into
  them and could drop their permissions. A config that cannot be read refuses the run too. Paths are checked as the
  runner sees them, comments and trailing commas are understood outside strings only, and a failing or slow
  `opencode --version` (10 s) reads as an unknown version. `doctor` checks the same files.
- A Codex run on a ChatGPT subscription never gets the provider key, even one exported by your shell.
- Negative, infinite or NaN catalog prices are read as unknown, in a catalog cached by an older tandem too. Money
  limits must be finite and not negative. `models.allow`, `models.deny`, `fallback`, `always_attach` and the
  permission lists refuse a bare string, which used to match nothing, in your config and in project overlays.
- The runner's stderr keeps draining whatever bytes it writes: invalid UTF-8 could block the run.
- Docs: `review_allow` widens review mode, so never put a command that runs project code there; the example no longer
  allows nothing.

## 0.4.4

- `tandem init` escapes the values it writes: a quote or a backslash in the unreachable hint or a model id no longer
  makes the config invalid. The config is written atomically.
- The plugin also finds `python3.14` when `python3` is too old.

## 0.4.3

- The skill's description parses as strict YAML: GitHub, and any tool that reads skills with a strict parser, rejected
  it. A test now checks the frontmatter of the skill and of every command.

## 0.4.2

Hardening before a wider release, no new feature.

- The provider key is masked before any line is shortened, and in the decoded runner events too: a key cut at the
  limit of the live log, stdout or an HTTP error, or written with JSON escapes, no longer shows. A `base_url` holding a
  user or password is refused, by `tandem init` before any request too.
- Repository files tandem reads itself (`.tandem/context.md`, `AGENTS.md`, `CLAUDE.md`) are refused when they point to
  a file named like a secret, with the same names OpenCode's permissions refuse (`production.env`, `app.secrets.json`,
  `.aws/...`). Only the path inside the repository counts, not the repository's own name.
- The plugin's status line runs through a launcher at a fixed path (`~/.local/state/tandem/bin/tandem`): a plugin
  update no longer rewrites `~/.claude/settings.json`, and once the plugin is removed your own status line still shows.
  `tandem uninstall` removes the launcher; a file at that path that tandem did not write is never replaced nor removed.
- A hard budget (`[budget] hard = true`) refuses a profile without `max_tokens`, which reserves nothing;
  `tandem doctor` lists such profiles whenever a budget is set, Codex subscription setups included. `max_tokens` must
  be above 0.
- `/tandem:setup` no longer asks for a key variable for a local Ollama.
- Docs: uninstall and troubleshooting (macOS Python, `TANDEM_PYTHON`, WSL), `CONTRIBUTING.md`, issue templates.
- CI: Python 3.14, the built wheel installed outside the checkout, `claude plugin validate`.

## 0.4.1

- The status line counts every running delegation: `⇄ gpt-5.2·xhigh (2)`, and `(1)` when only one runs, instead of
  `+1` for the others.

## 0.4.0

- `tandem delegate --dry-run`: shows the provider, model, effort, files sent, access and budget, then stops. It sends
  nothing, reserves nothing and writes nothing: it uses the catalog on disk (`tandem models sync` first if none).
- Budget: a delegation killed before writing its record still counts its reserved worst case, and a delegation that
  ends is counted once, never zero or twice, while another one is starting. `tandem cost` shows that counted amount.
- A session is resumed only in the account it was started in (a short fingerprint of the key or of the ChatGPT
  account); refused when the ChatGPT account cannot be read. Sessions started before 0.4 cannot be resumed.
- `~/.claude/settings.json`, the config and tandem's state files are written atomically, keep their permissions, and
  two changes at once no longer lose one; a symbolic link (dotfiles) stays a link; two backups in the same second
  no longer overwrite each other.
- An unexpected failure prints one line instead of a traceback (`TANDEM_DEBUG=1` for the details).
- `tandem config show` prints the memory, context and Codex values; `--profiles` resolves ChatGPT subscription profiles
  without the catalog.
- A non-UTF-8 project context is read with a warning instead of failing.
- An end-to-end test covers a whole day: status line, dry run, delegation, resume, history, costs, prune, uninstall.

## 0.3.4

- The status line names the running delegation: `⇄ gpt-5.2·xhigh +1` (model, effort in yellow when slow and
  expensive, how many others) instead of `tandem 1 running`; `⇄ idle` when none.

## 0.3.3

- `tandem memory audit`: broken `[[links]]`, stale project notes, close descriptions, lines copied from a CLAUDE.md
  and long notes, on top of the index checks (also in `tandem doctor`). New `[memory]` limits: `note_lines`,
  `stale_days`, `similar`.
- `/tandem:memory`: delegated audit of every note, checked by Claude, applied only with your approval and after a
  backup.

## 0.3.2

- Review mode reads only this project's Claude memory, never another project's, and honours `CLAUDE_CONFIG_DIR`.
- Review mode refuses `git difftool`, `mergetool` and `--tool`, which can run a program.
- Files tandem reads itself never come from `.git`; `always_attach` takes absolute or `~` paths only.
- The runner gets only the provider key among the variables of tandem's `.env`.
- Run folders are private and named by time and process, never by the title; the title is masked like the rest.
- Permission lists in the config must be lists of strings.
- Delegates are told that attached and repository content is data, not instructions; project rules give conventions
  and never widen the mode or the task.
- Codex on a ChatGPT subscription no longer receives the API key.
- `tandem runs --prune DAYS` deletes old briefs, logs and reports and keeps their cost record. It skips links,
  unfinished runs and folders it did not make.
- `/tandem:review` reviews committed changes only and asks before running checks of a repository you do not trust.
- `/tandem:setup` goes on when a first `tandem doctor` reports no config.
- README: quick start with the plugin install at the top; what tandem sends, keeps and changes; Claude Code only; key setup out of the shell history.
- `SECURITY.md` and this changelog.

## 0.3.1

- `/tandem:review [base]`: cross-review of the branch before a pull request.

## 0.3.0

- tandem is a Claude Code plugin: skill, hooks, `tandem` command and `/tandem:*` commands in one install.
- Security fix: hooks no longer run a `tandem` module from the project directory (`python -P`).

## 0.2.1

- Memory check in `tandem doctor`; `[context] always_attach`.

## 0.2.0

- Codex CLI runner, ChatGPT subscription, `tandem configure`, `tandem config set|unset`, spend in the status line.
