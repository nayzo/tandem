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

Claude is good at deciding and expensive at reading. tandem lets Claude Code hand the reading-heavy part of a task
(reviewing a big diff, mapping unfamiliar code, writing tests, a second opinion) to another model through
[OpenCode](https://opencode.ai) or [Codex CLI](https://github.com/openai/codex). Claude reads the report and decides.
The delegate never commits, and runs stay within your budget.

It works with any model your provider serves: GPT, Gemini, GLM, DeepSeek, Qwen, Kimi, or a local model through
Ollama. Mix them: a cheap model to explore, a strong one to review.

## Install

You need Claude Code, Python 3.11+, macOS, Linux or WSL, and either OpenCode 1.19+ with an OpenAI-compatible provider
(LiteLLM, OpenRouter, OpenAI, Ollama...) or Codex CLI (a provider or your ChatGPT subscription). See
[providers](docs/providers.md) for each one.

**1. Put your provider key in a private file**, not in the chat (skip it for Ollama or ChatGPT):

```bash
(umask 077 && mkdir -p ~/.config/tandem && touch ~/.config/tandem/.env)
${EDITOR:-nano} ~/.config/tandem/.env      # MY_PROVIDER_KEY=sk-...
```

**2. Install the plugin and set it up**, in Claude Code:

```text
/plugin marketplace add nayzo/tandem
/plugin install tandem@tandem
/tandem:setup
```

Setup asks for your provider and the name of the key variable, writes `~/.config/tandem/config.toml` and installs
the status line. `/tandem:doctor` checks everything afterwards.

<details>
<summary>Without the plugin</summary>

```bash
uv tool install git+https://github.com/nayzo/tandem     # or pipx
tandem init --hooks
tandem doctor
```

Don't use both for Claude: with the plugin, skip `tandem init --hooks`.
</details>

## Use it

Claude delegates on its own when a task is worth it: a review, exploring unfamiliar code, logs, tests to write, a second
opinion. It prints a `tail -f` line to follow the run, then gives its verdict. You can also ask:

> review this branch with tandem
>
> write the missing tests for src/billing in a worktree, with tandem

Say "without tandem" to keep a request in Claude. To delegate only when asked, or never:
`tandem config set delegation.mode on-demand` (or `off`).

Reviews read a temporary worktree of the commit, so you keep working on your branch meanwhile. Work runs in a new
worktree that tandem creates with git, or with your own tool (`tandem config set worktree.create "wt create {branch}"`).
`tandem worktree clean` removes them once merged.

| Command | What it does |
| --- | --- |
| `/tandem:review [base]` | cross-review your branch before a pull request |
| `/tandem:doctor` | check the setup, with a fix for each problem |
| `/tandem:cost` | what delegations cost today or this month |
| `/tandem:eco` | economy mode: delegate more when Claude's quota runs low |
| `/tandem:memory` | audit Claude's memory for the project |

The status line shows Claude's quota, economy mode, running delegations and today's spend:

```text
5h 42% (reset 12:24) | 7d 18% | eco auto | ⇄ gpt-5.2·xhigh (2), 4 today, $0.42/5.00 today
```

In a terminal, `tandem --help` lists every command.

## Configure

Setup writes a working config. Change it with `tandem configure`, `tandem config set KEY VALUE`, or by hand:

```toml
[provider]
preset = "litellm"
base_url = "https://llm-gateway.example.com"
key_env = "MY_PROVIDER_KEY"         # the variable's name, never the key

[budget]
daily = 10.0
hard = true

[profiles.review]
family = "pro"                      # newest "pro" model, never a pricier one
max_tokens = 600000
```

Profiles are tasks, not models: `explore`, `code`, `review`, `critical`. Set `runner = "codex"` on a profile to use
Codex instead of OpenCode.

Details: [configuration](docs/configuration.md), [providers](docs/providers.md), [example](examples/config.toml),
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

## Safety

`review` mode is read-only. `work` mode edits only in a linked git worktree and can't commit, push or reach the
network, but it isn't a sandbox: Claude reviews the whole diff. Your key never shows up in the chat or the logs, and
tandem talks only to your provider, with no telemetry.

Read [security](docs/security.md) before relying on it, and [privacy](docs/privacy.md) for what is sent and kept.

## Troubleshooting

- **Python too old** (macOS): `brew install python`, or set `TANDEM_PYTHON=/path/to/python3`.
- **Provider unreachable**: VPN, proxy or `base_url`. `tandem doctor` tells you which.
- **Delegation refused**: the message says why. `tandem delegate --dry-run ...` shows what would run.
- **Windows**: use WSL.
- **Anything else**: `TANDEM_DEBUG=1` shows the full error.

## Uninstall

Run `tandem uninstall` (in Claude Code: `! tandem uninstall`), then `/plugin uninstall tandem@tandem`. Your config
and history stay in `~/.config/tandem/` and `~/.local/state/tandem/`.

## Contributing

Issues and pull requests are welcome: a bug, a provider that misbehaves, a doc that is wrong, an idea. For a large
change, open an issue first. [CONTRIBUTING.md](CONTRIBUTING.md) explains the setup and the rules. Report security
issues privately, as [SECURITY.md](SECURITY.md) says.

## License

[MIT](LICENSE).
