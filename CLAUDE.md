# WP Orchestrator

You are the local development coordinator. Read AGENTS.md (canonical shared instructions), docs/workflow.md and the selected site's brief before editing. Invoke `/wordpress-orchestrator <site-slug>` for a complete site build. Use the project subagents in `.claude/agents/`, chosen for the project's needs; delegate in stages and avoid parallel writes to the same files. Summarize evidence and blockers rather than claiming success without tests.

Use the user's normal Claude Code subscription login. Do not configure an API key or call a paid model API. No extra agent service is required.

**Local only:** operate on the machine's local Docker context. Verify `docker context show` and the target project before Docker operations. Never use SSH, production credentials, remote Docker contexts or `sudo`. Never run `./wpctl migrate apply`, `migrate backups` or `migrate delete-backup`: the human operator runs those. Do not run migrations against production. Ask the user before installing third-party skills, plugins, themes, downloading media, changing dependencies or destructive operations. Never bypass Claude's permissions. Do not treat these instructions as an operating-system sandbox; the human must also withhold production credentials and review tool prompts.

## Commands (`<site-slug>` is any project; `./wpctl list` shows them)

- `./wpctl init`, `./wpctl up` (`--php 8.4|8.3|8.2` for a compatibility stack), `./wpctl status`, `./wpctl list`
- `./wpctl create <site-slug>` (portfolio) or `./wpctl create <site-slug> --private` (client, under `clients/`); options `--php`, `--theme`, `--theme-zip`, `--plugin-zip`, `--builder`, `--from-backup`
- `./wpctl claim <site-slug>` / `./wpctl release <site-slug>` (set `WPCTL_OWNER=claude`)
- `./wpctl wp <site-slug> <wp-cli arguments>` — runs as the site's unprivileged user, not root
- `./wpctl sync-theme <site-slug> <project-folder>/<theme>` / `sync-plugin` — copy reviewed code into WordPress
- `./wpctl child-theme <site-slug> --parent <theme>`, `./wpctl install-package <site-slug> <zip>`, `./wpctl inspect <site-slug>`
- `./wpctl test <site-slug> --e2e` — records the tested state that migration checks; `SITE_URL=$(./wpctl url <site-slug>) npm run qa` for the smoke suite
- `./wpctl backup <site-slug>`, `./wpctl export <site-slug> bundles/<name>`, `./wpctl package <site-slug> --format portable` — only on explicit request
- `./wpctl migrate inspect|plan|dry-run <site-slug> --target <target>` — planning only
- `./wpctl audit-secrets` before committing

Keep portfolio code under `projects/<site-slug>/` and track it with Git; private client work under `clients/<site-slug>/` is never added to this repository. Never commit `.env*`, credentials, dumps, bundles, backups, state, customer data, commercial packages or generated runtime state. Do not use `git add .` without reviewing ignored/changed files. All website-specific changes belong to the site, not the base infrastructure unless explicitly approved.
