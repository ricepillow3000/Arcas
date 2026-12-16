#!/usr/bin/env bash
# Cloud sessions skip a repo's plugins, so this puts Lauren Tan's official pstack in when it's missing.
# It runs from $HOME: a plugin command run inside the repo can wipe the pin in .claude/settings.json.
cd "$HOME" || exit 0
claude plugin list 2>/dev/null | grep -q "pstack@cursor-plugins" && exit 0
if ! { claude plugin marketplace add cursor/plugins && claude plugin install pstack@cursor-plugins --scope user; } >/dev/null 2>&1; then
  echo "Couldn't install the official pstack plugin, so use .claude/skills/pstack/ for now."
fi
exit 0
