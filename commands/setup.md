---
description: Set up tandem (config check, first config if needed, status line)
---

Set up tandem for this user. Never run an interactive command: `tandem init` always gets `--yes` and flags. Run the
steps in order and stop at the first command that fails: report its message and the fix, do not go on.

1. Run `tandem doctor` and read it. On a first install it reports no config ("no provider configured", maybe also
   OpenCode not found when the user only has Codex) and returns an error: that is expected, go on to step 2. Stop only
   on other problems.
2. If it reports no config, ask the user, in one message:
   - the provider: a preset (`litellm`, `openrouter`, `openai`, `ollama`, `custom`) or `none` for Codex with a
     ChatGPT subscription only;
   - for `litellm` and `custom`, the base URL (for `ollama`, only if it is not `http://localhost:11434`); for
     `litellm`, `openrouter`, `openai` and a `custom` provider that needs one, the name of the environment variable that
     holds the key (a local Ollama needs none: drop `--key-env`) (they put the key itself in `~/.config/tandem/.env` before you go on, created private with
     `(umask 077 && mkdir -p ~/.config/tandem && touch ~/.config/tandem/.env)`: never ask for the key in the chat);
   - for `none`, the Codex model to use.
   Then run one of:
   - `tandem init --yes --preset <preset> --base-url <url> --key-env <VAR>` (drop `--base-url` for presets that
     have a default URL);
   - `tandem init --yes --preset none --codex-model <model>`.
3. Tell the user, in two lines, that delegation is proactive by default (Claude delegates on its own when a task is
   worth it, and each delegated task sends the code it needs to their provider), and that
   `tandem config set delegation.mode on-demand` (or `off`) changes it. If `command -v wt` finds a program, show its
   path without running it and ask whether it is their worktree tool and tandem should create work worktrees with
   `wt create {branch}`; on yes, run `tandem init --yes --worktree-create "wt create {branch}"`.
4. Run `tandem init --yes --statusline` to install the status line (it keeps the user's own line above it, and points
   an existing tandem line at this plugin version).
5. Run `tandem doctor` again and report in a few lines: what works, what to fix.
