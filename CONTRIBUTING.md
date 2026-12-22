# Contributing to WP Orchestrator

Thanks for helping. Bug reports, documentation fixes, new theme and builder adapters, and agent improvements
are all welcome.

## Before you start

- For anything larger than a small fix, open an issue first so we can agree on the approach.
- Report security problems privately (see [SECURITY.md](SECURITY.md)), not in issues.
- Never include client data, credentials, database dumps, commercial theme or plugin packages, or screenshots of
  real client sites in issues or pull requests.

## Development setup

Requirements: Python 3.9+ (3.11+ to run every test), Docker with Compose, Node.js 20+ and Git.

```sh
python3 -m unittest discover -s tests          # unit tests: no Docker needed
python3 scripts/sync-agent-definitions.py --check
./wpctl audit-secrets
```

For changes to `docker/`, `config/`, `wpctl` or the runtime, also run the stack:

```sh
./wpctl init && ./wpctl up
./wpctl create demo-site
npm install && npx playwright install chromium
./wpctl test demo-site --e2e
```

## Guidelines

- **Standard library only** for Python in `wpctl` and `orchestrator/`. Do not add dependencies without
  discussing it in an issue first.
- **Nothing site-specific in shared code.** Every command takes an arbitrary `<site-slug>`; tests check that no
  site name or domain is hard-coded.
- **Agents and skills are written once**, in `.claude/agents/` and `.claude/skills/`. Regenerate the Codex
  adapters with `python3 scripts/sync-agent-definitions.py` and commit both.
- **Theme and builder adapters** (`adapters/`) describe third-party products. Set `"facts_verified": false`
  unless you tested the facts yourself, and say how in the pull request.
- **Add tests** for behaviour changes, and update the docs and [docs/validation.md](docs/validation.md) when
  you change what is or is not verified. Do not claim verification you did not run.
- Keep the safety model intact: agents never run `migrate apply`, never use SSH or production credentials, and
  never operate on a non-local Docker context.

## Commits and sign-off

This project uses the [Developer Certificate of Origin](https://developercertificate.org/). Sign off every
commit to certify that you wrote it or have the right to submit it under the project's license:

```sh
git commit -s -m "Describe the change"
```

By contributing, you agree that your contributions are licensed under the [Apache License 2.0](LICENSE).
