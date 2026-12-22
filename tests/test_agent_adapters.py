import subprocess
import sys
import unittest

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # older local Pythons: the TOML checks run in CI (Python 3.12)
    tomllib = None
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

class AgentAdapterTests(unittest.TestCase):
    def test_generated_adapters_match(self):
        subprocess.run([sys.executable, str(ROOT / 'scripts/sync-agent-definitions.py'), '--check'], check=True)

    @unittest.skipIf(tomllib is None, 'tomllib needs Python 3.11+')
    def test_role_parity_and_schema(self):
        source = {p.stem for p in (ROOT / '.claude/agents').glob('*.md')}
        targets = {p.stem: tomllib.loads(p.read_text()) for p in (ROOT / '.codex/agents').glob('*.toml')}
        self.assertEqual(len(source), 14)
        self.assertEqual(source, set(targets))
        for name, data in targets.items():
            self.assertEqual(data['name'], name)
            self.assertTrue(data['description'])
            self.assertIn('AGENTS.md', data['developer_instructions'])
            self.assertNotIn('CLAUDE.md', data['developer_instructions'])
            self.assertEqual(set(data), {'name', 'description', 'developer_instructions'})

    def test_skill_parity(self):
        source = {p.parent.name for p in (ROOT / '.claude/skills').glob('*/SKILL.md')}
        targets = {p.parent.name: p.read_text() for p in (ROOT / '.agents/skills').glob('*/SKILL.md')}
        self.assertEqual(len(source), 4)
        self.assertEqual(source, set(targets))
        for name, text in targets.items():
            self.assertTrue(text.startswith(f'---\nname: {name}\ndescription: '))
            self.assertNotIn('CLAUDE.md', text)
            self.assertNotIn('$ARGUMENTS', text)
            self.assertNotIn('argument-hint:', text)
        self.assertIn('spawn', targets['wordpress-orchestrator'].lower())
        for name in ('wordpress-orchestrator', 'website-migration'):
            self.assertIn('Never run', targets[name])

    def test_new_roles_present(self):
        source = {p.stem for p in (ROOT / '.claude/agents').glob('*.md')}
        for role in ('classic-theme-developer', 'theme-analyst', 'page-builder-specialist', 'migration-specialist',
                     'production-safety-reviewer'):
            self.assertIn(role, source)

    def test_reviewers_are_read_only(self):
        for name in ('security-reviewer', 'performance-reviewer', 'production-safety-reviewer', 'ui-ux-designer',
                     'content-editor', 'wordpress-architect'):
            header = (ROOT / '.claude/agents' / f'{name}.md').read_text().split('---')[1]
            self.assertNotIn('Edit', header, name)
            self.assertNotIn('Write', header, name)
            self.assertNotIn('Bash', header, name)

    def test_no_hardcoded_site_in_shared_instructions(self):
        for p in list((ROOT / '.claude').rglob('*.md')) + [ROOT / 'AGENTS.md', ROOT / 'CLAUDE.md']:
            self.assertNotIn('fitness', p.read_text().lower(), p)

    @unittest.skipIf(tomllib is None, 'tomllib needs Python 3.11+')
    def test_project_config(self):
        config = tomllib.loads((ROOT / '.codex/config.toml').read_text())
        self.assertEqual(config, {'agents': {'enabled': True, 'max_concurrent_threads_per_session': 3}})

if __name__ == '__main__':
    unittest.main()
