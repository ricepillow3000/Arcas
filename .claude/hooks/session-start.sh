#!/bin/bash
set -uo pipefail
cd "${CLAUDE_PROJECT_DIR:-.}"
found=""
for vault in . ../second-brain-vault ../../Vault "$HOME/Claude/Vault" "$HOME/second-brain-vault"; do
  [ -f "$vault/90-System/Memory-Bridge.md" ] || continue
  found="$(cd "$vault" && pwd)"
  gate="$vault/90-System/Automation/git-gate/install.py"
  if [ -f "$gate" ]; then
    [ -f "$(git rev-parse --git-path hooks 2>/dev/null)/gate.py" ] || python3 "$gate" . >/dev/null 2>&1 || echo "My git gate did not install here. Install it before the first commit."
  fi
  break
done
hooks="$(git rev-parse --git-path hooks 2>/dev/null)"
if [ -n "$hooks" ] && [ -f .claude/hooks/coin-flip.py ] && [ ! -f "$hooks/gate.py" ] && [ ! -f "$hooks/commit-msg" ]; then
  mkdir -p "$hooks" && cp .claude/hooks/coin-flip.py "$hooks/coin-flip.py" && cp .claude/hooks/commit-msg.sh "$hooks/commit-msg" && chmod +x "$hooks/commit-msg"
fi
cat .claude/workflow.md
if [ -n "$found" ]; then
  echo "My Obsidian vault is at $found. Before working, read its 90-System/Memory-Bridge.md (Protocol and Current focus) and 10-Projects/Repos.md. Before ending, update this repo's note and its Repos.md row there."
else
  echo "MY OBSIDIAN VAULT IS NOT IN THIS SESSION. First thing, before anything else: call add_repo with owner ricepillow3000 and repo second-brain-vault, clone it next to this repo as ../second-brain-vault, run .claude/hooks/session-start.sh again, then read the vault's 90-System/Memory-Bridge.md and 10-Projects/Repos.md. Before ending, update this repo's note there."
fi
