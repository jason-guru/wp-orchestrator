"""Migration safety, theme/builder adapters, package inspection, credential exclusion and client handover."""
import hashlib
import io
import json
import re
import shlex
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path

from wpo_helpers import FACTS, ROOT, Completed, make_project

from orchestrator import handover, migration, projects, sensitive, state, themes
from orchestrator.errors import InfrastructureError, ManualActionError, NotFoundError, ValidationError

REMOTE_WOO = {"wordpress_installed": True, "php_version": "8.3.14", "wp_version": "6.9", "home": "https://cafe.client.example",
              "table_prefix": "wp_", "hpos_tables": True, "form_tables": ["wp_gf_entry"],
              "plugins": [{"name": "woocommerce", "status": "active", "version": "10.3.0"},
                          {"name": "lumen-tools", "status": "active", "version": "0.1.0"},
                          {"name": "gravityforms", "status": "active", "version": "2.9"}],
              "themes": [{"name": "lumen", "status": "active", "version": "0.9.0"}], "inspected_at": "2026-12-18T10:00:00Z"}


class MigrationPlanTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        make_project(self.root, "lumen-cafe", "private")
        self.project = projects.resolve(self.root, "lumen-cafe")

    def tearDown(self):
        self.tmp.cleanup()

    def test_live_store_defaults_to_code_only_and_protects_data(self):
        p = migration.build_plan(self.project, FACTS, REMOTE_WOO)
        self.assertEqual((p["strategy"], p["status"]), ("code-only", "ready"))
        joined = " ".join(p["protected_data"])
        for needle in ["User accounts", "WooCommerce orders", "HPOS", "Form entries", "wp_gf_entry", "Media library"]:
            self.assertIn(needle, joined)
        self.assertTrue(any("woocommerce" in r and "Third-party" in r for r in p["risks"]))
        self.assertTrue(any("lumen-tools" in r and "upgrade routine" in r for r in p["risks"]))

    def test_fresh_over_live_site_is_blocked(self):
        p = migration.build_plan(self.project, FACTS, REMOTE_WOO, strategy="fresh")
        self.assertEqual(p["status"], "blocked")

    def test_selective_is_never_automated(self):
        p = migration.build_plan(self.project, FACTS, REMOTE_WOO, strategy="selective")
        self.assertEqual(p["status"], "blocked")
        self.assertTrue(any("never automated" in b for b in p["blockers"]))
        self.assertTrue(any("ID-dependent" in s for s in p["steps"]))

    def test_php_incompatibility_blocks(self):
        remote = dict(REMOTE_WOO, php_version="7.4.33")
        p = migration.build_plan(self.project, FACTS, remote)
        self.assertTrue(any("PHP 7.4.33" in b for b in p["blockers"]))

    def test_new_destination_uses_portable_package(self):
        p = migration.build_plan(self.project, FACTS, {"wordpress_installed": False, "php_version": "8.2.1"})
        self.assertEqual((p["strategy"], p["status"]), ("fresh", "ready"))
        self.assertIn("./wpctl package lumen-cafe --format portable", p["steps"][0])

    def test_plan_id_is_stable(self):
        a = migration.build_plan(self.project, FACTS, REMOTE_WOO)
        b = migration.build_plan(self.project, FACTS, REMOTE_WOO)
        self.assertEqual(a["plan_id"], b["plan_id"])

    def test_apply_requires_rehearsal(self):
        (self.root / ".env.migrate.client-a").write_text(
            "MIGRATE_METHOD=ssh-wpcli\nMIGRATE_HOST=h.example.test\nMIGRATE_USER=deploy\nMIGRATE_SSH_KEY=/k\n"
            "MIGRATE_WP_PATH=/var/www/html\n")
        with self.assertRaises(NotFoundError):
            migration.apply(self.root, "lumen-cafe", "client-a", confirm=lambda *a: None, preflight=lambda t: None)
        d = migration.mig_dir(self.root, "lumen-cafe", "client-a")
        plan = migration.build_plan(self.project, dict(FACTS, fingerprint=state.source_fingerprint(self.project.path)),
                                    REMOTE_WOO)
        (d / "plan.json").write_text(json.dumps(plan))
        (d / "dryrun.json").write_text(json.dumps({"plan_id": plan["plan_id"], "passed": False, "at": state.now()}))
        with self.assertRaises(ValidationError):
            migration.apply(self.root, "lumen-cafe", "client-a", confirm=lambda *a: None, preflight=lambda t: None)
        sel = migration.build_plan(self.project, FACTS, REMOTE_WOO, strategy="selective")
        (d / "plan.json").write_text(json.dumps(sel))
        with self.assertRaises(ManualActionError):
            migration.apply(self.root, "lumen-cafe", "client-a", confirm=lambda *a: None, preflight=lambda t: None)

    def test_apply_stops_on_concurrent_production_change(self):
        (self.root / ".env.migrate.client-a").write_text(
            "MIGRATE_METHOD=ssh-wpcli\nMIGRATE_HOST=h.example.test\nMIGRATE_USER=deploy\nMIGRATE_SSH_KEY=/k\n"
            "MIGRATE_WP_PATH=/var/www/html\nMIGRATE_URL=https://cafe.client.example\n")
        self.rehearse()
        changed = dict(REMOTE_WOO, plugins=REMOTE_WOO["plugins"] + [{"name": "new-plugin", "status": "active", "version": "1"}])
        session = FakeSsh(changed)
        confirmed = []
        with self.assertRaises(ValidationError) as cm:
            migration.apply(self.root, "lumen-cafe", "client-a", confirm=lambda *a: confirmed.append(a),
                            preflight=lambda t: None, session_factory=lambda t: session)
        self.assertEqual(cm.exception.code, "concurrent_change")
        self.assertEqual(confirmed, [])
        self.assertFalse(any(c.startswith(("mv", "mkdir", "tar")) for c in session.commands))

    # ------------------------------------------------------------ apply: rehearsal and verified rollback

    TARGET_ENV = ("MIGRATE_METHOD=ssh-wpcli\nMIGRATE_HOST=h.example.test\nMIGRATE_USER=deploy\nMIGRATE_SSH_KEY=/k\n"
                  "MIGRATE_WP_PATH=/var/www/html\nMIGRATE_URL=https://cafe.client.example\n")
    THEME = "/var/www/html/wp-content/themes/lumen"
    PLUGIN = "/var/www/html/wp-content/plugins/lumen-tools"

    def rehearse(self, db_upgrade=False, **override):
        """Write a plan and a passing dry-run record for the current sources."""
        (self.root / ".env.migrate.client-a").write_text(self.TARGET_ENV)
        d = migration.mig_dir(self.root, "lumen-cafe", "client-a")
        plan = migration.build_plan(self.project, dict(FACTS, fingerprint=state.source_fingerprint(self.project.path)),
                                    REMOTE_WOO)
        (d / "plan.json").write_text(json.dumps(plan))
        dr = {"plan_id": plan["plan_id"], "passed": True, "at": state.now(), "db_upgrade": db_upgrade,
              "source_fingerprint": state.source_fingerprint(self.project.path),
              "components": self.project.components}
        dr.update(override)
        (d / "dryrun.json").write_text(json.dumps(dr))
        return plan

    def run_apply(self, remote, health=200, db_upgrade=False):
        return migration.apply(self.root, "lumen-cafe", "client-a", db_upgrade=db_upgrade, confirm=lambda *a: None,
                               preflight=lambda t: None, session_factory=lambda t: remote,
                               http_get=lambda url: health, out=lambda *a: None)

    def test_apply_success_installs_rehearsed_code_and_keeps_database(self):
        self.rehearse()
        remote = FakeRemote(REMOTE_WOO)
        r = self.run_apply(remote)
        self.assertEqual((r["outcome"], r["healthy"]), ("applied", True))
        self.assertEqual(remote.fs[self.THEME], "new:lumen")
        self.assertEqual(remote.fs[self.PLUGIN], "new:lumen-tools")
        self.assertTrue(any(c.startswith("umask 077 && ") and " db export /home/deploy/wpctl-backups/lumen-cafe-" in c
                            for c in remote.commands))
        self.assertTrue(r["backup"].startswith("/home/deploy/wpctl-backups/lumen-cafe-"))
        self.assertEqual(remote.modes[r["backup"] + "/database.sql"], "-rw-------")
        self.assertFalse(any(" db import" in c or " db reset" in c or "search-replace" in c for c in remote.commands))
        self.assertFalse(remote.maintenance)

    def test_apply_refuses_what_was_not_rehearsed(self):
        self.rehearse(db_upgrade=False)
        remote = FakeRemote(REMOTE_WOO)
        with self.assertRaises(ValidationError) as cm:
            self.run_apply(remote, db_upgrade=True)
        self.assertEqual(cm.exception.code, "not_rehearsed")
        self.rehearse(db_upgrade=True)
        with self.assertRaises(ValidationError) as cm:
            self.run_apply(remote, db_upgrade=False)
        self.assertEqual(cm.exception.code, "not_rehearsed")
        self.rehearse(source_fingerprint="0" * 64)
        with self.assertRaises(ValidationError) as cm:
            self.run_apply(remote)
        self.assertEqual(cm.exception.code, "not_rehearsed")
        self.rehearse(components={"themes": ["lumen"], "plugins": [], "mu_plugins": False})
        with self.assertRaises(ValidationError) as cm:
            self.run_apply(remote)
        self.assertEqual(cm.exception.code, "not_rehearsed")
        d = migration.mig_dir(self.root, "lumen-cafe", "client-a")
        legacy = json.loads((d / "dryrun.json").read_text())
        for key in ("db_upgrade", "source_fingerprint", "components"):
            legacy.pop(key)
        (d / "dryrun.json").write_text(json.dumps(legacy))
        with self.assertRaises(ValidationError) as cm:
            self.run_apply(remote)
        self.assertEqual(cm.exception.code, "not_rehearsed")
        self.assertFalse(any(c.startswith(("mv", "mkdir", "tar")) for c in remote.commands))

    def test_failed_folder_replacement_is_rolled_back_and_verified(self):
        self.rehearse()
        remote = FakeRemote(REMOTE_WOO, fail=lambda c: c.startswith("mv -- /home/deploy/wpctl-backups/") and "/staging/" in c
                            and c.endswith("/plugins/lumen-tools"))
        with self.assertRaises(ManualActionError) as cm:
            self.run_apply(remote)
        self.assertEqual(cm.exception.code, "migration_rolled_back")
        self.assertIn("verified identical", cm.exception.message)
        self.assertEqual(remote.fs[self.THEME], "old:lumen")         # installed theme removed, original back
        self.assertEqual(remote.fs[self.PLUGIN], "old:lumen-tools")  # moved to backup, then restored
        self.assertFalse(remote.maintenance)
        record = json.loads((migration.mig_dir(self.root, "lumen-cafe", "client-a") / "applied.json").read_text())
        self.assertEqual(record["outcome"], "rolled_back")

    def test_new_component_is_removed_on_rollback(self):
        self.rehearse()
        remote = FakeRemote(REMOTE_WOO, absent={self.PLUGIN})
        with self.assertRaises(ManualActionError) as cm:
            self.run_apply(remote, health=500)
        self.assertEqual(cm.exception.code, "migration_rolled_back")
        self.assertNotIn(self.PLUGIN, remote.fs)
        self.assertEqual(remote.fs[self.THEME], "old:lumen")

    def test_failed_restore_reports_rollback_incomplete_with_recovery_steps(self):
        self.rehearse()
        remote = FakeRemote(REMOTE_WOO, fail=lambda c: c.startswith("mv -- /home/deploy/wpctl-backups/") and "/prev/" in c
                            and c.endswith("/themes/lumen"))
        with self.assertRaises(ManualActionError) as cm:
            self.run_apply(remote, health=500)
        e = cm.exception
        self.assertEqual(e.code, "rollback_incomplete")
        self.assertIn("ROLLBACK INCOMPLETE", e.message)
        self.assertIn("restoring themes/lumen failed", e.message)
        self.assertRegex(e.message, r"/home/deploy/wpctl-backups/lumen-cafe-\d{8}T\d{6}Z/database\.sql")
        self.assertRegex(e.message, r"mv -- /home/deploy/wpctl-backups/lumen-cafe-\S+/prev/themes/lumen /var/www/html/wp-content/themes/lumen")
        self.assertIn("Do not import database.sql", e.message)
        self.assertEqual(remote.fs[self.PLUGIN], "old:lumen-tools")  # the other component was still restored
        record = json.loads((migration.mig_dir(self.root, "lumen-cafe", "client-a") / "applied.json").read_text())
        self.assertEqual(record["outcome"], "rollback_incomplete")

    def test_restored_folder_that_differs_is_not_reported_as_rolled_back(self):
        self.rehearse()
        remote = FakeRemote(REMOTE_WOO, corrupt_restore=self.THEME)
        with self.assertRaises(ManualActionError) as cm:
            self.run_apply(remote, health=500)
        self.assertEqual(cm.exception.code, "rollback_incomplete")
        self.assertIn(f"{self.THEME} is not the original folder", cm.exception.message)

    def test_maintenance_mode_left_on_is_rollback_incomplete(self):
        self.rehearse()
        remote = FakeRemote(REMOTE_WOO, fail=lambda c: c.endswith("maintenance-mode deactivate"))
        with self.assertRaises(ManualActionError) as cm:
            self.run_apply(remote)
        self.assertEqual(cm.exception.code, "rollback_incomplete")
        self.assertIn("still in maintenance mode", cm.exception.message)

    def test_unverifiable_destination_is_refused_before_any_change(self):
        self.rehearse()
        remote = FakeRemote(REMOTE_WOO, fail=lambda c: c.startswith("cd -- "))
        with self.assertRaises(InfrastructureError) as cm:
            self.run_apply(remote)
        self.assertEqual(cm.exception.code, "cannot_verify_rollback")
        self.assertFalse(any(c.startswith(("mv", "mkdir", "tar")) or "maintenance-mode activate" in c
                             for c in remote.commands))

    # ------------------------------------------------------------ backup location

    def assert_backup_refused(self, remote, env_extra=""):
        self.rehearse()
        (self.root / ".env.migrate.client-a").write_text(self.TARGET_ENV + env_extra)
        with self.assertRaises(ValidationError) as cm:
            self.run_apply(remote)
        self.assertEqual(cm.exception.code, "unsafe_backup_dir")
        self.assertFalse(any(" db export " in c or c.startswith("mv ") or "maintenance-mode activate" in c
                             for c in remote.commands))
        return cm.exception

    def test_backup_inside_wordpress_folder_is_refused(self):
        e = self.assert_backup_refused(FakeRemote(REMOTE_WOO), "MIGRATE_BACKUP_DIR=/var/www/html/wp-content/bak\n")
        self.assertIn("overlaps the WordPress folder", e.message)

    def test_backup_inside_document_root_is_refused(self):
        # WordPress in a subfolder of public_html; backups next to it would still be served.
        remote = FakeRemote(REMOTE_WOO, aliases={"/var/www/html": "/home/deploy/public_html/shop"})
        remote.dirs.add("/home/deploy/public_html/shop")
        e = self.assert_backup_refused(remote, "MIGRATE_BACKUP_DIR=/home/deploy/public_html/backups\n")
        self.assertIn("public_html", e.message)
        self.assertFalse(any("mkdir" in c for c in remote.commands))   # refused before creating anything

    def test_backup_in_configured_web_root_is_refused(self):
        remote = FakeRemote(REMOTE_WOO)
        remote.dirs.add("/srv/site")
        e = self.assert_backup_refused(remote, "MIGRATE_BACKUP_DIR=/srv/site/backups\nMIGRATE_WEB_ROOT=/srv/site\n")
        self.assertIn("inside the web root /srv/site", e.message)

    def test_backup_symlinked_into_web_root_is_refused(self):
        remote = FakeRemote(REMOTE_WOO, aliases={"/home/deploy/wpctl-backups": "/var/www/html/backups"})
        e = self.assert_backup_refused(remote)
        self.assertIn("/var/www/html/backups", e.message)
        self.assertIn("rmdir -- /var/www/html/backups", remote.commands)  # the folder it just created is removed

    def test_backup_that_is_not_private_stops_before_site_changes(self):
        self.rehearse()
        remote = FakeRemote(REMOTE_WOO, modes={"/home/deploy/wpctl-backups": "drwxr-xr-x"})
        with self.assertRaises(InfrastructureError) as cm:
            self.run_apply(remote)
        self.assertEqual(cm.exception.code, "backup_not_private")
        self.assertFalse(any(" db export " in c or c.startswith("mv ") for c in remote.commands))

    def test_configured_backup_dir_is_used(self):
        self.rehearse()
        (self.root / ".env.migrate.client-a").write_text(self.TARGET_ENV + "MIGRATE_BACKUP_DIR=/srv/wpo-backups/\n")
        r = self.run_apply(FakeRemote(REMOTE_WOO))
        self.assertTrue(r["backup"].startswith("/srv/wpo-backups/lumen-cafe-"))

    def test_list_and_delete_backups(self):
        self.rehearse()
        remote = FakeRemote(REMOTE_WOO)
        r = self.run_apply(remote)
        name = r["backup"].rsplit("/", 1)[1]
        kw = dict(session_factory=lambda t: remote, preflight=lambda t: None)
        listed = migration.list_backups(self.root, "lumen-cafe", "client-a", **kw)
        self.assertEqual([b["name"] for b in listed["backups"]], [name])
        self.assertTrue(listed["backups"][0]["database"])
        for bad in ("../etc", "other-site-20261218T000000Z", "lumen-cafe-latest"):
            with self.assertRaises(ValidationError):
                migration.delete_backup(self.root, "lumen-cafe", "client-a", bad, confirm=lambda *a: None, **kw)
        asked = []
        migration.delete_backup(self.root, "lumen-cafe", "client-a", name, confirm=lambda *a: asked.append(a), **kw)
        self.assertEqual(asked[0][1], f"delete {name}")
        self.assertEqual(migration.list_backups(self.root, "lumen-cafe", "client-a", **kw)["backups"], [])

    def test_backup_of_incomplete_rollback_cannot_be_deleted(self):
        self.rehearse()
        remote = FakeRemote(REMOTE_WOO, fail=lambda c: c.startswith("mv -- /home/deploy/wpctl-backups/")
                            and "/prev/" in c)
        with self.assertRaises(ManualActionError):
            self.run_apply(remote, health=500)
        record = json.loads((migration.mig_dir(self.root, "lumen-cafe", "client-a") / "applied.json").read_text())
        name = record["backup"].rsplit("/", 1)[1]
        with self.assertRaises(ManualActionError) as cm:
            migration.delete_backup(self.root, "lumen-cafe", "client-a", name, confirm=lambda *a: None,
                                    session_factory=lambda t: remote, preflight=lambda t: None)
        self.assertEqual(cm.exception.code, "backup_needed")

    # ------------------------------------------------------------ dry run: rehearse, exercise, then compare

    def dry_run(self, ws, db_upgrade=False):
        self.rehearse()
        copy = self.root / "prod-copy"
        copy.mkdir(exist_ok=True)
        (copy / "manifest.json").write_text(json.dumps({"format": 1, "slug": "lumen-cafe", "created_at": state.now()}))
        return migration.dry_run(self.root, "lumen-cafe", "client-a", copy, db_upgrade=db_upgrade,
                                 workspace_factory=lambda: ws, http_get=lambda url: ws.load(), out=lambda *a: None)

    def test_dry_run_passes_and_records_rehearsal(self):
        ws = FakeDryRunWs()
        r = self.dry_run(ws)
        self.assertTrue(r["passed"], r["problems"])
        self.assertEqual((r["db_upgrade"], r["components"]), (False, self.project.components))
        self.assertEqual(r["source_fingerprint"], state.source_fingerprint(self.project.path))
        # final snapshot comes after the new code was loaded through WP-CLI and the home page
        events = ws.events
        last_sync = max(i for i, e in enumerate(events) if e.startswith("sync"))
        loads = [i for i, e in enumerate(events) if e in ("wp-load", "http") and i > last_sync]
        last_snapshot = max(i for i, e in enumerate(events) if e == "snapshot")
        self.assertTrue(loads and last_snapshot > max(loads))
        self.assertNotIn("update-db", events)

    def test_dry_run_fails_when_plugin_changes_protected_data_on_load(self):
        def on_load(ws):
            if "lumen-tools" in ws.synced:      # the new plugin's init hook rewrites order meta
                ws.tables["postmeta"] = "rewritten"
        r = self.dry_run(FakeDryRunWs(on_load=on_load))
        self.assertFalse(r["passed"])
        self.assertEqual(r["protected_changed"], ["postmeta"])
        self.assertIn("protected data changed: postmeta", r["problems"])

    def test_dry_run_counts_orders_in_posts(self):
        def on_load(ws):
            if "lumen-tools" in ws.synced:
                ws.tables["posts"] = "shop_order status changed"
        r = self.dry_run(FakeDryRunWs(on_load=on_load))
        self.assertFalse(r["passed"])
        self.assertIn("posts", r["protected_changed"])

    def test_dry_run_rehearses_db_upgrade(self):
        def on_upgrade(ws):
            ws.tables["wc_orders"] = "migrated"
        ws = FakeDryRunWs(on_upgrade=on_upgrade)
        r = self.dry_run(ws, db_upgrade=True)
        self.assertTrue(r["db_upgrade"])
        self.assertLess(ws.events.index("update-db"), len(ws.events) - 1)
        self.assertFalse(r["passed"])
        self.assertIn("wc_orders", r["protected_changed"])

    def test_dry_run_warmup_changes_are_not_blamed_on_new_code(self):
        def on_load(ws):
            if not ws.synced:                     # the live code writes a cache on its first load only
                ws.tables["usermeta"] = "session cache"
        r = self.dry_run(FakeDryRunWs(on_load=on_load))
        self.assertTrue(r["passed"], r["problems"])
        self.assertEqual(r["warmup_changed"], ["usermeta"])

    def test_dry_run_fails_when_new_code_overwrites_a_setting(self):
        def on_load(ws):
            if "lumen-tools" in ws.synced:      # the new plugin resets the live payment gateway settings
                ws.options["woocommerce_stripe_settings"] = "test-mode defaults"
        r = self.dry_run(FakeDryRunWs(on_load=on_load))
        self.assertFalse(r["passed"])
        self.assertEqual(r["options_changed"], ["woocommerce_stripe_settings"])
        self.assertIn("options: woocommerce_stripe_settings", r["problems"][0])

    def test_dry_run_ignores_options_that_change_on_every_load(self):
        def on_load(ws):
            ws.loads += 1
            ws.options["action_scheduler_lock_async-request-runner"] = str(ws.loads)
        r = self.dry_run(FakeDryRunWs(on_load=on_load))
        self.assertTrue(r["passed"], r["problems"])
        self.assertEqual(r["options_volatile"], ["action_scheduler_lock_async-request-runner"])

    def test_dry_run_never_records_option_values(self):
        r = self.dry_run(FakeDryRunWs())
        self.assertEqual(r["protected_before"]["options"], "2 options")
        text = (migration.mig_dir(self.root, "lumen-cafe", "client-a") / "dryrun.json").read_text()
        self.assertNotIn("sk_" + "live", text)
        self.assertNotIn(hashlib.sha256(b"sk_" b"live_x").hexdigest(), text)

    def test_dry_run_reports_tables_that_change_on_every_load(self):
        def on_load(ws):
            ws.loads += 1
            ws.tables["postmeta"] = f"view counter {ws.loads}"
        r = self.dry_run(FakeDryRunWs(on_load=on_load))
        self.assertFalse(r["passed"])
        self.assertEqual(r["volatile_tables"], ["postmeta"])
        self.assertTrue(any("change on every load" in x for x in r["problems"]))

    def test_dry_run_fails_when_wordpress_does_not_load(self):
        r = self.dry_run(FakeDryRunWs(load_fails_after_sync=True))
        self.assertFalse(r["passed"])
        self.assertTrue(any("did not load" in x for x in r["problems"]))

    def test_manual_facts_file_validated(self):
        f = self.root / "facts.json"
        f.write_text(json.dumps({"wordpress_installed": True, "password": "x"}))
        with self.assertRaises(ValidationError):
            migration.load_manual_facts(f)


