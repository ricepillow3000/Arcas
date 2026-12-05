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
