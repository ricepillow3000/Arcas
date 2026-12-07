"""AH-88 (John, 2026-11-02: "Make sure that the sales scanning clean sheet and findings are all accurate, no hallucinated
data... the sample sheet is perfectly accurate"). The website's sample sheet (site/index.html, figure#preview) claims to
be the engine's own result. It was typed by hand, and drifted: rows 11 and 22 left UnitCost uncoloured though the pane
colours it, row 22's quote dropped a part of the engine's reason, row 31 counted 19 "East" rows of 20, and the "Clean
sheet" tab said "No problems found in 60 rows." of a sheet on which the engine still lists 4 rows worth a check. This test
rebuilds the sheet, scans it the way the pane does (POST /scan, strength 5) and reads the page back cell by cell, word by
word.

AH-308 (John, 2026-12-04: "really simplify this down. Make it non-technical so stupid people can know what they're
looking at"): the sample is a small trial balance, an accountant's sheet, with one account typed on the wrong side. The
engine flags two rows and offers no fix for either, so the sample has no After fixes tab and no Accept: nothing here is
a fix the engine did not give."""
import datetime
import json
import math
import re
import shutil
import subprocess
from html.parser import HTMLParser
from pathlib import Path

from anomaly_hunter.engine.detectors import CYCLES
from anomaly_hunter.server import create_app
from test_student_ledger import TRIAL_BALANCE, with_totals

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "site" / "index.html"
CHECKS = ROOT / "site" / "checks.html"  # the full checks table, off the home page since AH-159
APP = create_app().test_client()
COLUMNS = ["Account", "Debit", "Credit"]
LETTERS = "ABC"
TOTALS = "a trial balance needs both the same"


def sample(planted=True):
    """THIS GENERATOR IS THE SAMPLE. The page shows all of its 16 rows (sheet rows 2-17, the header in row 1): the 15
    accounts of test_student_ledger.TRIAL_BALANCE and a Totals row. Every number on the page must come from here and from
    the engine's scan of it. Planted: row 3, Accounts Receivable typed on the Credit side (it belongs in Debit), which
    makes the Totals row's Debit and Credit differ by twice its 1800. Row 3 so the sheet plays on the first screen (AH-308). "Accumulated Depreciation - Equipment" is
    "Accumulated Depreciation" here: the site writes no spaced dash, and the engine answers the same for both."""
    rows = [["Accumulated Depreciation" if r[0].startswith("Accumulated") else r[0], r[1], r[2]] for r in TRIAL_BALANCE]
    if planted:
        (receivable,) = (r for r in rows if r[0] == "Accounts Receivable")
        receivable[1], receivable[2] = None, receivable[1]
    return with_totals(rows)


def orders():
    """The sheet the home page used to show (60 sales orders), kept for the checks table's "On another sheet" examples:
    a Units typed -5 and 7777, "east " for "East", and four sharp jumps in Total that are the peaks of a 4-day price cycle."""
    rows = []
    for k in range(60):
        units, cost = 40 + (k * 7) % 23, 1.99 + k % 4
        rows.append([(datetime.date(2026, 1, 6) + datetime.timedelta(days=k)).isoformat(), ["East", "West", "Central"][k % 3], units, cost, round(units * cost, 2)])
    rows[11 - 2][2], rows[22 - 2][2], rows[31 - 2][1] = -5, 7777, "east "
    return rows


