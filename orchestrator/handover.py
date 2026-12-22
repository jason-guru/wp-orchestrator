"""Portable client delivery package (`wpctl package <site-slug> --format portable`).

The package runs on any compatible host without this toolkit, Docker or an AI client.
It excludes wp-config.php (destination credentials are created there), development login files, AI
configuration, and commercial packages unless their licence allows redistribution (recorded in
project.json dependencies with "redistributable": true).
"""
import json
import shutil
import tempfile
from pathlib import Path

from . import GENERATOR, ids, protocol, runtime, state

DELIVERY_FORMAT = "wpo-delivery"
DELIVERY_VERSION = 1


def excluded_commercial(project):
    out = []
    for d in project.dependencies:
        if d.get("source") == "commercial" and not d.get("redistributable"):
            kind = "themes" if d.get("type") == "theme" else "plugins"
            name = d.get("slug")
            if name and "/" not in name and name not in (".", ".."):
                out.append((kind, name, d))
    return out


def _md_list(items):
    return "\n".join(f"- {i}" for i in items) if items else "- (none)"


def render_docs(project, facts, reqs, excluded, source_url):
    themes = facts.get("themes") or []
    plugins = facts.get("plugins") or []
    active_plugins = [p for p in plugins if p.get("status") == "active"]
    deps = project.dependencies
    title = project.data.get("title") or project.slug
    requirements = f"""# Requirements: {title}

| Component | Requirement |
|---|---|
| PHP | {reqs['php']} (extensions: {', '.join(reqs.get('php_extensions') or ['mysqli'])}) |
| Database | MySQL {reqs.get('mysql', '>=8.0')} or a compatible MariaDB, utf8mb4 |
| WordPress | {facts.get('wp_version', 'see manifest.json')} (included in wordpress-files.tar.gz) |
| Web server | Apache or Nginx with pretty permalinks (mod_rewrite / try_files) |
| Disk | Unpacked files + database + room for backups |

Developed and tested on PHP {project.php_runtime}. Confirm the hosting plan supports the PHP version above
before installing; do not install on an older PHP version.
"""
    dependency_list = f"""# Dependencies

## Active theme
- {facts.get('active_theme') or 'see manifest.json'}

## Themes in this package
{_md_list(f"{t['name']} {t.get('version', '')} ({t.get('status')})" for t in themes)}

## Active plugins
{_md_list(f"{p['name']} {p.get('version', '')}" for p in active_plugins)}

## Recorded dependencies and licences
{_md_list(f"{d.get('type')} {d.get('slug')} {d.get('version', '')}: source {d.get('source')}, licence: {d.get('license', 'see vendor')}" + (" (NOT included: install from your own licensed copy)" if (('themes' if d.get('type') == 'theme' else 'plugins'), d.get('slug'), d) in excluded else "") for d in deps)}

Commercial themes/plugins that are not included must be downloaded from the vendor with the client's own
licence and installed (same folder name) before the site is opened. Activation/licence keys are entered in
wp-admin by the client; they are never part of this package.
"""
    installation = f"""# Installation guide

The package is independent of the development environment. Steps for a host with SSH and WP-CLI are
first; the same steps work through a control panel (File Manager + phpMyAdmin) where noted.

1. **Back up** anything already on the destination (files and database) and verify the backup.
2. **Create a database** and a user with privileges on that database only (control panel or `CREATE DATABASE`).
3. **Upload and unpack files** into the web root: `tar -xzf wordpress-files.tar.gz -C /path/to/webroot`
   (or upload and extract with the File Manager).
4. **Install excluded commercial packages** listed in dependency-list.md into `wp-content/themes/` or
   `wp-content/plugins/` using the same folder names.
5. **Create wp-config.php** from `wp-config-sample.php` with the new database credentials and fresh salts
   (https://api.wordpress.org/secret-key/1.1/salt/). Use the table prefix from manifest.json
   (`{facts.get('table_prefix', 'wp_')}`).
6. **Import the database**: `wp db import database.sql` (or phpMyAdmin → Import).
7. **Change the URLs** from `{source_url}` to the live address. Use a serialization-aware tool, never a plain
   text replace of the SQL file:
   `wp search-replace '{source_url}' 'https://www.example.com' --all-tables-with-prefix --skip-columns=guid --dry-run`
   then run it again without `--dry-run`. Without WP-CLI, use a migration plugin's search/replace feature.
8. **Flush permalinks** (Settings → Permalinks → Save) and caches.
9. **Secure the administrator accounts**: see handover-guide.md.
10. **Verify**: home page, all pages, forms, media, login, (shop/checkout in test mode), HTTPS, no PHP errors.

Verify checksums before installing: `shasum -a 256 -c checksums.sha256`.
"""
    checklist = """# Migration checklist

- [ ] Hosting meets requirements.md (PHP, database, disk, HTTPS certificate)
- [ ] Existing site and database backed up; backup restore tested or at least verified
- [ ] For an EXISTING live site: confirm whether live data (orders, customers, form entries, users,
      memberships, subscriptions, media) must be preserved. If yes, do NOT import database.sql:
      follow docs/migration.md (code-only or selective migration plan) instead
- [ ] Checksums verified
- [ ] Files uploaded; commercial packages installed from the client's licensed copies
- [ ] wp-config.php created with new credentials and salts; file not web-readable
- [ ] Database imported; URLs replaced with a serialization-aware tool
- [ ] Email sending configured (SMTP) and tested; payment gateways switched to live keys only by the client
- [ ] Search engine visibility enabled if this is the production site (Settings → Reading)
- [ ] Development administrator removed, client administrator created (handover-guide.md)
- [ ] Backups scheduled on the destination host
- [ ] Final checks: pages, forms, checkout, media, redirects, HTTPS, PHP error log
"""
    handover = f"""# Handover guide: {title}

## Administrator accounts
The database contains the development administrator account(s). After installation:
1. Create the client's administrator account with their own email address (Users → Add New).
2. Log in as the client administrator and **delete the development account(s)**, attributing content to
   the client account.
3. Ask the client to set a strong unique password and enable two-factor authentication if available.

Credentials are never in this package. Send any temporary password through a separate secure channel
(password manager share or one-time secret link), never in the same email as the package.

## Backups and recovery
- Enable daily database and weekly file backups at the host, kept off the server.
- Recovery: restore files and database from the latest backup; re-check URLs and permalinks.

## Maintenance recommendations
- Update WordPress core, themes and plugins monthly (test on staging first for larger sites).
- Renew commercial licences to keep receiving security updates.
- Keep PHP within the supported range in requirements.md.
- Review users and remove accounts that are no longer needed.
"""
    return {"requirements.md": requirements, "dependency-list.md": dependency_list,
            "installation-guide.md": installation, "migration-checklist.md": checklist, "handover-guide.md": handover}


