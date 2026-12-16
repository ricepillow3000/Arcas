#!/usr/bin/env bash
# poteto-mode only starts when you type /pstack:poteto-mode, so this loads it into every session for you,
# read live from the official plugin's own file (never a copy in the repo).
# Claude Code cuts one hook's text past about 10,000 characters and poteto-mode is ~11,700, so settings.json runs
# this 3 times side by side ("1", "2", "3") and each one sends its own part, under 9,000 characters.
part=${1:-1}
"$(dirname "$0")/pstack-install.sh"
dir=${CLAUDE_CONFIG_DIR:-$HOME/.claude}/plugins/cache/cursor-plugins/pstack
skill=$(ls "$dir"/*/skills/poteto-mode/SKILL.md 2>/dev/null | sort -V | tail -1)
if [ -z "$skill" ]; then
  [ "$part" = 1 ] && echo "Lauren Tan's official pstack plugin isn't installed, so poteto-mode is off. Start a new session to install it."
  exit 0
fi
python3 - "$skill" "$part" <<'PY'
import json, sys
path, part = sys.argv[1], int(sys.argv[2])
parts, chunk = [], ""
for line in open(path).read().splitlines(keepends=True):
    if chunk and len(chunk) + len(line) > 9000:
        parts.append(chunk)
        chunk = ""
    chunk += line
parts.append(chunk)
if part > len(parts):
    sys.exit()
head = f"[poteto-mode, part {part} of {len(parts)}] "
if part == 1:
    head += ("/pstack:poteto-mode is on for this whole session (John turned it on for every session). It's the official "
             f"file at {path} . Follow it for every task, and read its playbooks, principles and worker.md from that folder. ")
print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": head + "\n\n" + parts[part - 1]}}))
PY
