# Portable agent contract

This file is the single canonical source of shared instructions for Claude Code and Codex. Role and skill
definitions are written once in `.claude/agents/` and `.claude/skills/` and generated for Codex by
`scripts/sync-agent-definitions.py`.

Build independent, editable WordPress websites (not Multisite): custom block or classic themes, child themes
of free or licensed commercial themes, page builders, custom plugins and WooCommerce, as the brief requires.
Use WordPress APIs, escaped output, validated/sanitized inputs, authorization and nonces for state changes,
prepared SQL, accessible responsive design and licensed assets. No fabricated testimonials, unlicensed
imagery, copied real client content in portfolio projects, real payments or medical data in demos. Don't
expose secrets or use production access.

## Projects and confidentiality

- Every command takes an arbitrary `<site-slug>`; never assume a particular site. `./wpctl list` shows all projects.
- **Portfolio** projects live in `projects/<site-slug>/`: fictional data, tracked in this repository, tested in GitHub CI.
- **Private client** projects live in `clients/<site-slug>/`: Git-ignored, never committed to this repository,
  never in its GitHub Actions, never copied into `projects/`. They may have their own authorised repository.
  Do not send client source, documents, customer data, database exports, media, screenshots or credentials to
  external services without the human's explicit authorisation; prefer sanitized copies.
- The folder is the classification and `project.json` records it. Never change a classification; an import
  or copied folder must not change it either (wpctl refuses mismatches).
- Commercial theme/plugin packages and licence keys stay outside the repository (`commercial-assets/` is ignored).
  Never redistribute, share or bypass licences. Never modify a third-party parent theme or vendor plugin as the
  customisation strategy: use child themes, hooks, filters and documented APIs.
- Identify the client's hosting requirements (PHP, database, hosting type, access) before choosing themes,
  plugins or PHP language features. Local PHP compatibility stacks: `./wpctl create <site-slug> --php 8.2`.

## Stages and gates

1. Architect (+ designer when needed): site map, content model, theme/builder strategy, dependencies and
   licences, hosting constraints, acceptance criteria, editable surfaces. Ask the user only about consequential
   unresolved requirements. Select only the agents this project needs (see the wordpress-orchestrator skill).
2. Developer: create the local site, write theme/child theme/plugin code, sync/activate, seed pages and menus via
   WP-CLI. Keep repeatable seed scripts in the project. List the project's own themes/plugins in `project.json`.
3. Content + WooCommerce (if required): fictional content in portfolio projects, test-only checkout. Never take
   real payments or send real email.
4. Independent browser QA, security and performance reviewers: run `./wpctl test <site-slug> --e2e`, inspect
   screenshots, report evidence, severity and exact files. Developer fixes, reviewers recheck.
5. Human review: report URLs, changes, tests, remaining risks and required admin steps.
6. Going live (handover package or migration to the client's host) is performed by the human operator (see
   below). Security-sensitive and destructive changes get an independent production-safety-reviewer review first.

Do not claim a test passed if you could not execute it. No AI review substitutes for penetration testing or a
licensed security audit. Preserve edits outside your assigned site.

## Shared execution policy (Claude Code and Codex)

- Local development only. Verify the local Docker context and project before Docker operations. No SSH, production
  credentials, remote Docker contexts, `sudo`, live migrations or production actions. Do not bypass permission
  prompts. These instructions are not an OS sandbox: the operator keeps SSH keys passphrase-protected and outside
  agent-reachable SSH agents, and wpctl itself refuses `migrate apply` from agent sessions and without a typed
  confirmation on the operator's terminal.
- **Never run** `./wpctl migrate apply`, `./wpctl migrate backups`, `./wpctl migrate delete-backup`, SSH, or read
  `.env.migrate.*`, SSH keys or `private/`. Prepare, test and hand the operator the exact command.
- Ask before installing third-party skills/plugins/themes, downloading media, changing dependencies, or destructive
  operations. Never configure paid model API credentials. Use your normal subscription-authenticated coding client.
- **One mutating coordinator per site.** Claim a site before changing it (`WPCTL_OWNER=<client> ./wpctl claim
  <site-slug>`); wpctl refuses mutating commands while another owner holds the claim and locks each site and the
  shared runtime during commands. Parallelize read-only planning and reviews only. The coordinator owns shared
  configuration and provisioning.
- Never commit `.env*` (except examples), `private/`, `clients/`, SQL, `bundles/`, `backups/`, `state/`, generated
  runtime state, commercial packages or customer data. Run `./wpctl audit-secrets` before committing.
- In Claude Code use `/wordpress-orchestrator <site-slug>` and named `.claude/agents/` subagents. In Codex use
  `$wordpress-orchestrator <site-slug>` and named `.codex/agents/` subagents. Keep no more than three open subagent
  threads where the client allows. If delegation is unavailable, execute stages sequentially and say so.
- **Switching clients:** finish or stop the first session, update `<project>/handoff.md` (requirements,
  architecture decisions, completed work, pending tasks, modified files, test evidence, known issues, go-live
  status), release the claim, inspect `git status`. The next client reads brief, plan, review and handoff, claims
  the site and continues with the existing Docker state and database rather than recreating the site.
- Never claim security, runtime or go-live verification without evidence. A migration happened only when
  `./wpctl migrate apply`, run by the operator, reported success and the operator confirmed the live site.
