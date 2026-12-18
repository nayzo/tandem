# tandem

Claude Code orchestrates, other models do bounded work through [OpenCode](https://opencode.ai), within budgets you set.

Claude is good at deciding and expensive at reading. tandem lets Claude hand a bounded, token-heavy task (review a large
diff, map unfamiliar code, write tests in a worktree, give a second opinion) to a model of your provider, then read a
short report and decide. Claude keeps the last word; the delegate never commits.

## How it works

1. Claude writes a brief and runs `tandem delegate --mode review|work --profile <p> ...` in the background.
2. tandem picks the model and reasoning effort from the profile, checks your allowlists and daily budget, and starts
   `opencode run` with a per-run config: tandem's agents, their permissions, the model, and the project's config off.
3. You follow it live (`tail -f <run dir>/live.log`); Claude reads `result.md`, verifies what matters and decides.
4. Profiles name tasks, not models: `explore`, `code`, `review`, `critical`. When your provider adds or removes models,
   tandem follows the family you chose, adopts a newer version only if it is not more expensive, and proposes the rest.

## Install

Requirements: Python 3.11+, macOS or Linux, [OpenCode](https://opencode.ai) 1.19+, Claude Code, an API key for an
OpenAI-compatible provider (a LiteLLM gateway, OpenRouter, OpenAI, a local Ollama...).

```bash
uv tool install git+https://github.com/nayzo/tandem     # or: pipx install git+https://github.com/nayzo/tandem
echo 'MY_PROVIDER_KEY=...' >> ~/.config/tandem/.env      # or export it in your shell
tandem init                                              # asks for the provider, writes ~/.config/tandem/config.toml
tandem doctor                                            # checks OpenCode, the provider and each profile
```

`tandem init --hooks` also installs a status line (Claude's quota, economy mode, running delegations) and the economy
hooks. `tandem uninstall` removes exactly what init installed.

Then ask Claude for something worth delegating ("review this branch with tandem"). The skill linked by `init` tells
Claude when and how to delegate.

## Commands

| Command | What it does |
| --- | --- |
| `tandem init` / `uninstall` | write your config from the provider's catalog, link the Claude skill, optional hooks |
| `tandem doctor [--probe MODEL]` | check everything; list models, prices, what each profile resolves to, proposals |
| `tandem models sync` | refresh the catalog now (it refreshes itself every 24 h) and list proposals |
| `tandem delegate ...` | run one delegation (used by Claude) |
| `tandem runs`, `tandem cost [--month]` | history and estimated cost by model and profile |
| `tandem config show [--profiles]` | effective configuration and where each value comes from |
| `tandem eco on/off/auto` | economy mode: Claude delegates more when its own quota runs low |

## Configuration

Your settings live in `~/.config/tandem/config.toml`: provider, allowed models and efforts, profiles, daily budget,
extra permissions. A repository may share context for delegates in an optional `.tandem/context.md`; it can never
change models, budgets or permissions, and you can extend or replace it locally. See
[docs/configuration.md](docs/configuration.md), [docs/providers.md](docs/providers.md) and
[examples/config.toml](examples/config.toml).

## Safety

`review` mode is read-only by allowlist. `work` mode only runs in a linked git worktree and denies commits, pushes,
network and secrets, but it is not a sandbox: review the whole diff. Budgets are estimates from catalog prices. Read
[docs/security.md](docs/security.md) before trusting it with anything.

## License

MIT
