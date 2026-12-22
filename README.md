# WP Orchestrator

Build WordPress sites on your own machine with AI coding agents, then hand them over or move them to the
client's hosting. It is aimed at freelancers and agencies.

- **Agents that work as a team.** Fourteen specialist agents for [Claude Code](https://code.claude.com/docs/en/overview) and Codex:
  architect, designer, content, block and classic themes, page builders, plugins, WooCommerce, theme analysis,
  migration, browser QA, and independent security, performance and production-safety reviewers.
- **A real local stack.** WordPress in Docker with PHP 8.5, plus 8.4, 8.3 and 8.2 stacks to match older client
  hosts. Every site gets its own Linux user, PHP-FPM pool, database and salts.
- **Any theme strategy.** Custom block themes, classic and free themes, licensed commercial themes and page
  builders (Elementor, Divi, Bricks, Beaver Builder) through child themes.
- **Tested before it leaves your machine.** WP-CLI checks, PHP lint and Playwright browser tests, recorded with
  a fingerprint of the sources.
- **Safe by default.** Agents work locally only. Going live is a human action, and live data (orders, users,
  form entries) is never overwritten by a code update.

Status: **0.4.0**, an early release. See [docs/validation.md](docs/validation.md) for what has and hasn't been verified.

## Requirements

- Docker with Compose: Docker Desktop, or an alternative such as Colima or Rancher Desktop. Images are
  multi-architecture (Apple Silicon and AMD64).
- Python 3.9+ (standard library only), Node.js 20+, npm and Git.
- Claude Code or Codex, signed in with your normal subscription. No model API key or agent server is needed.

## Quick start

```sh
git clone https://github.com/jason-guru/wp-orchestrator.git
cd wp-orchestrator
./wpctl init
./wpctl up                       # PHP 8.5 stack on http://<site-slug>.localhost:8088
./wpctl create my-site           # project in projects/my-site/ + a local WordPress site
./wpctl url my-site
```

The first admin login is saved under `private/` (mode 600). Use it yourself; do not paste it into an AI chat.

Then let the agents build:

```text
# Claude Code
/wordpress-orchestrator my-site Build the site described in projects/my-site/brief.md. Test and review locally.

# Codex
$wordpress-orchestrator my-site Build the site described in projects/my-site/brief.md. Test and review locally.
```

Write your brief in `projects/my-site/brief.md` first. [`examples/fitness-brief.md`](examples/fitness-brief.md)
shows the level of detail that works well.

Test it:

```sh
npm install && npx playwright install chromium
./wpctl test my-site --e2e       # lint, plugin tests, checksums, HTTP, Playwright; records the tested state
```

## Portfolio and client work

| | `projects/<site-slug>/` | `clients/<site-slug>/` |
|---|---|---|
| Purpose | Your own and portfolio sites | Confidential client work |
| Git / GitHub CI | Tracked / included | **Git-ignored / never** |
| Created with | `./wpctl create <site-slug>` | `./wpctl create <site-slug> --private` |

Each project's `project.json` records its classification, PHP runtime, requirements, custom components and
third-party dependencies. Run `./wpctl audit-secrets` before every commit. See [docs/projects.md](docs/projects.md).

## Agents and skills

| Skill | What it does |
|---|---|
| `wordpress-orchestrator` | Complete build: brief → plan → design → implementation → independent review → human approval |
| `theme-integration` | Analyse an existing, free or commercial theme or page builder, then customise it through a child theme |
| `website-provisioning` | Create and inspect a local site safely |
| `website-migration` | Plan and rehearse moving a site to client hosting while keeping live data |

The coordinator picks the agents each project needs and requires an independent review of sensitive changes.
[`AGENTS.md`](AGENTS.md) is the single shared policy for both clients. The agents are defined once in
`.claude/`, and the Codex versions are generated with `python3 scripts/sync-agent-definitions.py`. One
coordinator works on a site at a time (`./wpctl claim` / `release`), and work is handed over through
`handoff.md`. See [docs/agent-clients.md](docs/agent-clients.md).

## Commands

| Command | Purpose |
|---|---|
| `./wpctl init` / `up` / `stop` / `status` `[--php 8.4\|8.3\|8.2]` | Local stacks (data is kept on stop) |
| `./wpctl list` | All portfolio and client projects |
| `./wpctl create <site-slug> [--private] [--php …] [--theme …] [--plugin …] [--theme-zip …] [--plugin-zip …] [--builder …] [--from-backup …]` | Create a project and its local site |
| `./wpctl wp <site-slug> <args>` | WP-CLI as the site's unprivileged user |
| `./wpctl sync-theme` / `sync-plugin <site-slug> <folder>` | Copy reviewed code into the site |
| `./wpctl install-package <site-slug> <zip>` | Inspect, then install an authorised theme or plugin ZIP |
| `./wpctl child-theme <site-slug> --parent <theme>` | Scaffold a child theme in the project |
| `./wpctl inspect <site-slug>` | Theme architecture, builders, dependencies, PHP compatibility |
| `./wpctl adapters [themes\|builders\|hosting]` | Known themes, builders and hosting types |
| `./wpctl test <site-slug> [--e2e]` | Checks, and a record of the tested state |
| `./wpctl backup <site-slug>` / `restore <site-slug> --backup <id> --confirm-replace` | Local backups |
| `./wpctl export` / `import` | Full-site export and import |
| `./wpctl package <site-slug> --format portable` | Handover package for the client's host |
| `./wpctl migrate inspect\|plan\|dry-run <site-slug> --target <t>` | Plan and rehearse a migration to client hosting |
| `./wpctl migrate apply <site-slug> --target <t>` | **Human operator only**: apply a code-only migration |
| `./wpctl claim` / `release <site-slug>` | One coordinator per site |
| `./wpctl audit-secrets [--staged]` | Detect confidential files and content in Git |

Add `--json` before the command for one machine-readable result object. Exit codes: 0 ok, 2 usage,
3 validation, 4 not found, 5 conflict, 6 authorization, 8 infrastructure, 10 manual action.

## Going live

There are two ways, both started by a human:

1. **Handover package** (any host): `./wpctl package <site-slug> --format portable` produces the files, a
   portable database dump, checksums, and requirements, installation, migration and handover guides. Licensed
   commercial packages are left out unless their licence allows redistribution.
2. **Migration to the client's host**: `./wpctl migrate inspect|plan|dry-run` analyses the destination, writes
   a plan and rehearses it on a local copy of production. For hosts with SSH and WP-CLI, the operator runs
   `./wpctl migrate apply`. It needs a passphrase-protected key, a pinned host key and a confirmation typed on
   the terminal, and it refuses to run from an agent session. It replaces only code, backs up first and rolls
   back on failure.

There is no automatic merge of a development and a live database, because no tool can do that safely. See
[docs/migration.md](docs/migration.md).

## Architecture

```mermaid
flowchart LR
    dev(["You"]) --> agents["Claude Code / Codex<br/>coordinator + project agents"]
    dev --> wpctl
    agents --> wpctl["wpctl + orchestrator/<br/>(local Docker context only)"]
    agents -->|write code| src[("projects/{slug}/ (Git)<br/>clients/{slug}/ (ignored)")]
    src -->|sync-theme / sync-plugin| wpctl

    subgraph docker["Local Docker Compose stack per PHP version"]
        nginx["nginx 127.0.0.1:8088<br/>(8084 / 8083 / 8082 for 8.4 / 8.3 / 8.2)"]
        php["PHP-FPM, one pool + user per site"]
        db[("MySQL 8.0, one DB + user per site")]
    end
    wpctl --> php
    nginx --> php --> db

    operator(["Operator at a terminal"]) -->|"package (any host)"| client[("Client hosting")]
    operator -->|"migrate apply (code-only, SSH + WP-CLI)"| client
```

Sites share the PHP container of their stack, so do not use one stack for mutually untrusted code. The stack
listens on `127.0.0.1` only and is not a production server.

## CI

GitHub Actions is test-only. It never deploys and holds no secrets.

- `ci.yml`: unit tests, agent-adapter drift check, `audit-secrets`, shell, Python and PHP lint, and Compose
  validation.
- `e2e.yml`: builds the stack, smoke-tests a stock WordPress site, and runs the browser tests of every portfolio
  site in `projects/` that follows the CI contract ([docs/workflow.md](docs/workflow.md#ci-coverage-for-each-site)).

Client projects in `clients/` never enter CI.

## Documentation

[workflow](docs/workflow.md) · [projects](docs/projects.md) · [themes and builders](docs/themes-and-builders.md) ·
[migration](docs/migration.md) · [bundle format](docs/bundle-format.md) · [agent clients](docs/agent-clients.md) ·
[validation](docs/validation.md)

## Contributing and license

Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) and [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).
Report security issues privately, as described in [SECURITY.md](SECURITY.md).

Licensed under the [Apache License 2.0](LICENSE). WordPress is a trademark of the WordPress Foundation. This
project is independent and not affiliated with or endorsed by the WordPress Foundation, Automattic, Anthropic or
OpenAI.