class FakeSsh:
    """Answers the fixed WP-CLI inspection commands of migration.inspect_ssh."""

    def __init__(self, remote):
        self.remote = remote
        self.commands = []

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def run(self, cmd, stdin=None, capture=True):
        self.commands.append(cmd)
        r = self.remote
        if " cli info" in cmd:
            return Completed(0, json.dumps({"php_version": r["php_version"]}).encode())
        if " plugin list" in cmd:
            return Completed(0, json.dumps(r["plugins"]).encode())
        if " theme list" in cmd:
            return Completed(0, json.dumps(r["themes"]).encode())
        if " db tables" in cmd:
            assert "--format=csv" in cmd
            return Completed(0, b"wp_options,wp_users,wp_wc_orders\n")
        if " core version" in cmd:
            return Completed(0, r["wp_version"].encode())
        if " db prefix" in cmd:
            return Completed(0, b"wp_")
        if " option get home" in cmd:
            return Completed(0, r["home"].encode())
        if cmd.startswith("test -d"):
            return Completed(0)
        return Completed(0, b"1")


class FakeRemote(FakeSsh):
    """A destination with a tiny file system: folders map to a content label whose SHA-256 is its digest.
    $HOME is /home/deploy; `aliases` maps a path to its physical location (a symlink)."""

    HOME = "/home/deploy"

    def __init__(self, remote, fail=None, absent=(), corrupt_restore=None, aliases=None, modes=None):
        super().__init__(remote)
        self.fail = fail
        self.corrupt_restore = corrupt_restore
        self.aliases = dict(aliases or {})
        self.maintenance = False
        self.fs = {p: "old:" + p.rsplit("/", 1)[1] for p in ("/var/www/html/wp-content/themes/lumen",
                                                            "/var/www/html/wp-content/plugins/lumen-tools")
                   if p not in absent}
        self.dirs = {"/var/www/html", "/var/www/html/wp-content", self.HOME}
        self.modes = dict(modes or {})
        self.forced_modes = dict(modes or {})

    def real(self, path):
        path = path.replace("$HOME", self.HOME)
        for alias, target in self.aliases.items():
            if path == alias or path.startswith(alias + "/"):
                return target + path[len(alias):]
        return path

    def run(self, cmd, stdin=None, capture=True):
        self.commands.append(cmd)
        if self.fail and self.fail(cmd):
            return Completed(1, b"", b"simulated failure")
        if cmd.startswith("umask 077 && "):
            cmd = cmd[len("umask 077 && "):]
            if " db export " in cmd:
                dump = shlex.split(cmd)[-1]
                self.fs[dump] = "dump"
                self.modes[dump] = self.forced_modes.get(dump, "-rw-------")
                return Completed(0)
        if cmd.startswith("cd -- ") and cmd.endswith("&& pwd -P"):
            path = self.real(shlex.split(cmd.split(" && ")[0])[2])
            return Completed(0, path.encode()) if path in self.dirs else Completed(1)
        if cmd.startswith("cd -- "):
            path = shlex.split(cmd.split(" && ")[0])[2]
            if path not in self.fs:
                return Completed(1)
            return Completed(0, (hashlib.sha256(self.fs[path].encode()).hexdigest() + "  -\n").encode())
        if "maintenance-mode" in cmd:
            if cmd.endswith("is-active"):
                return Completed(0 if self.maintenance else 1)
            self.maintenance = cmd.endswith("activate") and not cmd.endswith("deactivate")
            return Completed(0)
        argv = shlex.split(cmd)
        if argv[0] not in ("mv", "rm", "test", "tar", "mkdir", "chmod", "ls"):
            self.commands.pop()
            return super().run(cmd, stdin, capture)
        argv = [self.real(a) for a in argv]
        if argv[0] == "mkdir":
            for d in argv[3:]:
                parts = d.split("/")
                for i in range(2, len(parts) + 1):
                    self.dirs.add("/".join(parts[:i]))
        elif argv[0] == "chmod":
            mode = {"600": "-rw-------", "700": "drwx------"}[argv[1]]
            self.modes[argv[3]] = self.forced_modes.get(argv[3], mode)
        elif argv[0] == "ls" and argv[1] == "-ld":
            return Completed(0, (self.modes.get(argv[3], "drwxr-xr-x") + " 2 deploy deploy 4096 " + argv[3]).encode())
        elif argv[0] == "ls" and argv[1] == "-1":
            base = argv[3] + "/"
            names = sorted({d[len(base):].split("/")[0] for d in self.dirs if d.startswith(base)})
            return Completed(0, "\n".join(names).encode())
        elif argv[0] == "mv":
            src, dst = argv[2], argv[3]
            if src not in self.fs:
                return Completed(1, b"", b"no such file")
            self.fs[dst] = self.fs.pop(src)
            if dst == self.corrupt_restore and "/prev/" in src:
                self.fs[dst] = "partially copied"
        elif argv[0] == "rm":
            target = argv[3]
            for coll in (self.fs, self.dirs):
                for k in [k for k in coll if k == target or k.startswith(target + "/")]:
                    coll.remove(k) if isinstance(coll, set) else coll.pop(k)
        elif argv[:2] == ["test", "-d"]:
            return Completed(0 if argv[2] in self.fs or argv[2] in self.dirs else 1)
        elif argv[:2] == ["test", "-s"]:
            return Completed(0 if argv[2] in self.fs else 1)
        elif argv[:3] == ["test", "!", "-e"]:
            return Completed(1 if argv[3] in self.fs or argv[3] in self.dirs else 0)
        elif argv[0] == "tar":
            staging = argv[-1]
            self.fs[f"{staging}/wp-content/themes/lumen"] = "new:lumen"
            self.fs[f"{staging}/wp-content/plugins/lumen-tools"] = "new:lumen-tools"
        return Completed(0)


