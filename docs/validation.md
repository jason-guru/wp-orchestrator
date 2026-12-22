# Validation record

What has been verified, and what has not. No claim is made for anything in the "Not verified" lists.

<a id="v04"></a>
## v0.4.0: first open-source release

v0.4.0 is the toolkit from v0.3 with the private-hosting deploy client and the deprecated v0.2 server mode
removed. Local development, testing, migration planning and handover are unchanged.

**Verified for this release:**
- `python3 -m unittest discover -s tests`: all tests pass. They cover slug and domain validation; migration target
  configuration (secrets and unsafe values refused); project workspaces and classification; secret detection; ZIP
  inspection; deterministic, tamper-evident bundles and unsafe archive members; SSH argument hardening, key
  encryption and host-key pinning; operator confirmation (agent sessions and missing terminals refused);
  migration planning, rehearsal and rollback against simulated hosts; handover packages; CI site selection;
  and CLI exit codes.
- `python3 scripts/sync-agent-definitions.py --check`: Claude Code and Codex definitions in sync.
- `./wpctl audit-secrets`: no findings.

**Carried over from v0.3** (verified on Apple Silicon with Docker Desktop, unchanged code paths):
- `./wpctl up` builds the PHP 8.5 image; sites serve HTTP 200; `./wpctl test <site> --e2e` runs PHP lint, plugin
  tests, core checksums, a home-page HTTP check and Playwright.
- `./wpctl backup` and `./wpctl package --format portable` succeed, with `--json` printing a single JSON object.
- `./wpctl up --php 8.2` builds and serves a PHP 8.2 stack on port 8082 next to the default stack.
- Migration rehearsal on a real local database is repeatable, and backup-location rules (no backups in the web
  root, private permissions) hold inside the Linux PHP container.

**Not verified:**
- The new `smoke` job in `.github/workflows/e2e.yml` and both workflows on GitHub-hosted runners (the YAML parses).
- `migrate dry-run` with a real production copy, and `migrate apply` with its rollback on a real client host
  (exercised only against simulated hosts).
- `create --private`, sites on the 8.4 and 8.3 stacks, `install-package` with real commercial ZIPs, `child-theme`
  sync and activation, and `restore`.
- Agent discovery of every agent and skill inside Claude Code and Codex sessions.
- Adapter facts for third-party themes and builders (all marked `facts_verified: false`).
- Docker alternatives to Docker Desktop (Colima, Rancher Desktop, OrbStack, Podman).

## Before relying on it

Run the README commands on your own machine, create two independent test sites and confirm that each site's PHP
worker cannot read the other's configuration. Test uploads, exports and imports. Sites share the PHP container of
their stack, so do not use one stack for mutually untrusted code.
