#!/usr/bin/env bash
# poteto-mode only starts when you type /pstack:poteto-mode, so this loads it into every session for you,
# read live from the official plugin's own file (never a copy in the repo).
"$(dirname "$0")/pstack-install.sh" # start-up hooks run side by side, so install first, right here
dir=${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/cache/cursor-plugins/pstack
skill=$(ls "$dir"/*/skills/poteto-mode/SKILL.md 2>/dev/null | sort -V | tail -1)
if [ -z "$skill" ]; then
  echo "Lauren Tan's official pstack plugin isn't installed, so poteto-mode is off. Start a new session to install it."
  exit 0
fi
# JSON, since Claude Code cuts a start-up hook's plain output at about 2 KB and poteto-mode is 11 KB
python3 - "$skill" <<'PY'
import json, sys
p = sys.argv[1]
head = ("/pstack:poteto-mode is on for this whole session (John turned it on for every session). It's the official file at "
        + p + " . Follow it for every task, and read its playbooks, principles and worker.md from that folder.\n\n")
print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": head + open(p).read()}}))
PY