class FakeDryRunWs:
    """Local workspace for dry runs: protected tables are labels; hooks simulate code that writes on load."""

    def __init__(self, on_load=None, on_upgrade=None, load_fails_after_sync=False):
        self.tables = {"users": "u1", "usermeta": "um1", "posts": "p1", "postmeta": "pm1", "wc_orders": "o1"}
        self.options = {"siteurl": "https://cafe.client.example", "woocommerce_stripe_settings": "sk_" "live_x"}
        self.loads = 0
        self.on_load, self.on_upgrade, self.load_fails_after_sync = on_load, on_upgrade, load_fails_after_sync
        self.synced, self.events = [], []

    def site_exists(self, slug):
        return True

    def import_bundle(self, slug, src, backups_dir=None):
        self.events.append("import")

    def sync_code(self, slug, path, kind):
        self.synced.append(Path(path).name)
        self.events.append(f"sync {Path(path).name}")

    def load(self):
        self.events.append("http")
        if self.on_load:
            self.on_load(self)
        return 200

    def wp(self, slug, *args, **kw):
        import subprocess
        if args[:2] == ("core", "update-db"):
            self.events.append("update-db")
            if self.on_upgrade:
                self.on_upgrade(self)
        elif args[:2] == ("core", "is-installed"):
            self.events.append("wp-load")
            if self.load_fails_after_sync and self.synced:
                raise subprocess.CalledProcessError(255, "wp")
            if self.on_load:
                self.on_load(self)

    def wp_value(self, slug, *args):
        assert "--skip-plugins" in args and "--skip-themes" in args, "snapshots must not load plugins"
        if "prefix" in args:
            return "wp_"
        if "tables" in args:
            assert "--format=csv" in args
            self.events.append("snapshot")
            return ",".join([f"wp_{t}" for t in self.tables] + ["wp_options"])
        sql = args[args.index("query") + 1]
        if "`wp_options`" in sql:
            assert "_transient_" in sql
            return "\n".join(f"{n}\t{hashlib.sha256(v.encode()).hexdigest()}" for n, v in self.options.items())
        return self.tables[re.search(r"`wp_(\w+)`", sql).group(1)]


