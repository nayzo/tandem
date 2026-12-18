# Security policy

## Supported versions

Only the latest release gets fixes. Update with `/plugin update tandem` or `uv tool upgrade tandem-delegate`.

## Reporting a vulnerability

Please report it privately through GitHub: **Security > Report a vulnerability** on this repository. Do not open a
public issue. Include the version, the runner (OpenCode or Codex) and the steps to reproduce.

You get an answer within a week. Once a fix is released, the advisory is published with credit, unless you prefer
otherwise.

## Scope

In scope: anything that lets a repository, a delegate or a crafted input make tandem read, send or write what
[docs/security.md](docs/security.md) says it does not, leak the provider key, or run code the user did not choose.
Out of scope: what docs/security.md lists under "What is not enforced", such as project scripts run in work mode.
