"""AH-350: four open PRs clashed on 2026-12-06 because every new guard went to the end of tools/mutations.json and of
GUARD-MAP.md's table, the one place two branches both touch. New mutants live in tools/mutations/<TICKET>.json and new
guard rows in docs/security/guards/<TICKET>.md; the two old files are frozen."""
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import mutate

FROZEN_MUTANTS = "f586452194336982"  # digest of the 1356 mutant ids of tools/mutations.json on main on 2026-12-07 (the last: pairs-rounding-exact-zero-tighten)
FROZEN_ROWS = "eb0468b5349db0eb"  # digest of the first cells of the 480 rows of GUARD-MAP.md's table, its header included, the same day (the last: 515)
REMOVED = "a guard truly removed with its code: update FROZEN_MUTANTS or FROZEN_ROWS here"
FIX = "put new mutants in tools/mutations/<TICKET>.json and their guard rows in docs/security/guards/<TICKET>.md"
OLD_ROW = re.compile(r"\| ([^|]+?) \|")  # any row, its first cell: a "| AH-351 |" row slipped past digits only (AH-350 review)
NAMED = re.compile(r"([a-z0-9]+(?:-[a-z0-9]+)+) \((?:loosen|tighten)\)")


def digest(items):
    return hashlib.sha256("\n".join(map(str, items)).encode()).hexdigest()[:16]


def old_ids():
    return [m["id"] for m in json.loads((ROOT / "tools/mutations.json").read_text(encoding="utf-8"))]


def old_rows():
    return [line for line in (ROOT / "docs/security/GUARD-MAP.md").read_text(encoding="utf-8").splitlines() if OLD_ROW.match(line)]


def frozen_problems(ids, rows):
    """A count would let a swap or a delete-then-add through, and those still end the file where PRs clash."""
    wrong = []
    if digest(ids) != FROZEN_MUTANTS:
        wrong.append(f"tools/mutations.json is not the one frozen on 2026-12-07 (a mutant added, swapped or removed): {FIX} ({REMOVED})")
    if digest(OLD_ROW.match(r).group(1) for r in rows) != FROZEN_ROWS:
        wrong.append(f"docs/security/GUARD-MAP.md's table is not the one frozen on 2026-12-07 (a row added, swapped or removed): {FIX} ({REMOVED})")
    return wrong


def duplicated(ids):
    return [f"mutant id {i} is used twice: rename the newer one" for i in sorted({i for i in ids if ids.count(i) > 1})]


def misnamed(folder, suffix):
    """Anything in the folder that is not <TICKET>.<suffix>: read_all would skip it, so its guards would run nowhere."""
    return [f"{p.name} in {folder.name}/ must be named like AH-350.{suffix}: {FIX}" for p in sorted(folder.iterdir())
            if not re.fullmatch(rf"[A-Z]+-\d+\.{suffix}", p.name)]


def named_but_not_loaded(rows, ids):
    return [i for row in rows for i in NAMED.findall(row.rstrip(" |").rsplit(" | ", 1)[-1]) if i not in ids]


def test_the_two_old_files_gain_no_new_guard():
    assert frozen_problems(old_ids(), old_rows()) == []


def test_a_guard_added_to_an_old_file_fails_naming_the_fix_and_one_in_the_folder_passes():
    assert frozen_problems(old_ids(), old_rows()) == []  # at the very limit
    for wrong in (frozen_problems([*old_ids(), "new-loosen"], old_rows()), frozen_problems(old_ids(), [*old_rows(), "| 510 |"]),
                  frozen_problems(old_ids(), [*old_rows(), "| AH-351 | 6 | a ticket's row in the old file | x-loosen (loosen) |"])):  # AH-350 review
        assert len(wrong) == 1 and FIX in wrong[0] and REMOVED in wrong[0]
    folder = [m["id"] for m in mutate.read_all()][len(old_ids()):]
    assert "guard-freeze-loosen" in folder and frozen_problems(old_ids(), old_rows()) == []


def test_a_mutant_that_lives_only_in_the_folder_is_found_and_ids_stay_unique():
    ids = [m["id"] for m in mutate.read_all()]
    assert "guard-freeze-loosen" in ids and "guard-freeze-loosen" not in old_ids()
    assert duplicated(ids) == []
    wrong = duplicated([*ids, "guard-freeze-loosen"])
    assert len(wrong) == 1 and "guard-freeze-loosen" in wrong[0] and "rename" in wrong[0]
    assert [m["id"] for m in mutate.load({"guard-freeze-tighten"})] == ["guard-freeze-tighten"]


def test_the_ticket_this_guard_belongs_to_has_both_its_files():
    assert (ROOT / mutate.FOLDER / "AH-350.json").exists() and (ROOT / mutate.GUARDS / "AH-350.md").exists()


