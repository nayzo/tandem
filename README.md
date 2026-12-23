<p align="center"><img src="docs/assets/banner.svg" alt="tandem: Claude Code orchestrates. Other models do the bounded work." width="820"></p>

<p align="center">
  <a href="https://github.com/nayzo/tandem/actions/workflows/ci.yml"><img src="https://github.com/nayzo/tandem/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI"></a>
  <a href="https://github.com/nayzo/tandem/releases/latest"><img src="https://img.shields.io/github/v/release/nayzo/tandem?sort=semver" alt="Latest release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/nayzo/tandem" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/python-3.11%20%7C%203.12%20%7C%203.13%20%7C%203.14-blue" alt="Python 3.11 to 3.14">
  <img src="https://img.shields.io/badge/dependencies-none-brightgreen" alt="No runtime dependencies">
  <img src="https://img.shields.io/badge/platform-macOS%20%7C%20Linux%20%7C%20WSL-lightgrey" alt="macOS, Linux, WSL">
  <a href="#install"><img src="https://img.shields.io/badge/Claude%20Code-plugin-d97757" alt="Claude Code plugin"></a>
</p>

**tandem lets Claude Code hand token-heavy work to another model, and keep the last word.**

Claude is good at deciding and expensive at reading. With tandem, Claude delegates a bounded task (review a large
diff, map unfamiliar code, write tests in a worktree, give a second opinion) to a model of your provider through
[OpenCode](https://opencode.ai) or [Codex CLI](https://github.com/openai/codex). It reads a short report, checks what
matters and decides. The delegate never commits, and every run stays within the budgets you set.

## Contents

- [Install](#install)
- [Use it](#use-it)
- [Configure](#configure)
- [How it works](#how-it-works)
- [Safety and privacy](#safety-and-privacy)
- [Troubleshooting](#troubleshooting)
- [Uninstall](#uninstall)

## Install

**You need:** Claude Code (terminal, desktop or IDE), Python 3.11+, macOS, Linux or WSL, and one runner:

- [OpenCode](https://opencode.ai) 1.19+ with an API key for an OpenAI-compatible provider (a LiteLLM gateway,
  OpenRouter, OpenAI, a local Ollama...);
- or [Codex CLI](https://github.com/openai/codex), with such a provider or your ChatGPT subscription (`codex login`).

tandem runs local programs, so it works in Claude Code only, not in claude.ai chat.

### 1. Store your provider key

Skip this step for a local Ollama or a ChatGPT subscription. The key goes in a file only you can read, never in the
chat:

```bash
(umask 077 && mkdir -p ~/.config/tandem && touch ~/.config/tandem/.env && chmod 600 ~/.config/tandem/.env)
${EDITOR:-nano} ~/.config/tandem/.env      # one line, e.g. MY_PROVIDER_KEY=sk-...
```

Exporting the variable in your shell profile works too.

### 2. Install the plugin

In Claude Code:

```text
/plugin marketplace add nayzo/tandem
/plugin install tandem@tandem
```

<details>
<summary>Without the plugin: the Python package</summary>

For `tandem` in your own terminal, or if you do not use plugins:

```bash
uv tool install git+https://github.com/nayzo/tandem     # or: pipx install git+https://github.com/nayzo/tandem
tandem init --hooks                                      # asks for the provider, writes the config, links the skill, installs the status line
tandem doctor
```

Use one install for Claude: with the plugin, do not also run `tandem init --hooks` (`tandem doctor` warns when both
are there). The package alone in your terminal next to the plugin is fine.
</details>

### 3. Set it up

```text
/tandem:setup
```

Claude asks for your provider (`litellm`, `openrouter`, `openai`, `ollama`, `custom`, or `none` for a ChatGPT
subscription only), its URL and the name of the variable that holds the key, never the key itself. It then writes
`~/.config/tandem/config.toml` from the provider's model catalog and installs the status line.

### 4. Check

```text
/tandem:doctor
```

It checks the runners, the provider and what model each profile resolves to, and gives a fix for each problem.

Updates: `/plugin update tandem`. Your config in `~/.config/tandem/` is never touched.

## Use it

Ask Claude for something worth delegating, in your own words:

> review this branch with tandem
>
> ask the other model where the session cookie is set, in this repo and in ../api
>
> write the missing tests for src/billing in a worktree, with tandem

The skill tells Claude when a task is worth delegating and how to write the brief. Claude announces each delegation
with a `tail -f` line to follow it live, then gives you its verdict.

**Commands in Claude Code**

| Command | What it does |
| --- | --- |
| `/tandem:review [base]` | cross-review your branch before a pull request: a delegate reviews the whole diff, Claude checks the risky parts, one verdict |
| `/tandem:doctor` | check everything, with a fix per problem |
| `/tandem:cost` | what delegations cost today, or this month |
| `/tandem:eco` | economy mode: Claude delegates more when its own quota runs low |
| `/tandem:memory` | audit Claude's memory for the project and propose fixes |
| `/tandem:setup` | first config and status line; run it again after changing provider |

**Status line**

```text
5h 42% (reset 12:24) | 7d 18% | eco auto | ⇄ gpt-5.2·xhigh (2), 4 today, $0.42/5.00 today
```

Claude's quota with its reset time, the economy mode, the running delegations (model and effort of the longest one,
then how many), and today's estimated spend against your daily budget (yellow from 80 %, red past it). Economy mode
turns on by itself at 75 % of the 5-hour window or 85 % of the week.

**In a terminal**, `tandem --help` lists every command and `tandem <command> --help` its options. The ones you will
use most: `tandem doctor`, `tandem cost [--month]`, `tandem runs [--prune DAYS]`, `tandem config show`,
`tandem configure`.

## Configure

`/tandem:setup` writes a working config. Change it with `tandem configure` (interactive),
`tandem config set KEY VALUE`, or by editing `~/.config/tandem/config.toml`:

```toml
[provider]
preset = "litellm"
base_url = "https://llm-gateway.example.com"
key_env = "MY_PROVIDER_KEY"         # the name of the variable, never the key

[budget]
daily = 10.0                        # estimated cost per day
hard = true                         # refuse a delegation over budget

[profiles.review]
family = "pro"                      # follows the newest "pro" model, never a pricier one
max_tokens = 600000
```

**Profiles name tasks, not models:** `explore` (cheap, fast), `code` (mechanical work in a worktree), `review` (pull
requests, audits) and `critical` (second opinion where a wrong answer is expensive). When your provider adds or
removes models, tandem follows the family you chose, adopts a newer version only if it is not more expensive, and
proposes the rest in `tandem doctor`.

**OpenCode or Codex**, per profile (`runner = "codex"`): OpenCode limits what the delegate may read; Codex runs in an
OS sandbox, stronger on writes and network, but it can read any file your user can.

More: [every setting](docs/configuration.md), [providers](docs/providers.md), [a full example](examples/config.toml),
[shared memory](docs/memory.md).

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

1. Claude writes a brief and runs `tandem delegate` in the background, in `review` mode (read-only) or `work` mode
   (edits in a linked git worktree only).
2. tandem picks the model and effort from the profile, checks your allowlists, the daily budget and `max_parallel`,
   reserves the worst case, and starts the runner with a per-run config.
3. You follow it live; Claude reads the report, verifies what matters and decides. Durable facts the delegate learned
   go back to Claude, who alone writes its [memory](docs/memory.md).

## Safety and privacy

- `review` mode is read-only by allowlist. `work` mode runs only in a linked git worktree and denies commits, pushes,
  network and secrets, but it is not a sandbox: Claude reviews the whole diff.
- A repository cannot change models, budgets or permissions. Secret-looking files are refused under OpenCode.
- Your provider key never appears in the chat, the logs or the reports. tandem has no server and no telemetry: it
  talks only to the provider you configure.
- Budgets are estimates from catalog prices, checked before each run.

Read [docs/security.md](docs/security.md) before trusting it with anything, and [docs/privacy.md](docs/privacy.md)
for exactly what is sent, kept and changed.

## Troubleshooting

- **`needs Python 3.11 or newer`**: macOS ships an older `python3`. Install a recent one (`brew install python` or
  `uv python install 3.13`), or set `TANDEM_PYTHON=/path/to/python3` in your shell profile.
- **Provider unreachable (exit 3)**: a VPN or proxy in the way, or a wrong `base_url`; `tandem doctor` shows which.
  Set `unreachable_hint` in `[provider]` to tell your team what to check.
- **A delegation is refused**: the message says why (budget, model not allowed, OpenCode too old, a global OpenCode
  config that sets tandem's agents). `tandem delegate --dry-run ...` shows what would run, without running it.
- **Nothing happens on `/tandem:*`**: run `tandem doctor`; restart Claude Code after an update.
- **Windows**: use WSL. Native Windows is not supported (tandem relies on POSIX locks and signals).
- Unexpected errors print one fixed line; `TANDEM_DEBUG=1` shows the details.

## Uninstall

1. `tandem uninstall` (from Claude Code: `! tandem uninstall`): gives your own status line back and removes what
   setup installed.
2. `/plugin uninstall tandem@tandem`, or `uv tool uninstall tandem-delegate` for the package.

If you removed the plugin first, your status line keeps working: tandem's launcher runs your own line once the plugin
is gone. Your config (`~/.config/tandem/`) and history (`~/.local/state/tandem/`) stay until you delete them.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Security issues: [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE)
