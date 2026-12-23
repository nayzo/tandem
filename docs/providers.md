# Providers

tandem talks to any OpenAI-compatible API. The preset decides where the model list and the prices come from.

| Preset | Models from | Prices | Default URL and key variable |
| --- | --- | --- | --- |
| `litellm` | `/v1/models`, then `/model/info` | from the gateway's model info | your gateway, `LITELLM_API_KEY` |
| `openrouter` | `/v1/models` | included | `https://openrouter.ai/api`, `OPENROUTER_API_KEY` |
| `openai` | `/v1/models` | unknown | `https://api.openai.com`, `OPENAI_API_KEY` |
| `ollama` | `/api/tags` | zero | `http://localhost:11434`, no key |
| `custom` | `/v1/models` | unknown unless listed | yours |

With unknown prices, use `[budget] daily_tokens` and `max_tokens`; a model with an unknown price passes a profile's
`max_price` only when it is in `[models] allow`.

## A company LiteLLM gateway

```toml
[provider]
preset = "litellm"
base_url = "https://llm-gateway.example.com"
key_env = "LLM_GATEWAY_KEY"
unreachable_hint = "Is your VPN on?"
```

```bash
(umask 077 && mkdir -p ~/.config/tandem && touch ~/.config/tandem/.env && chmod 600 ~/.config/tandem/.env)
${EDITOR:-nano} ~/.config/tandem/.env   # LLM_GATEWAY_KEY=<your key>, kept out of your shell history
tandem init --yes --preset litellm --base-url https://llm-gateway.example.com --key-env LLM_GATEWAY_KEY \
  --unreachable-hint "Is your VPN on?"
```

A team can agree on families (for example `explore = lite`, `review = pro`) and on budgets, and each developer keeps
their own config: nothing is imposed through the repository.

When the gateway removes a model, profiles that follow a family move to another version of it, pinned profiles fall
back or fail as configured, and `tandem doctor` says what happened.

## OpenRouter

```bash
tandem init --yes --preset openrouter --key-env OPENROUTER_API_KEY
```

OpenRouter ids look like `acme/acme-4.1-fast`; the default `family_pattern` ignores the `acme/` prefix.

One key gives you GPT, Gemini, GLM, DeepSeek, Qwen and others. Ids without a version-family shape, like
`z-ai/glm-5.4`, are never picked on their own: pin them on a profile.

```toml
[profiles.explore]
model = "z-ai/glm-5.4"
```

The delegate works through tools (read, grep, shell): pick a model that handles tool calls well, and try it on a
small task first.

## Codex with a ChatGPT subscription

No API key and no provider needed: install Codex CLI, run `codex login`, then
`tandem init --preset none --codex-auth chatgpt --codex-model <a model of your plan>` (or `tandem init` and answer
`none`). By hand, the config looks like:

```toml
[runners.codex]
auth = "chatgpt"

[profiles.review]
runner = "codex"
model = "a-model-id"   # one your subscription offers
```

Profiles left on OpenCode still use the `[provider]`. `tandem doctor` checks the Codex binary and the login.

## Codex through your provider

With `auth = "api"` (the default) Codex uses the `[provider]` and its key, read from the variable named by
`key_env`; prices come from the catalog as for OpenCode. Codex only speaks the Responses API: your provider must offer
`/v1/responses` (LiteLLM, OpenAI and OpenRouter do).

## Local models with Ollama

```bash
tandem init --yes --preset ollama --key-env ""
```

Local model names rarely follow a `name-version-family` shape: `init` then pins a model; edit the profiles.

## Model ids that do not fit the default pattern

Set `family_pattern` to a regex with named groups `version` and `family`; the version must be numbers separated by
dots. Example for ids like `acme-pro-v4.1`:

```toml
family_pattern = '^acme-(?P<family>[a-z]+)-v(?P<version>\d+(?:\.\d+)*)$'
```

Ids without a dotted version (dates, codenames) cannot follow a family: pin them with `model`.
