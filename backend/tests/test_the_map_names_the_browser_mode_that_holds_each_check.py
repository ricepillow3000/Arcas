"""AH-260: flow2 was split into flow2 and flow3, and the map still sent a reader to flow2 for checks that run in flow3."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCS = ["docs/MAP.md", "docs/security/GUARD-MAP.md"]
REF = re.compile(r'e2e (?:mode )?(\w+) [`"](AH-\d+)[`"](?: and [`"](AH-\d+)[`"])?')


def modes():
    src = (ROOT / "e2e/all.sh").read_text(encoding="utf-8")
    listed = re.search(r"\$\{MODES:-([^}]*)\}", src).group(1).split()
    return listed + re.findall(r'echo "== (\w+)"; mode', src)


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
    return {mode: "\n".join(lines) for mode, lines in held.items()}


def test_every_map_reference_to_a_browser_mode_names_a_mode_that_holds_that_check():
    known, held = modes(), blocks()
    wrong = []
    for doc in DOCS:
        for ref in REF.finditer((ROOT / doc).read_text(encoding="utf-8")):
            mode = ref.group(1)
            if mode not in known:
                continue
            for ticket in filter(None, ref.groups()[1:]):
                if not re.search(rf"{ticket}\b", held.get(mode, "")):
                    where = [m for m in known if re.search(rf"{ticket}\b", held.get(m, ""))]
                    wrong.append(f'{doc}: "{ref.group(0)}" names mode {mode}, but {ticket} is checked in {where or "no mode"}')
    assert not wrong, "\n".join(wrong)