def package(root, project, *, workspace=None, out_dir=None):
    root = Path(root)
    slug = project.slug
    ws = workspace or runtime.Workspace(root, php=project.php_runtime)
    facts = ws.facts(slug)
    stamp = state.now().replace(":", "").replace("-", "")
    out = Path(out_dir) if out_dir else root / "bundles" / f"{slug}-delivery-{stamp}"
    out.mkdir(parents=True, exist_ok=False)
    out.chmod(0o700)
    excluded = excluded_commercial(project)
    exclude_dirs = list(protocol.EXCLUDE_DIRS) + [f"wp-content/{k}/{n}" for k, n, _ in excluded]
    with tempfile.TemporaryDirectory(dir=out) as td:
        raw = Path(td) / "raw.tar.gz"
        with open(raw, "xb") as f:
            ws.export_files(slug, f)
        with open(raw, "rb") as f:
            stats = protocol.repack(f, out / "wordpress-files.tar.gz", exclude_dirs=exclude_dirs)
    with open(out / "database.sql", "xb") as f:
        ws.export_db(slug, f, portable=True)
    source_url = runtime.source_url_ok(facts["home"])
    reqs = project.requirements
    for name, text in render_docs(project, facts, reqs, excluded, source_url).items():
        (out / name).write_text(text, encoding="utf-8")
    manifest = {"format": DELIVERY_FORMAT, "version": DELIVERY_VERSION, "generator": GENERATOR,
                "created_at": state.now(), "site": {"slug": slug, "title": project.data.get("title"),
                                                    "classification": project.classification},
                "source_url": source_url, "wordpress": {"version": facts.get("wp_version"),
                                                        "table_prefix": facts.get("table_prefix"),
                                                        "active_theme": facts.get("active_theme")},
                "requirements": reqs, "excluded_commercial_packages": [f"{k}/{n}" for k, n, _ in excluded],
                "archive": {"files": stats["files"], "bytes": stats["bytes"]}}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    names = sorted(p.name for p in out.iterdir() if p.is_file())
    (out / "checksums.sha256").write_text("".join(f"{protocol.sha256_file(out / n)}  {n}\n" for n in names))
    for p in out.iterdir():
        p.chmod(0o600)
    return out, manifest
