# Security policy

## Reporting a vulnerability

Please **do not open a public issue** for security problems. Report them privately through GitHub:
**Security → Report a vulnerability** on this repository. Include the affected version or commit, steps to
reproduce, and the impact you expect.

You should get an acknowledgement within a week. Fixes are released as soon as they are ready, and reporters
are credited in the release notes unless they prefer otherwise.

## Scope

In scope:

- `wpctl` and the `orchestrator/` library: for example escaping the local-only Docker check, path traversal in
  archives or ZIPs, secrets leaking into Git, bundles or handover packages, and bypassing the operator
  confirmation for `migrate apply`.
- The Docker images and configuration in `docker/` and `config/`: for example one site's PHP worker reading
  another site's files or database credentials.
- Agent instructions and permissions (`AGENTS.md`, `CLAUDE.md`, `.claude/`, `.codex/`) that would let an agent
  reach production credentials or live hosts.

Out of scope:

- Vulnerabilities in WordPress core, themes or plugins. Report those to their maintainers.
- Running the local stack on a network-reachable host. The stack is a development environment bound to
  `127.0.0.1` and is not hardened for production or for mutually untrusted code.

## Supported versions

Only the latest release receives security fixes.
