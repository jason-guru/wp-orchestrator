"""WordPress Migration Toolkit: client hosting that has none of this toolkit installed.

    wpctl migrate inspect <site-slug> --target <t>   read-only facts about the destination
    wpctl migrate plan    <site-slug> --target <t>   strategy, protected data, risks, blockers
    wpctl migrate dry-run <site-slug> --target <t> --production-copy <bundle>
    wpctl migrate apply   <site-slug> --target <t>   code-only over SSH + WP-CLI (operator only)

Strategies: fresh (portable package to a new destination), code-only (reviewed themes/plugins, live
database untouched) and selective (approved content/layout/config changes on a live site). Selective
migration is planned, never automated: there is no generic database merge here, by design.

Automated apply is implemented only for code-only over SSH + WP-CLI. Everything else produces a guided
manual plan. Destination credentials stay in Git-ignored .env.migrate.<target> files as key *paths*;
an encrypted key's passphrase is typed by the operator.
"""
import datetime
import hashlib
import json
import re
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

from . import ids, projects, protocol, sshclient, state, targets, versions
from .errors import (AuthorizationError, ManualActionError, NotFoundError, UsageError, ValidationError,
                     InfrastructureError)

# Plugins whose data lives in the live database and must never be overwritten by a development copy.
PROTECTED_PLUGINS = {
    "woocommerce": "WooCommerce orders, customers, payments, inventory (HPOS tables and/or shop_order posts)",
    "woocommerce-subscriptions": "Subscriptions and renewal orders",
    "woocommerce-memberships": "Memberships",
    "memberpress": "Memberships and transactions",
    "paid-memberships-pro": "Memberships and orders",
    "restrict-content-pro": "Memberships",
    "gravityforms": "Form entries (gf_* tables)",
    "wpforms": "Form entries (WPForms Pro)",
    "wpforms-lite": "Form entries (Lite stores few/no entries)",
    "flamingo": "Contact Form 7 submissions",
    "ninja-forms": "Form submissions",
    "fluentform": "Form entries",
    "formidable": "Form entries",
    "easy-digital-downloads": "Orders and customers",
    "learndash": "Course progress",
    "mailpoet": "Subscribers",
    "wordfence": "Security settings and logs",
}
ALWAYS_PROTECTED = ["User accounts and password hashes", "Media library (uploads)", "Production credentials and "
                    "integration settings (API keys, SMTP, payment gateway keys)", "Comments"]
PLAN_MAX_AGE_H = 72
DRYRUN_MAX_AGE_H = 24


def mig_dir(root, slug, target):
    return state.state_dir(root, "migrations", slug, target)


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def _age_hours(stamp):
    t = datetime.datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    return (datetime.datetime.now(datetime.timezone.utc) - t).total_seconds() / 3600


# ---------------------------------------------------------------- remote commands (fixed, quoted)

def wp_cmd(t, *args):
    return sshclient.quote_remote([t.wp_cli, f"--path={t.wp_path}", "--skip-plugins", "--skip-themes", *args])


def wp_cmd_full(t, *args):
    """WP-CLI with plugins loaded (needed for health checks and DB upgrades after code changes)."""
    return sshclient.quote_remote([t.wp_cli, f"--path={t.wp_path}", *args])


def _table(prefix, name):
    if not re.fullmatch(r"[A-Za-z0-9_]{1,20}", prefix or ""):
        raise ValidationError("Unsafe table prefix reported by the destination")
    return f"`{prefix}{name}`"


def _split_tables(text):
    return [x for x in re.split(r"[,\s]+", text or "") if x]


INSPECT_QUERIES = {
    "users": "SELECT COUNT(*) FROM {users}",
    "last_user_registered": "SELECT MAX(user_registered) FROM {users}",
    "last_post_modified": "SELECT MAX(post_modified_gmt) FROM {posts}",
    "legacy_orders": "SELECT COUNT(*) FROM {posts} WHERE post_type IN ('shop_order','shop_subscription')",
    "comments": "SELECT COUNT(*) FROM {comments}",
}


def run_ok(session, cmd):
    r = session.run(cmd)
    if r.returncode != 0:
        err = (r.stderr or b"").decode(errors="replace")[-300:]
        raise InfrastructureError(f"Remote command failed ({r.returncode}): {err.strip()}", code="remote_failed")
    return (r.stdout or b"").decode(errors="replace").strip()


def inspect_ssh(session, t):
    facts = {"method": "ssh-wpcli", "inspected_at": state.now()}
    info = json.loads(run_ok(session, sshclient.quote_remote([t.wp_cli, "cli", "info", "--format=json"])) or "{}")
    facts["php_version"] = info.get("php_version") or (info.get("php_binary_version"))
    facts["wp_cli_version"] = info.get("wp_cli_version")
    r = session.run(wp_cmd(t, "core", "is-installed"))
    facts["wordpress_installed"] = r.returncode == 0
    if not facts["wordpress_installed"]:
        return facts
    facts["wp_version"] = run_ok(session, wp_cmd(t, "core", "version"))
    facts["home"] = run_ok(session, wp_cmd(t, "option", "get", "home"))
    facts["table_prefix"] = run_ok(session, wp_cmd(t, "db", "prefix"))
    facts["plugins"] = json.loads(run_ok(session, wp_cmd(t, "plugin", "list", "--fields=name,status,version",
                                                         "--format=json")) or "[]")
    facts["themes"] = json.loads(run_ok(session, wp_cmd(t, "theme", "list", "--fields=name,status,version",
                                                        "--format=json")) or "[]")
    # `wp db tables` supports list and csv output only (no json).
    tables = _split_tables(run_ok(session, wp_cmd(t, "db", "tables", "--all-tables-with-prefix", "--format=csv")))
    p = facts["table_prefix"]
    facts["hpos_tables"] = f"{p}wc_orders" in tables
    facts["form_tables"] = sorted(x for x in tables if re.search(r"(gf_entry|wpforms_entries|frmt_form_entry|"
                                                                  r"fluentform_submissions|nf3_)", x))[:20]
    names = {"users": _table(p, "users"), "posts": _table(p, "posts"), "comments": _table(p, "comments")}
    counts = {}
    for key, q in INSPECT_QUERIES.items():
        counts[key] = run_ok(session, wp_cmd(t, "db", "query", q.format(**names), "--skip-column-names"))
    if facts["hpos_tables"]:
        counts["hpos_orders"] = run_ok(session, wp_cmd(t, "db", "query", f"SELECT COUNT(*) FROM {_table(p, 'wc_orders')}",
                                                       "--skip-column-names"))
        counts["last_hpos_order"] = run_ok(session, wp_cmd(
            t, "db", "query", f"SELECT MAX(date_updated_gmt) FROM {_table(p, 'wc_orders')}", "--skip-column-names"))
    facts["activity"] = counts
    return facts


