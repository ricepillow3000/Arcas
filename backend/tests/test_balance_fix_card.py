"""AH-363: one Balance typed 100 too high in a ledger, with the row below carrying on from the right value, is proven
by two witnesses (the row above plus Debit minus Credit, and the row below), so the pane offers the fix card. A break the
row below does not agree with is a real movement nobody can prove: flagged, no fix. Synthetic sheets only."""
import json
import os
import subprocess

from anomaly_hunter.server import create_app

APP = create_app().test_client()
REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BRIDGE = os.path.join(REPO, "backend", "bench", "bridge.js")
HEAD = ["Date", "Account", "Description", "Debit", "Credit", "Balance"]
EXCEL_ROW = 23


def ledger(n=30, slip_at=EXCEL_ROW - 2, off=100, carry_on=True):
    grid, balance = [HEAD], 5000
    for k in range(n):
        debit, credit = (300 + 20 * k, 0) if k % 3 else (0, 150 + 10 * k)
        balance += (debit or 0) - (credit or 0)
        shown = balance + (off if k == slip_at else 0)
        if k == slip_at and not carry_on:
            balance += off
        grid.append([f"2026-09-{k + 1:02d}", "Cash", f"Entry {k + 1}", debit, credit, shown])
    return grid


def node(jobs):
    out = subprocess.run(["node", BRIDGE, os.path.join(REPO, "frontend")], input=json.dumps(jobs), capture_output=True,
                         text=True, check=True)
    return json.loads(out.stdout)


def scanned(grid):
    t = node([{"op": "table", "grid": grid}])[0]
    post = lambda lim: APP.post("/scan", json={"columns": t["columns"], "rows": t["rows"], "limits": lim, "order_by": None}).get_json()
    t["limits"] = {k: list(v) for k, v in post(None)["suggested_limits"].items()}
    return t, post(t["limits"])["rows"]


def card(t, rows, i, reason=None):
    job = {"op": "rec", "columns": t["columns"], "rows": t["rows"], "i": i, "limits": t["limits"], "reason": reason or rows[i]["reason"],
           "startRow": t["startRow"], "startCol": t["startCol"], "extra": rows[i], "calc": t["calc"][i] if t.get("calc") else None}
    return node([job])[0]


def test_a_balance_the_row_above_and_the_row_below_both_disprove_is_flagged_with_its_right_value_as_the_likely_fix():
    grid = ledger()
    true = grid[EXCEL_ROW - 1][5] - 100
    _, rows = scanned(grid)
    row = rows[EXCEL_ROW - 2]
    assert row["severity"] == "Medium"
    assert "does not follow the row above" in row["reason"]
    assert row["likely"] == {"Balance": true}


def test_the_pane_offers_the_change_on_that_balance_cell():
    grid = ledger()
    true = grid[EXCEL_ROW - 1][5] - 100
    t, rows = scanned(grid)
    changes = card(t, rows, EXCEL_ROW - 2)["changes"]
    assert [(c["cell"], c["new"]) for c in changes] == [(f"F{EXCEL_ROW}", str(true))]


def test_a_balance_that_breaks_where_the_row_below_does_not_agree_is_flagged_but_gets_no_fix():
    t, rows = scanned(ledger(carry_on=False))
    row = rows[EXCEL_ROW - 2]
    assert row["severity"] not in (None, "Noted")
    assert not row["likely"]
    assert card(t, rows, EXCEL_ROW - 2)["changes"] == []


def test_the_pane_writes_nothing_for_a_likely_value_when_the_row_below_does_not_agree():
    t, rows = scanned(ledger(carry_on=False))
    i = EXCEL_ROW - 2
    rows[i] = {**rows[i], "likely": {"Balance": 1}}
    said = "Balance 10200 does not follow the row above: Balance 9900 + Debit - Credit = 10000, where it does on 27 of 29 rows"
    assert card(t, rows, i, said)["changes"] == []
