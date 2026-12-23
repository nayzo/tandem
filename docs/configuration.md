# Configuration

## Layers

From lowest to highest priority:

```mermaid
flowchart BT
    D[1. built-in defaults] --> R[2. repository<br/>.tandem/context.md<br/>context only]
    R --> U[3. your config<br/>~/.config/tandem/config.toml + .env]
    U --> P[4. your project overlay<br/>may only narrow]
    P --> F[5. flags of one delegation<br/>checked against your allowlists]
```


1. **Built-in defaults** (`src/tandem/defaults.toml`).
2. **The repository** (optional): `.tandem/context.md`, text shared with every delegate working in that repository,
   such as where the guides are or which checks to run. Nobody on the team has to use tandem for it to exist. A
   repository can only share context: any setting found in a `.tandem/*.toml` file is ignored and reported.
3. **Your config**: `~/.config/tandem/config.toml` (`$XDG_CONFIG_HOME/tandem/` when set), and secrets from your
   environment or `~/.config/tandem/.env` (variables already set in the environment win).
4. **Your per-project overlay**: `~/.config/tandem/projects/<project>.toml` and `<project>.md`. The project name is
   the directory name of the main checkout, or the name given in `[projects]`. The `.md` is appended to the
   repository's context, or replaces it when its first line is `<!-- replace -->`. The `.toml` may only narrow your
   limits: lower budgets, `max_tokens`, `max_price`, `timeout` or effort, remove models, add `work_deny` rules. Anything
   that would widen them is ignored with a warning.
5. **Flags of one delegation** (`--profile`, `--model`, `--effort`): checked against your allowlists.

`tandem config show` prints every effective value with its source; `tandem config show --profiles` prints the
profiles with the model and effort each resolves to.

## Changing it

Edit the file, or let tandem write it for you: comments and layout are kept, and a change that would make the config
invalid is refused and never written.

```bash
tandem configure                                  # interactive: pick a profile, a setting, a value among the valid ones
tandem config set profiles.code.runner codex      # one setting; values are TOML literals or plain text
tandem config set models.efforts '["low", "medium", "high", "xhigh"]'   # keep the efforts your profiles use
tandem config unset profiles.code.runner
```