MANUAL_FACT_KEYS = {"wordpress_installed", "php_version", "wp_version", "home", "table_prefix", "plugins", "themes",
                    "hpos_tables", "activity", "notes"}


def load_manual_facts(path):
    data = json.loads(Path(path).read_text())
    if not isinstance(data, dict) or set(data) - MANUAL_FACT_KEYS:
        raise ValidationError(f"Facts file keys must be among {sorted(MANUAL_FACT_KEYS)}")
    if not isinstance(data.get("wordpress_installed"), bool):
        raise ValidationError("Facts file needs wordpress_installed: true|false")
    data["method"] = "manual"
    data["inspected_at"] = state.now()
    return data


MANUAL_QUESTIONNAIRE = """Collect these facts on the destination (wp-admin → Tools → Site Health → Info, and the host's
control panel), save them as JSON and run:  ./wpctl migrate inspect {slug} --target {target} --facts-file <file>

{{
  "wordpress_installed": true,
  "php_version": "8.2.x",
  "wp_version": "x.y",
  "home": "https://client.example",
  "table_prefix": "wp_",
  "plugins": [{{"name": "woocommerce", "status": "active", "version": "x.y.z"}}],
  "themes": [{{"name": "astra", "status": "active", "version": "x.y.z"}}],
  "hpos_tables": false,
  "activity": {{"users": "12", "legacy_orders": "0"}},
  "notes": "hosting type, backup facility, staging availability, file manager / SFTP access"
}}
"""


def inspect(root, slug, target_name, *, facts_file=None, session_factory=sshclient.Session,
            preflight=sshclient.preflight, out=print):
    projects.resolve(root, slug)
    t = targets.load_migration_target(root, target_name)
    if facts_file:
        facts = load_manual_facts(facts_file)
    elif t.uses_ssh:
        preflight(t)
        with session_factory(t) as s:
            facts = inspect_ssh(s, t)
    else:
        raise ManualActionError(MANUAL_QUESTIONNAIRE.format(slug=slug, target=target_name), code="facts_required")
    facts["target"] = t.public()
    p = mig_dir(root, slug, target_name) / "inspect.json"
    p.write_text(json.dumps(facts, indent=2, sort_keys=True) + "\n")
    p.chmod(0o600)
    return facts


# ---------------------------------------------------------------- planning (pure; unit-tested)

def _versions(items):
    return {i.get("name"): i.get("version") for i in items or [] if i.get("name")}


