"""Every gate, in layers, fastest first - run before every commit: python tools/check.py [--e2e] [--keep-going]
0 CI workflows parse  1 security lint (ruff, Bandit rules), secrets anywhere in the git history, every mutant's text in its file once  2 pane self-check, website links and scripts  3 relay abuse tests and load test  4 engine tests + API fuzzing
5 accuracy: the industry bench and the blind 14-domain bench (gates: no crash, no harmful fix, no new Medium+ false alarm), the group scorecard, the five-sheet eval
6 dependencies with known vulnerabilities, the web engine lock as --relock writes it (needs the internet)  7 browser e2e, the website in a browser and the web engine against the PC's, with --e2e (needs .venv + playwright)
8 mutation testing, with --mutate: every guard broken on purpose must turn a test red (tools/mutate.py; --e2e adds the browser's mutants)
Stops at the first red layer (a broken base hides the real failure); --keep-going runs them all. Exit 1 = a red layer."""
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
LAYERS = [
    # a ": " in a step name made build-exe.yml unreadable to GitHub: no job ran, and nothing here noticed (2026-10-15)
    ("CI workflows parse", [PY, "-c", "import sys, yaml; [yaml.safe_load(open(f, encoding='utf-8')) for f in sys.argv[1:]]",
                            *map(str, sorted(ROOT.glob(".github/workflows/*.yml")))]),
    ("security lint", [PY, "-m", "ruff", "check", "--select", "S", "--ignore", "S101", "backend/anomaly_hunter", "tools"]),
    # a key deleted later is still in every clone and on GitHub: nothing read the history before AH-87 (a shallow
    # checkout skips with a note; CI fetches the whole history and runs it with --full)
    ("secrets in the git history", [PY, "tools/secret_history.py"]),
    # AH-209: a mutant whose text a change moved plants nothing; only CI's mutation job read that, after the push
    ("mutants match their code", [PY, "tools/mutate.py", "--stale"]),
    ("pane self-check", ["node", "frontend/selfcheck.js"]),
    ("website links and scripts", ["node", "tools/test_site.mjs"]),
    # AH-267: the comparisons the web engine's parity check makes, tried on made-up answers, and the worker with no engine
    # beside it answering every request in words (the real run, in a browser, is --e2e)
    ("web parity comparisons", ["node", "tools/web_parity.mjs", "--self-test", "--broken"]),
    ("relay abuse tests", ["node", "relay/test.mjs"]),
    # AH-158: the abuse tests fire bursts of 6; this fires 2,200 at once and needs exactly the caps through
    ("relay load test", ["node", "relay/load.mjs"]),
    ("engine tests + fuzzing", [PY, "-m", "pytest", "-q", "backend/tests"]),
    ("industry bench", [PY, "backend/bench/score.py", "."]),
    ("blind 14-domain bench", [PY, "backend/bench/score.py", ".", "--blind"]),
    # AH-223: the benches grade every planted slip together, so a small group's misses hid among the big group's catches
    ("group scorecard", [PY, "backend/bench/groups.py", "."]),
    # AH-229: five .xlsx sheets read as the pane reads them; fails on a missed planted error or an added false alarm
    ("five-sheet eval", [PY, "eval/run_eval.py"]),
    ("known-vulnerable dependencies", [PY, "-m", "pip_audit", "--skip-editable"]),
    # every pin too, not only what this PC installed: setuptools (the build tool) and the Windows-only pins are never
    # installed here, and setuptools 84.0.0 carried GHSA-xmj3-9gf7-h52w while the line above was green (AH-96)
    # --strict: a mistyped or made-up name in constraints.txt only printed "Dependency not found on PyPI" and passed (AH-105)
    ("known-vulnerable pins", [PY, "-m", "pip_audit", "-r", "constraints.txt", "--no-deps", "--disable-pip", "--strict"]),
    # AH-267: the same for the pins of the web engine (Pyodide's own builds, which are not constraints.txt's): its
    # cryptography 47.0.0 carried 4 advisories, so the page does not load it at all
    ("known-vulnerable web engine pins", [PY, "tools/web_engine.py", "--audit"]),
    # AH-267 review: the lock is only ever what --relock writes; it downloads ~30 MB on a cold cache, so it sits here
    ("web engine lock is what --relock writes", [PY, "tools/web_engine.py", "--relock", "--check"]),
]
if "--e2e" in sys.argv:
    LAYERS.append(("browser e2e", ["bash", "e2e/all.sh"]))
    LAYERS.append(("website in a browser", ["node", "tools/test_site.mjs", "--browser"]))
    # AH-267: builds the web engine and answers every bench sheet through it in Chromium and through Flask in CPython
    LAYERS.append(("web engine parity", ["node", "tools/web_parity.mjs"]))
# AH-155: 15 of 110 planted bugs passed every test above while all of them were green
if "--mutate" in sys.argv:
    LAYERS.append(("mutation testing", [PY, "tools/mutate.py", *(["--e2e"] if "--e2e" in sys.argv else [])]))


def main():
    results = []
    for name, cmd in LAYERS:
        t = time.time()
        r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)  # noqa: S603 - fixed commands from LAYERS above
        ok = r.returncode == 0
        last = [line for line in (r.stdout + r.stderr).strip().splitlines() if line.strip()][-1:] or [""]
        results.append((name, ok))
        print(f"{'PASS' if ok else 'FAIL'}  {name:30s} {time.time() - t:5.0f}s  {last[0][:110]}", flush=True)
        if not ok:
            print((r.stdout + r.stderr)[-4000:])
            if "--keep-going" not in sys.argv:
                break
    red = [n for n, ok in results if not ok]
    print("ALL GREEN" if not red and len(results) == len(LAYERS) else f"RED: {', '.join(red) or 'stopped early'}")
    return 1 if red else 0


if __name__ == "__main__":
    sys.exit(main())