`tandem init` detects OpenCode and Codex (version, ChatGPT login, whether Codex's sandbox starts) and asks which
profiles should run with Codex; `--codex-profiles`, `--codex-auth` and `--codex-model` do the same without questions.

## Keys

### Top level

| Key | Default | Meaning |
| --- | --- | --- |
| `report_language` | `"en"` | language of the delegates' reports (`fr`, `es`, `de`... or a language name) |
| `max_parallel` | `4` | delegations allowed at once |
| `catalog_ttl_hours` | `24` | how long the provider's model list is cached |
| `family_pattern` | see defaults | regex with named groups `version` and `family` splitting a model id |

The default pattern reads `vendor-6.2-pro` as family `pro`, version 6.2, and ignores a `provider/` prefix. Models that
do not match have no family: they can still be pinned with `model`.

### `[provider]`

| Key | Meaning |
| --- | --- |
| `preset` | `litellm`, `openrouter`, `openai`, `ollama` or `custom` (see [providers.md](providers.md)) |
| `base_url` | provider URL without `/v1` |
| `key_env` | name of the environment variable holding the key; empty for none. The key is never written anywhere |
| `unreachable_hint` | added to the error when the provider cannot be reached, e.g. `"Is your VPN on?"` |

### `[models]`

| Key | Default | Meaning |
| --- | --- | --- |
| `allow` | `[]` | when not empty, only these model ids can be used |
| `deny` | `[]` | never these |
| `efforts` | all | reasoning efforts allowed, among `none minimal low medium high xhigh max` |

A profile whose `effort` is not in `efforts` is a configuration error.

### `[budget]`

| Key | Meaning |
| --- | --- |
| `daily` | estimated cost per day (catalog prices times tokens reported by OpenCode) |
| `daily_tokens` | tokens per day; the only limit that applies to models with unknown prices |
| `hard` | `true`: `--over-budget` is refused, and so is a profile without `max_tokens` |

Before a delegation starts, tandem adds today's spend, the worst case of the delegations still running and its own
worst case (`max_tokens` at the output price). Above a budget it refuses, unless `--over-budget` is passed and the
budget is not hard. A profile without `max_tokens` reserves nothing, so the budget only stops the delegations after it:
tandem warns, `tandem doctor` lists those profiles, and a hard budget refuses them. Long reviews can read millions of
(mostly cached) tokens: set `max_tokens` from what your own runs use (`tandem cost`), not too low, or they stop halfway.

### `[profiles.<name>]`

How a profile becomes a model:

```mermaid
flowchart TD
    S[delegation with a profile] --> A{"--model given?"}
    A -->|yes| AL[must be in the catalog,<br/>allowed and under max_price]
    A -->|no| B{model pinned<br/>in the profile?}
    B -->|yes, still offered| PIN[use it]
    B -->|no| C{family selector}
    C --> V[latest version of the family]
    V --> P{more expensive than<br/>the one in use?}
    P -->|no| ADOPT[adopt it]
    P -->|yes| PROP[keep the current one,<br/>propose the new one]
    C -->|family gone| FB[fallback profile or model]
    B -->|yes, removed| C
```


The four default profiles are `explore`, `code`, `review` and `critical`; you can add your own.

| Key | Meaning |
| --- | --- |
| `description` | the task the profile is for; Claude reads it to choose |
| `family` | follow the newest model of this family |
| `model` | pin this exact model id (wins over `family`) |
| `effort` | reasoning effort |
| `timeout` | seconds |
| `max_price` | highest output price per million tokens accepted |
| `max_tokens` | stop the delegation above this many tokens (status `budget`) |
| `fallback` | model ids or families tried in order when the main choice is unavailable |
| `on_missing` | `fallback` (default) or `fail` when a pinned model disappears |
| `runner` | `opencode` (default) or `codex`; set in your config only, a project overlay cannot change it |

**How a family follows the provider.** The first time, a family resolves to its newest version, and tandem keeps
that model's prices as the profile's reference. Later, a version is adopted by itself only if it costs no more (input
and output) than the reference; otherwise tandem keeps the previous one and proposes the newer one in `tandem doctor`
and `tandem models sync`. When the previous model is removed and every remaining version costs more, the profile goes
to its `fallback` list. Families named in `fallback` have no reference: they take their newest version within
`max_price`, so set `max_price` on profiles where that matters.

**Efforts.** When a model is known to refuse an effort (`tandem doctor --probe MODEL`), tandem uses the next lower
allowed one and says so. A model without reasoning gets no effort.

### `[runners.codex]`

Used by profiles with `runner = "codex"`.

| Key | Default | Meaning |
| --- | --- | --- |
| `auth` | `"api"` | `api`: the `[provider]` above, its key and catalog prices; `chatgpt`: your `codex login` |
| `binary` | `"codex"` | the Codex executable, a name on PATH or a path |

With `auth = "chatgpt"` there is no catalog: every Codex profile must pin `model`, and runs are counted in tokens only
(`daily_tokens`, `max_tokens`); `tandem cost` shows them as `subscription`. Codex reports its tokens at the end of a
run, so `max_tokens` is checked then: the `timeout` is what bounds a Codex run while it works.

```toml
[runners.codex]
auth = "chatgpt"

[profiles.code]
runner = "codex"
model = "a-model-id"   # one your subscription offers (see `codex` itself)
effort = "high"
max_tokens = 400000
```

### `[permissions]`

| Key | Meaning |
| --- | --- |
| `review_allow` | extra shell commands allowed in review mode (the base denies still win). It widens review mode: never add a command that runs project code (`make`, `npm run`...) |
| `review_dirs` | extra directories review mode may read, e.g. a neighbouring repository |
| `work_deny` | extra shell commands denied in work mode |

### `[context]`

| Key | Default | Meaning |
| --- | --- | --- |
| `always_attach` | `[]` | files attached to every delegation, e.g. `["~/.claude/CLAUDE.md"]`; a missing file is a warning. User config only: a project overlay cannot add files |

### `[memory]`

Limits of the memory checks in `tandem doctor` and `tandem memory audit`. Warnings only: they never block a delegation.

| Key | Default | Meaning |
| --- | --- | --- |
| `index_lines` | `150` | lines of `MEMORY.md` before a warning (Claude Code loads only its start) |
| `index_kb` | `20` | size of `MEMORY.md` before a warning (it is loaded every session and sent with every delegation) |
| `note_kb` | `12` | size of one note before a warning |
| `note_lines` | `40` | lines of one note before a warning (it usually mixes several facts or keeps history) |
| `stale_days` | `30` | age of the latest date in a `project` note before it is flagged as maybe out of date |
| `similar` | `0.75` | similarity of two descriptions (0 to 1) from which the notes may say the same thing |

### `[delegation]`

| Key | Default | Meaning |
| --- | --- | --- |
| `mode` | `"proactive"` | `proactive`: Claude delegates on its own when a task is worth it; `on-demand`: only when asked or in economy mode; `off`: never on its own, economy mode included |

A project overlay may lower it, never raise it. In `proactive` mode the session-start hook adds a short standing
instruction to Claude's context; an explicit request ("with tandem", "without tandem") always wins.

### `[worktree]`

| Key | Default | Meaning |
| --- | --- | --- |
| `create` | `"git"` | how `delegate --new-worktree` creates a work worktree: `git`, or your command with `{branch}` and optionally `{base}`, e.g. `"wt create {branch}"` |

The command runs in the repository without a shell; tandem then checks that the new worktree is on the branch, at the
expected commit and in this repository, and records it only then. Its output goes to
`~/.local/state/tandem/worktrees/last-create.log`. A project overlay cannot set it. Review worktrees always use plain
`git worktree add --detach`.

### `[eco]`

Economy mode turns on when Claude's own quota is high, so Claude delegates more. It never changes budgets.

| Key | Default | Meaning |
| --- | --- | --- |
| `five_hour` | `75` | % of the 5-hour window |
| `weekly` | `85` | % of the weekly window |
| `min_reset_minutes` | `30` | ignore the 5-hour window when it resets sooner |
| `max_age_hours` | `6` | ignore quota data older than this |

### `[projects]`

Maps a checkout path to a project name for the overlays: `"~/code/my-service" = "my-service"`.

## Plugin

The Claude Code plugin reads the same files: nothing in this page changes. It lives in Claude Code's plugin cache, a
new folder per version. The status line runs through a launcher at a fixed path (`~/.local/state/tandem/bin/tandem`)
that tandem's SessionStart hook points at the current version after `/plugin update`: `settings.json` is changed once,
when an older install moves to the launcher (after a backup, touching only tandem's own entry), then never on updates.
Once the plugin is removed, the launcher runs your own status line. `tandem doctor` says whether tandem runs as
the plugin or the package, and warns when both installed the skill or the hooks.

## Files

- Config: `~/.config/tandem/` (`config.toml`, `.env`, `projects/`).
- State: `~/.local/state/tandem/` (`$XDG_STATE_HOME/tandem/`): `runs/` (one directory per delegation with brief,
  events, live log, result and metadata), `current/` (running delegations), `catalog.json`, `resolved.json`,
  `probes.json`, `installed.json`.