def build_plan(project, local_facts, remote, *, strategy=None):
    """Decide strategy, protected data, risks and blockers. Never decides a database merge."""
    blockers, risks, steps = [], [], []
    comps = project.components
    local_plugins, remote_plugins = _versions(local_facts.get("plugins")), _versions(remote.get("plugins"))
    remote_active = {p.get("name") for p in remote.get("plugins") or [] if p.get("status") == "active"}
    php = remote.get("php_version")
    req = project.requirements["php"]
    if php:
        try:
            if not versions.satisfies(php, req):
                blockers.append(f"Destination PHP {php} does not satisfy the project's requirement {req}")
        except ValidationError:
            risks.append(f"Could not compare destination PHP {php!r} with {req}")
    else:
        risks.append("Destination PHP version unknown: confirm it before migrating")
    if not remote.get("wordpress_installed"):
        chosen = strategy or "fresh"
        if chosen != "fresh":
            blockers.append(f"Strategy {chosen} needs an existing WordPress installation at the destination")
        steps = ["Build the portable package: ./wpctl package {slug} --format portable",
                 "Follow installation-guide.md on the destination (files, wp-config.php, database, URL replacement)",
                 "Install commercial packages from the client's own licences (dependency-list.md)",
                 "Verify with migration-checklist.md, then complete handover-guide.md"]
        protected = []
    else:
        protected = list(ALWAYS_PROTECTED)
        for plugin, what in PROTECTED_PLUGINS.items():
            if plugin in remote_active:
                protected.append(what)
        if remote.get("hpos_tables"):
            protected.append("WooCommerce HPOS order tables (wc_orders*, wc_order_*)")
        if remote.get("form_tables"):
            protected.append("Form entry tables: " + ", ".join(remote["form_tables"][:5]))
        chosen = strategy or "code-only"
        if chosen == "fresh":
            blockers.append("The destination already runs WordPress: a fresh import would overwrite live data. "
                            "Use code-only or selective, or have the client explicitly approve replacing the site.")
        if chosen == "code-only":
            names = comps.get("themes", []) + comps.get("plugins", [])
            if not names:
                blockers.append("The project declares no theme/plugin sources (project.json components)")
            for n in comps.get("plugins", []):
                if n in remote_plugins and remote_plugins[n] != local_plugins.get(n):
                    risks.append(f"Plugin {n}: destination {remote_plugins[n]} → local {local_plugins.get(n)}; "
                                 "check its upgrade routine (database migrations run on first load or need "
                                 "an explicit update command)")
            for n, v in local_plugins.items():
                if n in remote_plugins and remote_plugins[n] != v and n not in comps.get("plugins", []):
                    risks.append(f"Third-party plugin {n} differs ({remote_plugins[n]} live, {v} local). Code-only "
                                 "deploys only the project's own components; update third-party plugins at the "
                                 "destination through its normal update process after a backup.")
            missing = [n for n in local_plugins if n not in remote_plugins and n not in comps.get("plugins", [])
                       and any(p.get("name") == n and p.get("status") == "active" for p in local_facts.get("plugins") or [])]
            if missing:
                risks.append("Active locally but absent at the destination (install separately, licensed): "
                             + ", ".join(sorted(missing)))
            lv, rv = local_facts.get("wp_version"), remote.get("wp_version")
            if lv and rv and lv != rv:
                risks.append(f"WordPress core differs (local {lv}, destination {rv}); code-only does not change core")
            steps = ["Dry run on a production copy with the same options apply will use (--db-upgrade or not)",
                     "Back up destination database and the affected theme/plugin folders (automated for ssh-wpcli)",
                     "Upload reviewed components to a staging folder on the destination",
                     "Maintenance mode on; swap component folders; maintenance mode off",
                     "Health check (WordPress loads, home page HTTP 200, no fatal error)",
                     "On failure: restore previous folders from the backup automatically and verify them against "
                     "their recorded digests (otherwise: rollback incomplete, with recovery steps)"]
        if chosen == "selective":
            blockers.append("Selective migration is never automated. Follow the manual plan in plan.md and have it "
                            "reviewed by production-safety-reviewer before execution.")
            steps = ["List exactly which pages/posts/templates/menus/options change (by slug, not ID)",
                     "Export them locally (wp export --post__in=… → WXR; builder templates via the builder's own "
                     "export) and review the file",
                     "Check ID-dependent references: menu items, featured images, reusable blocks/patterns, builder "
                     "global widgets, WooCommerce product IDs in content, form IDs in shortcodes",
                     "Import on a fresh production copy first (dry-run) and compare protected data before/after",
                     "Apply on production in a maintenance window, using the builder's/plugin's documented import",
                     "Never overwrite options that hold credentials or integration settings; change them in wp-admin"]
            risks.append("Serialized data and builder meta must be moved with serialization-aware tools only")
        if chosen not in ("fresh", "code-only", "selective"):
            raise UsageError("Strategy must be fresh, code-only or selective")
    plan = {"slug": project.slug, "strategy": chosen, "created_at": state.now(), "blockers": blockers,
            "risks": risks, "protected_data": protected, "steps": [s.replace("{slug}", project.slug) for s in steps],
            "components": comps, "remote_inspected_at": remote.get("inspected_at"),
            "remote_fingerprint": _digest({"plugins": remote.get("plugins"), "themes": remote.get("themes")}),
            "local_fingerprint": local_facts.get("fingerprint")}
    plan["plan_id"] = _digest({k: v for k, v in plan.items() if k != "created_at"})[:16]
    plan["status"] = "blocked" if blockers else "ready"
    return plan


def render_plan_md(plan, target):
    lines = [f"# Migration plan: {plan['slug']} → {target}", "",
             f"Plan id `{plan['plan_id']}` · strategy **{plan['strategy']}** · status **{plan['status']}** · "
             f"created {plan['created_at']}", "", "## Blockers"]
    lines += [f"- {b}" for b in plan["blockers"]] or ["- none"]
    lines += ["", "## Protected production data (must not be overwritten)"]
    lines += [f"- {p}" for p in plan["protected_data"]] or ["- (new destination)"]
    lines += ["", "## Risks to review"] + ([f"- {r}" for r in plan["risks"]] or ["- none found"])
    lines += ["", "## Steps"] + [f"{i}. {s}" for i, s in enumerate(plan["steps"], 1)]
    lines += ["", "## Recovery", "- Keep the pre-migration backup until the client has accepted the result.",
              "- Do not restore an older production database over newer orders/customers: restore only the "
              "affected code, or reconcile data manually."]
    return "\n".join(lines) + "\n"


def plan(root, slug, target_name, *, strategy=None):
    project = projects.resolve(root, slug)
    d = mig_dir(root, slug, target_name)
    if not (d / "inspect.json").is_file():
        raise NotFoundError(f"Run ./wpctl migrate inspect {slug} --target {target_name} first", code="not_inspected")
    remote = json.loads((d / "inspect.json").read_text())
    record = state.read_test_record(root, slug)
    if not record or not record.get("facts"):
        raise NotFoundError(f"Run ./wpctl test {slug} first (local site facts are needed)", code="untested")
    local = dict(record["facts"], fingerprint=record.get("fingerprint"))
    p = build_plan(project, local, remote, strategy=strategy)
    (d / "plan.json").write_text(json.dumps(p, indent=2, sort_keys=True) + "\n")
    (d / "plan.md").write_text(render_plan_md(p, target_name))
    return p


# ---------------------------------------------------------------- dry run (local, on a production copy)

def dryrun_slug(slug, target):
    return "mig-" + hashlib.sha256(f"{slug}/{target}".encode()).hexdigest()[:8]


# Whole-table checksums: any change to these fails a dry run.
PROTECTED_SNAPSHOT_TABLES = ("users", "usermeta", "comments", "commentmeta", "wc_orders", "wc_orders_meta",
                             "wc_order_addresses", "wc_order_operational_data", "woocommerce_order_items",
                             "woocommerce_order_itemmeta", "gf_entry", "gf_entry_meta", "wpforms_entries")
# posts/postmeta hold legacy WooCommerce orders (shop_order), subscriptions, EDD payments, form entries of
# several plugins and all content. They are compared row by row, ignoring only caches that a page render writes
# on its own (oEmbed results and editor locks), and a change fails the dry run like any other protected table.
_POST_COLUMNS = ("ID, post_author, post_date_gmt, post_content, post_title, post_excerpt, post_status, comment_status, "
                 "ping_status, post_password, post_name, to_ping, pinged, post_modified_gmt, post_content_filtered, "
                 "post_parent, guid, menu_order, post_type, post_mime_type, comment_count")
