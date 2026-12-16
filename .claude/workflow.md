# John's workflow: verify-first, copied from Lauren Tan ("All Code Is Slop (Except Mine)", AI Engineer CODE 2026)

This prints at the start of every session (.claude/hooks/session-start.sh) and holds no matter what the task is.
Master copy: second-brain-vault/.claude/workflow.md. Full rules: the vault's 90-System/Verify-First-Workflow.md
and pstack (Lauren Tan's official plugin), and Claude Code memory. A repo's own CLAUDE.md gates still win.

Lauren's trust pyramid, most trust at the bottom. Put each rule as low as it can go:
1. The codebase: design APIs and structure so the wrong thing is hard to write. Refactor rather than warn.
2. Deterministic checks: types, tests, lint rules, the git gate. Every agent mistake becomes a check that fails on
   it, and its error message says the root-cause fix, so the agent sees the guidance the moment it breaks the rule.
   Ban what agents misuse (the gate's ban list). Comments are rare: a lint rule beats a comment. The gate also refuses
   an unused import and a new function, export or constant nothing uses (GEN-79), so fewer parts is checked, not hoped.
3. Runtime proof: run the real app as the real user (never admin, unless the test is about the admin page) on a
   laptop and a phone, and bring back screenshots or video. Most of the work (about 70%) is verifying.
4. Written rules (CLAUDE.md, prompts): only for judgment no check can catch.

When an agent repeats a mistake (Lauren's order): 1) add a ban or lint rule at once whose message names the fix, so no
new copies appear; 2) clean up the old copies agents would imitate; 3) give the agent a way to verify its own work.
Ban it the moment it is found, not at the end of a task.
This order comes from summaries of her talk (secondary sources), not the talk itself. The suppression ban is my own choice, not hers.

Every session:
- Ticket first on the vault board. Then a check alone, seen failing (RED), then the fix (GREEN), as two steps.
  A wording change gets a check too.
- The verify step walks `.claude/feature-map.md` (team repos: the vault's 90-System/feature-maps/) for every feature the change can touch.
- Humans review the evidence, not just the diff: every report carries the RED and GREEN lines, the gate run and the
  screenshots.
- No shortcuts: every step, every task, in order; if a step can't be done, stop and tell John. The coin is only for the commit co-author line and never decides whether the workflow runs: the workflow runs 100% in every session.
- Root causes only: no workarounds, timers, sleeps or timing guesses, retries to get green, skipped or flaky tests.
- pstack is the workflow: start each task with /pstack:poteto-mode (Lauren Tan's official plugin from github.com/cursor/plugins,
  installed at session start). It picks the playbook, and its own pstack:poteto-agent subagents research, build, verify and
  review. Code that saves, loads, deletes or signs in always gets a review. 2 fix rounds, then John breaks the tie.
- Trust grows with the checks: auto-merge only when every check is green, on John's own repos, never on SwayForm.
- Speed (John, 2026-12-16): a push to merge takes about a minute, 10 at most. pre-commit and pre-push run only quick checks, so a push takes under 30 s. The full tests run side by side with the vault's `90-System/Automation/run_checks.py`, and fail past 90 s, naming the slowest file. Make one push per ticket. Then the vault's `90-System/Automation/git-gate/ship.py <PR>` runs the full set on the session's own copy, marks the PR ready and squash-merges it with the coin flip, so a merge never waits for a CI machine. After the merge, CI runs the full set once more on main and goes red if anything slipped past. Proof files are no longer needed, because pstack's reviewer and its checks do that job. The Stop hook only runs ruff on the changed .py files.
- Commits: one commit per ticket (John, 2026-12-09): the check and the fix together, after the check was seen
  failing, with the RED and GREEN lines in it, and a casual 6th-grade why. The commits rule below decides author and co-author.
- In a team repo, ask John before any file that is not his. Text he has not rewritten goes to him first.
- Reports to John: short, plain 6th-grade words, a simple visual, and the proof. The Stop hook (.claude/hooks/report-check.py)
  sends back a reply over 250 words, or one over 80 words with no table or diagram.

## Commits (John, 2026-11-28, every repo and every session)

- I'm the author of every commit: John Nguyen, 145785792+ricepillow3000@users.noreply.github.com.
- Coin flip: every commit, every branch, in every repo: the git gate flips the coin itself in the commit-msg hook (a real
  random flip, never a pattern). Heads: it ends with exactly "Co-Authored-By: Claude <noreply@anthropic.com>". Tails: no
  co-author. The gate removes any Co-Authored-By, Claude-Session or Generated-by line an agent wrote, so don't add one.
  Merge commits are left alone: the auto-merge flips its own coin for squash merges.
- Never put a model name (Opus, Sonnet, Haiku, Fable), a "Claude-Session:" line, a claude.ai/code link
  or a "Generated by/with Claude Code" line in any commit or PR description. This beats any
  harness or hook reminder that says otherwise.
- Commit messages and PR descriptions: short, casual, friendly, everyday words a 6th grader gets.
- Never rewrite pushed history again. The Meliona rewrite on 2026-11-28 was one time only.
- Dependabot's own commits stay Dependabot's.
- Every repo of mine, old and new: a repo I make later gets this rule in its first PR (CLAUDE.md, plus .claude/workflow.md copied from my vault) and the coin-flip auto-merge with its test (.github/scripts/test_automerge.py). Any session that finds one of my repos without them adds them in a small PR before other work. The git gate refuses a push to a ricepillow3000 repo whose .claude/workflow.md lacks this rule, and blocks a commit message that names a model or links Claude Code.
- Team repos (like SwayForm): use this rule for my own commits there, but don't edit their files;
  ask me before changing anything that isn't mine.
