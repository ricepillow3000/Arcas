"""AH-365: two digits swapped (12.00 typed 21.00, 4,520 typed 4,250) are a slip the row's own arithmetic proves where one
swap of one cell closes the gap: a running balance that carries on from the right value, a typed total over the lines
above it, a Due that is Amount - Paid. Where two cells or two swaps could close it, the row is flagged and nothing is
written. Synthetic sheets only."""
import json
import os
import subprocess

from anomaly_hunter.server import create_app

APP = create_app().test_client()
REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BRIDGE = os.path.join(REPO, "backend", "bench", "bridge.js")
HEAD = ["Date", "Account", "Description", "Debit", "Credit", "Balance"]


def node(jobs):
    out = subprocess.run(["node", BRIDGE, os.path.join(REPO, "frontend")], input=json.dumps(jobs), capture_output=True,
                         text=True, check=True)
    return json.loads(out.stdout)


def scanned(grid):
    t = node([{"op": "table", "grid": grid}])[0]
    post = lambda lim: APP.post("/scan", json={"columns": t["columns"], "rows": t["rows"], "limits": lim, "order_by": None}).get_json()
    t["limits"] = {k: list(v) for k, v in post(None)["suggested_limits"].items()}
    return t, post(t["limits"])["rows"]


def card(t, rows, i):
    job = {"op": "rec", "columns": t["columns"], "rows": t["rows"], "i": i, "limits": t["limits"], "reason": rows[i]["reason"],
           "startRow": t["startRow"], "startCol": t["startCol"], "extra": rows[i], "calc": t["calc"][i] if t.get("calc") else None}
    return node([job])[0]


def ledger(n=30, start=5000):
    grid, balance = [HEAD], start
    for k in range(n):
        debit, credit = (300 + 20 * k, 0) if k % 3 else (0, 150 + 10 * k)
        balance += (debit or 0) - (credit or 0)
        grid.append([f"2026-09-{k + 1:02d}", "Cash", f"Entry {k + 1}", debit, credit, balance])
    return grid


def listing(total_off=0, lines=None):
    grid = [["Date", "Category", "Amount"]] + [[f"2026-09-{k + 1:02d}", "Travel", round(40 + 3.7 * k, 2)] for k in range(18)]
    for row, v in (lines or {}).items():
        grid[row][2] = v
    grid.append(["Total", "", round(sum(r[2] for r in grid[1:]) + total_off, 2)])
    return grid


def invoices(slips, n=24, paid_rows=None):
    grid = [["Invoice No", "Amount", "Paid", "Balance Due"]]
    for k in range(n):
        a = round(1000 + 137.43 * k, 2)
        paid = (a, "", round(a / 2, 2))[k % 3]
        if paid_rows is not None and k + 1 not in paid_rows:
            paid = ""
        grid.append([f"INV-{4001 + k}", a, paid, round(a - (paid or 0), 2)])
    for row, amount in slips.items():
        grid[row][1] = amount
    return grid


def said(rows, i):
    return [x for x in rows[i]["reason"].split("; ") if "two digits swapped" in x or "close it" in x]


def test_a_debit_with_two_digits_swapped_in_a_running_balance_ledger_gets_the_swap_as_its_likely_fix():
    grid = ledger()
    true = grid[14][3]
    assert true == 560
    grid[14][3] = 650
    t, rows = scanned(grid)
    row = rows[13]
    assert row["severity"] == "Medium"
    assert "Debit 650 looks like 560 with two digits swapped" in row["reason"]
    assert row["likely"] == {"Debit": 560}
    assert [(c["cell"], c["new"]) for c in card(t, rows, 13)["changes"]] == [("D15", "560")]


def test_a_line_with_two_digits_swapped_in_a_list_with_a_typed_total_gets_the_swap_as_its_likely_fix():
    grid = listing()
    true = grid[8][2]
    assert true == 65.9
    grid[8][2] = 56.9
    t, rows = scanned(grid)
    row = rows[7]
    assert row["severity"] == "Medium"
    assert "Amount 56.9 looks like 65.9 with two digits swapped" in row["reason"]
    assert row["likely"] == {"Amount": 65.9}
    assert [(c["cell"], c["new"]) for c in card(t, rows, 7)["changes"]] == [("C9", "65.9")]