ROW_DIGEST_TABLES = {
    "posts": (_POST_COLUMNS, "post_type <> 'oembed_cache'"),
    "postmeta": ("meta_id, post_id, meta_key, meta_value",
                 "LEFT(meta_key, 8) <> '_oembed_' AND meta_key NOT IN ('_edit_lock', '_edit_last')"),
}
# options hold credentials and integration settings (payment gateway keys, SMTP, API keys) and site settings.
# Compared per option, so a change can be named. Excluded: caches WordPress rebuilds by itself.
OPTIONS_WHERE = ("LEFT(option_name, 11) <> '_transient_' AND LEFT(option_name, 16) <> '_site_transient_' "
                 "AND option_name NOT IN ('cron', 'doing_cron', 'rewrite_rules', 'recently_activated')")
SNAPSHOT_EXCLUSIONS = ["posts of type oembed_cache", "postmeta keys _oembed_*, _edit_lock, _edit_last",
                       "options _transient_*, _site_transient_*, cron, doing_cron, rewrite_rules, recently_activated",
                       "options that the live code changes on every load (measured, reported as options_volatile)"]


def _row_digest_sql(table, columns, where):
    """Order-independent digest of every row: COUNT plus XOR of 64-bit prefixes of per-row SHA-256."""
    return (f"SELECT CONCAT(COUNT(*), ':', COALESCE(BIT_XOR(CAST(CONV(LEFT(SHA2(CONCAT_WS(0x1f, {columns}), 256), "
            f"16), 16, 10) AS UNSIGNED)), 0)) FROM {table} WHERE {where}")


def snapshot(ws, slug):
    """Checksums of the protected data of a local site. Plugins and themes are never loaded here, so taking
    a snapshot cannot itself change what it measures."""
    skip = ("--skip-plugins", "--skip-themes")
    prefix = ws.wp_value(slug, *skip, "db", "prefix")
    tables = set(_split_tables(ws.wp_value(slug, *skip, "db", "tables", "--all-tables-with-prefix", "--format=csv")))
    out = {}
    for t in PROTECTED_SNAPSHOT_TABLES:
        if f"{prefix}{t}" in tables:
            out[t] = ws.wp_value(slug, *skip, "db", "query", f"CHECKSUM TABLE {_table(prefix, t)}",
                                 "--skip-column-names")
    for t, (columns, where) in ROW_DIGEST_TABLES.items():
        if f"{prefix}{t}" in tables:
            out[t] = ws.wp_value(slug, *skip, "db", "query", _row_digest_sql(_table(prefix, t), columns, where),
                                 "--skip-column-names")
    if f"{prefix}options" in tables:
        rows = ws.wp_value(slug, *skip, "db", "query", f"SELECT option_name, SHA2(option_value, 256) FROM "
                           f"{_table(prefix, 'options')} WHERE {OPTIONS_WHERE}", "--skip-column-names")
        out["options"] = dict(line.split("\t", 1) for line in rows.splitlines() if "\t" in line)
    return out


def _changed(before, after):
    """Protected tables whose data changed, appeared or disappeared (options are compared per row)."""
    return sorted(k for k in set(before) | set(after) if k != "options" and before.get(k) != after.get(k))


def _option_changes(before, after):
    """Names of options added, removed or changed."""
    a, b = before.get("options") or {}, after.get("options") or {}
    return {n for n in set(a) | set(b) if a.get(n) != b.get(n)}


def _summary(snap):
    """Snapshot for dryrun.json: option values are never written, not even hashed (they include secrets)."""
    return {k: (f"{len(v)} options" if k == "options" else v) for k, v in snap.items()}


def to_legacy_layout(copy_dir, dest):
    """Accept a v0.2-format export or a whm-deployment full bundle as the production copy."""
    copy_dir = Path(copy_dir)
    m = json.loads((copy_dir / "manifest.json").read_text())
    if m.get("format") == 1:
        return copy_dir
    if m.get("protocol") == "whm-deployment" and m.get("deployment_mode") in ("fresh", "full-replace"):
        protocol.validate_bundle(copy_dir, scan=False)
        dest = Path(dest)
        dest.mkdir()
        import shutil
        shutil.copyfile(copy_dir / "wordpress-files.tar.gz", dest / "files.tar.gz")
        shutil.copyfile(copy_dir / "database.sql", dest / "db.sql")
        legacy = {"format": 1, "slug": None, "url": m["source"]["url"],
                  "sha256": {"files.tar.gz": protocol.sha256_file(dest / "files.tar.gz"),
                             "db.sql": protocol.sha256_file(dest / "db.sql")}}
        (dest / "manifest.json").write_text(json.dumps(legacy))
        return dest
    raise ValidationError("Production copy must be a wpctl export (format 1) or a whm-deployment full bundle")


def _exercise(ws, slug, url, http_get):
    """Load WordPress with all plugins and the theme (as apply's health check does), then the home page."""
    import subprocess
    try:
        ws.wp(slug, "core", "is-installed")
        loaded = True
    except subprocess.CalledProcessError:
        loaded = False
    return loaded, http_get(url + "/")


