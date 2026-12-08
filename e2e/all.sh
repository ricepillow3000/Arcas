#!/bin/bash
# Browser test, all modes, fresh servers (engine on :5055, AI stand-in for John's relay on :5099). Usage: e2e/all.sh (modes: MODES="flow web" narrows)
# Linux/macOS or Git Bash on Windows. Port 5055 must be free: stop the installed engine first.
D=$(cd "$(dirname "$0")" && pwd); R=$(cd "$D/.." && pwd)
export NODE_PATH=${NODE_PATH:-$(npm root -g)}
PY=$R/.venv/bin/python; [ -x "$PY" ] || PY=$R/.venv/Scripts/python.exe
if curl -sk -m 2 https://127.0.0.1:5055/health >/dev/null; then echo "Port 5055 is in use (the installed engine?). Stop it, then run this again."; exit 2; fi
ENGINE= STUB=
# Windows: venv python.exe is a launcher with a child process - kill the whole tree, not just the launcher
end() { [ -n "$1" ] || return 0; if [ -r "/proc/$1/winpid" ]; then taskkill //F //T //PID "$(cat /proc/$1/winpid)" >/dev/null 2>&1; else kill "$1" 2>/dev/null; fi; }
stop() { end "$ENGINE"; end "$STUB"; ENGINE= STUB=
  for i in $(seq 40); do curl -sk -m 1 https://127.0.0.1:5055/health >/dev/null || curl -s -m 1 http://127.0.0.1:5099 >/dev/null || break; sleep 0.25; done; sleep 0.5; }
engine() { (cd "$R" && exec env "$@" "$PY" "$D/engine.py" "$D/cert" &> "$D/engine.out") & ENGINE=$!
  for i in $(seq 40); do curl -sk https://127.0.0.1:5055/health >/dev/null && return; sleep 0.25; done; echo "engine did not start"; }
# a fresh AI answer cache too: a kept answer from the last run would never reach the stub, and test nothing
rm -rf "$D/ai.log" "$D/cert/ai-cache" "$D/cert/latest-scan.csv" "$D/cert/latest-flags.csv"; (exec "$PY" "$D/stub_ai.py" "$D/ai.log" &> "$D/stub.out") & STUB=$!
fail=0
# modes web and web2 (AH-268) are the pane with no engine on the PC: they run with nothing on 5055, after the engine's modes
WEBS=; for m in web web2; do case " $MODES " in *" $m "*) WEBS="$WEBS $m";; esac; done; [ -n "$MODES" ] || WEBS="web web2"
only_web() { [ -n "$MODES" ] && [ -z "$(for m in $MODES; do case $m in web|web2) ;; *) echo $m;; esac; done)" ]; }
only_web || engine GEMINI_API_KEY=
# a print is not a check (AH-260: flow2 crept to 146 of its 150 s and nobody read the line): the full run fails a mode with
# under ROOM s left. A narrowed MODES run, how tools/mutate.py judges a mutant, keeps only the limit: the clock never kills one
LIMIT=150 ROOM=30
mode() { local t=$SECONDS s; (cd "$D" && timeout $LIMIT node run.mjs $1) || fail=1; s=$((SECONDS - t)); echo "== $1 took $s s of $LIMIT"
  [ -n "$MODES" ] || [ $s -le $((LIMIT - ROOM)) ] || { echo "== $1 took $s s of $LIMIT: over $((LIMIT - ROOM)), no room left. Split the mode in e2e/run.mjs (as AH-209 and AH-260 did); never raise the limit."; fail=1; }; }
for m in ${MODES:-flow flow2 flow3 tester apply ask ai live}; do case $m in web|web2) ;; *) echo "== $m"; mode $m;; esac; done
if ! only_web; then
  echo "== launch"; (cd "$D" && timeout 60 node launch.mjs) || fail=1
  end "$ENGINE"; sleep 1; engine GEMINI_API_KEY=
  echo "== nokey"; mode nokey
fi
stop
for m in $WEBS; do echo "== $m"; t=$SECONDS; (cd "$D" && PY=$PY timeout $LIMIT node web.mjs $m) || fail=1; s=$((SECONDS - t)); echo "== $m took $s s of $LIMIT"
  [ -n "$MODES" ] || [ $s -le $((LIMIT - ROOM)) ] || { echo "== $m took $s s of $LIMIT: over $((LIMIT - ROOM)), no room left. Split the mode; never raise the limit."; fail=1; }; done
exit $fail