def test_a_gap_that_divides_by_nine_but_no_one_swap_explains_gets_no_fix():
    t, rows = scanned(listing(total_off=99))
    assert not any(r.get("likely") for r in rows)
    assert all("two digits swapped" not in r["reason"] for r in rows if r["reason"])
    assert any(r["severity"] in ("Medium", "High") for r in rows)


def test_a_balance_whose_break_one_swap_does_not_close_gets_no_fix():
    grid = ledger()
    grid[14][3] = 770
    _, rows = scanned(grid)
    assert rows[13]["severity"] in ("Medium", "High")
    assert not rows[13]["likely"]


def test_a_due_that_two_cells_could_each_be_swapped_to_close_is_flagged_and_gets_no_fix():
    grid = invoices({7: 1842.58})
    assert grid[7][2] == 1824.58 and grid[7][3] == 0.0
    t, rows = scanned(grid)
    row = rows[6]
    assert row["severity"] == "Medium"
    assert "Amount" in row["cells"] and "Paid" in row["cells"]
    assert not row["likely"]
    assert card(t, rows, 6)["changes"] == []


def test_a_due_that_only_one_cell_could_be_swapped_to_close_gets_the_swap_as_its_likely_fix():
    grid = invoices({9: 2909.44})
    t, rows = scanned(grid)
    assert rows[8]["severity"] == "Medium"
    assert rows[8]["likely"] == {"Amount": 2099.44}
    assert [(c["cell"], c["new"]) for c in card(t, rows, 8)["changes"]] == [("B10", "2099.44")]


def swap_first_two(v):
    t = f"{v:.2f}"
    return float(t[1] + t[0] + t[2:])


def short_list(lines, total):
    grid = [["Date", "Category", "Amount"]] + [[f"2026-09-{k + 1:02d}", "Travel", v] for k, v in enumerate(lines)]
    grid.append(["Total", "", round(total, 2)])
    return grid


def test_a_swap_that_puts_a_zero_first_is_not_two_digits_swapped():
    lines = [10.5, 77.7, 55.5, 33.3, 66.6, 44.4]
    t, rows = scanned(short_list(lines, sum(lines) - 9))
    assert not any(r.get("likely") for r in rows)
    assert all("looks like" not in r["reason"] for r in rows)
    lines = [12.5, 77.7, 55.5, 33.3, 66.6, 44.4]
    t, rows = scanned(short_list(lines, sum(lines) + 9))
    assert rows[0]["likely"] == {"Amount": 21.5}


def test_a_gap_a_cent_wider_than_the_swap_closes_gets_no_fix():
    typed, true = [56.9, 77.7, 55.5, 33.3, 22.2, 44.4], [65.9, 77.7, 55.5, 33.3, 22.2, 44.4]
    t, rows = scanned(short_list(typed, sum(true)))
    assert rows[0]["likely"] == {"Amount": 65.9}
    t, rows = scanned(short_list(typed, sum(true) + 0.01))
    assert not any(r.get("likely") for r in rows)


def test_a_typed_total_that_is_itself_the_swapped_number_gets_no_fix_for_any_line():
    grid = listing()
    grid[-1][2] = swap_first_two(grid[-1][2])
    t, rows = scanned(grid)
    assert not any(r.get("likely") for r in rows)
    assert any(r["severity"] in ("Medium", "High") for r in rows)


def test_two_lines_that_could_each_be_swapped_to_close_a_total_get_no_fix():
    grid = listing(lines={3: 12.3})
    true = grid[8][2]
    assert true == 65.9
    grid[8][2] = 56.9
    t, rows = scanned(grid)
    assert not any(r.get("likely") for r in rows)


