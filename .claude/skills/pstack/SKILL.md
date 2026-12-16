---
name: pstack
description: Local copy of Lauren Tan's official pstack playbooks (poteto-mode, unslop, the principles), from github.com/cursor/plugins. Use before non-trivial code edits, bug fixes or refactors, and before calling a task done, when the /pstack:poteto-mode or /pstack:unslop plugin commands are not loaded.
---

# pstack, local copy

The official plugin is `pstack@cursor-plugins` (`.claude/settings.json`). When it is loaded, use `/pstack:poteto-mode` and
`/pstack:unslop`. When a cloud sandbox blocks the plugin download, read these copies instead:

- `skills/poteto-mode/SKILL.md`: before non-trivial code edits, bug fixes and refactors. Its playbooks are in
  `skills/poteto-mode/playbooks/`, its principles in `skills/principle-*/SKILL.md`, and the Claude Code name map in
  `docs/harness/claude-code.md`.
- `skills/unslop/SKILL.md`: before calling a task done, on the diff's prose, comments and the reply.

pstack runs all the work here, its own subagents included. `CLAUDE.md` adds the coin-flip commit script and three
checks on every change: RED, GREEN, and proof as the real user with screenshots.

Copied unchanged from the Claude Code build (`harness/pstack/claude-code`) of cursor/plugins at commit
`ddb8f8d2a0ba1b73f23431b5f03c80a3dfc6a108` (pstack 0.15.51, MIT, `LICENSE`). Left out: poteto-mode's `scripts/` (the PR
watcher and worktree audit, TypeScript), `references/bugbot-triage.md` (Cursor's Bugbot only, and its "Temporary"
heading trips my git gate's excuse-word check) and the skills poteto-mode names that are not principles (architect, arena,
swarm, interrogate and others): those come only with the plugin.
