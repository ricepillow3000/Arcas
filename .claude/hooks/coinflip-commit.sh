#!/usr/bin/env bash
# Usage: .claude/hooks/coinflip-commit.sh "commit message" [more git commit args, e.g. -- path]
# Heads: commit as the configured git user alone. Tails: add Claude as co-author. One fair byte of /dev/urandom decides.
set -euo pipefail
msg=${1:?usage: coinflip-commit.sh "commit message" [git commit args]}
shift
for arg in "$@"; do
  case $arg in
  -n | --no-verify)
    echo "No $arg: my git gate has to see every commit." >&2
    exit 1
    ;;
  esac
done
if ! git config user.name >/dev/null || ! git config user.email >/dev/null; then
  echo "Set git config user.name and user.email before committing." >&2
  exit 1
fi
file=$(mktemp)
trap 'rm -f "$file"' EXIT
printf '%s\n' "$msg" | grep -viE '^(co-authored-by|claude-session):|generated (by|with) claude' >"$file" || true
if (($(od -An -N1 -tu1 /dev/urandom) % 2)); then
  side=tails
  printf '\nCo-Authored-By: Claude <noreply@anthropic.com>\n' >>"$file"
else
  side=heads
fi
git commit -F "$file" "$@"
echo "coin: $side"