def test_a_balance_the_row_below_carries_on_from_is_never_the_swapped_cell():
    grid = ledger(start=4690)
    assert grid[13][5] == 7000 and grid[14][3] == 560 and grid[14][5] == 7560
    grid[14][3] = 650
    _, rows = scanned(grid)
    assert rows[13]["likely"] == {"Debit": 560}


def test_a_balance_the_row_above_carries_on_to_is_never_the_swapped_cell():
    grid = ledger(start=5340)
    assert grid[13][5] == 7650 and grid[14][3] == 560
    grid[14][3] = 650
    _, rows = scanned(grid)
    assert rows[13]["likely"] == {"Debit": 560}


# AH-414 fix round 2: a balance no row below (or above) carries on from could be the slip as well as any part of its row,
# so a swap there proves nothing: flagged, no fix
def test_a_balance_swapped_on_the_last_row_is_flagged_with_no_fix_since_its_amount_could_be_the_slip():
    grid = ledger()
    true = grid[-1][5]
    grid[-1][5] = swap_first_two(true) if swap_first_two(true) != true else true
    t, rows = scanned(grid)
    assert rows[-1]["severity"] == "Medium" and not rows[-1].get("likely")


def test_the_opening_balance_swapped_is_flagged_with_no_fix_since_the_next_amount_could_be_the_slip():
    grid = ledger()
    assert grid[1][5] == 4850
    grid[1][5] = 4580
    t, rows = scanned(grid)
    assert not any(r.get("likely") for r in rows[:2])


def test_a_last_balance_typed_wrong_by_a_gap_a_swap_of_its_debit_would_close_gets_no_card_for_the_right_debit():
    grid = ledger()
    grid[-1][3], grid[-1][4] = 250, 0
    grid[-1][5] = grid[-2][5] + 250 + 270  # Debit 250 right, Balance typed 270 over: 520 would close it
    t, rows = scanned(grid)
    assert rows[-1]["severity"] == "Medium" and not rows[-1].get("likely")
    assert direct(grid) == {} and carried_fixes(grid) == {}


def test_two_swapped_amounts_in_24_invoices_are_both_found_and_three_are_not():
    two = invoices({9: 2909.44, 12: 2151.73})
    _, rows = scanned(two)
    assert rows[8]["likely"] == {"Amount": 2099.44} and rows[11]["likely"] == {"Amount": 2511.73}
    three = invoices({9: 2909.44, 12: 2151.73, 15: 4292.02})
    _, rows = scanned(three)
    assert not any(r.get("likely") for r in rows)


def test_a_due_that_is_amount_minus_paid_is_read_from_10_rows_and_not_from_9():
    _, rows = scanned(invoices({9: 2909.44}, n=10))
    assert rows[8]["likely"] == {"Amount": 2099.44}
    _, rows = scanned(invoices({9: 2909.44}, n=9))
    assert not any(r.get("likely") for r in rows)


def test_a_paid_column_filled_on_3_rows_is_a_part_of_the_rule_and_on_2_is_not():
    _, rows = scanned(invoices({9: 2909.44}, paid_rows={3, 6, 9, 12}))
    assert rows[8]["likely"] == {"Amount": 2099.44}
    _, rows = scanned(invoices({9: 2909.44}, paid_rows={3, 6, 9}))
    assert not any(r.get("likely") for r in rows)


def test_a_row_the_sum_check_already_says_is_not_said_again_as_a_swap():
    grid = [["Order", "Net", "VAT", "Gross"]]
    for k in range(100):
        net = round(100 + 7.3 * k, 2)
        grid.append([f"O-{k}", net, round(net * 0.2, 2), round(net * 1.2, 2)])
    grid[40][3] = swap_first_two(grid[40][3])
    _, rows = scanned(grid)
    assert "does not add up" in rows[39]["reason"]
    assert "looks like" not in rows[39]["reason"]


def test_two_columns_that_hold_the_same_rule_say_a_swapped_row_once():
    grid = invoices({9: 2909.44})
    grid[0].append("Balance Due copy")
    for row in grid[1:]:
        row.append(row[3])
    _, rows = scanned(grid)
    assert rows[8]["reason"].count("looks like") == 1


