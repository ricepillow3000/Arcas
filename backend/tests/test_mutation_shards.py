"""AH-479: CI's mutation job took ~5 h of the 6 h job limit on one runner. It now runs as 6 shards side by side
(`--shard I/N`), and the split must never drop or double a mutant: a dropped one is a guard nothing checks any more."""
import json
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import mutate

MUTANTS = json.loads((ROOT / "tools/mutations.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("e2e", [False, True])
@pytest.mark.parametrize("n", [1, 4, 6])
def test_the_shards_are_disjoint_and_together_exactly_the_whole_selection(n, e2e):
    whole = [m["id"] for m in mutate.select(MUTANTS, e2e=e2e)]
    assert whole, "nothing selected, so nothing proven"
    shards = [[m["id"] for m in mutate.select(MUTANTS, e2e=e2e, shard=f"{i}/{n}")] for i in range(1, n + 1)]
    flat = [i for s in shards for i in s]
    assert len(flat) == len(set(flat)), "a mutant is in two shards"
    assert sorted(flat) == sorted(whole), "a mutant is in no shard"
    assert max(map(len, shards)) - min(map(len, shards)) <= 1, "shards are uneven"
    assert shards[0] == whole[::n], "a shard keeps mutations.json order, every Nth from its own start"


def test_the_browser_mutants_are_spread_over_the_shards_not_piled_in_one():
    browser = {m["id"] for m in MUTANTS if mutate.E2E in m["tests"]}
    assert len(browser) >= 6
    per_shard = [len(browser & {m["id"] for m in mutate.select(MUTANTS, e2e=True, shard=f"{i}/6")}) for i in range(1, 7)]
    assert min(per_shard) >= 1, per_shard


@pytest.mark.parametrize("bad", ["0/5", "6/5", "x", "1/0", "2", "1/2/3", "-1/5", "a/b", ""])
def test_a_bad_shard_is_refused_with_a_clear_message(bad):
    r = subprocess.run([sys.executable, str(ROOT / "tools/mutate.py"), "--stale", "--shard", bad], capture_output=True, text=True)
    assert r.returncode != 0
    assert "--shard" in r.stderr and "I/N" in r.stderr, r.stderr
    with pytest.raises(SystemExit):
        mutate.select(MUTANTS, e2e=True, shard=bad)


def test_the_mutation_job_runs_every_shard_with_room_to_finish():
    import re

    import yaml
    job = yaml.safe_load((ROOT / ".github/workflows/security.yml").read_text(encoding="utf-8"))["jobs"]["mutation"]
    shards = job["strategy"]["matrix"]["shard"]
    assert shards == list(range(1, len(shards) + 1)), "every shard I of N must be in the matrix, none twice"
    assert job["strategy"]["fail-fast"] is False, "one red shard must not cancel the others' findings"
    assert "${{ matrix.shard }}" in job["name"], "the shard shows in the check's name"
    run = next(s["run"] for s in job["steps"] if "tools/mutate.py" in s.get("run", ""))
    assert re.search(rf"--e2e --shard \$\{{\{{ matrix\.shard \}}\}}/{len(shards)}\b", run), run
    assert job["timeout-minutes"] <= 120


def test_the_mutation_job_runs_weekly_and_on_the_button_never_on_a_push():
    import yaml
    job = yaml.safe_load((ROOT / ".github/workflows/security.yml").read_text(encoding="utf-8"))["jobs"]["mutation"]
    assert job.get("if") == "github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'", (
        "John, 2026-12-16: 12 mutation jobs on every push jammed the runners; run it on the Monday schedule "
        "and the Run workflow button only")
