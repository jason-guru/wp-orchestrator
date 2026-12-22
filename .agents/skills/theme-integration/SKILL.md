---
name: theme-integration
description: Start work on an existing, free or commercial theme or page builder: analyse it, then customise it safely through a child theme.
---

<!-- Generated from .claude/skills/theme-integration/SKILL.md. -->

Read AGENTS.md and docs/themes-and-builders.md, and the user's request and skill arguments.

1. Install only authorised packages: wordpress.org themes/plugins with `./wpctl create <site-slug> --theme <slug>` or `--plugin <slug>` (ask before downloading), commercial ZIPs the human provides from outside the repository (`commercial-assets/` is ignored) with `--theme-zip` / `./wpctl install-package <site-slug> <zip>`. The package is inspected before installation; only metadata is recorded in project.json. Never copy, redistribute or commit commercial packages or licence keys.
2. Delegate theme-analyst for the pre-development analysis (architecture, required plugins, builder dependencies, WordPress/PHP/WooCommerce compatibility with the client's hosting, licensing, demo import, customisation APIs, update safety, performance). Check `./wpctl inspect <site-slug>` and `./wpctl adapters`.
3. Customise through a child theme: `./wpctl child-theme <site-slug> --parent <theme>`, then classic-theme-developer or page-builder-specialist. Use hooks, filters, template overrides and theme/builder settings; never edit the parent theme or vendor plugins. State unsupported builder functionality and manual steps clearly.
4. Sync, test (`./wpctl test <site-slug> --e2e`) and record the dependencies and licence requirements for handover.
