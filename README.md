<p align="center"><img src="docs/assets/banner.svg" alt="tandem: Claude Code orchestrates. Other models do the bounded work." width="820"></p>

<p align="center">
  <a href="https://github.com/nayzo/tandem/actions/workflows/ci.yml"><img src="https://github.com/nayzo/tandem/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="https://github.com/nayzo/tandem/releases/latest"><img src="https://img.shields.io/github/v/release/nayzo/tandem?sort=semver" alt="Latest release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/nayzo/tandem" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13%20%7C%203.14-blue" alt="Python 3.11 to 3.14">
  <img src="https://img.shields.io/badge/dependencies-none-brightgreen" alt="No runtime dependencies">
  <img src="https://img.shields.io/badge/platform-macOS%20%7C%20Linux%20%7C%20WSL-lightgrey" alt="macOS, Linux, WSL">
  <a href="#as-a-claude-code-plugin-recommended"><img src="https://img.shields.io/badge/Claude%20Code-plugin-d97757" alt="Claude Code plugin"></a>
</p>

Claude Code orchestrates, other models do bounded work through [OpenCode](https://opencode.ai) or
[Codex CLI](https://github.com/openai/codex), within budgets you set.

Claude is good at deciding and expensive at reading. tandem lets Claude hand a bounded, token-heavy task (review a large
diff, map unfamiliar code, write tests in a worktree, give a second opinion) to a model of your provider, then read a
short report and decide. Claude keeps the last word; the delegate never commits.

**Quick start**, in Claude Code (needs Python 3.11+ and [OpenCode](https://opencode.ai) or
[Codex CLI](https://github.com/openai/codex)):

```text
/plugin marketplace add nayzo/tandem
/plugin install tandem@tandem
/tandem:setup
```

Then ask Claude to "review this branch with tandem", or run `/tandem:review`. Details in [Install](#install).

## How it works

```mermaid
sequenceDiagram
    autonumber
    actor You
    participant C as Claude Code
    participant T as tandem
    participant O as OpenCode or Codex
    participant M as Model of your provider
    You->>C: "review this branch"
    C->>C: decides it is worth delegating, writes a brief
    C->>T: tandem delegate --mode review --profile review
    T->>T: checks, picks model and effort, reserves budget
    T->>O: opencode run or codex exec, per-run config
    loop until done, timeout or token cap
        O->>M: prompt and tool results
        M-->>O: reads, greps, git diff...
    end
    O-->>T: events
    T-->>You: live.log, follow it with tail -f
    T-->>C: result.md, short report
    C->>C: verifies what matters
    C-->>You: verdict, Claude keeps the last word
```

What a single delegation goes through before the model sees anything:

```mermaid
flowchart LR
    A[brief] --> B{guards}
    B -->|"work mode outside a linked worktree,<br/>missing attachment, foreign session"| X[refused, exit 2]
    B --> C[pick model and effort<br/>from the profile]
    C -->|"not allowed, too expensive"| X
    C --> D{budget and<br/>max_parallel}
    D -->|over the hard limit| Y[refused, exit 1]
    D --> E[reserve the worst case]
    E --> F[run OpenCode or Codex<br/>review: read-only<br/>work: worktree only]
    F --> G[report, real cost,<br/>reservation released]
```

1. Claude writes a brief and runs `tandem delegate --mode review|work --profile <p> ...` in the background.
2. tandem picks the model and reasoning effort from the profile, checks your allowlists and daily budget, and starts
   `opencode run` with a per-run config: tandem's agents, their permissions, the model, and the project's config off.
3. You follow it live (`tail -f <run dir>/live.log`); Claude reads `result.md`, verifies what matters and decides.
4. Profiles name tasks, not models: `explore`, `code`, `review`, `critical`. When your provider adds or removes models,
   tandem follows the family you chose, adopts a newer version only if it is not more expensive, and proposes the rest.

## Install

Requirements: Python 3.11+, macOS or Linux, Claude Code, and at least one runner. tandem works in Claude Code only
(terminal, desktop or IDE): it runs local programs, so it does nothing in claude.ai chat or Cowork.

- [OpenCode](https://opencode.ai) 1.19+ with an API key for an OpenAI-compatible provider (a LiteLLM gateway,
  OpenRouter, OpenAI, a local Ollama...);
- or [Codex CLI](https://github.com/openai/codex), with the same kind of provider or your ChatGPT subscription
  (`codex login`). Set `runner = "codex"` on the profiles that should use it.

### As a Claude Code plugin (recommended)

In Claude Code:

```text
/plugin marketplace add nayzo/tandem
/plugin install tandem@tandem
/tandem:setup
```

The plugin brings the skill, the economy hooks, the `tandem` command (Claude runs it from its own folder with your
Python) and `/tandem:setup`, `/tandem:review`, `/tandem:memory`, `/tandem:doctor`, `/tandem:cost`, `/tandem:eco`. `/tandem:review` cross-reviews
your branch before a pull request: a delegate reviews the whole diff while Claude checks the risky parts, then Claude
gives one verdict. `/tandem:setup` checks your machine,
writes your config on first use and installs the status line, the one thing a plugin cannot set itself. Put your
provider key in `~/.config/tandem/.env` yourself before (see the package install below), never in the chat. `/plugin update tandem`
updates everything at once; your config in `~/.config/tandem/` is never touched.

### As a Python package

For `tandem` in your own terminal, or without the plugin:

```bash
uv tool install git+https://github.com/nayzo/tandem     # or: pipx install git+https://github.com/nayzo/tandem
(umask 077 && mkdir -p ~/.config/tandem && touch ~/.config/tandem/.env && chmod 600 ~/.config/tandem/.env)
${EDITOR:-nano} ~/.config/tandem/.env                    # one line: MY_PROVIDER_KEY=..., out of your shell history
tandem init                                              # detects OpenCode and Codex, asks for the provider, writes ~/.config/tandem/config.toml
tandem doctor                                            # checks OpenCode, the provider and each profile
```

The key file is private to you; you can export the variable in your shell instead.

Use one install for Claude: with the plugin, do not also run `tandem init --hooks` (`tandem doctor` warns when both
are there). The package alone in your terminal next to the plugin is fine.

### Uninstall

Run `tandem uninstall` first (from Claude Code: `! tandem uninstall`): it gives your own status line back and removes
what init installed. Then `/plugin uninstall tandem@tandem`, or `uv tool uninstall tandem-delegate` for the package.
If you removed the plugin first, your status line still works: tandem's launcher runs your own line once the plugin
is gone. `tandem uninstall` from the package cleans up; by hand, put your own command back as `statusLine.command` in
`~/.claude/settings.json` (it is the part after `--wrap`).
Your config (`~/.config/tandem/`) and run history (`~/.local/state/tandem/`) stay until you delete them.

### Troubleshooting

- **`needs Python 3.11 or newer`**: macOS ships an older `python3`. Install a recent one (`brew install python` or
  `uv python install 3.13`), or point tandem at it with `TANDEM_PYTHON=/path/to/python3` in your shell profile.
- **Provider unreachable (exit 3)**: a VPN or proxy in the way, or a wrong `base_url`; `tandem doctor` shows which.
  Set `unreachable_hint` in `[provider]` to tell your team what to check.
- **Windows**: use WSL. Native Windows is not supported (tandem relies on POSIX locks and signals).
- **Nothing happens on `/tandem:*`**: run `tandem doctor`; with the plugin, restart Claude Code after an update.

### Status line and economy mode

`tandem init --hooks` (package) or `/tandem:setup` (plugin) installs the status line. The status line shows Claude's quota (5 hours
and week, with the reset time), the economy mode, running delegations (`⇄ gpt-5.2·xhigh (2)`: the model and effort of the
longest-running one, yellow for `xhigh` and `max`, then how many run in all; `⇄ idle` when none), and today's estimated spend against your daily
budget (`$0.42/5.00 today`, yellow from 80 %, red past it). Economy mode turns on by itself at 75 % of the 5-hour
window or 85 % of the week; change the thresholds in `[eco]` or with `tandem configure`. `tandem uninstall` removes exactly what init installed.

Then ask Claude for something worth delegating ("review this branch with tandem"). The skill tells Claude when and
how to delegate.

## Commands

| Command | What it does |
| --- | --- |
| `/tandem:setup`, `/tandem:review [base]`, `/tandem:memory`, `/tandem:doctor`, `/tandem:cost`, `/tandem:eco` | the plugin's commands, inside Claude Code |
| `tandem init` / `uninstall` | write your config from the provider's catalog, link the Claude skill, optional hooks (`--statusline`: the status line without the hooks) |
| `tandem doctor [--probe MODEL]` | check everything; list models, prices, what each profile resolves to, proposals |
| `tandem models sync` | refresh the catalog now (it refreshes itself every 24 h) and list proposals |
| `tandem delegate ... [--dry-run]` | run one delegation (used by Claude); `--dry-run` shows the provider, model, files sent, access and budget, and stops |
| `tandem memory audit` | mechanical checks of Claude's memory for the project |
| `tandem runs [--prune DAYS]`, `tandem cost [--month]` | history and estimated cost by model and profile; `--prune` deletes old briefs, logs and reports and keeps their cost record |
| `tandem config show [--profiles]` | effective configuration and where each value comes from |
| `tandem configure` | change profiles and Codex settings interactively, with the choices that fit your machine |
| `tandem config set KEY VALUE` / `unset KEY` | the same in one line, e.g. `tandem config set profiles.code.runner codex` |
| `tandem eco on/off/auto` | economy mode: Claude delegates more when its own quota runs low |

## OpenCode or Codex

Each profile names its runner; you can mix them (OpenCode for reviews, Codex for work in a worktree...).

```mermaid
flowchart LR
    P[profile] -->|runner = opencode| O[OpenCode<br/>permission rules<br/>reads limited to the project]
    P -->|runner = codex| C[Codex CLI<br/>OS sandbox<br/>no network, no writes in review]
    O --> K[your provider<br/>API key, priced]
    C --> K
    C -->|auth = chatgpt| S[your ChatGPT subscription<br/>tokens counted, no price]
```

OpenCode limits what the delegate reads; Codex's sandbox is stronger on writes and network but lets it read any file
your user can. See [docs/security.md](docs/security.md).

## Shared memory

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
- `tandem memory audit`, run in a project, checks its memory without any model (`tandem doctor` runs the quick part): an index too
  long or too heavy (Claude Code loads only its start, and it travels with every delegation), notes it names that are
  gone, notes it no longer names, broken `[[links]]`, project notes whose latest date is old, notes with close
  descriptions, lines copied from the project's `CLAUDE.md` or `AGENTS.md` or your own `CLAUDE.md`, long notes, unreadable
  notes. Limits are in `[memory]`.
- `/tandem:memory` goes further: a delegate reads every note and proposes merges, contradictions to settle, stale
  facts and cuts; Claude checks them and applies only what you approve, after a backup. The index stays fast with
  one short line per note saying when to read it; a few headings by topic help, sub-folders do not.

## Configuration

Your settings live in `~/.config/tandem/config.toml`: provider, allowed models and efforts, profiles, daily budget,
extra permissions. A repository may share context for delegates in an optional `.tandem/context.md`; it can never
change models, budgets or permissions, and you can extend or replace it locally. See
[docs/configuration.md](docs/configuration.md), [docs/providers.md](docs/providers.md) and
[examples/config.toml](examples/config.toml).

## Safety

`review` mode is read-only by allowlist. `work` mode only runs in a linked git worktree and denies commits, pushes,
network and secrets, but it is not a sandbox: review the whole diff. Budgets are estimates from catalog prices. A
session is resumed only with the same provider and the same account (a short fingerprint of the key is recorded, never
the key). An unexpected failure prints one fixed line; `TANDEM_DEBUG=1` shows the details. Read
[docs/security.md](docs/security.md) before trusting it with anything.

## What tandem sends, keeps and changes

- **Sent to your provider**, through OpenCode or Codex, only when Claude delegates: the brief Claude wrote, the
  project's `AGENTS.md` and `CLAUDE.md`, Claude's memory index for that project, `.tandem/context.md` and your
  personal context for the project (`~/.config/tandem/projects/<project>.md`), your `always_attach` files, the files passed with `--attach`, and whatever the delegate reads while it works: project
  files, this project's memory notes and your `review_dirs` in review mode (secret-looking files are refused under
  OpenCode; Codex can read any of your files). The provider is the one you configure; tandem has no server of its own
  and no telemetry.
- **Other network calls**, all to your provider: its model list and prices (`/v1/models`, `/model/info` for LiteLLM,
  `/api/tags` for Ollama), cached 24 hours (`catalog_ttl_hours`); with `tandem doctor --probe MODEL` only, a few
  tiny test requests that check which parameters the model accepts; and, from the status line, a TCP connection to the provider's host at most once a minute to show whether
  it is reachable. Nothing is sent in that check.
- **Read from your machine:** your provider key from the environment or `~/.config/tandem/.env` (of the variables in that file, only
  the key is passed to the runner, and not even that to Codex on a ChatGPT subscription; your shell environment is
  passed as is, except the provider key, which Codex on a ChatGPT subscription never gets), Claude Code's quota from its status line input, and its plugin list.
- **Kept on disk**, in `~/.local/state/tandem/` (or `$XDG_STATE_HOME/tandem`; delegation folders readable by you
  only): each delegation's brief, live log, events and report, until you run `tandem runs --prune DAYS`, and its
  record (title, model, tokens, cost, paths, session id, a short fingerprint of the account), kept for costs; the model catalog cache; economy mode state. The provider key
  is masked in everything tandem writes.
- **Changed outside its own folders:** only `~/.claude/settings.json`, and only when you ask (`/tandem:setup`,
  `tandem init`): the status line entry, and with the package's `--hooks` two hooks; the package's `tandem init`
  also links the skill into `~/.claude/skills/`. Every
  change is preceded by a backup, the plugin then keeps the status line pointed at its current version, and
  `tandem uninstall` restores what was there. tandem never changes Claude's permissions.
- **Hooks of the plugin:** at session start, the status line path refresh above, adding `-P` to tandem commands older
  versions installed, and a one-line notice to you on the economy mode state; on each prompt, one line added to
  Claude's context when economy mode is on, nothing otherwise.

## License

MIT
