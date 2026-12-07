"""AH-260: flow2 was split into flow2 and flow3, and the map still sent a reader to flow2 for checks that run in flow3."""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import mutate

DOCS = ["docs/MAP.md", "docs/security/GUARD-MAP.md", *sorted(str(p.relative_to(ROOT)) for p in (ROOT / mutate.GUARDS).glob("*.md"))]
REF = re.compile(r'e2e(?:/run\.mjs)? (?:modes? )?(\w+) \(?[`"](AH-\d+)\b[`"]?(?: and [`"](AH-\d+)[`"])?')
JUDGED = re.compile(r"judged in mode (\w+)")
ID = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)+")


def modes():
    src = (ROOT / "e2e/all.sh").read_text(encoding="utf-8")
    listed = re.search(r"\$\{MODES:-([^}]*)\}", src).group(1).split()
    return listed + ["web", "web2"] + re.findall(r'echo "== (\w+)"; mode', src)


def blocks():
    held = {}
    name = None
    for line in (ROOT / "e2e/run.mjs").read_text(encoding="utf-8").splitlines():
        start = re.match(r'if \(mode === "(\w+)"\) \{', line)
        if start:
            name = start.group(1)
            held.setdefault(name, [])
        if name:
            held[name].append(line)
        if line == "}":
            name = None
    held["web"] = held["web2"] = [(ROOT / "e2e/web.mjs").read_text(encoding="utf-8")]  # AH-268: the page with no engine has a file of its own, two modes
    return {mode: "\n".join(lines) for mode, lines in held.items()}


def wrong_references(text, doc, known, held):
    wrong = []
    for ref in REF.finditer(text):
        mode = ref.group(1)
        for ticket in filter(None, ref.groups()[1:]):
            if mode in known and re.search(rf"{ticket}\b", held.get(mode, "")):
                continue
            where = [m for m in known if re.search(rf"{ticket}\b", held.get(m, ""))]
            why = "is not a browser mode" if mode not in known else f"does not hold {ticket}"
            wrong.append(f'{doc}: "{ref.group(0)}" names {mode}, which {why}; {ticket} is checked in {where or "no mode"}')
    return wrong


def wrong_judged_modes(text, doc, mutant_modes):
    wrong = []
    for line in text.splitlines():
        start = 0
        for said in JUDGED.finditer(line):
            for name in ID.findall(line[start:said.start()]):
                if name in mutant_modes and mutant_modes[name] != said.group(1):
                    wrong.append(f'{doc}: "{name}" is said judged in mode {said.group(1)}, but its mutant file has {mutant_modes[name]}')
            start = said.end()
    return wrong


def test_every_map_reference_to_a_browser_mode_names_a_mode_that_holds_that_check():
    known, held = modes(), blocks()
    wrong = []
    for doc in DOCS:
        wrong += wrong_references((ROOT / doc).read_text(encoding="utf-8"), doc, known, held)
    assert not wrong, "\n".join(wrong)


def test_a_mutant_the_map_says_is_judged_in_a_mode_is_judged_in_that_mode():
    mutants = mutate.read_all()
    mutant_modes = {m["id"]: m["modes"] for m in mutants if "modes" in m}
    wrong = []
    for doc in DOCS:
        wrong += wrong_judged_modes((ROOT / doc).read_text(encoding="utf-8"), doc, mutant_modes)
    assert not wrong, "\n".join(wrong)


def test_a_misspelt_or_unknown_mode_in_the_map_is_caught():
    known, held = modes(), blocks()
    for text in ('(e2e flwo2 "AH-212")', "e2e flow4 `AH-212`", 'e2e/run.mjs flow2 "AH-212: two tables"', "e2e mode flow2 (`AH-212`)"):
        assert wrong_references(text, "planted", known, held), text
    assert not wrong_references('e2e/run.mjs flow3 "AH-212: two tables"', "planted", known, held)


def test_a_planted_wrong_judged_mode_is_caught():
    assert wrong_judged_modes("past-undo-loosen (loosen), each judged in mode flow2", "planted", {"past-undo-loosen": "flow3"})
    assert not wrong_judged_modes("past-undo-loosen (loosen), each judged in mode flow3", "planted", {"past-undo-loosen": "flow3"})
