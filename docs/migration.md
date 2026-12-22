# Migration to external client hosting

Clients host their site on infrastructure they own: shared hosting, cPanel, a VPS or managed WordPress. The migration toolkit plans and rehearses changes for those destinations. It automates one narrow, reversible case and turns every other case into a guided manual plan.

**There is no generic database merge.** Development and production databases diverge: orders, users, form entries, comments and media keep arriving on the live site. No algorithm can merge two WordPress databases safely in general, so this toolkit never tries.

## Destination configuration

Copy `.env.migrate.example` to `.env.migrate.<target>` (Git-ignored; Claude Code is denied read access). Keys:

| Key | Meaning |
|---|---|
| `MIGRATE_METHOD` | `ssh-wpcli`, `portable-package`, `provider-tool`, `migration-plugin` or `manual` (default) |
| `MIGRATE_HOSTING_TYPE` | `vps`, `cpanel`, `managed`, `shared`, `admin-only` or `unknown` |
| `MIGRATE_HOST`, `MIGRATE_PORT`, `MIGRATE_USER` | SSH access (`ssh-wpcli` only) |
| `MIGRATE_SSH_KEY`, `MIGRATE_KNOWN_HOSTS` | Key **path** and pinned known_hosts (see below) |
| `MIGRATE_WP_PATH` | WordPress root on the destination |
| `MIGRATE_WP_CLI` | WP-CLI binary on the destination (default `wp`) |
| `MIGRATE_URL` | Public origin (`https://client.example`), used for health checks |
| `MIGRATE_PHP_VERSION` | Destination PHP version, when known without SSH |
| `MIGRATE_BACKUP_DIR` | Absolute folder for pre-migration backups (default `~/wpctl-backups`). Must be outside every web root; see [Backups](#backups) |
| `MIGRATE_WEB_ROOT` | The site's document root when WordPress is installed in a subfolder of it, so backups are kept out of it too |

`./wpctl adapters hosting` lists hosting profiles (vps, cpanel, managed, shared, admin-only) and what each typically allows.

## SSH key and host key (operator, `ssh-wpcli` only)

1. Use a dedicated key **with a passphrase**: `ssh-keygen -t ed25519 -f ~/.ssh/wpo_<target>`. Give the public key to
   the client or their host, restricted to the WordPress account.
2. Pin the host key out of band. Get the fingerprint from the hosting control panel or the client; do not trust it on
   first use: `ssh-keyscan -t ed25519 <host> > ~/.ssh/known_hosts_<target>`, then compare
   `ssh-keygen -lf ~/.ssh/known_hosts_<target>` with the trusted value.

### Authorization

`migrate apply` changes a live site, so it runs only when all of these hold:

- **The key needs a passphrase.** ssh runs with `-F none`, `IdentityAgent=none` and `IdentitiesOnly=yes`, so an
  unlocked key in an ssh-agent cannot be used silently. `MIGRATE_ALLOW_UNENCRYPTED_KEY=true` weakens this; leave it unset.
- **Host keys are verified strictly** (`StrictHostKeyChecking=yes`) against the pinned file. An unpinned host stops
  with `host_key_not_pinned`.
- **The operator types a confirmation on `/dev/tty`.** wpctl refuses when it detects an AI agent session
  (`CLAUDECODE`, `CODEX_*`) or when no terminal is attached.
- **Claude Code deny rules and AGENTS.md** forbid agents from running `migrate apply`, `migrate backups` and
  `migrate delete-backup`, and from reading `.env.migrate.*` or `~/.ssh`.

None of these is an operating-system sandbox. Keep the key, its passphrase and client credentials away from any
account where an agent runs.

## Workflow

```sh
./wpctl migrate inspect <site-slug> --target <target>                       # read-only facts
./wpctl migrate inspect <site-slug> --target <target> --facts-file f.json  # no SSH: facts collected by hand
./wpctl migrate plan    <site-slug> --target <target> [--strategy fresh|code-only|selective]
./wpctl migrate dry-run <site-slug> --target <target> --production-copy <bundle> [--db-upgrade]
./wpctl migrate apply   <site-slug> --target <target> [--db-upgrade]        # operator only; same option as the dry run
./wpctl migrate backups <site-slug> --target <target>                       # operator only; list backups on the destination
./wpctl migrate delete-backup <site-slug> --target <target> --backup <name> # operator only; after client sign-off
```

Results are written under `state/migrations/<site-slug>/<target>/`: `inspect.json`, `plan.json`, `plan.md`, `dryrun.json` and `applied.json`.

### Inspect

Over `ssh-wpcli`, inspect runs a fixed list of quoted WP-CLI commands with `--skip-plugins --skip-themes`. It never accepts free-form commands. It records PHP, WordPress and WP-CLI versions, home URL, table prefix, plugins, themes, HPOS order tables, form-entry tables and activity counts. For any other method it prints a questionnaire; you answer it in JSON and pass the file with `--facts-file`.

### Plan

The plan chooses a strategy, lists **protected data** (users and password hashes, media, orders, subscriptions, form entries, memberships, LMS progress, and anything else that only the live site produces), lists risks, and lists **blockers**:

| Strategy | What it does | Automated? |
|---|---|---|
| `fresh` | Portable package (`./wpctl package <site-slug>`) installed on a new, empty destination | Manual install following the package's guide. Blocked if the destination already has a live site |
| `code-only` | Replace reviewed themes/plugins; the live database is untouched | `apply` over `ssh-wpcli` only |
| `selective` | Content, layout or settings changes applied to a live site | **Always manual.** The plan lists what to re-create by hand (or with export/import tools for the specific content type) |

The plan also checks the project's PHP requirement against the destination's PHP. Build locally with `./wpctl create <site-slug> --php 8.2` (or 8.3 or 8.4) to match an older host.

### Dry-run

```sh
./wpctl migrate dry-run <site-slug> --target <target> --production-copy <bundle> [--db-upgrade]
```

The dry run rehearses on a local copy exactly what apply will do on the destination. It creates a temporary local site, `mig-<hash>`, imports the production copy the operator exported (`--production-copy`), and then:

1. **Warm-up.** Loads the copy once with its own live code (WP-CLI with plugins, plus the home page), so caches that the old code writes on first load are not blamed on the new code. Changes made here are reported as `warmup_changed`.
2. **Volatility check.** Loads it a second time with the live code and compares. Options that change on every load (timestamps, locks such as `action_scheduler_lock_*`) are listed as `options_volatile` and left out of the comparison. A protected *table* that changes on every load (a view counter in postmeta, for example) can't be judged automatically: it is reported in `volatile_tables` and fails the dry run, so rehearse it manually.
3. **Initial snapshot** of the protected data.
4. **Installs** the project's components.
5. **`wp core update-db`**, only when `--db-upgrade` is given. Apply must use the same choice.
6. **Exercises** the updated site: WordPress loaded with all plugins and the theme (`wp core is-installed`), then the home page.
7. **Final snapshot.**

The dry run fails if any protected data changed, a table appeared or disappeared, WordPress did not load, the upgrade failed, the home page did not answer 200, or the sources changed during the run.

What is compared:
- `CHECKSUM TABLE` for users, usermeta, comments, commentmeta, the WooCommerce HPOS and order-item tables, and the Gravity Forms and WPForms entry tables.
- A row-by-row digest of **posts and postmeta**, which hold legacy WooCommerce orders, subscriptions, EDD payments and the form entries of several plugins. Only caches a page render writes on its own are ignored: posts of type `oembed_cache`, and postmeta keys `_oembed_*`, `_edit_lock` and `_edit_last`.
- **options**, compared one option at a time, so the result names them (`options_changed`). This covers payment gateway and SMTP settings, API keys, the site URL and every plugin setting. Excluded: transients, `cron`, `doing_cron`, `rewrite_rules`, `recently_activated`, and the measured volatile options. A new plugin that resets a live setting to its defaults fails the dry run.

Option values are never written to `dryrun.json`, not even as hashes, because they include secrets. Only option names and counts are recorded.

`dryrun.json` records the plan id, source fingerprint, components and `db_upgrade` choice. The temporary site stays so you can inspect it; remove it yourself when done.

Not exercised: wp-admin requests (`admin_init` hooks run on the destination when an administrator first logs in) and scheduled WP-Cron events. If a component does work in either, check it by hand on the dry-run site.

Production copies contain personal data. Keep them in `backups/` or `bundles/` (Git-ignored) and delete them after use.

### Apply (operator only)

Apply covers `code-only` over `ssh-wpcli`. It refuses unless all of these hold:

- A dry-run for **this** plan passed within the last 24 hours, and the plan is under 72 hours old.
- Apply uses exactly what was rehearsed: the same source fingerprint, the same `project.json` components and the same `--db-upgrade` choice. Otherwise it refuses with `not_rehearsed`; run the dry run again. Dry runs recorded before this check existed are refused too.
- Local project sources haven't changed since the plan was made.
- The destination's installed themes and plugins are unchanged since the plan (checked again over SSH right before applying). A change gives `concurrent_change`: inspect and plan again.
- Each live component folder can be fingerprinted on the destination (`find`, `sort` and `sha256sum`). Otherwise apply stops with `cannot_verify_rollback` before changing anything.
- The operator types `apply <site-slug>` on the terminal (agents are refused).

Steps:

1. Record a digest (path list plus file contents) of each live component folder.
2. Resolve and check the backup folder (see [Backups](#backups)). Anything unsafe stops apply here, before the site is touched.
3. Remote database backup with `wp db export` into `<backup folder>/<site-slug>-<stamp>/database.sql`, written under `umask 077`. It is checked to be non-empty and to be mode 600 in a mode 700 folder.
4. Upload the components to a staging folder inside that backup folder.
5. Maintenance mode on.
6. For each component, move the live folder to the backup, then move the new folder in. Every step's result is checked and recorded.
7. `wp core update-db`, only with `--db-upgrade`.
8. Maintenance mode off, WordPress load check, home page health check.

**On any failure, apply rolls back and proves it:**
- New folders are removed, and only where the original is safe in the backup or never existed.
- Originals are moved back, and every command's exit status is checked.
- Each restored folder must match its recorded digest, and components that did not exist before must be gone.
- Maintenance mode must be off.

If everything verifies, the result is `migration_rolled_back` (exit 10). If anything does not, the result is **`rollback incomplete`** (`rollback_incomplete`, exit 10). That message gives the failed steps, the backup location (the absolute `<backup folder>/<site-slug>-<stamp>/`, with `database.sql` and `prev/`) and the exact commands to finish recovery. Every outcome is written to `applied.json`.

The database backup is never imported automatically. It predates any newer orders, users or entries. If `--db-upgrade` had already run, the old code may need a reviewed repair plan rather than a database restore.

### Backups

The pre-migration database dump contains customer data: users and password hashes, orders, form entries. Before writing it, apply:

1. **Checks the configured `MIGRATE_BACKUP_DIR` as written.** It is refused if it is inside or contains the WordPress folder, is inside `MIGRATE_WEB_ROOT`, or has a path component named like a document root (`public_html`, `private_html`, `www`, `htdocs`, `httpdocs`, `httpsdocs`, `html`, `web`, `public`, `wwwroot`, `webroot`, `docroot`). Nothing is created for a refused path.
2. **Creates the folder** (default `~/wpctl-backups`) under `umask 077`.
3. **Resolves its physical path** (`pwd -P`, so symlinks are followed) and checks that path again. A folder created just before a refusal is removed (`rmdir`, empty folders only).
4. **Makes it mode 700** and checks with `ls -ld` that it is owner-only.

If WordPress sits in a subfolder of the document root (for example `public_html/shop`), set `MIGRATE_WEB_ROOT` so the whole document root is excluded. The name check catches common layouts, but it is a heuristic, not proof that a folder can't be served.

Backups are never deleted automatically. After the client has accepted the result:

```sh
./wpctl migrate backups <site-slug> --target <target>
./wpctl migrate delete-backup <site-slug> --target <target> --backup <site-slug>-<stamp>
```

`delete-backup` asks the operator to type `delete <name>`. It accepts only this site's backup names and refuses the backup of a migration whose rollback is incomplete. Both commands are operator-only, and Claude Code is denied them.

## Not automated

- Fresh installs on external hosting: use the handover package and its guide.
- Selective (content) migration: always a reviewed manual plan.
- Restoring an older database over a live site: never automated. Before any restore, account for the orders, users and entries created since the backup.
- Provider dashboards, migration plugins and DNS changes: these are manual by definition.