def git(cwd, *args, check=True):
    """Own config only: this box signs every commit (commit.gpgsign), and a setup commit that failed once left the old-way
    test green on "not something we can merge"."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG")} | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", "-c", "commit.gpgsign=false", *args],
                          cwd=cwd, capture_output=True, text=True, env=env, check=check)


def merge(tmp_path, edit_a, edit_b):
    """Two branches off one commit holding the real tail of both old files; True when they merge clean."""
    mutants = (ROOT / "tools/mutations.json").read_text(encoding="utf-8").splitlines(keepends=True)[-12:]
    rows = (ROOT / "docs/security/GUARD-MAP.md").read_text(encoding="utf-8").splitlines(keepends=True)[-4:]
    (tmp_path / "tools").mkdir()
    (tmp_path / "docs/security").mkdir(parents=True)
    (tmp_path / "tools/mutations.json").write_text("".join(mutants), encoding="utf-8")
    (tmp_path / "docs/security/GUARD-MAP.md").write_text("".join(rows), encoding="utf-8")
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-qm", "base")
    for name, edit in (("a", edit_a), ("b", edit_b)):
        git(tmp_path, "checkout", "-qb", name, "main")
        edit(tmp_path, name)
        git(tmp_path, "add", "-A")
        git(tmp_path, "commit", "-qm", name)
    git(tmp_path, "checkout", "-q", "a")
    return git(tmp_path, "merge", "--no-edit", "b", check=False)


def old_way(root, name):
    path = root / "tools/mutations.json"
    path.write_text(path.read_text(encoding="utf-8").rstrip("\n").removesuffix("]").rstrip() + f',\n {{"id": "{name}-loosen"}}\n]\n', encoding="utf-8")
    rows = root / "docs/security/GUARD-MAP.md"
    rows.write_text(rows.read_text(encoding="utf-8") + f"| 600 | 1 | guard {name} |\n", encoding="utf-8")


def new_way(root, name):
    (root / mutate.FOLDER).mkdir(parents=True, exist_ok=True)
    (root / mutate.GUARDS).mkdir(parents=True, exist_ok=True)
    (root / mutate.FOLDER / f"AH-{name}.json").write_text(f'[{{"id": "{name}-loosen"}}]\n', encoding="utf-8")
    (root / mutate.GUARDS / f"AH-{name}.md").write_text(f"| AH-{name} | 1 | guard {name} |\n", encoding="utf-8")


def test_two_branches_adding_guards_the_documented_way_merge_without_a_conflict(tmp_path):
    assert merge(tmp_path, new_way, new_way).returncode == 0


def test_the_same_two_edits_made_the_old_way_conflict(tmp_path):
    done = merge(tmp_path, old_way, old_way)
    assert done.returncode != 0 and "CONFLICT" in done.stdout


def test_a_swap_or_a_delete_then_add_in_an_old_file_is_caught_not_only_a_longer_file():
    for ids, rows in ((old_ids()[1:] + ["swapped-in"], old_rows()), (old_ids(), old_rows()[1:] + ["| 999 | 1 | swapped in |"])):
        wrong = frozen_problems(ids, rows)
        assert len(wrong) == 1 and FIX in wrong[0]
    assert old_ids()[-1] == "pairs-rounding-exact-zero-tighten" and old_rows()[-1].startswith("| 515 |")


def test_a_misnamed_file_in_either_folder_is_caught_naming_the_fix(tmp_path):
    for name in ("AH-351.JSON", "ah-351.json", "AH-351.jsonc", "AH-351.json.bak", "notes.json", "AH-351"):
        (tmp_path / name).write_text("[]", encoding="utf-8")
    assert len(misnamed(tmp_path, "json")) == 6
    for fine in ("AH-352.json", "AH-99.json", "GEN-1234.json"):
        (tmp_path / fine).write_text("[]", encoding="utf-8")
    assert not any(fine in m.split(" in ")[0] for m in misnamed(tmp_path, "json") for fine in ("AH-352", "AH-99.", "GEN-1234"))
    assert FIX in misnamed(tmp_path, "json")[0]
    assert misnamed(ROOT / mutate.FOLDER, "json") == [] and misnamed(ROOT / mutate.GUARDS, "md") == []


def test_every_mutant_a_guard_row_names_is_loaded():
    ids = {m["id"] for m in mutate.read_all()}
    rows = [line for f in [ROOT / "docs/security/GUARD-MAP.md", *sorted((ROOT / mutate.GUARDS).glob("*.md"))]
            for line in f.read_text(encoding="utf-8").splitlines() if line.startswith("| ")]
    assert named_but_not_loaded(rows, ids) == []
    assert named_but_not_loaded(["| AH-9 | 1 | g | c | a | b | typo-loosen (loosen), real-tighten (tighten) |"], {"real-tighten"}) == ["typo-loosen"]