def dry_run(root, slug, target_name, production_copy, *, db_upgrade=False, workspace_factory=None, http_get=None,
            out=print):
    """Rehearse exactly what apply will do, on a local copy of production:

    import copy → load it once with the live code (warm-up, so caches the old code writes on every load are
    not blamed on the new code) → snapshot → install the project's components → [core update-db, when apply
    will run it] → load WordPress with plugins + request the home page → snapshot again.
    Any difference in protected data fails. The rehearsed options and source fingerprint are recorded and
    apply refuses anything else.
    """
    from . import runtime
    project = projects.resolve(root, slug)
    d = mig_dir(root, slug, target_name)
    if not (d / "plan.json").is_file():
        raise NotFoundError(f"Run ./wpctl migrate plan {slug} --target {target_name} first", code="no_plan")
    p = json.loads((d / "plan.json").read_text())
    if p["status"] != "ready":
        raise ValidationError("The plan has blockers; resolve them and re-plan", code="plan_blocked")
    if p["strategy"] != "code-only":
        raise ManualActionError(f"Dry runs are automated for code-only plans; {p['strategy']} plans are rehearsed "
                                "manually on a production copy (plan.md)", code="manual_dry_run")
    fingerprint = state.source_fingerprint(project.path)
    if fingerprint != p.get("local_fingerprint"):
        raise ValidationError("Project sources changed since planning; re-test and re-plan before the dry run",
                              code="stale_plan")
    http_get = http_get or _http_status
    copy_manifest = json.loads((Path(production_copy) / "manifest.json").read_text())
    ws = (workspace_factory or (lambda: runtime.Workspace(root, php=project.php_runtime)))()
    dslug = dryrun_slug(slug, target_name)
    with tempfile.TemporaryDirectory(dir=state.state_dir(root, "tmp")) as td:
        src = to_legacy_layout(production_copy, Path(td) / "copy")
        legacy = json.loads((src / "manifest.json").read_text())
        if legacy.get("slug") != dslug:
            # Re-label the copy for the throwaway dry-run site (checksums unchanged).
            if src == Path(production_copy):
                import shutil
                shutil.copytree(src, Path(td) / "relabel")
                src = Path(td) / "relabel"
            legacy["slug"] = dslug
            (src / "manifest.json").write_text(json.dumps(legacy))
        if not ws.site_exists(dslug):
            ws.create(dslug, title=f"Dry run {slug} -> {target_name}")
        ws.import_bundle(dslug, src, backups_dir=state.state_dir(root, "tmp"))
    url = runtime.local_url(dslug, project.php_runtime)

    imported = snapshot(ws, dslug)
    _exercise(ws, dslug, url, http_get)                     # warm-up with the live code
    baseline = snapshot(ws, dslug)
    _exercise(ws, dslug, url, http_get)                     # second load with the live code: measures volatility
    before = snapshot(ws, dslug)
    volatile_options = _option_changes(baseline, before)
    volatile_tables = _changed(baseline, before)
    for kind in ("themes", "plugins"):
        for n in project.components.get(kind, []):
            ws.sync_code(dslug, project.path / n, kind[:-1])
    upgrade_ok = None
    if db_upgrade:
        import subprocess
        try:
            ws.wp(dslug, "core", "update-db")
            upgrade_ok = True
        except subprocess.CalledProcessError:
            upgrade_ok = False
    loaded, status = _exercise(ws, dslug, url, http_get)
    after = snapshot(ws, dslug)
    sources_stable = state.source_fingerprint(project.path) == fingerprint

    changed = _changed(before, after)
    options_changed = sorted(_option_changes(before, after) - volatile_options)
    if options_changed:
        changed = sorted(changed + ["options"])
    problems = []
    if changed:
        problems.append("protected data changed: " + ", ".join(changed)
                        + (f" (options: {', '.join(options_changed[:20])})" if options_changed else ""))
    if volatile_tables:
        problems.append("these protected tables change on every load even with the live code, so the new code "
                        "cannot be judged automatically: " + ", ".join(volatile_tables) + ". Rehearse manually.")
    if upgrade_ok is False:
        problems.append("core update-db failed")
    if not loaded:
        problems.append("WordPress did not load with the new code (wp core is-installed failed)")
    if status != 200:
        problems.append(f"home page answered HTTP {status}")
    if not sources_stable:
        problems.append("project sources changed during the dry run")
    result = {"plan_id": p["plan_id"], "at": state.now(), "dry_run_site": dslug, "url": url,
              "production_copy_created": copy_manifest.get("created_at"),
              # What was rehearsed: apply must match all three.
              "source_fingerprint": fingerprint, "components": project.components, "db_upgrade": bool(db_upgrade),
              "warmup_changed": sorted(_changed(imported, baseline)
                                       + (["options"] if _option_changes(imported, baseline) else [])),
              "protected_before": _summary(before), "protected_after": _summary(after),
              "protected_changed": changed, "options_changed": options_changed,
              "options_volatile": sorted(volatile_options), "volatile_tables": volatile_tables,
              "snapshot_exclusions": SNAPSHOT_EXCLUSIONS,
              "wordpress_loaded": loaded, "db_upgrade_ok": upgrade_ok, "home_status": status,
              "problems": problems, "passed": not problems}
    (d / "dryrun.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return result


def _http_status(url):
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            body = r.read(200000).decode(errors="replace")
            return 500 if "critical error" in body.lower() else r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (urllib.error.URLError, OSError):
        return 0


# ---------------------------------------------------------------- apply (code-only over SSH)

DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")


def tree_digest_cmd(path):
    """Remote shell command: one SHA-256 over a folder's path list and file contents (needs find, sort,
    sha256sum). Ownership and mtimes are ignored; renaming a folder keeps its digest."""
    q = sshclient.quote_remote([path])
    return (f"cd -- {q} && {{ find . -print | LC_ALL=C sort; "
            f"find . -type f -exec sha256sum -- {{}} + | LC_ALL=C sort; }} | sha256sum")


def remote_tree_digest(session, path):
    r = session.run(tree_digest_cmd(path))
    value = (r.stdout or b"").decode(errors="replace").split()[:1]
    if r.returncode != 0 or not value or not DIGEST_RE.match(value[0]):
        return None
    return value[0]


def _rollback(session, t, entries, out):
    """Undo the folder swap and prove it: every original folder must be back with its original digest and every
    folder that did not exist before must be gone. Returns (verified, problems)."""
    q = sshclient.quote_remote
    problems = []

    def step(cmd, what):
        r = session.run(cmd)
        if r.returncode != 0:
            err = (r.stderr or b"").decode(errors="replace").strip()[-200:]
            problems.append(f"{what} failed ({r.returncode}){': ' + err if err else ''}")
            return False
        return True

    for e in reversed(entries):
        if not (e["backup_attempted"] or e["install_attempted"]):
            continue
        # Only remove what is at the live path when the original is safe elsewhere (or never existed).
        if e["install_attempted"] and (e["backed_up"] or not e["existed"]):
            step(q(["rm", "-rf", "--", e["live"]]), f"removing new {e['kind']}/{e['name']}")
        if e["backed_up"]:
            step(q(["mv", "--", e["backup"], e["live"]]), f"restoring {e['kind']}/{e['name']}")
    for e in entries:
        if not (e["backup_attempted"] or e["install_attempted"]):
            continue
        if e["existed"]:
            now = remote_tree_digest(session, e["live"])
            e["restored"] = now == e["original_digest"]
            if not e["restored"]:
                problems.append(f"{e['live']} is not the original folder after rollback "
                                f"(digest {now or 'unavailable'}, expected {e['original_digest']})")
        else:
            e["restored"] = session.run(q(["test", "!", "-e", e["live"]])).returncode == 0
            if not e["restored"]:
                problems.append(f"{e['live']} (new in this migration) is still present after rollback")
    if session.run(wp_cmd(t, "maintenance-mode", "is-active")).returncode == 0:
        step(wp_cmd(t, "maintenance-mode", "deactivate"), "leaving maintenance mode")
        if session.run(wp_cmd(t, "maintenance-mode", "is-active")).returncode == 0:
            problems.append("the site is still in maintenance mode")
    return not problems, problems


def _recovery_steps(t, backup, entries, db_upgrade_ran):
    q = sshclient.quote_remote
    lines = [f"Backup on {t.host}: database dump {backup}/database.sql (taken before any change, owner-only "
             f"permissions); previous components under {backup}/prev/.", "Recovery, on the destination:"]
    n = 1
    for e in entries:
        if e.get("restored") is not False:
            continue
        if e["existed"]:
            lines.append(f"  {n}. Check that {e['backup']} holds the original {e['kind'][:-1]}, then: "
                         f"{q(['rm', '-rf', '--', e['live']])} && {q(['mv', '--', e['backup'], e['live']])}")
        else:
            lines.append(f"  {n}. {q(['rm', '-rf', '--', e['live']])}")
        n += 1
    lines.append(f"  {n}. {t.wp_cli} --path={t.wp_path} maintenance-mode deactivate   (if still active)")
    lines.append(f"  {n + 1}. Verify: {t.wp_cli} --path={t.wp_path} core is-installed, and load the home page.")
    lines.append("  Do not import database.sql over the live site: it predates any newer orders, users or entries."
                 + (" Database upgrade routines ran; if the old code cannot read the upgraded data, plan the repair "
                    "with production-safety-reviewer instead." if db_upgrade_ran else ""))
    return "\n".join(lines)


# Folder names that are document roots on common hosts (cPanel, Plesk, DirectAdmin, Debian/Ubuntu defaults).
DOCROOT_NAMES = {"public_html", "private_html", "www", "htdocs", "httpdocs", "httpsdocs", "html", "web", "public",
                 "wwwroot", "webroot", "docroot"}
BACKUP_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,23}-[0-9]{8}T[0-9]{6}Z$")