def head_slips(n):
    slips = {}
    for row in range(3, 70, 3):
        true = round(1000 + 137.43 * (row - 1), 2)
        if swap_first_two(true) != true:
            slips[row] = swap_first_two(true)
        if len(slips) == n:
            return slips


def test_a_rule_that_holds_on_80_percent_of_the_first_64_rows_is_read_and_on_less_is_not():
    _, rows = scanned(invoices(head_slips(12), n=400, paid_rows=set(range(3, 70, 3))))
    assert sum(bool(r.get("likely")) for r in rows) >= 10
    _, rows = scanned(invoices(head_slips(13), n=400, paid_rows=set(range(3, 70, 3))))
    assert not any(r.get("likely") for r in rows)


def test_a_break_that_a_debit_and_the_last_balance_could_each_be_swapped_to_close_gets_no_fix():
    grid = ledger(start=5000 + 7880 - ledger()[-1][5])
    assert grid[-1][5] == 7880 and grid[-1][3] == 880
    grid[-1][3] = 808
    _, rows = scanned(grid)
    assert rows[-1]["severity"] in ("Medium", "High")
    assert not rows[-1]["likely"]


def test_the_pane_writes_nothing_for_a_likely_value_the_engine_does_not_say_is_two_digits_swapped():
    t, rows = scanned(ledger())
    rows[13] = {**rows[13], "likely": {"Debit": 1}, "reason": "Debit 560 is not 1"}
    assert card(t, rows, 13)["changes"] == []


def test_a_due_read_where_the_total_row_holds_formulas_is_still_checked():
    grid = invoices({9: 2909.44})
    fm = [[None] * 4 for _ in grid]
    n = len(grid) - 1
    grid.append(["Total", round(sum(r[1] for r in grid[1:]), 2), round(sum(r[2] or 0 for r in grid[1:]), 2), round(sum(r[3] for r in grid[1:]), 2)])
    fm.append([None] + [f"=SUM(R[-{n}]C:R[-1]C)"] * 3)
    t = node([{"op": "table", "grid": grid, "formulas": fm}])[0]
    body = {"columns": t["columns"], "rows": t["rows"], "formulas": t["calc"], "limits": None, "order_by": None}
    lim = {k: list(v) for k, v in APP.post("/scan", json=body).get_json()["suggested_limits"].items()}
    rows = APP.post("/scan", json={**body, "limits": lim}).get_json()["rows"]
    assert rows[8]["likely"] == {"Amount": 2099.44}


def test_a_column_with_a_formula_on_a_data_row_is_no_part_of_the_rule():
    grid = invoices({9: 2909.44})
    fm = [[None] * 4 for _ in grid]
    for r in range(1, len(grid)):
        fm[r][3] = "=RC[-2]-RC[-1]"
    t = node([{"op": "table", "grid": grid, "formulas": fm}])[0]
    body = {"columns": t["columns"], "rows": t["rows"], "formulas": t["calc"], "limits": None, "order_by": None}
    lim = {k: list(v) for k, v in APP.post("/scan", json=body).get_json()["suggested_limits"].items()}
    rows = APP.post("/scan", json={**body, "limits": lim}).get_json()["rows"]
    assert not any(r.get("likely") for r in rows)


def direct(grid, computed=None):
    import numpy as np
    import pandas as pd
    from anomaly_hunter.engine.pipeline import running_drift
    df = pd.DataFrame(grid[1:], columns=grid[0])
    df["Date"] = pd.to_datetime(df["Date"])
    types = {c: "number" if c in ("Debit", "Credit", "Balance") else "text" for c in grid[0]}
    types["Date"] = "date"
    fixes = [{} for _ in range(len(df))]
    running_drift(df, types, None, computed, fixes)
    return {i: f for i, f in enumerate(fixes) if f}


