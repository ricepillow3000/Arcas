"""AH-360: like test_complex_bench.py and the industry bench (bench/score.py), but for accountants' ledgers: the real pane
code (node bridge.js: tableFromGrid, recommendFix) and the engine run on synthetic ledgers (bench/ledgers.py) whose
planted mistakes are never shown to the engine. Scores how many are found, how many get the right fix, and how many wrong
fixes and false alarms there are, with one test per bar."""
import collections
import json
import os
import re
import subprocess
import sys
import time

import pytest
from anomaly_hunter.server import create_app

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BENCH = os.path.join(REPO, "backend", "bench")
sys.path.insert(0, BENCH)
import ledgers

BRIDGE = os.path.join(BENCH, "bridge.js")
APP = create_app().test_client()
NO_VALUE = ("duplicate_entry", "missing_double_underline")


def node(jobs):
    out = subprocess.run(["node", BRIDGE, os.path.join(REPO, "frontend")], input=json.dumps(jobs), capture_output=True,
                         text=True, check=True)
    return json.loads(out.stdout)


def flag(row):
    return row["severity"] not in (None, "Noted")


def close(a, b):
    try:
        a, b = float(a), float(b)
    except (TypeError, ValueError):
        return a is not None and b is not None and str(a).strip() == str(b).strip()
    return abs(a - b) <= max(1e-9, 0.01 * abs(b))


def blank(v):
    return v is None or str(v).strip() == ""


def scan(t, limits, borders):
    body = {"columns": t["columns"], "rows": t["rows"], "limits": limits, "order_by": None, "borders": borders}
    if t.get("calc") and any(c for r in t["calc"] for c in r):
        body["formulas"] = t["calc"]
    r = APP.post("/scan", json=body).get_json()
    assert "error" not in r, r
    return r


def cell_at(t, cell):
    letters, number = re.match(r"([A-Z]+)(\d+)", cell).groups()
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    k = n - 1 - t["startCol"]
    return int(number) - 1, str(t["columns"][k]) if 0 <= k < len(t["columns"]) else None


def index(cell):
    """The sheet column a cell address names, counted from 0 (A is 0)."""
    n = 0
    for ch in re.match(r"[A-Z]+", cell).group():
        n = n * 26 + ord(ch) - 64
    return n - 1


def grade(d, t, res, recs):
    planted = {p["row"]: p for p in d["planted"]}
    rows = res["rows"]
    grid_rows = [t["startRow"] + 1 + k for k in range(len(t["rows"]))]
    changes = collections.defaultdict(list)
    for g, rec in zip(recs["rows"], recs["recs"]):
        for ch in rec["changes"]:
            r, col = cell_at(t, ch["cell"])
            changes[r].append((col, ch["new"], index(ch["cell"])))
    out = {"found": {}, "fixed": {}, "wrong": [], "fa": [], "fa_unplanted": [], "wrote": {}}
    for g, p in planted.items():
        seen = g in grid_rows and flag(rows[grid_rows.index(g)])
        out["found"][g] = seen
        mine = changes.get(g, []) if seen else []
        at = lambda c, i: i == p["ci"] if p.get("ci") is not None else c == p["col"]
        if p["true"] is not None:
            out["fixed"][g] = any(at(c, i) and close(n, p["true"]) for c, n, i in mine)
        elif p["kind"] not in NO_VALUE and p["kind"] != "total_misses_rows":
            out["fixed"][g] = any(at(c, i) and blank(n) for c, n, i in mine)
        also = p.get("also", {})
        for c, n, i in mine:
            right = (p["true"] is not None and at(c, i) and close(n, p["true"])) or (c in also and blank(n) and blank(also[c])) or (c in also and not blank(also[c]) and close(n, also[c]))
            if not right:
                out["wrong"].append((g, p["kind"], c, n))
        out["wrote"][g] = [(c, n) for c, n, i in mine]
    clean = not d["planted"]
    for k, g in enumerate(grid_rows):
        if g in planted:
            continue
        if flag(rows[k]):
            for c, n, i in changes.get(g, []):
                out["wrong"].append((g, "clean row", c, n))
        if rows[k]["severity"] in ("Medium", "High"):
            if clean:
                out["fa"].append((g, rows[k]["reason"]))
            elif g not in d["totals"] and g not in d["dup_sources"]:
                out["fa_unplanted"].append((g, rows[k]["reason"]))
    return out


