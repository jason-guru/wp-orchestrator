---
name: website-migration
description: Plan a migration of a locally developed site to external client hosting while preserving production data; rehearse, never apply.
disable-model-invocation: true
argument-hint: "[site slug and migration target]"
---
Read CLAUDE.md, AGENTS.md and docs/migration.md, and the user's request: $ARGUMENTS. Delegate to migration-specialist and have production-safety-reviewer review the result.

1. Confirm the destination: hosting type and available access (SSH with WP-CLI, control panel, managed host tools, WordPress admin only). The operator configures `.env.migrate.<target>`; never read it or any client credential.
2. `./wpctl migrate inspect <site-slug> --target <target>` (for hosts without SSH, the command prints a questionnaire; the operator fills it in and passes `--facts-file`). The operator may need to run inspect themselves when it prompts for a key passphrase.
3. `./wpctl migrate plan <site-slug> --target <target>`; review protected data, risks and blockers. Selective migrations are always manual; there is no generic database merge.
4. For code-only plans, a dry run on an authorised, recent production copy: `./wpctl migrate dry-run <site-slug> --target <target> --production-copy <bundle>`. Add `--db-upgrade` only if the operator will apply with it: apply refuses options, components or code that the dry run did not rehearse. A failed dry run (protected data changed after the updated site was loaded) blocks apply; report the changed tables, do not work around them. Ask the human before handling production data.
5. Hand the operator the result and the exact apply command (`./wpctl migrate apply <site-slug> --target <target>`, plus `--db-upgrade` exactly when the dry run used it), or for fresh/manual strategies the portable package (`./wpctl package <site-slug> --format portable`) and its installation guide. Remind the operator that `MIGRATE_BACKUP_DIR` must be outside every web root (and to set `MIGRATE_WEB_ROOT` when WordPress is in a subfolder of it), and that backups are removed with `./wpctl migrate delete-backup` only after client sign-off. Never run apply, `migrate backups` or `migrate delete-backup` yourself.