def _is_backup_of(name, slug):
    return (BACKUP_NAME_RE.match(name) is not None and name.startswith(f"{slug}-")
            and re.fullmatch(r"[0-9]{8}T[0-9]{6}Z", name[len(slug) + 1:]) is not None)


def _within(path, parent):
    return path == parent or path.startswith(parent.rstrip("/") + "/")


def _resolved(session, path_expr):
    """Physical path (symlinks resolved) of a folder; path_expr is already shell-safe."""
    real = run_ok(session, f"cd -- {path_expr} && pwd -P")
    if not WP_REAL_RE.match(real):
        raise InfrastructureError(f"Unexpected path from the destination: {real!r}", code="remote_failed")
    return real


WP_REAL_RE = re.compile(r"^/[A-Za-z0-9._/@+-]{0,300}$")


def _backup_dir_problems(path, wp_real, web_real):
    reasons = []
    if _within(path, wp_real) or _within(wp_real, path):
        reasons.append(f"it overlaps the WordPress folder {wp_real}")
    if web_real and _within(path, web_real):
        reasons.append(f"it is inside the web root {web_real}")
    docroot_like = [c for c in path.strip("/").split("/") if c.lower() in DOCROOT_NAMES]
    if docroot_like:
        reasons.append(f"its path contains {', '.join(docroot_like)}, a typical document root")
    return reasons


def resolve_backup_root(session, t, *, create):
    """The destination's backup folder, resolved physically and refused when a web server could serve it:
    inside the WordPress folder, inside MIGRATE_WEB_ROOT, or under a folder named like a document root.
    The configured path is checked before anything is created and the physical path (symlinks resolved) after;
    a folder created for a refused path is removed again (rmdir: only if still empty).
    With create=True it is made owner-only (mode 700). Returns None when create=False and it is absent."""
    q = sshclient.quote_remote
    expr = q([t.backup_dir]) if t.backup_dir else '"$HOME/wpctl-backups"'
    wp_real = _resolved(session, q([t.wp_path]))
    web_real = _resolved(session, q([t.web_root])) if t.web_root else None

    def refuse(path, reasons):
        raise ValidationError(f"Refusing backup folder {path}: " + "; ".join(reasons) + ". Database dumps hold "
                              "customer data and must not be reachable over HTTP. Set MIGRATE_BACKUP_DIR in "
                              f".env.migrate.{t.name} to a folder outside every web root.", code="unsafe_backup_dir")

    if t.backup_dir:
        reasons = _backup_dir_problems(t.backup_dir, wp_real, web_real)
        if reasons:
            refuse(t.backup_dir, reasons)
    existed = session.run(f"test -d {expr}").returncode == 0
    if not existed:
        if not create:
            return None
        run_ok(session, f"umask 077 && mkdir -p -- {expr}")
    real = _resolved(session, expr)
    reasons = _backup_dir_problems(real, wp_real, web_real)
    if reasons:
        if not existed:
            session.run(q(["rmdir", "--", real]))
        refuse(real, reasons)
    if create:
        run_ok(session, q(["chmod", "700", "--", real]))
        require_private(session, real, "drwx------")
    return real


