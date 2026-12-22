---
name: website-provisioning
description: Safely create and inspect a local WordPress development site using the workspace CLI.
---

<!-- Generated from .claude/skills/website-provisioning/SKILL.md. -->

Read README.md and AGENTS.md. Verify the local Docker context; never use a remote context. Use `./wpctl init` and `./wpctl up` (add `--php 8.4|8.3|8.2` for a compatibility stack when the client's hosting cannot run PHP 8.5), then create only a new site: `./wpctl create <site-slug>` for a fictional portfolio site or `./wpctl create <site-slug> --private` for client work. Options: `--php <version>`, `--theme <wp.org-slug>`, `--theme-zip <path>` / `--plugin-zip <path>` for authorised packages kept outside the repository, `--builder <name>`, `--from-backup <path>`. Ask before downloading themes/plugins. Confirm the site with `./wpctl url <site-slug>` and `./wpctl wp <site-slug> core is-installed`. Initial credentials are in private/; do not display them in reports. If provisioning fails, stop and report the exact error; never drop databases, prune Docker volumes or rerun a partial create blindly. Use only local commands.
