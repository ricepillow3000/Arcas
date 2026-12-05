"""AH-287: a test was renamed and its mutant still named the old one, so CI's mutation job stopped before judging any
mutant. Every pytest test a mutant names is defined in the file it names."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_every_test_a_mutant_names_is_defined_in_its_file():
    missing = []
    for m in json.loads((ROOT / "tools/mutations.json").read_text(encoding="utf-8")):
        for test in m["tests"]:
            path, _, name = test.partition("::")
            if name and path.endswith(".py"):
                source = (ROOT / path).read_text(encoding="utf-8")
                if not re.search(rf"^\s*def {re.escape(name.split('[')[0])}\(", source, re.M):
                    missing.append(f"{m['id']}: {test}")
    assert missing == []


def test_every_mutant_is_named_in_the_mutants_column_of_the_guard_map():
    rows = [line for line in (ROOT / "docs/security/GUARD-MAP.md").read_text(encoding="utf-8").splitlines() if re.match(r"\| \d+ \|", line)]
    named = {i for row in rows for i in re.findall(r"([a-z0-9]+(?:-[a-z0-9]+)+) \((?:loosen|tighten)\)", row.rstrip(" |").rsplit(" | ", 1)[-1])}
    ids = [m["id"] for m in json.loads((ROOT / "tools/mutations.json").read_text(encoding="utf-8"))]
    assert [i for i in ids if i not in named] == []