def test_the_running_balance_check_alone_names_the_one_cell_a_swap_puts_right():
    grid = ledger()
    grid[14][3] = 650
    assert direct(grid) == {13: {"Debit": 560}}
    grid = ledger(start=4690)
    grid[14][3] = 650
    assert direct(grid) == {13: {"Debit": 560}}
    grid = ledger(start=5340)
    grid[14][3] = 650
    assert direct(grid) == {13: {"Debit": 560}}
    grid = ledger()
    true = grid[-1][5]
    grid[-1][5] = swap_first_two(true)
    assert direct(grid) == {}  # the last balance, and the opening one, could be the slip as well (AH-414 fix round 2)
    grid = ledger()
    grid[1][5] = 4580
    assert direct(grid) == {}


def test_the_running_balance_check_alone_writes_nothing_for_a_break_two_cells_could_close_a_formula_or_a_pair_of_breaks():
    import numpy as np
    grid = ledger(start=5000 + 7880 - ledger()[-1][5])
    grid[-1][3] = 808
    assert direct(grid) == {}
    grid = ledger()
    grid[14][3] = 650
    assert direct(grid, {"Debit": np.ones(30, bool)}) == {}
    grid = ledger()
    grid[14][5] = 7780
    assert direct(grid) == {}


def typed_total_swaps(grid, formula_at=None):
    import numpy as np
    import pandas as pd
    from anomaly_hunter.engine.pipeline import typed_totals
    df = pd.DataFrame(grid[1:], columns=grid[0])
    df["Amount"] = df["Amount"].astype(float)
    df.attrs["total_rows"] = {len(df) - 1}
    skip = np.zeros(len(df), bool)
    skip[-1] = True
    cells = [[None] * 3 for _ in range(len(df))]
    if formula_at is not None:
        cells[formula_at][2] = "=R[-1]C+1"
    swaps = ([[] for _ in range(len(df))], [{} for _ in range(len(df))])
    typed_totals(df, {"Date": "date", "Category": "text", "Amount": "number"}, skip, cells, swaps)
    return {i: f for i, f in enumerate(swaps[1]) if f}


def test_a_line_a_formula_wrote_is_never_the_swapped_cell_of_a_typed_total():
    grid = listing()
    grid[8][2] = 56.9
    assert typed_total_swaps(grid) == {7: {"Amount": 65.9}}
    assert typed_total_swaps(grid, formula_at=7) == {}


def carried_fixes(grid):
    import numpy as np
    import pandas as pd
    from anomaly_hunter.engine.pipeline import carried
    df = pd.DataFrame(grid[1:], columns=grid[0])
    df["Date"] = pd.to_datetime(df["Date"])
    types = {c: "number" if c in ("Debit", "Credit", "Balance") else "text" for c in grid[0]}
    types["Date"] = "date"
    fix = carried(df, types, np.zeros(len(df), bool), {})[1]
    return {i: f for i, f in enumerate(fix) if f}


def test_the_carry_check_alone_names_the_one_cell_a_swap_puts_right():
    grid = ledger()
    grid[14][3] = 650
    assert carried_fixes(grid) == {13: {"Debit": 560}}
    grid = ledger(start=4690)
    grid[14][3] = 650
    assert carried_fixes(grid) == {13: {"Debit": 560}}
    grid = ledger(start=5340)
    grid[14][3] = 650
    assert carried_fixes(grid) == {13: {"Debit": 560}}
    grid = ledger()
    true = grid[-1][5]
    grid[-1][5] = swap_first_two(true)
    assert carried_fixes(grid) == {}  # the last balance, and the opening one, could be the slip as well (AH-414 fix round 2)
    grid = ledger()
    grid[1][5] = 4580
    assert carried_fixes(grid) == {}
    grid = ledger(start=5000 + 7880 - ledger()[-1][5])
    grid[-1][3] = 808
    assert carried_fixes(grid) == {}


