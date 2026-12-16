#!/usr/bin/env bash
# Cloud sessions skip a repo's plugins, so this puts Lauren Tan's official pstack in when it's missing.
# It runs from $HOME: a plugin command run inside the repo can wipe the pin in .claude/settings.json.
cd "$HOME" || exit 0
exec 9>"$HOME/.pstack-install.lock" && flock 9 # poteto-mode-on.sh runs 3 at once: one installs, the others wait
t=()
command -v timeout >/dev/null && t=(timeout 60) # a stuck download can't hold session start
"${t[@]}" claude plugin list 2>/dev/null | grep -q "pstack@cursor-plugins" && exit 0
if ! { "${t[@]}" claude plugin marketplace add cursor/plugins && "${t[@]}" claude plugin install pstack@cursor-plugins --scope user; } >/dev/null 2>&1; then
  echo "Couldn't install Lauren Tan's official pstack plugin from cursor/plugins. Check the network to github.com, then start a new session."
fi
exit 0
