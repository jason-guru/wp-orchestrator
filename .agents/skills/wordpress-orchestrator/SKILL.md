---
name: wordpress-orchestrator
description: Coordinate a local WordPress website from brief through design, implementation, independent review and human approval.
---

<!-- Generated from .claude/skills/wordpress-orchestrator/SKILL.md. -->

# Orchestrate a WordPress website

Read AGENTS.md, docs/workflow.md, and the user's request and skill arguments. This skill runs in the main Codex session. Spawn named project subagents from `.codex/agents/` for independent work, then wait for and integrate their results. If subagents are unavailable, perform the stages sequentially and report that limitation. Do not spawn recursively. Do not assume a subagent ran unless it returned a result.

0. **Resolve the project.** `./wpctl list` shows every project, its classification and its local PHP runtime. Portfolio projects live in `projects/<site-slug>/` (fictional data, tracked, CI-tested); private client projects live in `clients/<site-slug>/` (Git-ignored, never in GitHub Actions, never copied into portfolio folders). Never change a project's classification. Claim the site before mutating it: `WPCTL_OWNER=<your client name> ./wpctl claim <site-slug>`; if another coordinator holds the claim, stop and read `handoff.md`.
1. Validate the local Docker context. Record the brief and acceptance criteria in `<project>/brief.md`, including the **client's hosting requirements** (PHP and database versions, hosting type, access) before choosing themes, plugins or PHP features. For a new site: `./wpctl create <site-slug> [--private] [--php <version>] [--theme <wp.org-slug> | --theme-zip <path>] [--builder <name>]`. Never overwrite an existing site.
2. **Select agents for this project only**, not all of them:
   - always: wordpress-architect (plan), browser-qa, security-reviewer;
   - design work: ui-ux-designer; copy: content-editor;
   - custom block theme or blocks: block-theme-developer; classic theme, child theme or customising an existing/free/commercial theme: theme-analyst first, then classic-theme-developer;
   - Elementor/Divi/Bricks/other builders: page-builder-specialist (after theme-analyst);
   - custom functionality: plugin-developer; shop: woocommerce-specialist;
   - heavy pages, many plugins or shared-hosting limits: performance-reviewer;
   - moving to client hosting: migration-specialist; any migration, go-live or destructive change: production-safety-reviewer (independent review is required).
   Record the chosen agents and the reasons in `<project>/plan.md`.
3. Implement in stages. Never allow parallel writes to the same site, its database or shared runtime files; parallelize read-only planning and reviews only. Use child themes, hooks and supported APIs; never modify third-party parent themes or vendor plugins, never bypass licensing. Keep commercial packages outside the repository (`commercial-assets/` is ignored).
4. Sync code via wpctl (`sync-theme`, `sync-plugin`, `install-package`), seed editable pages via WP-CLI, and keep the repeatable seed in `<project>/seed/seed.sh`. List the project's own themes/plugins in `project.json` `components` so code-only migrations include them.
5. Delegate reviewers independently. Run `./wpctl test <site-slug> --e2e` (records the tested state that migration checks; private sites are tested locally only). Inspect screenshots. Record actual results, failures and skipped checks in `<project>/review.md`.
6. Have developers fix findings and rerun affected checks. Stop if blockers remain or permission is required. Report local URL, implementation, editability, security/performance notes, QA evidence and remaining risk. Ask the human for review.

**Going live is an operator action.** You may prepare and validate (`./wpctl inspect`, `./wpctl test`, `./wpctl migrate plan|dry-run`, `./wpctl package <site-slug> --format portable` on explicit request), and you may ask production-safety-reviewer to review. Never run `./wpctl migrate apply`, SSH or anything with production credentials; give the human the exact command instead (`./wpctl migrate apply <site-slug> --target <target>`).

For handoff between coding clients, update `<project>/handoff.md` (requirements, architecture decisions, completed work, pending tasks, modified files, test evidence, known issues, go-live status), then `./wpctl release <site-slug>`. Do not include credentials or database contents. Review `git status` before handing off (private projects are not in this repository's Git; they may have their own).