def make_zip(entries, modes=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in entries.items():
            info = zipfile.ZipInfo(name)
            if modes and name in modes:
                info.external_attr = modes[name] << 16
            z.writestr(info, data)
    return buf.getvalue()


class PackageInspectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def zip(self, entries, modes=None):
        p = self.d / f"pkg{len(list(self.d.iterdir()))}.zip"
        p.write_bytes(make_zip(entries, modes))
        return p

    def test_theme_zip(self):
        p = self.zip({"nova/style.css": "/*\nTheme Name: Nova (fictional)\nVersion: 2.1\nRequires PHP: 8.1\n"
                                        "License: GPLv2\n*/", "nova/functions.php": "<?php // purchase code check\n",
                      "nova/theme.json": "{}", "nova/templates/index.html": ""})
        info = themes.inspect_zip(p)
        self.assertEqual((info["kind"], info["slug"]), ("theme", "nova"))
        self.assertEqual(info["headers"]["Requires PHP"], "8.1")
        self.assertTrue(info["signals"]["license_activation"])
        self.assertTrue(info["signals"]["block_templates"])

    def test_capitalised_commercial_folder(self):
        p = self.zip({"Nova/style.css": "/* Theme Name: Nova */"})
        self.assertEqual(themes.inspect_zip(p)["slug"], "Nova")

    def test_child_theme_and_plugin(self):
        child = themes.inspect_zip(self.zip({"nova-child/style.css": "/*\nTheme Name: Nova Child\nTemplate: nova\n*/"}))
        self.assertEqual(child["child_theme_of"], "nova")
        plugin = themes.inspect_zip(self.zip({"nova-tools/nova-tools.php": "<?php\n/* Plugin Name: Nova Tools */"}))
        self.assertEqual(plugin["kind"], "plugin")

    def test_unsafe_zips(self):
        for entries, modes in [({"../evil.php": "x"}, None), ({"/abs/style.css": "x"}, None),
                               ({"nova/style.css": "/* Theme Name: x */", "other/x.php": "x"}, None),
                               ({"nova/style.css": "/* Theme Name: x */", "nova/link": "/etc/passwd"},
                                {"nova/link": stat.S_IFLNK | 0o777}),
                               ({"nova/readme.txt": "not a theme"}, None), ({"nova\\style.css": "x"}, None)]:
            with self.assertRaises(ValidationError, msg=str(entries)):
                themes.inspect_zip(self.zip(entries, modes))

    def test_extract(self):
        p = self.zip({"nova/style.css": "/* Theme Name: Nova */", "nova/inc/a.php": "<?php"})
        info, folder = themes.extract_zip(p, self.d / "out")
        self.assertTrue((folder / "inc/a.php").is_file())

    def test_packages_inside_repo_must_be_ignored(self):
        self.assertTrue(themes.in_tracked_repo(ROOT, ROOT / "projects" / "theme.zip"))
        self.assertFalse(themes.in_tracked_repo(ROOT, ROOT / "commercial-assets" / "theme.zip"))
        self.assertFalse(themes.in_tracked_repo(ROOT, Path("/tmp/theme.zip")))


class AdapterAndChildThemeTests(unittest.TestCase):
    def test_adapters_load_and_are_honest(self):
        for kind in ("themes", "builders"):
            adapters = themes.load_adapters(kind)
            self.assertTrue(adapters)
            for name, a in adapters.items():
                self.assertIs(a["facts_verified"], False, name)
                self.assertIn("distribution", a)
                if a["distribution"] == "commercial":
                    self.assertTrue(a["install"].get("zip_required"), name)
        self.assertEqual(set(themes.load_adapters("hosting")), {"vps", "cpanel", "managed", "shared", "admin-only"})

    def test_builder_detection(self):
        found = themes.detect_builders([{"name": "elementor"}, {"name": "woocommerce"}], [{"name": "Divi"}])
        self.assertEqual(sorted(found), ["divi", "elementor"])

    def test_child_theme_scaffold(self):
        with tempfile.TemporaryDirectory() as d:
            t = themes.scaffold_child_theme(Path(d), "astra", slug="lumen-cafe")
            style = (t / "style.css").read_text()
            self.assertIn("Template: astra", style)
            self.assertIn("get_template_directory_uri", (t / "functions.php").read_text())
            a = themes.analyse_source(t, "theme")
            self.assertEqual(a["headers"]["Template"], "astra")
            with self.assertRaises(ValidationError):
                themes.scaffold_child_theme(Path(d), "astra", slug="lumen-cafe")
            with self.assertRaises(ValidationError):
                themes.scaffold_child_theme(Path(d), "../x")


class CredentialExclusionTests(unittest.TestCase):
    def test_path_rules(self):
        flagged = {f["path"] for f in sensitive.check_paths([
            "clients/harbor/project.json", ".env.deploy", ".env.local", "dump.sql", "keys/id_ed25519", "x/server.pem",
            "projects/a/wp-config.php", "commercial-assets/avada.zip", "projects/a/test-results/s.png",
            "README.md", ".env.example", "projects/a/theme/style.css", "tests/fixtures/whm/valid/x.json"])}
        self.assertEqual(flagged, {"clients/harbor/project.json", ".env.deploy", ".env.local", "dump.sql",
                                   "keys/id_ed25519", "x/server.pem", "projects/a/wp-config.php",
                                   "commercial-assets/avada.zip", "projects/a/test-results/s.png"})

    def test_content_rules(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "a.txt").write_text("-----BEGIN " + "OPENSSH PRIVATE KEY-----\nabc\n")
            (Path(d) / "b.php").write_text("define('DB_" + "PASSWORD', 'abcdefghijklmnop');")
            (Path(d) / "c.md").write_text("Use DEPLOY_SSH_KEY=~/.ssh/key (a path)")
            self.assertEqual({f["path"] for f in sensitive.check_contents(d, ["a.txt", "b.php", "c.md"])}, {"a.txt", "b.php"})

    def test_repository_is_clean(self):
        self.assertEqual(sensitive.audit(ROOT), [])


class FakeWs:
    def __init__(self):
        from wpo_helpers import FakeWorkspace
        self.inner = FakeWorkspace()

    def facts(self, slug):
        return self.inner.facts(slug)

    def export_files(self, slug, f):
        from wpo_helpers import wordpress_tar
        f.write(wordpress_tar({"./wp-includes/version.php": b"<?php $wp_version = '6.9';",
                               "./wp-config.php": b"<?php secret",
                               "./wp-content/themes/lumen/style.css": b"/* Theme Name: Lumen */",
                               "./wp-content/themes/nova/style.css": b"/* Theme Name: Nova (commercial) */",
                               "./wp-content/plugins/nova-core/nova-core.php": b"<?php"}))

    def export_db(self, slug, f, portable=False):
        self.inner.export_db(slug, f, portable)


class HandoverTests(unittest.TestCase):
    def test_portable_package(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            ws = make_project(root, "lumen-cafe", "private")
            data = json.loads((ws / "project.json").read_text())
            data["dependencies"] = [{"type": "theme", "slug": "nova", "source": "commercial", "redistributable": False,
                                     "license": "marketplace"},
                                    {"type": "plugin", "slug": "nova-core", "source": "commercial", "redistributable": True}]
            (ws / "project.json").write_text(json.dumps(data))
            project = projects.resolve(root, "lumen-cafe")
            out, manifest = handover.package(root, project, workspace=FakeWs(), out_dir=root / "delivery")
            names = sorted(p.name for p in out.iterdir())
            self.assertEqual(names, ["checksums.sha256", "database.sql", "dependency-list.md", "handover-guide.md",
                                     "installation-guide.md", "manifest.json", "migration-checklist.md",
                                     "requirements.md", "wordpress-files.tar.gz"])
            import tarfile
            with tarfile.open(out / "wordpress-files.tar.gz") as t:
                files = t.getnames()
            self.assertNotIn("wp-config.php", files)
            self.assertFalse(any(f.startswith("wp-content/themes/nova") for f in files))
            self.assertTrue(any(f.startswith("wp-content/plugins/nova-core") for f in files))
            self.assertEqual(manifest["excluded_commercial_packages"], ["themes/nova"])
            text = "".join((out / n).read_text() for n in names if n.endswith(".md"))
            self.assertIn("search-replace 'http://lumen-cafe.localhost:8088'", text)
            self.assertIn("NOT included", text)
            for forbidden in ["CLAUDE", "AGENTS.md", "wpctl deploy", ".env", "portfolio-admin\n"]:
                self.assertNotIn(forbidden, text)
            sums = (out / "checksums.sha256").read_text()
            self.assertEqual(len(sums.splitlines()), len(names) - 1)


if __name__ == "__main__":
    unittest.main()