def scan(rows, columns=COLUMNS):
    """Exactly what the pane sends (frontend/features/scan.js runScan): order_by null, the slider's default 5."""
    r = APP.post("/scan", json={"columns": columns, "rows": rows, "limits": None, "order_by": None, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


# ---- the page, read as a tree (stdlib only) ----
VOID = {"meta", "link", "br", "img", "input", "hr", "source", "area", "base", "col", "embed", "param", "track", "wbr"}


class Node:
    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.kids, self.parent = tag, dict(attrs), [], parent

    def text(self):
        return "".join(k if isinstance(k, str) else k.text() for k in self.kids).replace("\xa0", " ")

    def classes(self):
        return set((self.attrs.get("class") or "").split())

    def all(self, tag=None, cls=None, **attrs):
        out = []
        for k in self.kids:
            if isinstance(k, Node):
                if (tag is None or k.tag == tag) and (cls is None or cls in k.classes()) and all(k.attrs.get(a.replace("_", "-")) == v for a, v in attrs.items()):
                    out.append(k)
                out += k.all(tag, cls, **attrs)
        return out

    def one(self, tag=None, cls=None, **attrs):
        found = self.all(tag, cls, **attrs)
        assert len(found) == 1, f"{len(found)} <{tag} class={cls} {attrs}> on the page"
        return found[0]


class Tree(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = self.cur = Node("#root", {}, None)

    def handle_starttag(self, tag, attrs):
        n = Node(tag, attrs, self.cur)
        self.cur.kids.append(n)
        if tag not in VOID:
            self.cur = n

    def handle_startendtag(self, tag, attrs):
        self.cur.kids.append(Node(tag, attrs, self.cur))

    def handle_endtag(self, tag):
        n = self.cur
        while n is not self.root and n.tag != tag:
            n = n.parent
        if n is not self.root:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.kids.append(data)


def page(path=PAGE):
    t = Tree()
    t.feed(path.read_text(encoding="utf-8"))
    return (t.root.one("figure", id="preview") if path == PAGE else None), t.root


def quoted(s):
    """The words inside the outer quotes: 'In Excel, Arcas says: "Region "east " looks like..."' -> 'Region "east " looks like...'"""
    return s[s.index('"') + 1:s.rindex('"')]


# ---- the pane's own words, ported from frontend/ (and checked against the real files below when node is here) ----
def js(v):
    """A number as JavaScript's String() writes it (57.0 -> "57")."""
    return str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)


def plain_reason(reason):  # frontend/features/scan.js plainReason, with its default separator: each reason on its own line (AH-149)
    s = re.sub(r"^Flagged by \d+ of \d+: ", "", reason or "")
    s = re.sub(r"(\S[^;]*?) weird limit is ([^;\s]+); this is ([^;\s]+)",
               lambda m: f"{m[1]} is {m[3]}, {'below' if float(m[3]) < float(m[2]) else 'above'} its usual limit of {m[2]}", s)
    s = re.sub(r"Unusual combination of values, mainly (.+?)(?=;|$)", r"Unusual mix of values, mostly in \1", s)
    lines = s.replace(" is unusual relative to its local trend near", " breaks its usual pattern near").replace(" 00:00:00", "").split("; ")
    # AH-228 P-11: a jump said in both words keeps only "jumped sharply"
    return "\n".join(x for x in lines if not ((m := re.search(r" breaks its usual pattern near (.+)$", x))
                                              and f"{x[:m.start()]} jumped sharply near {m[1]}" in lines))


HINTS = [
    (r" adds up to a (?:debit|credit) balance of \S+ but an account like it normally has a (?:debit|credit) balance$",
     "an amount typed in the wrong column (Debit for Credit) is the usual cause"),
    (r"^\S.* \S+ on the .+ row, but the accounts above add up to \S+$", "a total typed by hand, or a SUM that misses a row, is the usual cause"),
    (rf"^\S.* adds up to \S+ but .+ adds up to \S+ \(off by \S+\): {TOTALS}$", "an amount in the wrong column or one mistyped amount is the usual cause"),
]


def what_to_check(r):
    """frontend/features/fix.js recommendFix for the parts these reasons have: a sentence the engine says with no fix (no
    likely, exact or maybe value) gives the card's "What to check" text and writes nothing. Any other reason means the
    port no longer covers the row: it fails, never guesses."""
    hint = next((h for rx, h in HINTS if re.search(rx, r["reason"])), None)
    assert hint and not (r["likely"] or r["exact"] or r["maybe"]), f"the port does not cover: {r['reason']}"
    return f"{r['reason']}: {hint}. Check it against the source."


UNCLEAR = "Nothing here is clearly broken, but the values are unusual together. Check them against the source; if they're right, leave them."
SURE = "Something in this row doesn't fit the rest of the sheet. Check the values under Why it was flagged against your source, and correct any that are off."


def words_for(explanation, severity):  # frontend/features/fix.js wordsFor (AH-317)
    return SURE if explanation == UNCLEAR and severity in ("High", "Medium") else explanation


def shown(v):
    return "blank" if v is None else js(v)


def test_the_sample_sheet_on_the_website_is_the_engines_real_result_cell_by_cell():
    ws, _ = page()
    rows, body = sample(), scan(sample())
    out = body["rows"]
    flagged = {i + 2: r for i, r in enumerate(out) if r["severity"]}
    table = ws.one("div", id="p-found").one("table", cls="grid")
    head = [th.text() for th in table.one("thead").all("th")]
    assert head == ["Row", *COLUMNS, "Finding"]
    shown_rows = {}
    for tr in table.one("tbody").all("tr"):
        n = int(tr.one("th").text())
        tds = tr.all("td")
        shown_rows[n] = tr
        want = rows[n - 2]
        got = [td.text() for td in tds[:3]]
        assert got[0] == want[0], f"row {n}: {got} vs {want}"
        assert [float(x) if x else None for x in got[1:]] == want[1:], f"row {n}: {got} vs {want}"
        # the colours: Medium (or High) fills the cells the reasons name, Low outlines them; nothing else is coloured
        r = flagged.get(n)
        fill = {head[k + 1] for k, td in enumerate(tds[:3]) if "flag" in td.classes()}
        ring = {head[k + 1] for k, td in enumerate(tds[:3]) if "q" in td.classes()}
        sev = r["severity"] if r else None
        assert fill == (set(r["cells"]) if sev in ("High", "Medium") else set()), f"row {n}: filled {fill}, the pane colours {r and r['cells']}"
        assert ring == (set(r["cells"]) if sev == "Low" else set()), f"row {n}: outlined {ring}, the pane colours {r and r['cells']}"
    assert sorted(shown_rows) == list(range(2, 2 + len(rows))) and set(flagged) <= set(shown_rows), f"the page shows rows {sorted(shown_rows)}; the engine flags {sorted(flagged)}"
    assert {n for n, tr in shown_rows.items() if tr.all("button", cls="rowbtn")} == set(flagged) == {3, 17}
    # the line over the table counts the probably wrong rows (AH-302), and the first of them is the one outlined
    sure = [n for n, r in flagged.items() if r["severity"] in ("High", "Medium")]
    assert ws.one("p", cls="sum").text() == f"Arcas found {len(sure)} rows that are probably wrong. The first one is marked below."
    assert [n for n, tr in shown_rows.items() if "data-lead" in tr.attrs] == [min(sure)]
    assert table.attrs["aria-label"] == f"Sample trial balance with {['no', 'one', 'two', 'three'][len(flagged)]} flagged rows"
    top = ws.one("div", cls="ws-top")
    assert top.one("b").text() == "Trial balance" and top.one("span").text() == f"{len(rows)} rows · {len(COLUMNS)} columns"
    assert [b.text() for b in ws.all("button", role="tab")] == ["Findings", "Scanning"]


def pane_steps():
    """The pane's progress line (frontend/features/scan.js scan()), read from the file: step 1 as it starts, step 1 with
    its percent (a template), step 2 for a sheet of N rows (a template) and auto-fix's step."""
    src = (ROOT / "frontend/features/scan.js").read_text(encoding="utf-8")
    first = re.search(r'busy\("(Step 1 of 3: [^"]+)", 0\)', src)[1]
    pct = re.search(r"busy\(`(Step 1 of 3: [^`]+?) \$\{Math\.round\(p \* 100\)\}%`, p\)", src)[1]
    second = re.search(r"busy\(`(Step 2 of 3: [^`]*?)\$\{n\(s\.rows\.length\)\}([^`]*)`\)", src)
    auto = re.search(r'busy\("(Fixing [^"]+)"\)', src)[1]
    # AH-227 W-26: step 3 too, the words the pane says as it highlights (frontend/features/highlight.js paint), up to its count
    third = re.search(r"busy\(`(Step 3 of 3: [^`$]*?) \$\{n\(k\)\}", (ROOT / "frontend/features/highlight.js").read_text(encoding="utf-8"))[1]
    return first, pct, lambda rows: f"{second[1]}{rows}{second[2]}", auto, third


def test_the_scanning_tab_shows_the_panes_own_progress_words_for_this_sheet():
    """It showed stage names the pane never says ("Scanning: reading sheet data", "Testing each column's limits")."""
    ws, _ = page()
    first, pct, second, auto, third = pane_steps()
    n = len(sample())
    panel = ws.one("div", id="p-busy")
    steps = [li for li in panel.one("ol", cls="stages").all("li")]
    # AH-227 W-26: it said "Step 2 of 3" and never showed a step 3; the pane's own step 3 now plays, then Auto-fix's last
    assert [li.text() for li in steps[:3]] == [first, second(n), third]
    assert steps[3].text() == f"{auto} only with Auto-fix on" and steps[3].one("span", cls="small").text() == "only with Auto-fix on"
    assert ">Auto-fix (optional)</summary>" in (ROOT / "frontend/taskpane.html").read_text(encoding="utf-8")
    # the ticker's words (site/home.js STAGES): what the pane shows for this sheet, in its order. Step 1 as it starts, then
    # step 1 once after each slice it reads (frontend/services/excel.js readSheet: READ_CELLS cells a slice, the header
    # row read too), then step 2. It showed 0% and 40%: a sheet of 305 cells is read in one slice, so the pane says 100%
    home = (ROOT / "site/home.js").read_text(encoding="utf-8")
    stages = json.loads(re.search(r"const STAGES = (\[[^\]]*\]);", home)[1])
    cells = int(re.search(r"export const READ_CELLS = (\d+);", (ROOT / "frontend/constants/index.js").read_text(encoding="utf-8"))[1])
    total, step = n + 1, max(1, cells // len(COLUMNS))
    slices = [f"{pct} {math.floor(100 * min(k + step, total) / total + 0.5)}%" for k in range(0, total, step)]
    assert stages == [first, *slices, second(n), third]
    assert panel.one("p", cls="ticker").text() == stages[0]


def test_every_finding_on_the_website_says_what_the_pane_says_and_offers_no_fix_the_engine_did_not_give():
    ws, _ = page()
    rows, body = sample(), scan(sample())
    flagged = {i + 2: r for i, r in enumerate(body["rows"]) if r["severity"]}
    assert not ws.all("button", cls="m-accept"), "an Accept on a finding the engine gives no fix for"
    for n, r in flagged.items():
        row, said = rows[n - 2], plain_reason(r["reason"])
        tr = ws.one("tr", id=f"r{n}")
        why = tr.one("td", cls="why")
        assert not why.all("b"), f"row {n}: a fix beside a finding the engine gives none for"
        box = ws.one("div", cls="matrix", id=f"m{n}")
        severity = {"High": "Very likely wrong", "Medium": "Probably wrong", "Low": "Worth a check"}[r["severity"]]
        assert box.one("div", cls="m-head").one("b").text() == f"Row {n} · {severity}"
        dl = dict(zip([dt.text() for dt in box.all("dt")], [dd.text() for dd in box.all("dd")]))
        assert quoted(box.one("p", cls="m-said").text()) == said, f"row {n}: the quote is not the pane's words"
        # AH-227 W-13: said where a person sees it, in Excel ("In the pane:" named a part of Excel few people know)
        assert box.one("p", cls="m-said").text().startswith('In Excel, Arcas says: "'), f"row {n}: the quote's lead-in"
        assert dl["What to check"] == what_to_check(r), f"row {n}: {dl}"
        if m := re.fullmatch(r"(.+) adds up to a (debit|credit) balance of (\S+) but an account like it normally has a (debit|credit) balance", said):
            side, usual = m[2].capitalize(), m[4].capitalize()
            assert row[0] == m[1] and float(m[3]) == row[COLUMNS.index(side)] and row[COLUMNS.index(usual)] is None and side != usual, f"row {n}: {said}"
            assert why.text() == f"{side} balance, normally {usual}"
            assert list(dl) == ["Found", "What to check"] and dl["Found"] == f"{row[0]}: Debit {shown(row[1])}, Credit {shown(row[2])}"
        elif m := re.fullmatch(rf"(\w+) adds up to (\S+) but (\w+) adds up to (\S+) \(off by (\S+)\): {TOTALS}", said):
            sums = {m[1]: float(m[2]), m[3]: float(m[4])}
            assert sums == {c: sum(x[j] or 0 for x in rows[:-1]) for j, c in enumerate(COLUMNS) if c in sums} and abs(sums["Debit"] - sums["Credit"]) == float(m[5]), f"row {n}: {said}"
            assert row[0] == "Totals" and row[1:] == [sums["Debit"], sums["Credit"]]
            assert why.text() == f"Totals differ by {m[5]}"
            assert list(dl) == ["Found", "What to check", "Behind it"] and dl["Found"] == f"Totals: Debit {js(sums['Debit'])}, Credit {js(sums['Credit'])}, {m[5]} apart"
        else:
            raise AssertionError(f"row {n}: the test does not cover '{said}'")
    # every detail box belongs to a flagged row, and every flagged row has one
    assert {int(m.attrs["id"][1:]) for m in ws.all("div", cls="matrix")} == set(flagged)


def test_one_mistake_explains_both_flags_and_the_page_says_so_only_as_far_as_the_engine_agrees():
    """The Totals row's gap (3600) is twice the account typed on the wrong side (1800): moved to Credit, the engine flags
    nothing and both totals read the same. The Totals box says that, in those numbers."""
    ws, _ = page()
    rows, mended = sample(), sample(planted=False)
    out = scan(rows)["rows"]
    flagged = {i + 2: r for i, r in enumerate(out) if r["severity"]}
    gap = float(re.search(r"\(off by (\S+)\)", flagged[17]["reason"])[1])
    (n,) = (k + 2 for k, (a, b) in enumerate(zip(rows, mended)) if a != b and a[0] != "Totals")
    side = lambda r: "Debit" if r[1] is not None else "Credit"
    amount = lambda r: r[1] if r[1] is not None else r[2]
    assert n == 3 and amount(rows[n - 2]) == amount(mended[n - 2]) and side(rows[n - 2]) != side(mended[n - 2]) and gap == 2 * amount(rows[n - 2])
    assert not [r for r in scan(mended)["rows"] if r["severity"]], "with the account on its own side the engine still flags a row"
    assert mended[-1][1] == mended[-1][2]
    behind = dict(zip([dt.text() for dt in ws.one("div", id="m17").all("dt")], [dd.text() for dd in ws.one("div", id="m17").all("dd")]))["Behind it"]
    assert behind == f"{rows[n - 2][0]}'s {js(amount(rows[n - 2]))} on row {n} is in {side(rows[n - 2])}. In {side(mended[n - 2])}, both totals would read {js(mended[-1][1])}."


def test_the_checks_table_says_what_the_sample_shows_or_that_it_has_none():
    """The checks were 8 numbered cards with examples; they are a table (AH-98) whose third column, "In the sample",
    names the sample's own row where it has an instance and says plainly where it has none. Every row link lands on a
    row the engine flags for that check, every number beside it is that row's, and the fact over the table counts both.
    Since AH-159 the table is on checks.html, its links to the home page's sample (index.html#r17)."""
    _, home = page()
    _, root = page(CHECKS)
    body = scan(sample())
    flagged = {i + 2: r for i, r in enumerate(body["rows"]) if r["severity"]}
    table = root.one("table", cls="checks-table")
    assert [th.text() for th in table.one("thead").all("th")] == ["Check", "What it catches", "In the sample"]
    checks = {tr.one("th").text(): tr.one("td", cls="in-sample") for tr in table.one("tbody").all("tr")}
    what = {tr.one("th").text(): tr.all("td")[0].text() for tr in table.one("tbody").all("tr")}
    # the cycles the series check leaves alone, named as it holds them (detectors.CYCLES) and no other
    m = re.search(r"a cycle of ([\d, ]+ or \d+) rows", what["Dates"])
    assert m and [int(x) for x in re.findall(r"\d+", m[1])] == list(CYCLES), what["Dates"]
    assert "Repeating cycles" not in what["Dates"]
    # AH-135: the site's own names for three checks in plain words (Temporal, Completeness, Plausibility were jargon); AH-171:
    # one vocabulary; AH-227 W-07: the rulebook's W13 names, one each
    assert list(checks) == ["Totals that don't add up", "Formulas", "Typing slips", "Spelling", "Dates", "Blanks and duplicates", "Numbers", "Fairness", "Ask AI, optional"]
    # AH-227 W-24: eight checks read every row; Ask AI, the table's last row, runs only when asked, so it is not counted
    assert root.one("p", cls="fact").text() == f"{len(checks) - 1} checks \u00b7 {len(flagged)} rows flagged in the sample"
    assert "trial balance" in what["Totals that don't add up"]
    # one link, to the Totals row of the trial balance (the account on the wrong side, row 3, is no total)
    links = {name: cell.all("a", cls="to-row") for name, cell in checks.items()}
    assert {name for name, a in links.items() if a} == {"Totals that don't add up"}
    (a,) = links["Totals that don't add up"]
    n = int(a.attrs["href"].removeprefix("index.html#r"))
    assert a.text() == f"Row {n}" and n == 17 and TOTALS in flagged[n]["reason"] and home.one("tr", id=f"r{n}").one("th").text() == str(n)
    m = re.fullmatch(rf"Debit adds up to (\S+) but Credit adds up to (\S+) \(off by \S+\): {TOTALS}", flagged[n]["reason"])
    assert checks["Totals that don't add up"].text().removeprefix(a.text()) == f"Debit {m[1]}, Credit {m[2]}"
    for name, cell in checks.items():
        if name != "Totals that don't add up":
            assert cell.one("span", cls="nil").text().startswith(("None in this sample", "Not run on this sample")), name
    # the three checks the sample no longer shows keep their example, said as another sheet's and held to the engine's
    # answer on the sales sheet the home page used to show
    sales_out = scan(orders(), ["OrderDate", "Region", "Units", "UnitCost", "Total"])
    sold = {i + 2: r for i, r in enumerate(sales_out["rows"]) if r["severity"]}
    other = lambda name: checks[name].one("span", cls="other-sheet").text()
    assert other("Typing slips") == f"On another sheet: Units 7777, usual limit {js(sales_out['limits']['Units'][3])}" and f"Units weird limit is {js(sales_out['limits']['Units'][3])}; this is 7777" in sold[22]["reason"]
    assert "a figure far past its column's usual range" in what["Typing slips"], what["Typing slips"]
    assert other("Spelling") == 'On another sheet: "east " to "East"' and sold[31]["likely"] == {"Region": "East"}
    assert other("Dates") == "On another sheet: a jump in Total on 2026-01-09" and "Total jumped sharply near 2026-01-09" in plain_reason(sold[5]["reason"])
    # the sample has no people column: no fairness test runs and the pane shows no fairness line, so the example is the
    # engine's sentence on an illustrative people sheet, never "Region: even" (which read like this sample's result)
    assert body["fairness"] == {"protected": {}, "tests": []}
    people = [[f"P{i}", ["Female", "Male"][i % 2], 25 + i % 30, 40000 + (i * 7919) % 20000] for i in range(200)]
    for i in (5, 50, 90, 133, 170):
        people[i][3] = 999999
    f = APP.post("/scan", json={"columns": ["Name", "Gender", "Age", "Salary"], "rows": people, "strength": 5}).get_json()
    said = [t["text"] for t in f["fairness"]["tests"]]
    fair = checks["Fairness"].one("span", cls="other-sheet").one("span", cls="say").text()
    assert fair in said and fair.split(":")[0] not in COLUMNS, f"{fair} is not what the engine says: {said}"
    # the rest are general forms on another sheet, not claims about this one (a change here is a change to re-check by hand)
    assert [checks[k].one("span", cls="other-sheet").text() for k in ("Blanks and duplicates", "Numbers", "Ask AI, optional")] == [
        "On another sheet: #N/A, a repeated row", "On another sheet: Month 13, 99999", 'A request: "Use the usual spelling"']
    # AH-171: the Formulas example is the engine's own sentence for a Total typed over a column of =Qty*Price formulas
    # (the pane sends each cell's R1C1 formula, AH-152); the sample has no formulas, said so
    assert checks["Formulas"].one("span", cls="nil").text() == "None in this sample: it has no formulas"
    items = [[f"Item {i}", 10 * (2 + i % 7), 5 + i % 4, 10 * (2 + i % 7) * (5 + i % 4)] for i in range(40)]
    formulas = [[None, None, None, "=RC[-2]*RC[-1]"] for _ in items]
    formulas[31][3] = None  # typed over: 50 x 8 = 400 today, wrong the day Qty changes
    said = {i: r["reason"].split("; ") for i, r in enumerate(APP.post("/scan", json={"columns": ["Item", "Qty", "Price", "Total"], "rows": items, "strength": 5, "formulas": formulas}).get_json()["rows"]) if r["severity"]}
    eg = checks["Formulas"].one("span", cls="other-sheet").one("span", cls="say").text()
    assert list(said) == [31] and eg in said[31] and eg.startswith("Total 400 "), f"{eg} is not what the engine says: {said}"
    # ...and those other-sheet examples are the engine's too: a small sheet with each one planted gets each one flagged
    # for it (they were only words pinned here, AH-129)
    cols, small = ["OrderID", "Month", "Region", "Units", "Total"], []
    for k in range(60):
        u = 40 + (k * 7) % 23
        small.append([f"A{1000 + k}", 1 + k % 12, ["East", "West", "Central"][k % 3], u, round(u * 2.5 + (k * 13) % 7, 2)])
    small[9][3], small[20], small[30][1], small[40][4] = "#N/A", list(small[19]), 13, 99999
    said = {i + 2: r["reason"] for i, r in enumerate(APP.post("/scan", json={"columns": cols, "rows": small, "strength": 5}).get_json()["rows"]) if r["severity"]}
    for n, words in ((11, "Excel error #N/A in Units"), (22, "Duplicate of row 21"), (32, "Month 13 is outside what Month can be"), (42, "Total 99999 is all 9s")):
        assert words in said.get(n, ""), f"row {n}: {said.get(n)}"


def test_the_python_port_of_the_panes_words_matches_the_pane():
    """The words above are ported from frontend/; this runs the pane's own functions on the same answers (node)."""
    node = shutil.which("node")
    if not node:
        return  # CI's Python job has node; a PC without it still checks everything above against the port
    rows = sample()
    out = scan(rows)
    probe = [{"reason": "Flagged by 1 of 3: Debit jumped sharply near 2026-01-09 00:00:00", "severity": sev} for sev in ("High", "Medium", "Low")]
    script = """
      import { plainReason, fairnessNote } from "SCAN";
      import { recommendFix, wordsFor, UNCLEAR, SURE } from "FIX";
      let s = ""; process.stdin.on("data", (d) => (s += d)).on("end", () => {
        const { columns, rows, out, limits, fair, probe } = JSON.parse(s);
        const probed = probe.map((r) => wordsFor(recommendFix(columns, rows, 0, limits, r.reason, 0, 0, r.likely, null, r.maybe).explanation, r.severity));
        const each = out.map((r, i) => r.severity ? [i + 2, plainReason(r.reason), (({ explanation, changes }) => ({ explanation: wordsFor(explanation, r.severity), changes }))(recommendFix(columns, rows, i, limits, r.reason, 0, 0, r.likely, null, r.maybe))] : null).filter(Boolean);
        process.stdout.write(JSON.stringify({ each, probed, words: [UNCLEAR, SURE], fair: fairnessNote(fair) }));
      });
    """.replace("SCAN", (ROOT / "frontend/features/scan.js").as_uri()).replace("FIX", (ROOT / "frontend/features/fix.js").as_uri())
    got = json.loads(subprocess.run([node, "--input-type=module", "-e", script], input=json.dumps({
        "columns": COLUMNS, "rows": rows, "out": out["rows"], "limits": out["limits"], "fair": out["fairness"], "probe": probe}),
        # encoding: node always writes UTF-8, and text=True decoded it with the Windows code page, so the "x"
        # of "Units x UnitCost" came back as a replacement character and the two ports read as different
        capture_output=True, text=True, encoding="utf-8", check=True, timeout=60).stdout)
    assert got["words"] == [UNCLEAR, SURE]
    assert got["probed"] == [SURE, SURE, UNCLEAR]
    assert [n for n, _, _ in got["each"]] == [3, 17]
    for n, said, rec in got["each"]:
        r = out["rows"][n - 2]
        assert said == plain_reason(r["reason"]), n
        assert rec["explanation"] == words_for(what_to_check(r), r["severity"]) and rec["changes"] == [], n
    assert got["fair"] == ""  # no fairness line in the pane for this sheet


def test_the_home_pages_short_checks_name_the_samples_own_rows():
    """AH-159: the home page lists its checks a line each; where a line names a row of the sample ("In the sample: Row 17"),
    the engine flags that row for that check, and the link glides to it on the same page."""
    _, root = page()
    flagged = {i + 2: r for i, r in enumerate(scan(sample())["rows"]) if r["severity"]}
    section = root.one("section", id="checks")
    items = {li.one("h3").text(): li for li in section.one("ul", cls="check-list").all("li")}
    assert list(items) == ["Spelling", "Formulas", "Numbers", "Dates", "Blanks and duplicates", "Fairness"]
    for name, li in items.items():
        links = li.all("a", cls="to-row")
        if name != "Numbers":
            assert not links, name  # this sample has none of them: no row is named
            continue
        (a,) = links
        n = int(a.attrs["href"].removeprefix("#r"))
        assert a.text() == f"Row {n}" and a.attrs.get("data-glide") == "frame" and li.text().endswith(f"In the sample: Row {n}"), f"{name}: {li.text()}"
        assert n == 17 and TOTALS in flagged[n]["reason"], f"{name}: row {n} is flagged for {flagged[n]['reason']}"
        assert root.one("tr", id=f"r{n}").one("th").text() == str(n)
