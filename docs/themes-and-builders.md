# Themes, page builders and commercial packages

The toolkit supports custom block themes (the original workflow), classic and hybrid themes, free themes from wordpress.org, commercial themes and plugins supplied by the client, and page builders.

## Rules

- **Never edit a third-party parent theme or vendor plugin.** Customise through a child theme, hooks, a small site plugin or the builder's own templates. Vendor updates overwrite direct edits and make the site impossible to update.
- **Never bypass licensing.** Use only packages the client or you are licensed to use. Do not null, patch out or fake licence checks. Licence keys are entered in wp-admin by a human, never written into files, `project.json` or prompts.
- **Commercial packages stay out of Git.** Keep ZIPs in `commercial-assets/` (ignored) or outside the repository. `install-package` refuses a ZIP sitting in a tracked part of the repository. The handover package leaves commercial packages out unless `project.json` marks them `"redistributable": true`.
- **Ask before downloading** demo content, starter templates or media. Those are network downloads with their own licences.

## Workflow

```sh
# new site with a free theme and a page builder plugin
./wpctl create <site-slug> --theme astra --plugin elementor --builder elementor

# client-supplied commercial theme (inspected before install)
./wpctl create <site-slug> --private --php 8.2 --theme-zip ~/Licensed/Divi.zip --builder divi
./wpctl install-package <site-slug> ~/Licensed/some-addon.zip --activate

# analyse what is installed and what the project contains
./wpctl inspect <site-slug>

# child theme in the project, then sync it into the site
./wpctl child-theme <site-slug> --parent Divi
./wpctl sync-theme <site-slug> <projects-or-clients>/<site-slug>/<child-folder>
./wpctl wp <site-slug> theme activate <child-folder>
```

`./wpctl adapters [themes|builders|hosting]` lists the adapters in `adapters/`. They are JSON notes on known themes and builders: architecture, companion plugins, how to customise them, and how to detect them. Every adapter has `"facts_verified": false`. Check the vendor's current documentation before relying on one. Adding an adapter is a JSON file, not code.

## ZIP inspection

Every ZIP is inspected before extraction. It is refused when it contains:

- more than one top-level folder, or a folder name outside `[A-Za-z0-9._-]`
- absolute paths, `..`, backslashes, symlinks or encrypted entries
- more than 20,000 entries, more than 512 MiB uncompressed, or a compression ratio above 200:1 (zip bomb)

The report gives the package type (theme or plugin, read from `style.css` or plugin headers), version, `Requires PHP`, the parent theme for child themes, and signals worth a human look. Signals include licence/purchase-code activation, TGM plugin activation (bundled plugins), `wp_remote_*` requests, `eval`/`base64_decode`, customizer use, and block or WooCommerce templates. Signals are hints, not a security review: have the `security-reviewer` agent read any vendor code you intend to change around.

## Agents

| Agent | Use for |
|---|---|
| `theme-analyst` | Read-only analysis of an existing theme or builder setup before any change |
| `classic-theme-developer` | Child themes, template overrides and hooks for classic/hybrid themes |
| `block-theme-developer` | Custom block themes and block-based child themes |
| `page-builder-specialist` | Builder templates, global styles and builder-specific QA |
| `security-reviewer` | Independent review of custom and vendor-adjacent code |

The `theme-integration` skill (`/theme-integration <site-slug>` in Claude Code, `$theme-integration` in Codex) runs these steps in order.

## Builders and going live

Builder layouts live in the database (post meta), not in files. So:

- A code-only migration ships the child theme and custom plugins but **not** layouts built in the editor.
- Moving layouts to a live site is selective migration: export and import templates with the builder's own tools, or re-create them by hand, following `./wpctl migrate plan`. See [migration.md](migration.md).
- A fresh install from the handover package carries layouts with the database.
