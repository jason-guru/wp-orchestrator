#!/usr/bin/env python3
"""Generate Codex adapters from the existing Claude role/skill definitions.
Uses only Python standard library. Run from any directory; --check is read-only.
"""
import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def parse_markdown(path):
    text = path.read_text(encoding='utf-8')
    if not text.startswith('---\n'):
        raise ValueError(f'Missing frontmatter: {path}')
    header, body = text[4:].split('\n---\n', 1)
    fields = dict(line.split(': ', 1) for line in header.splitlines() if ': ' in line)
    return fields, body.strip()


def portable(body):
    # Order matters: the three-item form must be rewritten before the two-item forms.
    body = body.replace('CLAUDE.md, AGENTS.md and docs/', 'AGENTS.md and docs/')
    return (body.replace('CLAUDE.md and AGENTS.md', 'AGENTS.md')
                .replace('CLAUDE.md, AGENTS.md', 'AGENTS.md')
                .replace('README.md and CLAUDE.md', 'README.md and AGENTS.md')
                .replace('CLAUDE.md and docs/', 'AGENTS.md and docs/')
                .replace('CLAUDE.md, AGENTS.md and docs/', 'AGENTS.md and docs/')
                .replace('Read README.md and AGENTS.md.', 'Read README.md and AGENTS.md.')
                .replace('the user\'s request: $ARGUMENTS', 'the user\'s request and skill arguments')
                .replace('This skill runs in the main Claude Code session; use the Agent tool for named project subagents.', 'This skill runs in the main Codex session. Spawn named project subagents from `.codex/agents/` for independent work, then wait for and integrate their results. If subagents are unavailable, perform the stages sequentially and report that limitation. Do not spawn recursively.'))


def outputs():
    for src in sorted((ROOT / '.claude/agents').glob('*.md')):
        fields, body = parse_markdown(src)
        name = fields['name']
        instructions = portable(body) + '\n\nRead AGENTS.md before acting. Follow the parent\'s local-only permissions; do not request unrestricted access, deploy, or spawn further agents. Stay within your assigned task and return evidence. Role restrictions are behavioral instructions, not a separate security sandbox.'
        # JSON basic strings are valid TOML basic strings for the characters used here.
        pairs = {'name': name, 'description': fields['description'], 'developer_instructions': instructions}
        content = '# Generated from .claude/agents/' + src.name + '; do not edit directly.\n'
        content += ''.join(f'{k} = {json.dumps(v, ensure_ascii=False)}\n' for k, v in pairs.items())
        yield ROOT / '.codex/agents' / (name + '.toml'), content
    for src in sorted((ROOT / '.claude/skills').glob('*/SKILL.md')):
        fields, body = parse_markdown(src)
        name = fields['name']
        content = f'---\nname: {name}\ndescription: {fields["description"]}\n---\n'
        content += '\n<!-- Generated from .claude/skills/' + name + '/SKILL.md. -->\n\n' + portable(body) + '\n'
        yield ROOT / '.agents/skills' / name / 'SKILL.md', content


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    stale = []
    for path, content in outputs():
        if args.check:
            if not path.is_file() or path.read_text(encoding='utf-8') != content:
                stale.append(str(path.relative_to(ROOT)))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding='utf-8')
    if stale:
        parser.exit(1, 'Stale or missing adapters: ' + ', '.join(stale) + '\n')
    print('Codex adapters in sync.' if args.check else 'Generated Codex adapters.')

if __name__ == '__main__':
    main()
