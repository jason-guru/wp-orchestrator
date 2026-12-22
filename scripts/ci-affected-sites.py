#!/usr/bin/env python3
"""Decide which sites the E2E workflow tests. Prints space-separated site slugs (possibly none).

A site takes part in E2E when projects/<slug>/ contains seed/seed.sh and playwright.config.js and is a
portfolio project. Private client projects (clients/<slug>/, or anything whose project.json is not
"portfolio") never take part: they are Git-ignored and must not reach GitHub Actions.
- schedule / manual run without a list: every site.
- manual run with --sites "a b": those sites (validated against the site list).
- push / pull_request: sites whose own files changed; every site when shared infrastructure
  changed or when the diff can't be computed (safe default).
Standard library only; reasons go to stderr.
"""
import argparse, json, re, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SLUG = re.compile(r'[a-z][a-z0-9-]{0,23}')
PRIVATE_PREFIXES = ('clients/', 'private/', 'bundles/', 'backups/', 'commercial-assets/')
# Changes here can affect every site: they share one PHP image, wpctl and the test harness.
SHARED_FILES = {'wpctl', 'compose.local.yml', '.dockerignore', 'playwright.config.js', 'package.json',
                'package-lock.json', '.github/workflows/e2e.yml', 'scripts/ci-affected-sites.py', 'scripts/ci-e2e.sh'}
SHARED_DIRS = ('docker/', 'config/', 'tests/browser/', 'orchestrator/')
# Planning/record documents inside a site folder never change the running site.
SITE_DOCS = {'brief.md', 'plan.md', 'content.md', 'design.md', 'review.md', 'handoff.md'}


def log(msg):
    print(msg, file=sys.stderr)


def is_portfolio(folder):
    meta = folder / 'project.json'
    if not meta.is_file():
        return True  # v0.2 portfolio folder
    try:
        return json.loads(meta.read_text()).get('classification') == 'portfolio'
    except (OSError, ValueError):
        return False


def discover_sites(root=ROOT):
    projects = root / 'projects'
    if not projects.is_dir():
        return []
    return sorted(p.name for p in projects.iterdir()
                  if p.is_dir() and not p.is_symlink() and SLUG.fullmatch(p.name) and is_portfolio(p)
                  and (p / 'seed' / 'seed.sh').is_file() and (p / 'playwright.config.js').is_file())


def select_sites(changed, sites):
    """Pure decision from a list of changed paths. Returns (selected, reason)."""
    selected = set()
    for path in changed:
        if path.startswith(PRIVATE_PREFIXES):
            log(f'error: confidential path in the diff, never tested in CI: {path.split("/")[0]}/…')
            continue
        if path in SHARED_FILES or path.startswith(SHARED_DIRS):
            return list(sites), f'shared infrastructure changed ({path})'
        parts = path.split('/')
        if parts[0] == 'projects' and len(parts) >= 3:
            slug, rest = parts[1], '/'.join(parts[2:])
            if rest in SITE_DOCS:
                continue
            if slug in sites:
                selected.add(slug)
            else:
                log(f'note: projects/{slug}/ changed but it has no seed/seed.sh + playwright.config.js; not tested')
    return sorted(selected), 'changed sites' if selected else 'no site-affecting changes'


def changed_files(base, head):
    if not base or set(base) == {'0'}:
        return None
    for spec in (f'{base}...{head}', f'{base}..{head}'):
        r = subprocess.run(['git', 'diff', '--name-only', spec], cwd=ROOT, capture_output=True, text=True)
        if r.returncode == 0:
            return [line for line in r.stdout.splitlines() if line]
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--event', required=True)
    ap.add_argument('--base', default='')
    ap.add_argument('--head', default='HEAD')
    ap.add_argument('--sites', default='', help='manual selection: "all" or space-separated slugs')
    a = ap.parse_args(argv)
    sites = discover_sites()
    log(f'E2E-capable sites: {" ".join(sites) or "(none)"}')
    requested = a.sites.split()
    if requested and requested != ['all']:
        bad = [s for s in requested if s not in sites]
        private = [s for s in requested if '/' in s or (ROOT / 'clients' / s).exists()]
        if private:
            ap.exit(2, 'Private or path-like site selection rejected: CI tests portfolio projects only\n')
        if bad:
            ap.exit(2, f'Unknown or non-E2E site(s): {" ".join(bad)}\n')
        selected, reason = sorted(set(requested)), 'manual selection'
    elif a.event in ('schedule', 'workflow_dispatch'):
        selected, reason = sites, f'{a.event}: all sites'
    else:
        changed = changed_files(a.base, a.head)
        if changed is None:
            selected, reason = sites, 'diff unavailable: all sites'
        else:
            selected, reason = select_sites(changed, sites)
    log(f'Selected ({reason}): {" ".join(selected) or "(none)"}')
    print(' '.join(selected))


if __name__ == '__main__':
    main()