def require_private(session, path, expected):
    """Check owner-only permissions with `ls -ld` (portable across GNU and BSD)."""
    out = run_ok(session, sshclient.quote_remote(["ls", "-ld", "--", path]))
    if out[:10] != expected:
        raise InfrastructureError(f"{path} is not owner-only on the destination ({out[:10]!r}, expected "
                                  f"{expected!r}); nothing was changed on the site", code="backup_not_private")


def _remote_session(root, slug, target_name, session_factory, preflight):
    projects.resolve(root, slug)
    t = targets.load_migration_target(root, target_name)
    if not t.uses_ssh:
        raise ManualActionError(f"Target {target_name} uses {t.method}: manage its backups with the host's tools",
                                code="manual_apply")
    preflight(t)
    return t, session_factory(t)


def list_backups(root, slug, target_name, *, session_factory=sshclient.Session, preflight=sshclient.preflight):
    """Pre-migration backups of one site on the destination (read-only)."""
    t, session = _remote_session(root, slug, target_name, session_factory, preflight)
    with session as s:
        broot = resolve_backup_root(s, t, create=False)
        if not broot:
            return {"backup_dir": t.backup_dir or "~/wpctl-backups", "backups": []}
        names = run_ok(s, sshclient.quote_remote(["ls", "-1", "--", broot])).split()
        found = []
        for n in sorted(names):
            if _is_backup_of(n, slug):
                has_db = s.run(sshclient.quote_remote(["test", "-s", f"{broot}/{n}/database.sql"])).returncode == 0
                found.append({"name": n, "path": f"{broot}/{n}", "database": has_db})
    return {"backup_dir": broot, "backups": found}


def delete_backup(root, slug, target_name, name, *, confirm=sshclient.operator_confirm,
                  session_factory=sshclient.Session, preflight=sshclient.preflight):
    """Remove one pre-migration backup after the client has accepted the result (operator only)."""
    if not _is_backup_of(name or "", slug):
        raise ValidationError(f"--backup must name one of {slug}'s backups (as listed by migrate backups)",
                              code="bad_backup_name")
    applied = mig_dir(root, slug, target_name) / "applied.json"
    if applied.is_file():
        last = json.loads(applied.read_text())
        if last.get("outcome") == "rollback_incomplete" and str(last.get("backup", "")).endswith("/" + name):
            raise ManualActionError("This backup belongs to a migration whose rollback is incomplete. Finish the "
                                    "recovery first; it may be the only copy of the original components.",
                                    code="backup_needed")
    t, session = _remote_session(root, slug, target_name, session_factory, preflight)
    q = sshclient.quote_remote
    with state.lock(root, f"migrate-{slug}"), session as s:
        broot = resolve_backup_root(s, t, create=False)
        path = f"{broot}/{name}" if broot else None
        if not path or s.run(q(["test", "-d", path])).returncode != 0:
            raise NotFoundError(f"No backup {name} on {t.host}", code="no_backup")
        confirm(f"Delete pre-migration backup {path} on {t.host}.\n  This removes the database dump and the previous "
                "components. Do this only after the client has accepted the migrated site.", f"delete {name}")
        run_ok(s, q(["rm", "-rf", "--", path]))
        if s.run(q(["test", "!", "-e", path])).returncode != 0:
            raise InfrastructureError(f"{path} still exists after deletion", code="remote_failed")
    return {"deleted": path}


