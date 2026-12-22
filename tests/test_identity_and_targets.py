"""Dynamic website identifiers, domain generation, project classification and target configuration."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from wpo_helpers import ROOT, git_init, make_project

from orchestrator import ids, projects, targets
from orchestrator.errors import ConflictError, NotFoundError, ValidationError


class SlugTests(unittest.TestCase):
    def test_arbitrary_valid_slugs(self):
        for s in ["abc", "lumen-cafe", "harbor-dental-2", "a1b2c3", "x" * 24]:
            self.assertEqual(ids.validate_slug(s), s)

    def test_rejected_slugs(self):
        for s in ["ab", "x" * 25, "Lumen", "-lead", "trail-", "double--hyphen", "1start", "a_b", "../etc", "a/b",
                  "a;id", "a b", "", None, "café"]:
            with self.assertRaises(ValidationError, msg=s):
                ids.validate_slug(s)

    def test_reserved_slugs(self):
        for s in ["www", "admin", "staging", "wordpress", "projects", "clients", "bundles", "whm-x", "wp-hosting"]:
            with self.assertRaises(ValidationError, msg=s):
                ids.validate_slug(s)

    def test_legacy_slugs_for_local_commands(self):
        self.assertEqual(ids.validate_existing_slug("ab"), "ab")
        for s in ["../a", "A", "a;b", "a" * 25]:
            with self.assertRaises(ValidationError):
                ids.validate_existing_slug(s)


class DomainTests(unittest.TestCase):
    def test_generation_uses_configured_base(self):
        self.assertEqual(ids.generate_domain("restaurant", "sites.example.net"), "restaurant.sites.example.net")
        self.assertEqual(ids.generate_domain("lumen-cafe", "hosting.example.test"), "lumen-cafe.hosting.example.test")

    def test_generation_validates_both_parts(self):
        for slug, base in [("Bad", "example.test"), ("good-slug", "https://example.test"), ("good-slug", "example")]:
            with self.assertRaises(ValidationError):
                ids.generate_domain(slug, base)

    def test_no_hardcoded_domain_in_logic(self):
        for p in list((ROOT / "orchestrator").glob("*.py")) + [ROOT / "wpctl"]:
            self.assertNotIn("sites.example.net", p.read_text(), p)


class TargetTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        (self.root / name).write_text(text)

    BASE = ("MIGRATE_METHOD=ssh-wpcli\nMIGRATE_HOSTING_TYPE=vps\nMIGRATE_HOST=h.example.test\n"
            "MIGRATE_USER=deploy\nMIGRATE_SSH_KEY=/k\nMIGRATE_WP_PATH=/var/www/html\n")

    def test_missing_or_invalid_target_name(self):
        with self.assertRaises(NotFoundError):
            targets.load_migration_target(self.root, "missing")
        with self.assertRaises(ValidationError):
            targets.load_migration_target(self.root, "../x")

    def test_secrets_refused(self):
        for extra in ["MIGRATE_PASSWORD=hunter2\n", "MIGRATE_SSH_PRIVATE_KEY=abc\n",
                      "MIGRATE_SSH_KEY=-----BEGIN " + "OPENSSH PRIVATE KEY-----\n", "CLOUDFLARE_TOKEN=x\n"]:
            self.write(".env.migrate.client-a", self.BASE + extra)
            with self.assertRaises(ValidationError, msg=extra):
                targets.load_migration_target(self.root, "client-a")

    def test_unsafe_values_refused(self):
        for line in ["MIGRATE_HOST=-oProxyCommand=evil", "MIGRATE_USER=root;id", "MIGRATE_PORT=0",
                     "MIGRATE_URL=https://x.example/path", "MIGRATE_WP_CLI=wp;id"]:
            self.write(".env.migrate.client-a", self.BASE + line + "\n")
            with self.assertRaises(ValidationError, msg=line):
                targets.load_migration_target(self.root, "client-a")

    def test_migration_targets(self):
        self.write(".env.migrate.client-a", "MIGRATE_METHOD=ssh-wpcli\nMIGRATE_HOSTING_TYPE=vps\nMIGRATE_HOST=h.example.test\n"
                                            "MIGRATE_USER=deploy\nMIGRATE_SSH_KEY=/k\nMIGRATE_WP_PATH=/var/www/html\n")
        t = targets.load_migration_target(self.root, "client-a")
        self.assertTrue(t.uses_ssh)
        self.write(".env.migrate.client-b", "MIGRATE_METHOD=manual\nMIGRATE_HOSTING_TYPE=admin-only\n")
        self.assertFalse(targets.load_migration_target(self.root, "client-b").uses_ssh)
        self.write(".env.migrate.client-c", "MIGRATE_METHOD=ssh-wpcli\nMIGRATE_HOST=h.example.test\nMIGRATE_USER=d\n"
                                            "MIGRATE_SSH_KEY=/k\nMIGRATE_WP_PATH=/var/www/../etc\n")
        with self.assertRaises(ValidationError):
            targets.load_migration_target(self.root, "client-c")


class ClassificationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_resolution_and_classification(self):
        make_project(self.root, "lumen-cafe", "portfolio")
        make_project(self.root, "harbor-dental", "private")
        self.assertEqual(projects.resolve(self.root, "lumen-cafe").manifest_classification, "portfolio")
        p = projects.resolve(self.root, "harbor-dental")
        self.assertTrue(p.private)
        self.assertEqual(p.manifest_classification, "private-staging")
        self.assertEqual([x.slug for x in projects.all_projects(self.root)], ["harbor-dental", "lumen-cafe"])

    def test_duplicate_slug_across_workspaces(self):
        make_project(self.root, "lumen-cafe", "portfolio")
        make_project(self.root, "lumen-cafe", "private")
        with self.assertRaises(ConflictError):
            projects.resolve(self.root, "lumen-cafe")
        with self.assertRaises(ConflictError):
            projects.create(self.root, "lumen-cafe", "private")

    def test_classification_cannot_change_silently(self):
        ws = make_project(self.root, "harbor-dental", "private")
        data = json.loads((ws / "project.json").read_text())
        data["classification"] = "portfolio"
        (ws / "project.json").write_text(json.dumps(data))
        with self.assertRaises(ConflictError):
            projects.resolve(self.root, "harbor-dental")

    def test_create_scaffolds_private_project(self):
        p = projects.create(self.root, "harbor-dental", "private", php="8.2")
        self.assertEqual(p.path, self.root / "clients/harbor-dental")
        self.assertEqual(p.path.stat().st_mode & 0o777, 0o700)
        for f in ("project.json", "brief.md", "handoff.md"):
            self.assertTrue((p.path / f).is_file())
        handoff = (p.path / "handoff.md").read_text()
        for section in ("Requirements", "Architecture decisions", "Completed work", "Pending tasks", "Modified files",
                        "Test evidence", "Known issues", "Deployment status"):
            self.assertIn(f"## {section}", handoff)
        self.assertEqual(p.requirements["php"], ">=8.2")
        self.assertEqual(p.php_runtime, "8.2")

    def test_legacy_portfolio_inference(self):
        make_project(self.root, "lumen-cafe", "portfolio", meta=False)
        p = projects.resolve(self.root, "lumen-cafe")
        self.assertTrue(p.legacy)
        self.assertEqual(p.components["themes"], ["lumen"])
        self.assertEqual(p.components["plugins"], ["lumen-tools"])

    def test_private_project_without_metadata_refused(self):
        make_project(self.root, "harbor-dental", "private", meta=False)
        with self.assertRaises(ValidationError):
            projects.resolve(self.root, "harbor-dental")


class PrivateWorkspaceExclusionTests(unittest.TestCase):
    def test_confidential_paths_are_ignored(self):
        for path in ["clients/harbor-dental/project.json", "private/local-x.txt", "bundles/x/manifest.json",
                     "backups/x/db.sql", "state/tests/x.json", "generated/local/x.conf", "commercial-assets/theme.zip",
                     ".env.deploy", ".env.deploy.clients", ".env.migrate.client-a", ".env.local", "dump.sql",
                     "dump.sql.gz", "projects/lumen/test-results/a.png", "projects/lumen/playwright-report/index.html",
                     "projects/lumen/node_modules/x/index.js"]:
            r = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", "--no-index", path])
            self.assertEqual(r.returncode, 0, f"{path} is not ignored")

    def test_examples_are_tracked(self):
        for path in [".env.example", ".env.migrate.example"]:
            r = subprocess.run(["git", "-C", str(ROOT), "check-ignore", "-q", "--no-index", path])
            self.assertEqual(r.returncode, 1, f"{path} should not be ignored")


if __name__ == "__main__":
    unittest.main()