def test_on_hundreds_of_millions_a_gap_a_cent_wider_than_the_swap_closes_gets_no_fix():
    rest = [700000000.7, 550000000.5, 330000000.3, 660000000.6, 440000000.4]
    typed, true = [214567890.1] + rest, [124567890.1] + rest
    t, rows = scanned(short_list(typed, sum(true)))
    assert rows[0]["likely"] == {"Amount": 124567890.1}
    t, rows = scanned(short_list(typed, sum(true) + 0.01))
    assert not any(r.get("likely") for r in rows)


def test_a_total_typed_over_a_sum_is_not_a_swapped_salary_where_the_sum_check_already_says_it():
    grid = [["Employee", "Salary", "Bonus", "Total"]]
    for k in range(60):
        salary, bonus = 40000 + 500 * k, 1000 + 20 * k
        grid.append([f"E-{k}", salary, bonus, salary + bonus])
    grid[41][1:] = [78500, 9420, 96920]
    _, rows = scanned(grid)
    assert "does not add up" in rows[40]["reason"]
    assert "Salary" not in (rows[40].get("likely") or {})


def test_a_paid_with_a_minus_sign_that_the_amount_rule_holds_without_gets_its_own_sign_back_and_is_never_swapped_with_another_column():
    # AH-389: Amount = Paid + Balance Due also holds with Amount and Balance Due in each other's column, and that card
    # wrote 448.5 over the Amount of a 897 invoice: the one-cell slip (a minus sign) is what the row says
    grid = invoices({})
    paid = grid[3][2]
    assert paid == 637.43 and grid[3][3] == 637.43
    grid[3][2] = -paid
    t, rows = scanned(grid)
    row = rows[2]
    assert row["severity"] == "Medium" and row["cells"] == ["Paid"]
    assert "Paid -637.43 has a minus sign: Amount = Paid + Balance Due on" in row["reason"]
    assert row["likely"] == {"Paid": paid}
    assert [c["new"] for c in card(t, rows, 2)["changes"]] == [str(paid)]


def test_a_negative_paid_that_the_rule_does_not_hold_without_gets_no_minus_sign_reason():
    grid = invoices({})
    grid[3][2] = -100.0
    _, rows = scanned(grid)
    assert "has a minus sign" not in rows[2]["reason"]


def blank_sided(n=30, start=5000):
    grid, balance = [HEAD], start
    for k in range(n):
        debit, credit = (300 + 20 * k, "") if k % 3 else ("", 150 + 10 * k)
        balance += (debit or 0) - (credit or 0)
        grid.append([f"2026-09-{k + 1:02d}", "Cash", f"Entry {k + 1}", debit, credit, balance])
    return grid


def test_a_credit_typed_with_a_minus_sign_that_its_balance_carries_on_without_gets_the_amount_without_the_sign_as_its_likely_fix():
    grid = ledger()
    assert grid[10][4] == 240
    grid[10][4] = -240
    t, rows = scanned(grid)
    row = rows[9]
    assert row["severity"] == "Medium"
    assert "Credit -240 has a minus sign: " in row["reason"]
    assert row["likely"] == {"Credit": 240}
    assert [(c["cell"], c["new"]) for c in card(t, rows, 9)["changes"]] == [("E11", "240")]


def test_a_credit_column_that_has_other_negative_amounts_gets_no_minus_sign_fix():
    grid, balance = [HEAD], 5000
    for k in range(30):
        debit, credit = (300 + 20 * k, 0) if k % 3 else (0, 150 + 10 * k)
        if k == 3:
            credit = -credit
        typed = credit
        if k == 9:
            typed = -credit
        balance += debit - credit
        grid.append([f"2026-09-{k + 1:02d}", "Cash", f"Entry {k + 1}", debit, typed, balance])
    _, rows = scanned(grid)
    assert not any(r.get("likely") for r in rows)


def test_a_balance_typed_20_too_high_among_blank_sided_lines_is_the_slip_when_the_row_below_carries_on_from_the_right_value():
    grid = blank_sided()
    true = grid[13][5]
    grid[13][5] = true + 20
    t, rows = scanned(grid)
    row = rows[12]
    assert row["severity"] == "Medium"
    assert row["likely"] == {"Balance": true}
    assert [(c["cell"], c["new"]) for c in card(t, rows, 12)["changes"]] == [("F14", str(true))]
    assert not rows[13]["reason"]


