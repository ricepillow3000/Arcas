#!/usr/bin/env bash
# Stop hook: a turn that leaves changed files can't end while a fast gate is red (exit 2 sends Claude back).
# The engine tests and benches take 20+ minutes, so they stay in python tools/check.py before a commit and in CI.
input=$(cat)
python3 -c 'import json, sys; sys.exit(0 if json.loads(sys.argv[1] or "{}").get("stop_hook_active") else 1)' "$input" && exit 0
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 0
[ -z "$(git status --porcelain)" ] && exit 0
py=python3
[ -x .venv/bin/python ] && py=.venv/bin/python
run() {
  if ! out=$("$@" 2>&1); then
    printf '%s\n' "$out" | tail -30 >&2
    echo "Red gate: $* . Fix the cause (never loosen the check), then end the turn. Needs pip install -e \".[dev]\" -c constraints.txt and node." >&2
    exit 2
  fi
}
run "$py" -c "import sys, yaml; [yaml.safe_load(open(f, encoding='utf-8')) for f in sys.argv[1:]]" .github/workflows/*.yml
run "$py" -m ruff check --select S --ignore S101 backend/anomaly_hunter tools
run "$py" tools/mutate.py --stale
run node frontend/selfcheck.js
run node tools/test_site.mjs
run node tools/web_parity.mjs --self-test --broken
run node relay/test.mjs
run node relay/load.mjs
exit 0