@pytest.fixture(scope="module")
def card():
    start = time.time()
    books = ledgers.make()
    for d in books:
        assert len({p["row"] for p in d["planted"]}) == len(d["planted"]), d["name"]
    tables = node([{"op": "table", "grid": d["grid"], "formulas": d.get("formulas")} for d in books])
    scanned = []
    for d, t in zip(books, tables):
        lim = scan(t, None, d.get("borders"))
        limits = {k: list(v) for k, v in lim["suggested_limits"].items()}
        scanned.append(scan(t, limits, d.get("borders")) | {"limits": limits})
    jobs, owners = [], []
    for n, (d, t, res) in enumerate(zip(books, tables, scanned)):
        t["gridRows"] = [t["startRow"] + 1 + k for k in range(len(t["rows"]))]
        for k, row in enumerate(res["rows"]):
            if flag(row):
                jobs.append({"op": "rec", "columns": t["columns"], "rows": t["rows"], "i": k, "limits": res["limits"],
                             "reason": row["reason"], "startRow": t["startRow"], "startCol": t["startCol"], "extra": row,
                             "calc": t["calc"][k] if t.get("calc") else None})
                owners.append((n, t["gridRows"][k]))
    recs = node(jobs) if jobs else []
    per = [{"rows": [], "recs": []} for _ in books]
    for (n, g), rec in zip(owners, recs):
        per[n]["rows"].append(g)
        per[n]["recs"].append(rec)
    graded = [grade(d, t, res, r) for d, t, res, r in zip(books, tables, scanned, per)]
    result = tally(books, graded)
    result["seconds"] = time.time() - start
    show(result)
    return result


def tally(books, graded):
    kinds = collections.defaultdict(lambda: collections.Counter())
    per, missed, wrong = [], [], []
    for d, g in zip(books, graded):
        c = collections.Counter()
        for p in d["planted"]:
            row = p["row"]
            for tab in (c, kinds[p["kind"]]):
                tab["planted"] += 1
                tab["found"] += g["found"][row]
                if row in g["fixed"]:
                    tab["fixable"] += 1
                    tab["fixed"] += g["fixed"][row]
                    if p.get("provable", True):
                        tab["fixable_p"] += 1
                        tab["fixed_p"] += g["fixed"][row]
            if not g["found"][row]:
                missed.append((d["name"], row, p["kind"]))
        for row, kind, col, new in g["wrong"]:
            c["wrong"] += 1
            kinds[kind]["wrong"] += 1
            wrong.append((d["name"], row, kind, f"{col}={new!r}"))
        c["fa"] += len(g["fa"])
        c["fa_unplanted"] += len(g["fa_unplanted"])
        per.append((d["name"], c))
    total = collections.Counter()
    for _, c in per:
        total.update(c)
    return {"per": per, "kinds": dict(kinds), "total": total, "missed": missed, "wrong": wrong,
            "fa": [(d["name"], *x) for d, g in zip(books, graded) for x in g["fa"]],
            "fa_unplanted": [(d["name"], *x) for d, g in zip(books, graded) for x in g["fa_unplanted"]],
            "found": 100 * total["found"] / max(1, total["planted"]), "fixed": 100 * total["fixed_p"] / max(1, total["fixable_p"]),
            "fixed_all": 100 * total["fixed"] / max(1, total["fixable"])}


def show(r):
    line = "{:26s} planted {:3d} found {:3d} fixed {:3d}/{:<3d} (all {:3d}/{:<3d}) wrong {:3d} clean-FA {:3d} other-FA {:3d}"
    print()
    for name, c in r["per"]:
        print(line.format(name, c["planted"], c["found"], c["fixed_p"], c["fixable_p"], c["fixed"], c["fixable"], c["wrong"], c["fa"], c["fa_unplanted"]))
    print("--- per kind")
    for kind, c in sorted(r["kinds"].items()):
        print(line.format(kind, c["planted"], c["found"], c["fixed_p"], c["fixable_p"], c["fixed"], c["fixable"], c["wrong"], 0, 0))
    print("MISSED:", *r["missed"], sep="\n  ")
    print("WRONG FIXES:", *r["wrong"], sep="\n  ")
    print("CLEAN-LEDGER FALSE ALARMS:", *r["fa"], sep="\n  ")
    print("OTHER-ROW FALSE ALARMS (broken ledgers):", *r["fa_unplanted"], sep="\n  ")
    print(f"SCORECARD found {r['found']:.0f}% fixed {r['fixed']:.0f}% of provable (all {r['fixed_all']:.0f}%) wrong {r['total']['wrong']} "
          f"clean-FA {r['total']['fa']}  ({r['seconds']:.1f}s)")


def test_the_ledgers_hold_enough_planted_mistakes_and_clean_ones():
    books = ledgers.make()
    assert 12 <= len(books) <= 16
    assert 25 <= sum(len(d["planted"]) for d in books) <= 35
    assert sum(not d["planted"] for d in books) >= 3
    assert {p["kind"] for d in books for p in d["planted"]} == {
        "debit_credit_swap", "number_as_text", "transposed_digits", "wrong_running_balance", "total_misses_rows",
        "duplicate_entry", "wrong_sign", "missing_double_underline"}


def test_at_least_90_percent_of_planted_ledger_mistakes_are_found(card):
    assert card["found"] >= 90, card["missed"]


def test_at_least_80_percent_of_planted_ledger_mistakes_get_the_right_fix(card):
    assert card["fixed"] >= 80


def test_no_fix_card_on_a_ledger_writes_a_wrong_value(card):
    assert card["total"]["wrong"] == 0, card["wrong"]


def test_clean_ledgers_raise_no_medium_or_high_false_alarm(card):
    assert card["total"]["fa"] == 0, card["fa"]