def apply(root, slug, target_name, *, db_upgrade=False, confirm=sshclient.operator_confirm,
          session_factory=sshclient.Session, preflight=sshclient.preflight, http_get=None, out=print):
    project = projects.resolve(root, slug)
    t = targets.load_migration_target(root, target_name)
    d = mig_dir(root, slug, target_name)
    try:
        p = json.loads((d / "plan.json").read_text())
        dr = json.loads((d / "dryrun.json").read_text())
    except FileNotFoundError:
        raise NotFoundError("A plan and a passing dry run are required before apply", code="not_rehearsed")
    if p["status"] != "ready" or p["strategy"] != "code-only":
        raise ManualActionError(f"Automated apply supports ready code-only plans only (this plan: {p['strategy']}, "
                                f"{p['status']}). Follow plan.md manually.", code="manual_apply")
    if not t.uses_ssh:
        raise ManualActionError(f"Target {target_name} uses {t.method}: follow plan.md manually", code="manual_apply")
    if dr.get("plan_id") != p["plan_id"] or not dr.get("passed"):
        raise ValidationError("The dry run does not match this plan or did not pass", code="not_rehearsed")
    if _age_hours(dr["at"]) > DRYRUN_MAX_AGE_H or _age_hours(p["created_at"]) > PLAN_MAX_AGE_H:
        raise ValidationError("Plan or dry run is too old; inspect, plan and dry-run again", code="stale_plan")
    fingerprint = state.source_fingerprint(project.path)
    if fingerprint != p.get("local_fingerprint"):
        raise ValidationError("Project sources changed since planning; re-test, re-plan and dry-run again",
                              code="stale_plan")
    # Apply exactly what was rehearsed: same code, same components, same options.
    if "source_fingerprint" not in dr or "db_upgrade" not in dr or "components" not in dr:
        raise ValidationError("The dry run predates rehearsal recording; run the dry run again", code="not_rehearsed")
    if dr["source_fingerprint"] != fingerprint:
        raise ValidationError("Project sources differ from the code rehearsed in the dry run; dry-run again",
                              code="not_rehearsed")
    if dr["components"] != project.components:
        raise ValidationError("project.json components differ from the dry run; dry-run again", code="not_rehearsed")
    if bool(dr["db_upgrade"]) != bool(db_upgrade):
        raise ValidationError(f"The dry run was rehearsed {'with' if dr['db_upgrade'] else 'without'} --db-upgrade; "
                              f"apply must use the same option (or dry-run again "
                              f"{'with' if db_upgrade else 'without'} it)", code="not_rehearsed")
    preflight(t)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    content = f"{t.wp_path}/wp-content"
    comps = [("themes", n) for n in project.components.get("themes", [])] + \
            [("plugins", n) for n in project.components.get("plugins", [])]
    q = sshclient.quote_remote
    with state.lock(root, f"migrate-{slug}"), session_factory(t) as s:
        now_facts = inspect_ssh(s, t)
        if _digest({"plugins": now_facts.get("plugins"), "themes": now_facts.get("themes")}) != p["remote_fingerprint"]:
            raise ValidationError("The destination's themes/plugins changed since planning (concurrent production "
                                  "change). Inspect and plan again.", code="concurrent_change")
        # Record what is live now, so a rollback can be proven (read-only).
        entries = []
        for k, n in comps:
            live = f"{content}/{k}/{n}"
            existed = s.run(q(["test", "-d", live])).returncode == 0
            digest = remote_tree_digest(s, live) if existed else None
            if existed and not digest:
                raise InfrastructureError(f"Could not fingerprint {live} on the destination (find, sort and sha256sum "
                                          "are required to verify a rollback); nothing was changed",
                                          code="cannot_verify_rollback")
            entries.append({"kind": k, "name": n, "live": live, "existed": existed, "original_digest": digest,
                            "backup_attempted": False, "backed_up": False, "install_attempted": False,
                            "installed": False})
        confirm(f"Apply code-only migration of {slug} to {target_name} ({t.host}:{t.wp_path})\n"
                f"  Components: {', '.join(f'{k}/{n}' for k, n in comps)}\n"
                f"  The live database is not replaced{' (database upgrade routines WILL run)' if db_upgrade else ''}.\n"
                f"  Backups go to {t.backup_dir or '~/wpctl-backups'} on the destination (owner-only).",
                f"apply {slug}")
        backup_root = resolve_backup_root(s, t, create=True)
        backup = f"{backup_root}/{slug}-{stamp}"
        staging = f"{backup}/staging"
        for e in entries:
            e["backup"] = f"{backup}/prev/{e['kind']}/{e['name']}"
            e["staged"] = f"{staging}/wp-content/{e['kind']}/{e['name']}"
        run_ok(s, "umask 077 && " + q(["mkdir", "-p", "--", f"{backup}/prev/themes", f"{backup}/prev/plugins",
                                       staging]))
        run_ok(s, "umask 077 && " + wp_cmd(t, "db", "export", f"{backup}/database.sql"))
        run_ok(s, q(["test", "-s", f"{backup}/database.sql"]))
        run_ok(s, q(["chmod", "600", "--", f"{backup}/database.sql"]))
        run_ok(s, q(["chmod", "700", "--", backup]))
        require_private(s, f"{backup}/database.sql", "-rw-------")
        require_private(s, backup, "drwx------")
        with tempfile.TemporaryDirectory() as td:
            arc = Path(td) / "code.tar.gz"
            protocol.code_archive(arc, [(k, n, project.path / n) for k, n in comps])
            with open(arc, "rb") as f:
                r = s.run(q(["tar", "-xzf", "-", "-C", staging]), stdin=f)
            if r.returncode != 0:
                raise InfrastructureError("Upload to the destination staging folder failed; nothing was changed")
        healthy = False
        db_upgrade_ran = False
        try:
            run_ok(s, wp_cmd(t, "maintenance-mode", "activate"))
            for e in entries:
                if e["existed"]:
                    e["backup_attempted"] = True
                    run_ok(s, q(["mv", "--", e["live"], e["backup"]]))
                    e["backed_up"] = True
                e["install_attempted"] = True
                run_ok(s, q(["mv", "--", e["staged"], e["live"]]))
                e["installed"] = True
            if db_upgrade:
                db_upgrade_ran = True
                run_ok(s, wp_cmd_full(t, "core", "update-db"))
            run_ok(s, wp_cmd_full(t, "maintenance-mode", "deactivate"))
            run_ok(s, wp_cmd_full(t, "core", "is-installed"))
            status = (http_get or _http_status)((t.url or now_facts.get("home", "")).rstrip("/") + "/")
            healthy = status == 200
            if not healthy:
                raise InfrastructureError(f"Health check failed: home page answered {status}")
        except Exception as e:
            out(f"Migration failed ({e}); restoring and verifying previous components from {backup} ...")
            verified, problems = _rollback(s, t, entries, out)
            record = {"at": state.now(), "plan_id": p["plan_id"], "backup": backup, "outcome":
                      "rolled_back" if verified else "rollback_incomplete", "error": str(e),
                      "rollback_problems": problems, "db_upgrade_ran": db_upgrade_ran,
                      "components": [{k: v for k, v in x.items() if k != "original_digest"} for x in entries]}
            (d / "applied.json").write_text(json.dumps(record, indent=2) + "\n")
            if not verified:
                raise ManualActionError(
                    f"ROLLBACK INCOMPLETE after a failed code-only migration ({e}).\nProblems:\n  - "
                    + "\n  - ".join(problems) + "\n" + _recovery_steps(t, backup, entries, db_upgrade_ran),
                    code="rollback_incomplete")
            raise ManualActionError(f"Code-only migration failed ({e}). The previous components were restored and "
                                    f"verified identical to the originals. Database backup: {backup}/database.sql on "
                                    "the destination."
                                    + (" Database upgrade routines had already run: review before retrying."
                                       if db_upgrade_ran else ""), code="migration_rolled_back")
    result = {"at": state.now(), "plan_id": p["plan_id"], "backup": backup, "outcome": "applied",
              "components": comps, "db_upgrade_ran": db_upgrade_ran, "healthy": healthy}
    (d / "applied.json").write_text(json.dumps(result, indent=2) + "\n")
    return result
