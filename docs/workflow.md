# Local agent workflow

## Development lifecycle

1. Create the project: `./wpctl create <slug>` for portfolio work in `projects/<slug>/`, or `./wpctl create <slug> --private [--php 8.x]` for client work in `clients/<slug>/` (Git-ignored, never in CI). Claim it (`WPCTL_OWNER=<you> ./wpctl claim <slug>`) and write `brief.md`. Portfolio work uses fictional branding and licensed assets; client data stays in `clients/` and is shared with AI tools only as far as the client has authorised. `examples/fitness-brief.md` is a sample brief.
2. For an existing or commercial theme or a page builder, run the `theme-integration` skill first (analysis, then a child theme; see [themes-and-builders.md](themes-and-builders.md)). The orchestrator asks the architect and UI/UX agent for a plan. It records acceptance criteria and decisions. Content agent proposes copy. Developer agents implement under the project folder; they do not write shared infrastructure in parallel.
3. `./wpctl create` provisions an independent WordPress installation on the stack for the project's PHP version. This is not WordPress Multisite. Local MySQL is a shared container with distinct users/databases. Existing site creation must not be retried blindly after failure: inspect the registry, files and DB, then resolve partial state manually.
4. Sync custom theme/plugin code with `wpctl sync-theme` or `sync-plugin`, activate using `wpctl wp <slug> theme activate <name>` / `plugin activate <name>`. Use native block themes and editable pages. Seed with repeatable scripts or WP-CLI. Theme/plugin sync replaces the selected directory; keep source in Git and review before syncing. Installed WordPress files live in Docker volumes, not the project source tree.
5. Verify features, accessibility, desktop/mobile screenshots, security and resource use. The bundled Playwright checks are smoke tests only; add site-specific tests for booking forms, navigation, checkout and other behavior. The agent must record skipped checks honestly. Use fictional data and test payments only. PHP's sendmail is disabled, but plugins may have their own mail/API transports: do not configure them.
6. Run `./wpctl test <slug> --e2e`, which records the tested state and source fingerprint that migration checks. Ask the human to review the site. When approved, `./wpctl package <slug>` builds a client handover package, or the operator migrates (see step 7). `./wpctl export <slug> bundles/<slug>-v1` still produces the v0.2 format. Exports include all public WordPress files (except cache and root config) and the database, not just Git changes. Avoid writes during export. Bundle hashes detect accidental corruption, not authenticity; transfer only trusted bundles over verified SSH. They contain password hashes and potentially sensitive content.
7. Going live: hand the client the package from step 6, or the human operator migrates to the client's hosting with `./wpctl migrate` ([migration.md](migration.md)). Agents plan and rehearse (`migrate inspect|plan|dry-run`) but never run `migrate apply`. Existing live sites get code-only changes; their database (orders, users, form entries) is never replaced.

## CI coverage for each site

GitHub Actions (`.github/workflows/`) never deploys or migrates. `ci.yml` runs static checks on every push and pull request except documentation-only changes; it covers every site automatically (PHP lint for all `projects/**/*.php`, shell syntax, `projects/<slug>/plugin-tests/*-test.php`). `e2e.yml` builds the Docker stack on the runner and tests sites end to end. A site takes part only when its folder follows this contract:

| File | Purpose |
| --- | --- |
| `projects/<slug>/seed/seed.sh` | Executable, idempotent: syncs and activates the site's theme/plugins and seeds pages, options and navigation on a freshly created site. Must refuse non-local Docker contexts. |
| `projects/<slug>/playwright.config.js` | Requires the root `playwright.config.js`, overrides `testDir` to `./tests` and output/report folders to `projects/<slug>/test-results` and `projects/<slug>/playwright-report`. |
| `projects/<slug>/tests/*.spec.js` | Site acceptance tests; read the base URL from the config (`SITE_URL` is set from `./wpctl url <slug>`). |
| `projects/<slug>/ci.json` (optional) | `{"form_marker_prefix": "XYZ"}` when tests submit forms with marker strings; CI then fails if the marker appears in the database or container logs. |
| `projects/<slug>/plugin-tests/*-test.php` (optional) | Dependency-free PHP tests, run with `php` in CI. Keep them outside synced plugin directories. |

Only portfolio sites under `projects/` take part; `clients/` is refused by the CI scripts. Which sites run: on push/PR only sites whose `projects/<slug>/` files changed (planning documents such as `brief.md` and `review.md` excluded); every site when shared infrastructure changes (`docker/`, `config/`, `wpctl`, `compose.local.yml`, Playwright/npm files, the CI scripts); every site on the weekly schedule (Mondays 06:17 UTC) to catch breakage from rolling image tags; and all or selected sites on a manual run. Reproduce a site's CI checks locally against an existing site with `scripts/ci-e2e.sh --no-provision <slug>`.

## Optional official skills

Review the upstream [WordPress Agent Skills](https://github.com/WordPress/agent-skills) and its current installation instructions. Install only reviewed skills with human approval; pin or record the upstream revision. This repository contains our own agent prompts and CLI, not a vendored copy of WordPress's skills. The orchestrator is designed to make use of installed skills without requiring them.

## Agent permissions

Use ordinary Claude Code or Codex permission prompts. Do not use bypass-permission mode. Keep production credentials out of the agent environment (including SSH agent access, cloud tokens, and remote Docker contexts). Docker access is powerful; project instructions and CLI endpoint checks are not a sandbox. For stronger protection run the agent in a separate development account or VM with no production credentials. Inspect third-party skills and dependencies as untrusted code.

## Runtime upgrades

Use the same tested image versions on both platforms. The Dockerfile takes `PHP_VERSION` (8.5 default; 8.4, 8.3 and 8.2 for compatibility stacks via `./wpctl up --php …`) and uses rolling official image tags. For repeatable releases, record/pin multi-arch image digests after testing. Pull/rebuild locally and test all existing sites. Production runtimes are managed by the client's host, not by this repository. Rebuilding the image alone does not update WordPress core in persisted site directories; manage site core/plugin/theme updates explicitly through reviewed local changes and migrations.

## Cross-client handoff

Use one coordinator at a time. Before switching clients, update the project's `handoff.md` with decisions, pending work, modified paths, local URL and actual validation results. Review `git status`, retain existing site state, and move the claim (`./wpctl release` / `claim`). See [agent-clients.md](agent-clients.md).
