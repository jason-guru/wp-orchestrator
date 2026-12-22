import importlib.machinery, importlib.util, io, tempfile, unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(name, path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


ci = load('ci_affected_sites', ROOT / 'scripts/ci-affected-sites.py')
SITES = ['bakery', 'fitness']


class SelectSitesTests(unittest.TestCase):
    def select(self, *paths):
        with redirect_stderr(io.StringIO()):
            return ci.select_sites(list(paths), SITES)[0]

    def test_only_changed_site(self):
        self.assertEqual(self.select('projects/fitness/ironpeak/theme.json'), ['fitness'])
        self.assertEqual(self.select('projects/bakery/seed/seed.php', 'projects/fitness/ci.json'), ['bakery', 'fitness'])

    def test_site_docs_do_not_trigger(self):
        self.assertEqual(self.select('projects/fitness/review.md', 'projects/fitness/handoff.md'), [])
        # A nested README is code-adjacent, not a planning record: it still counts.
        self.assertEqual(self.select('projects/fitness/ironpeak/readme.txt'), ['fitness'])

    def test_shared_infrastructure_selects_all(self):
        for path in ['docker/site-admin', 'config/php.ini', 'wpctl', 'compose.local.yml', 'package-lock.json',
                     'tests/browser/smoke.spec.js', '.github/workflows/e2e.yml', 'scripts/ci-e2e.sh']:
            self.assertEqual(self.select('projects/fitness/x.php', path), SITES, path)

    def test_unrelated_changes_select_none(self):
        self.assertEqual(self.select('README.md', '.claude/agents/browser-qa.md', 'scripts/sync-agent-definitions.py',
                                     'docs/workflow.md', 'tests/test_toolkit.py'), [])

    def test_site_without_e2e_contract_is_ignored(self):
        self.assertEqual(self.select('projects/draft-site/theme/style.css'), [])


class DiscoveryAndCliTests(unittest.TestCase):
    def test_discovery_requires_seed_and_playwright_config(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for slug, files in {'good': ['seed/seed.sh', 'playwright.config.js'], 'noseed': ['playwright.config.js'],
                                'Bad_Name': ['seed/seed.sh', 'playwright.config.js']}.items():
                for f in files:
                    p = root / 'projects' / slug / f
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_text('')
            self.assertEqual(ci.discover_sites(root), ['good'])

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(ci, 'discover_sites', return_value=SITES), redirect_stdout(out), redirect_stderr(err):
            ci.main(list(argv))
        return out.getvalue().split()

    def test_schedule_and_manual_run_all(self):
        self.assertEqual(self.run_cli('--event', 'schedule'), SITES)
        self.assertEqual(self.run_cli('--event', 'workflow_dispatch', '--sites', 'all'), SITES)
        self.assertEqual(self.run_cli('--event', 'workflow_dispatch', '--sites', 'fitness'), ['fitness'])

    def test_manual_unknown_site_rejected(self):
        with self.assertRaises(SystemExit):
            self.run_cli('--event', 'workflow_dispatch', '--sites', 'fitness; rm -rf /')

    def test_missing_base_falls_back_to_all(self):
        self.assertEqual(self.run_cli('--event', 'push', '--base', '0' * 40), SITES)
        self.assertEqual(self.run_cli('--event', 'pull_request', '--base', ''), SITES)

    def test_push_uses_git_diff(self):
        with mock.patch.object(ci, 'changed_files', return_value=['projects/bakery/a.php']):
            self.assertEqual(self.run_cli('--event', 'push', '--base', 'abc123'), ['bakery'])


if __name__ == '__main__':
    unittest.main()
