"""Bundle format (whm-deployment 1.0): schema fixtures, bundle production and local validation."""
import gzip
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path

from wpo_helpers import FACTS, ROOT, FakeWorkspace, make_project, wordpress_tar

from orchestrator import bundle, jsonschema_lite, projects, protocol
from orchestrator.errors import ValidationError

FIXTURES = ROOT / "tests/fixtures/whm"


class SchemaFixtureTests(unittest.TestCase):
    def test_valid_fixtures(self):
        for p in sorted((FIXTURES / "valid").glob("*.json")):
            self.assertEqual(jsonschema_lite.validate_named(json.loads(p.read_text()), "manifest.schema.json"), [], p.name)

    def test_invalid_fixtures(self):
        for p in sorted((FIXTURES / "invalid").glob("*.json")):
            self.assertTrue(jsonschema_lite.validate_named(json.loads(p.read_text()), "manifest.schema.json"), p.name)

    def test_response_fixtures(self):
        statuses = {}
        for p in sorted((FIXTURES / "responses").glob("*.json")):
            r = protocol.parse_response(p.read_text())
            statuses[p.stem] = protocol.deployed(r)
        self.assertEqual(statuses, {"deploy-rejected": False, "deploy-rolled-back": False, "deploy-success": True})

    def test_unparseable_response_is_not_success(self):
        for text in ["", "Permission denied (publickey).", '{"status": "success"}', '{"status":"ok","protocol_version":"1.0"}']:
            self.assertFalse(protocol.deployed(protocol.parse_response(text)), text)


class BundleTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def build(self, mode, classification="portfolio", slug="lumen-cafe", **kw):
        make_project(self.root, slug, classification) if not (self.root / projects.WORKSPACES[classification] / slug).exists() else None
        project = projects.resolve(self.root, slug)
        return bundle.build_bundle(self.root, project, mode, facts=FACTS, workspace=FakeWorkspace(), **kw)

    def test_code_only_bundle(self):
        path, m, digest = self.build("code-only")
        self.assertEqual(sorted(p.name for p in path.iterdir()),
                         ["checksums.sha256", "manifest.json", "requirements.json", "wordpress-files.tar.gz"])
        self.assertEqual(m["code_scope"], {"core": False, "themes": ["lumen"], "plugins": ["lumen-tools"], "mu_plugins": False})
        self.assertEqual(m["site"], {"slug": "lumen-cafe", "classification": "portfolio", "requested_domain": None,
                                     "title": "Lumen Cafe (fictional)"})
        self.assertEqual(digest, protocol.sha256_file(path / "manifest.json"))
        with tarfile.open(path / "wordpress-files.tar.gz") as t:
            names = t.getnames()
        self.assertIn("wp-content/themes/lumen/style.css", names)
        self.assertTrue(all(n.startswith("wp-content") for n in names))
        self.assertEqual(path.stat().st_mode & 0o777, 0o700)

    def test_fresh_bundle_from_local_site(self):
        path, m, _ = self.build("fresh")
        self.assertEqual(m["source"], {"url": "http://lumen-cafe.localhost:8088"})
        self.assertTrue(m["wordpress"]["woocommerce"]["used"])
        sources = {p["slug"]: p["source"] for p in m["wordpress"]["plugins"]}
        self.assertEqual(sources, {"lumen-tools": "custom", "woocommerce": "wordpress.org"})
        with tarfile.open(path / "wordpress-files.tar.gz") as t:
            names = set(t.getnames())
        self.assertNotIn("wp-config.php", names)
        self.assertNotIn("wp-content/cache/page.html", names)
        self.assertIn("wp-content/uploads/2026/12/menu.txt", names)
        self.assertTrue(all(not n.startswith("./") for n in names))

    def test_private_bundle_is_protected(self):
        _, m, _ = self.build("fresh", classification="private", slug="harbor-dental")
        self.assertEqual(m["site"]["classification"], "private-staging")
        self.assertFalse(m["security"]["search_indexing"])
        self.assertTrue(m["security"]["contains_personal_data"])
        st = m["security"]["staging"]
        self.assertTrue(st["block_email"] and st["block_payments"] and st["block_external_http"])

    def test_private_staging_protections_cannot_be_disabled(self):
        ws = make_project(self.root, "harbor-dental", "private")
        data = json.loads((ws / "project.json").read_text())
        data["deploy"]["staging"] = {"block_payments": False, "block_email": False, "mail_redirect": "qa@example.invalid"}
        (ws / "project.json").write_text(json.dumps(data))
        _, m, _ = self.build("fresh", classification="private", slug="harbor-dental")
        self.assertTrue(m["security"]["staging"]["block_payments"])
        self.assertTrue(m["security"]["staging"]["block_email"])
        self.assertEqual(m["security"]["staging"]["mail_redirect"], "qa@example.invalid")

    def test_requested_domain(self):
        _, m, _ = self.build("fresh", requested_domain="menu.client.example")
        self.assertEqual(m["site"]["requested_domain"], "menu.client.example")

    def test_tampering_detected(self):
        path, _, _ = self.build("code-only")
        with open(path / "wordpress-files.tar.gz", "ab") as f:
            f.write(b"x")
        with self.assertRaises(ValidationError):
            protocol.validate_bundle(path)

    def test_extra_file_rejected(self):
        path, _, _ = self.build("code-only")
        (path / "notes.txt").write_text("x")
        with self.assertRaises(ValidationError):
            protocol.validate_bundle(path)

    def test_classification_mismatch_rejected(self):
        path, _, _ = self.build("code-only")
        with self.assertRaises(ValidationError):
            protocol.validate_bundle(path, expected_classification="private-staging")

    def test_unsafe_archives(self):
        def bad(name, typ=tarfile.REGTYPE):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as t:
                i = tarfile.TarInfo(name)
                i.type = typ
                i.linkname = "/etc/passwd"
                t.addfile(i, io.BytesIO(b"") if typ == tarfile.REGTYPE else None)
            buf.seek(0)
            return buf
        for name, typ in [("../escape", tarfile.REGTYPE), ("/etc/x", tarfile.REGTYPE), ("a\\b", tarfile.REGTYPE),
                          ("wp-content/link", tarfile.SYMTYPE), ("wp-content/hard", tarfile.LNKTYPE),
                          ("wp-content/fifo", tarfile.FIFOTYPE)]:
            with self.assertRaises(ValidationError, msg=name):
                protocol.repack(bad(name, typ), self.root / f"out-{abs(hash(name))}.tar.gz")

    def test_code_scope_enforced_on_scan(self):
        out = self.root / "a.tar.gz"
        protocol.repack(io.BytesIO(wordpress_tar()), out)
        with self.assertRaises(ValidationError):
            protocol.scan_archive(out, {"core": False, "themes": ["lumen"], "plugins": [], "mu_plugins": False})

    def test_sql_precheck(self):
        p = self.root / "d.sql"
        p.write_text("CREATE TABLE `wp_options` (x int);\nCREATE DEFINER=`root`@`%` TRIGGER t BEFORE INSERT ON x FOR EACH ROW SET @a=1;\n")
        with self.assertRaises(ValidationError):
            protocol.sql_precheck(p, "wp_")
        p.write_text("CREATE TABLE `wp_posts` (x int);\n")
        with self.assertRaises(ValidationError):
            protocol.sql_precheck(p, "wp_")

    def test_symlinked_component_source_refused(self):
        ws = make_project(self.root, "lumen-cafe")
        (ws / "lumen" / "evil.php").symlink_to("/etc/passwd")
        with self.assertRaises(ValidationError):
            self.build("code-only")

    def test_deterministic_archive(self):
        a, b = self.root / "a.tar.gz", self.root / "b.tar.gz"
        protocol.repack(io.BytesIO(wordpress_tar()), a)
        protocol.repack(io.BytesIO(wordpress_tar()), b)
        self.assertEqual(protocol.sha256_file(a), protocol.sha256_file(b))
        with gzip.open(a) as g:
            g.read(1)


if __name__ == "__main__":
    unittest.main()
