# Contributing

Thanks for helping. Issues and pull requests are welcome; for a large change, open an issue first so we agree on the
approach before you write it.

## Set up

```bash
git clone https://github.com/nayzo/tandem && cd tandem
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/python -m pytest
```

Python 3.11+ on macOS or Linux (WSL on Windows). tandem has no runtime dependency: keep it that way.

## Rules

- Tests first: every fix comes with a test that fails without it. The suite must stay green on every Python version
  of the CI.
- Nothing tandem writes or prints may hold a provider key, a URL with credentials, or the content of a secret file.
  A change that touches what is sent to a provider, written to disk or added to `~/.claude/settings.json` needs a
  test for it.
- Keep the docs true: README, `docs/` and `CHANGELOG.md` change with the code they describe.
- No personal paths, company names or private hosts in the repository; examples use reserved domains (`example.test`,
  `example.com`).
- Plugin changes: `claude plugin validate .` passes, and `.claude-plugin/plugin.json` keeps the version of
  `src/tandem/__init__.py`.

## Security issues

Do not open a public issue: see [SECURITY.md](SECURITY.md).
