# Claude Code and Codex adapters

Claude Code and Codex share one policy (`AGENTS.md`), the same project agents and skills, and the same local Docker sites. There are 14 agents and 4 skills.

| | Claude Code | Codex |
|---|---|---|
| Entry command | `claude` | `codex` |
| Main instructions | `CLAUDE.md` + `AGENTS.md` | `AGENTS.md` |
| Main skill | `/wordpress-orchestrator <site-slug>` | `$wordpress-orchestrator <site-slug>` |
| Role definitions | `.claude/agents/*.md` | `.codex/agents/*.toml` |
| Skill discovery | `.claude/skills/` | `.agents/skills/` |
| Local execution | Mac + Docker Desktop | Same Mac + Docker Desktop |

Other skills: `website-provisioning` creates a new local project and site, `theme-integration` analyses and customises existing or commercial themes and builders, and `website-migration` plans and rehearses migrations to client hosting. For Codex, invoke with `$<skill>`; for Claude Code, use the corresponding slash command. Neither client connects to production: `migrate apply` is operator-only and refuses to run inside an agent session.

## Recommended usage

- Use the normal subscription sign-in on each client. Usage limits and model access differ; parallel agents may use more allowance. No model API, MCP server or separate AI service is required by this toolkit.
- Start in the repository root. Codex must be local (CLI or local IDE integration), not a remote workspace that cannot reach your Docker context. Trust the project only after reviewing its files. Keep normal approval/sandbox controls and approve narrow local operations as needed. Do not grant unrestricted shell access to bypass a failure.
- Codex's project config allows up to three concurrently open subagent threads (excluding the coordinator). It does not choose a model or provider. Close finished threads before opening more. All agents inherit the parent session's actual permissions. Reviewer read-only behavior is an instruction, not a separate sandbox.
- Use a single mutating coordinator. For example, Claude builds, then Codex reviews and tests; optionally return findings to Claude for fixes. Keep local site state. Do not run `wpctl create` over an existing site. Hand over the site claim (`./wpctl release` then `./wpctl claim` with `WPCTL_OWNER` set). Keep the project's `handoff.md` with brief/plan/review references, modified files, test evidence and next task. No secrets or real customer data.

## Maintain the definitions

`AGENTS.md` is the common execution policy. Edit the `.claude/agents/` role bodies and `.claude/skills/` skill bodies as the source definitions. Run `python3 scripts/sync-agent-definitions.py` to regenerate the Codex adapters; the generator adapts Claude-specific invocation text and removes Claude-only metadata. Generated files are ordinary files (not symlinks), so ZIP extraction on macOS works without special options. Check consistency using `python3 scripts/sync-agent-definitions.py --check`. Do not edit generated adapters directly.

## Verify discovery on your Mac

1. Run `codex --version` and start `codex` in the repository root. Confirm the project is trusted and check `/skills` or `$` completion for the four skills.
2. Ask: `Spawn the wordpress-architect and ui-ux-designer custom subagents to read examples/fitness-brief.md and return a plan. Do not edit files, access Docker or deploy.` Inspect the returned agent reports and `/subagents` if supported.
3. Run the README local setup and test the full build workflow. Repeat with Claude Code if desired. If the client does not support custom subagents, ask it to perform the workflow sequentially and report the limitation.

References: [Codex subagents](https://developers.openai.com/codex/subagents), [Codex skills](https://developers.openai.com/codex/skills), [Codex config](https://developers.openai.com/codex/config-reference). The adapters were statically checked; actual discovery and invocation need verification on your Mac.
