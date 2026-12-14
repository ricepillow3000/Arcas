#!/bin/bash
set -uo pipefail
cd "${CLAUDE_PROJECT_DIR:-.}"
for vault in . ../second-brain-vault "$HOME/second-brain-vault" /home/user/second-brain-vault; do
  gate="$vault/90-System/Automation/git-gate"
  [ -f "$gate/install.py" ] || continue
  for repo in . "$vault"/../*/; do
    git -C "$repo" rev-parse --git-dir >/dev/null 2>&1 || continue
    python3 "$gate/install.py" "$repo" >/dev/null 2>&1 || echo "My git gate did not install in $repo. Install it before the first commit."
  done
  cat "$vault/.claude/workflow.md"
  exit 0
done
cat .claude/workflow.md
