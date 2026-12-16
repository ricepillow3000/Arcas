#!/usr/bin/env bash
# Usage: .claude/hooks/coinflip-commit.sh "commit message" [more git commit args, e.g. -- path]
# Heads: commit as the configured git user alone. Tails: add Claude as co-author. One fair byte of /dev/urandom decides.
set -euo pipefail
msg=${1:?usage: coinflip-commit.sh "commit message" [git commit args]}
shift
value=
for arg in "$@"; do
  if [ -n "$value" ]; then value= && continue; fi # this one is the last flag's value, like an author name
  [ "$arg" = -- ] && break
  skip=
  case $arg in
  --no-veri*) [[ --no-verify == "$arg"* ]] && skip=1 ;; # git takes a shortened long flag
  --*=*) ;;
  --message | --file | --author | --date | --template | --cleanup | --trailer | --fixup | --squash | --reuse-message | \
    --reedit-message | --pathspec-from-file) value=1 ;;
  --*) ;;
  -*)
    flags=${arg#-} && before=${flags%%[mFcCtSu]*} # -qn, -nm; after m, F, c, C, t, S or u comes its value
    [[ $before == *n* ]] && skip=1
    [[ $before == "$flags" || ${flags:${#before}} != [mFcCt] ]] || value=1
    ;;
  esac
  if [ -n "$skip" ]; then
    echo "No $arg: my git gate has to see every commit." >&2
    exit 1
  fi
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
