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


RS1 = [["Date", "Description", "Debit", "Credit", "Balance"], ["2024-04-01", "Balance b/d", "", "", 4200], ["2024-04-02", "Receipt 0", 85, "", 4665],
       ["2024-04-03", "Receipt 1", 465, "", 4750], ["2024-04-04", "Receipt 2", 210, "", 4960], ["2024-04-05", "Payment 3", "", 126, 4834],
       ["2024-04-06", "Payment 4", "", 426, 4408], ["2024-04-07", "Payment 5", "", 508, 3900], ["2024-04-08", "Payment 6", "", 290, 3610],
       ["2024-04-09", "Receipt 7", 85, "", 3695], ["2024-04-10", "Payment 8", "", 294, 3401], ["2024-04-11", "Receipt 9", 876, "", 4277]]


def test_two_neighbouring_amounts_typed_in_each_others_rows_under_right_balances_get_no_balance_card_but_both_readings():
    # AH-444: receipts 465 and 85 typed in each other's rows broke two steps as a Balance 4665 typed for 4285 would
    for grid in (RS1, [RS1[0]] + RS1[1:][::-1]):  # newest first too
        t, rows = scanned(grid)
        said = " ".join(r["reason"] for r in rows)
        assert "Debit 85 and 465 are typed in each other's rows" in said or "Debit 465 and 85 are typed in each other's rows" in said, said
        assert not any(r.get("likely") for r in rows)
        assert all(card(t, rows, k)["changes"] == [] for k, r in enumerate(rows) if r["severity"] in ("Medium", "High"))


def test_a_payment_and_a_receipt_typed_in_each_others_rows_are_named_too_and_a_lone_balance_typo_keeps_its_card():
    grid = [r[:] for r in RS1]
    grid[2][2], grid[3][2] = 465, 85  # the sheet as it should be, then:
    grid[4][2:4], grid[5][2:4] = grid[5][2:4], grid[4][2:4]  # Receipt 2 and Payment 3 trade their Debit and Credit cells
    _, rows = scanned(grid)
    assert "the amounts of this row and the row below are typed in each other's rows" in " ".join(r["reason"] for r in rows)
    assert not any(r.get("likely") for r in rows)
    grid = [r[:] for r in RS1]
    grid[2][2], grid[3][2] = 465, 85
    grid[5][4] += 100  # Balance 4934 typed for 4834: no two rows' amounts exchanged explain it
    t, rows = scanned(grid)
    assert rows[4]["likely"] == {"Balance": 4834} and [c["new"] for c in card(t, rows, 4)["changes"]] == ["4834"]
