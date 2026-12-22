## What and why


## How it was tested
<!-- Commands you ran and their results. Say what you could not run. -->
- [ ] `python3 -m unittest discover -s tests`
- [ ] `python3 scripts/sync-agent-definitions.py --check` (if agents or skills changed)
- [ ] `./wpctl audit-secrets`
- [ ] `./wpctl test <site> --e2e` (if docker/, config/, wpctl or the runtime changed)

## Checklist
- [ ] Commits are signed off (`git commit -s`)
- [ ] Docs and docs/validation.md updated where behaviour or verification changed
- [ ] No client data, credentials, dumps, commercial packages or site-specific values