def test_a_typed_total_that_is_the_sum_of_all_but_the_last_rows_gets_the_full_sum_as_its_likely_fix():
    grid = listing()
    grid[-1][2] = round(sum(r[2] for r in grid[1:-3]), 2)
    full = round(sum(r[2] for r in grid[1:-1]), 2)
    t, rows = scanned(grid)
    row = rows[-1]
    assert row["severity"] == "Medium"
    assert row["likely"] == {"Amount": full}
    assert [c["new"] for c in card(t, rows, len(rows) - 1)["changes"]] == [str(full)]


def test_a_typed_total_off_by_an_amount_no_trailing_rows_explain_gets_no_fix():
    t, rows = scanned(listing(total_off=77.7))
    assert not any(r.get("likely") for r in rows)


def test_a_typed_total_that_stops_short_of_one_row_only_gets_no_fix():
    grid = listing()
    grid[-1][2] = round(sum(r[2] for r in grid[1:-2]), 2)
    _, rows = scanned(grid)
    assert not any(r.get("likely") for r in rows)


def test_a_unit_of_rounding_in_a_blank_sided_ledger_of_whole_numbers_is_no_slip():
    grid = blank_sided()
    for r in grid[14:]:
        r[5] += 1
    _, rows = scanned(grid)
    assert not any(r["reason"] and "Balance" in r["reason"] for r in rows)


def test_a_cent_of_drift_in_a_blank_sided_ledger_kept_in_cents_is_still_flagged():
    grid, balance = [HEAD], 5000.1
    for k in range(30):
        debit, credit = (round(300.1 + 20.2 * k, 2), "") if k % 3 else ("", round(150.3 + 10.7 * k, 2))
        balance = round(balance + (debit or 0) - (credit or 0), 2)
        grid.append([f"2026-09-{k + 1:02d}", "Cash", f"Entry {k + 1}", debit, credit, round(balance + (0.01 if k == 12 else 0), 2)])
    _, rows = scanned(grid)
    assert "Balance" in rows[12]["reason"] and rows[12]["severity"] == "Medium"


def test_a_typed_total_a_nickel_off_the_sum_of_all_but_the_last_rows_gets_no_fix():
    grid = listing()
    grid[-1][2] = round(sum(r[2] for r in grid[1:-3]) + 0.05, 2)
    _, rows = scanned(grid)
    assert not any(r.get("likely") for r in rows)


def test_a_balance_break_that_un_signing_a_credit_and_swapping_the_digits_of_a_debit_both_close_gets_no_fix():
    grid, balance = [HEAD], 5000
    for k in range(30):
        debit, credit = (300 + 20 * k, 0) if k % 3 else (0, 150 + 10 * k)
        if k == 10:
            debit, credit = 91, 36
        balance += debit - credit
        grid.append([f"2026-09-{k + 1:02d}", "Cash", f"Entry {k + 1}", debit, -credit if k == 10 else credit, balance])
    t, rows = scanned(grid)
    assert rows[10]["severity"] == "Medium"
    assert not rows[10].get("likely") and card(t, rows, 10)["changes"] == []


def test_the_second_rows_amount_swapped_gets_no_fix_since_the_opening_balance_above_it_could_be_the_slip():
    grid = ledger()
    assert grid[2][3] == 320
    grid[2][3] = 230
    assert direct(grid) == {} and carried_fixes(grid) == {}


def test_a_break_that_a_rows_debit_and_its_credit_could_each_be_swapped_to_close_gets_no_fix():
    grid = ledger()
    assert grid[14][3] == 560 and grid[14][4] == 0
    for r in range(14, len(grid)):
        grid[r][5] -= 120
    grid[14][3], grid[14][4] = 650, 120  # 650 for 560 or 120 for 210: each swap closes the gap of 90
    assert direct(grid) == {} and carried_fixes(grid) == {}

