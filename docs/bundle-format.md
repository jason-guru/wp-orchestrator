# Bundle format (`whm-deployment` 1.0)

A bundle is a self-describing, checksummed snapshot of a WordPress site, or of just its custom code, that a
receiving host can validate before installing anything. WP Orchestrator uses it for migration rehearsals
(`./wpctl migrate dry-run --production-copy`). It is documented here so that hosting integrations can consume
the same format. The protocol identifier `whm-deployment` is historical and kept for compatibility.

- Schemas: [`schemas/whm-deployment/1.0/`](../schemas/whm-deployment/1.0/) (JSON Schema, draft 2020-12 subset)
- Reference implementation: [`orchestrator/bundle.py`](../orchestrator/bundle.py) (build) and
  [`orchestrator/protocol.py`](../orchestrator/protocol.py) (archives, manifest, validation)
- Examples: [`tests/fixtures/whm/valid/`](../tests/fixtures/whm/valid/); rejected cases in `tests/fixtures/whm/invalid/`

## Files

A bundle is a flat directory containing only these files:

| File | Present | Content |
|---|---|---|
| `manifest.json` | always | Site, mode, WordPress facts, requirements, security policy, per-file SHA-256 and size |
| `wordpress-files.tar.gz` | always | Deterministic archive: the whole site (fresh, full-replace) or only `code_scope` (code-only) |
| `database.sql` | fresh, full-replace | Portable dump: no `USE`, grants, triggers, routines, events, views or definers |
| `requirements.json` | always | PHP version and extensions, database engine and version |
| `checksums.sha256` | always | `sha256sum`-compatible list of every other file |

Any other file makes the bundle invalid.

## Modes

| `deployment_mode` | Archive | Database | Use |
|---|---|---|---|
| `fresh` | Whole site | Included | A site that does not exist at the destination yet |
| `code-only` | Only the themes and plugins named in `code_scope` | **Not included** | Updating a live site whose data (orders, users, form entries) must be kept |
| `full-replace` | Whole site | Included | Replacing an existing site's files **and** database. Destructive: a receiving host should require a separate human approval |

## Manifest

Abridged:

```json
{
  "protocol": "whm-deployment",
  "schema_version": "1.0",
  "deployment_id": "dep-20261218T100000-abcdef",
  "created_at": "2026-12-18T10:00:00Z",
  "generator": {"name": "wp-orchestrator", "version": "0.4.0"},
  "site": {"slug": "lumen-cafe", "classification": "portfolio", "requested_domain": null},
  "deployment_mode": "code-only",
  "code_scope": {"core": false, "themes": ["lumen"], "plugins": ["lumen-tools"], "mu_plugins": false},
  "wordpress": {"version": "6.9", "table_prefix": "wp_", "themes": [], "plugins": [], "woocommerce": {"used": false}},
  "requirements": {"php": ">=8.2", "database": {"engine": "mysql", "version": ">=8.0"}},
  "files": {"wordpress-files.tar.gz": {"sha256": "…", "size": 12345}, "requirements.json": {"sha256": "…", "size": 210}},
  "security": {"contains_personal_data": false, "search_indexing": true},
  "post_deploy": {"db_upgrade": false, "flush_rewrite_rules": true}
}
```

- **`site.slug`**: 3–24 characters, lowercase, single hyphens, starting with a letter; reserved names are refused
  ([`orchestrator/ids.py`](../orchestrator/ids.py)).
- **`site.classification`**: `portfolio` or `private-staging`. A `private-staging` manifest always carries a
  `security.staging` policy with `block_email`, `block_payments` and `block_external_http` set to `true`, and
  `search_indexing: false`. Project files cannot switch these protections off.
- **`source.url`** (fresh, full-replace): the origin the database was exported from, for search-replace at the
  destination.

## Rules a receiving host should apply

These are the checks `protocol.validate_bundle` performs locally before a bundle leaves the machine:

1. Only the five file names above; every checksum and size matches; the manifest validates against the schema
   for its mode.
2. Archive members are regular files and directories only: no absolute paths, `..`, backslashes, symlinks, hard
   links or devices. There are limits on member count, total size, file size and path length.
3. `wp-config.php` and `.maintenance` are never shipped; `wp-content/cache` and upgrade folders are excluded.
4. A code-only archive contains nothing outside `code_scope`.
5. `database.sql` has no statements that act outside the site's own database, and contains the `<prefix>options`
   table.
6. The slug and classification match what the receiver expects. A classification change is refused unless a
   human approves it.

Hashes detect corruption and tampering in transit only when the receiver gets the manifest digest through a
trusted channel. On their own, they do not prove who made the bundle.
