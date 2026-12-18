---
description: Set up tandem (config check, first config if needed, status line)
---

Set up tandem for this user. Never run an interactive command: `tandem init` always gets `--yes` and flags.

1. Run `tandem doctor` and read it.
2. If it reports no config, ask the user which provider to use (a preset such as `litellm`, `openrouter`, `openai`,
   `ollama`, `custom` with a base URL, or `none` for Codex with a ChatGPT subscription) and the environment variable
   that holds the key. Remind them to put the key in `~/.config/tandem/.env` themselves: never ask for the key in the
   chat. Then run `tandem init --yes --preset <preset> [--base-url <url>] [--key-env <VAR>]`.
3. Run `tandem init --yes --statusline` to install the status line (it keeps the user's own line above it).
4. Run `tandem doctor` again and report in a few lines: what works, what to fix.
