"""wpctl structured output, exit codes and CI eligibility (no Docker needed)."""
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from wpo_helpers import ROOT, load_script

ci = load_script("ci_affected_sites_cli", ROOT / "scripts/ci-affected-sites.py")


def wpctl(*args, env=None):
    e = dict(os.environ, **(env or {}))
    return subprocess.run([sys.executable, str(ROOT / "wpctl"), *args], capture_output=True, text=True, env=e)


class CliTests(unittest.TestCase):
    def test_version_and_help(self):
        self.assertIn("0.4.0", wpctl("--version").stdout)
        help_text = wpctl("--help").stdout
        for c in ["migrate", "package", "backup", "restore", "inspect", "test", "list"]:
            self.assertIn(c, help_text)
        for removed in ["deploy", "remote", "--production"]:
            self.assertNotIn(f"    {removed} ", help_text)
            self.assertEqual(wpctl(removed).returncode, 2, removed)

    def test_json_list(self):
        r = wpctl("--json", "list")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["status"], "success")
        self.assertTrue(all(p["classification"] in ("portfolio", "private") for p in data["projects"]))

    def test_invalid_slug_exit_code(self):
        r = wpctl("--json", "inspect", "../etc")
        self.assertEqual(r.returncode, 3)
        self.assertEqual(json.loads(r.stdout)["error"]["code"], "invalid_slug")

    def test_unknown_project_exit_code(self):
        r = wpctl("--json", "url", "no-such-site-xyz")
        self.assertEqual(r.returncode, 4)

    def test_adapters_json(self):
        data = json.loads(wpctl("--json", "adapters", "builders").stdout)
        self.assertIn("elementor", data["builders"])


class CiEligibilityTests(unittest.TestCase):
    def test_private_paths_never_selected(self):
        with redirect_stderr(io.StringIO()):
            sel, _ = ci.select_sites(["clients/harbor-dental/theme/style.css", "commercial-assets/x.zip"], ["fitness"])
        self.assertEqual(sel, [])

    def test_private_manual_selection_rejected(self):
        with mock.patch.object(ci, "discover_sites", return_value=["fitness"]), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            for sites in ["clients/harbor-dental", "../clients/x"]:
                with self.assertRaises(SystemExit):
                    ci.main(["--event", "workflow_dispatch", "--sites", sites])

    def test_library_changes_select_all(self):
        with redirect_stderr(io.StringIO()):
            self.assertEqual(ci.select_sites(["orchestrator/runtime.py"], ["a1", "b2"])[0], ["a1", "b2"])

    def test_non_portfolio_project_json_excluded(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for slug, cls in [("good-site", "portfolio"), ("odd-site", "private")]:
                p = root / "projects" / slug
                (p / "seed").mkdir(parents=True)
                (p / "seed/seed.sh").write_text("")
                (p / "playwright.config.js").write_text("")
                (p / "project.json").write_text(json.dumps({"classification": cls}))
            self.assertEqual(ci.discover_sites(root), ["good-site"])

    def test_e2e_script_refuses_private_in_ci(self):
        r = subprocess.run(["bash", str(ROOT / "scripts/ci-e2e.sh"), "--no-provision", "no-such-site-xyz"],
                           capture_output=True, text=True, env=dict(os.environ, GITHUB_ACTIONS="true",
                                                                    WPCTL_LOCAL_PRIVATE="1"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("portfolio sites only", r.stdout + r.stderr)

    def test_workflows_never_deploy_or_use_secrets_for_production(self):
        for wf in (ROOT / ".github/workflows").glob("*.yml"):
            text = wf.read_text()
            for forbidden in ["wpctl deploy", "wpctl remote", "migrate apply", "SSH_PRIVATE_KEY", "CLOUDFLARE",
                              "DEPLOY_HOST", "ssh-agent"]:
                self.assertNotIn(forbidden, text, f"{wf.name}: {forbidden}")


if __name__ == "__main__":
    unittest.main()
