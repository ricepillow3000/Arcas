"""AH-408: a schedule's own arithmetic, read from its numbers: a loan's Principal = Payment - Interest and Balance = the
row above's less this Principal, a sinking fund's Balance = the row above's + Payment + Interest, a roll-forward's
Ending = Beginning + Additions - Deductions with the next Beginning this Ending. A row that breaks one is flagged; a value
is offered only where one cell, changed to one value, closes every equation it sits in. Synthetic sheets only."""
import json
import os
import subprocess

import numpy as np
import pandas as pd
from anomaly_hunter.engine.schedules import check
from anomaly_hunter.server import create_app

APP = create_app().test_client()
REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BRIDGE = os.path.join(REPO, "backend", "bench", "bridge.js")
LOAN = ["Payment Number", "Payment", "Interest", "Principal", "Balance"]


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
           "startRow": t["startRow"], "startCol": t["startCol"], "extra": rows[i], "calc": None}
    return node([job])[0]


def checked(grid):
    return said(grid[0][1:], [[np.nan if x == "" else x for x in r[1:]] for r in grid[1:]])


def flagged(rows):
    return [i for i, r in enumerate(rows) if r["severity"] in ("Medium", "High")]


def loan(amount=12000.0, rate=0.01, n=12):
    pmt = round(amount * rate / (1 - (1 + rate) ** -n), 2)
    grid, bal = [LOAN, ["0 - Start", "", "", "", amount]], amount
    for k in range(1, n + 1):
        interest = round(bal * rate, 2)
        principal = round(pmt - interest, 2)
        bal = round(bal - principal, 2)
        grid.append([k, pmt, interest, principal, bal])
    return grid


def sinking(pmt=5000.0, rate=0.04, n=10):
    grid, bal = [["Period", "Deposit", "Interest Earned", "Fund Balance"]], 0.0
    for k in range(1, n + 1):
        interest = round(bal * rate, 2)
        bal = round(bal + pmt + interest, 2)
        grid.append([k, pmt, interest, bal])
    return grid


def rollforward():
    grid, begin = [["Quarter", "Beginning", "Additions", "Deductions", "Ending"]], 4000
    for k, (a, d) in enumerate([(700, 250), (820, 310), (640, 900), (910, 420), (560, 380), (730, 615), (480, 290)], 1):
        grid.append([f"Q{k}", begin, a, d, begin + a - d])
        begin += a - d
    return grid


def test_a_clean_loan_sinking_fund_and_roll_forward_raise_no_flag():
    for grid in (loan(), sinking(), rollforward()):
        assert flagged(scanned(grid)[1]) == []


def test_a_transposed_interest_is_proved_by_the_payment_and_principal_beside_it():
    grid = loan()
    assert grid[7][2] == 71.73
    grid[7][2] = 17.73
    assert checked(grid) == {6: (["Interest 17.73 should be 71.73: Payment 1066.19 minus Principal 994.46 is 71.73"], {"Interest": 71.73})}
    t, rows = scanned(grid)
    assert flagged(rows) == [6]
    assert [c["new"] for c in card(t, rows, 6)["changes"]] == ["71.73"]


def test_a_wrong_balance_is_named_on_its_own_row_only_with_the_balance_it_should_carry():
    grid = loan()
    true = grid[8][4]
    grid[8][4] = round(true + 396, 2)
    got = checked(grid)
    assert list(got) == [7] and got[7][1] == {"Balance": true}
    assert "the row above's Balance 6179.02 minus Principal 1004.4 is" in got[7][0][0]


def test_a_wrong_last_balance_is_still_proved_by_its_own_row():
    grid = loan()
    true = grid[-1][4]
    grid[-1][4] = 45.0
    assert checked(grid)[len(grid) - 2][1] == {"Balance": true}

def test_a_sinking_fund_interest_slip_is_proved_by_its_balance():
    grid = sinking()
    true = grid[5][2]
    grid[5][2] = round(true + 90, 2)
    assert checked(grid) == {4: ([f"Interest Earned {grid[5][2]} should be {true}: Fund Balance {grid[5][3]} minus the row above's Fund Balance {grid[4][3]} minus Deposit 5000 is {true}".replace(".0 ", " ")], {"Interest Earned": true})}


def test_a_roll_forward_ending_that_the_next_beginning_does_not_carry_is_written_back():
    grid = rollforward()
    true = grid[3][4]
    grid[3][4] = true + 555
    t, rows = scanned(grid)
    assert flagged(rows) == [2]
    assert [float(c["new"]) for c in card(t, rows, 2)["changes"]] == [true]


def test_where_two_cells_could_each_close_the_gap_the_row_is_flagged_and_nothing_is_written():
    grid = [["Payment", "Interest", "Principal", "Balance"]] + [[300 + 7 * k, 40 + 3 * k, 260 + 4 * k, 9000 - sum(260 + 4 * j for j in range(k + 1))] for k in range(8)]
    grid[4][0] = 999
    t, rows = scanned(grid)
    assert 3 in flagged(rows)
    assert card(t, rows, 3)["changes"] == []


def test_a_penny_of_rounding_is_no_slip_of_the_schedule():
    grid = loan()
    grid[5][3] = round(grid[5][3] + 0.01, 2)
    assert checked(grid) == {}


def test_a_last_payment_rounded_up_to_close_the_loan_is_no_slip():
    grid = [["Jahr", "Restschuld", "Zins", "Tilgung", "Annuitaet"], [1, 100000, 5000, 18097, 23097],
            [2, 81903, 4095, 19002, 23097], [3, 62901, 3145, 19952, 23097], [4, 42949, 2147, 20950, 23097],
            [5, 21999, 1100, 21999, 23099]]
    assert flagged(scanned(grid)[1]) == []
    assert checked(grid) == {}
    grid = loan()
    grid[-1][1], grid[-1][3], grid[-1][4] = round(grid[-1][1] + 0.03, 2), round(grid[-1][3] + 0.03, 2), round(grid[-1][4] - 0.03, 2)
    assert checked(grid) == {}


def said(columns, rows):
    """The schedule check alone: {row: (reasons, fixes)} where it says anything."""
    df = pd.DataFrame(rows, columns=columns, dtype=float)
    out, fixes = check(df, {c: "number" for c in columns}, np.zeros(len(df), bool))
    return {i: (o, fixes[i]) for i, o in enumerate(out) if o}


def chain(rows):
    """The rows with a running total of their first column after them: a chain, so the table is read as a schedule."""
    total = 0.0
    for r in rows:
        total += r[0]
        r.insert(len(r), total)
    return rows


def parts(n, gaps=(), off=7.0):
    """Rows of a, b, c, t with c = a - b, off by `off` on the rows in gaps, and t the running total of a."""
    return chain([[1000.0 + 37 * k, 100.0 + 11 * k, 900.0 + 26 * k + (off if k in gaps else 0)] for k in range(n)])


def test_an_equation_that_holds_on_four_in_five_of_its_rows_proves_two_slips_and_on_two_in_three_says_nothing():
    grid = loan()
    for row in (3, 9):
        grid[row][4] = round(grid[row][4] + 300, 2)
    assert sorted(checked(grid)) == [2, 8]
    grid = loan(n=24)
    for row in (3, 7, 11, 15, 19):
        grid[row][4] = round(grid[row][4] + 300, 2)
    assert checked(grid) == {}


def test_an_equation_broken_in_two_places_flags_neither_row_where_it_proves_no_cell():
    assert said(["a", "b", "c", "t"], parts(12, gaps=(5,)))
    assert said(["a", "b", "c", "t"], parts(12, gaps=(2, 8))) == {}


def test_four_rows_that_hold_are_enough_to_read_an_equation():
    assert list(said(["a", "b", "c", "t"], parts(5, gaps=(2,)))) == [2]


def test_an_equation_read_on_fewer_than_half_the_rows_says_nothing():
    rows = parts(5, gaps=(2,)) + [[2000.0 + k, 300.0 + 7 * k, np.nan, np.nan] for k in range(7)]
    assert said(["a", "b", "c", "t"], rows) == {}


def test_a_slip_of_five_cents_is_a_slip():
    grid = loan()
    true = grid[6][3]
    grid[6][3] = round(true + 0.05, 2)
    assert checked(grid)[5][1] == {"Principal": true}


def test_a_gap_that_is_exactly_another_cell_of_its_row_is_a_part_the_row_adds_not_a_slip():
    rows = [r + [50.0 + 13 * k] for k, r in enumerate(parts(10))]
    rows[4][2] -= rows[4][4]
    assert said(["a", "b", "c", "t", "d"], rows) == {}


def test_an_equation_that_holds_only_where_two_other_columns_are_zero_leaves_them_out():
    rows = [r + [0.0, 0.0] for r in parts(10)]
    rows[3][4], rows[3][5] = 44.0, 69.0
    rows[3][2] -= 113.0
    assert said(["a", "b", "c", "t", "d", "e"], rows) == {}


def test_an_equation_that_holds_only_on_rows_where_two_of_its_cells_are_zero_proves_nothing():
    rows = chain([[500.0 + 31 * k, 500.0 + 31 * k, 0.0, 0.0] for k in range(10)])
    rows[3][2], rows[3][3] = 43.0, 63.0
    assert said(["a", "b", "c", "d", "t"], rows) == {}


def test_a_last_balance_of_zero_still_witnesses_the_chain_of_a_short_loan():
    rows = [[np.nan, np.nan, np.nan, 1200.0]] + [[260.0 - 10 * k, 60.0 - 10 * k, 200.0, 1000.0 - 200 * k] for k in range(6)]
    rows[3][3] = 690.0
    got = said(["Payment", "Interest", "Principal", "Balance"], rows)
    assert list(got) == [3] and got[3][1] == {"Balance": 600.0}


def test_a_sinking_fund_balance_slip_is_written_back_not_the_interest_beside_it():
    grid = sinking()
    true = grid[6][3]
    grid[6][3] = round(true + 900, 2)
    t, rows = scanned(grid)
    assert flagged(rows) == [5]
    assert [(c["cell"][0], float(c["new"])) for c in card(t, rows, 5)["changes"]] == [("D", true)]


def test_a_steady_column_with_one_other_value_gets_no_value_from_the_schedule():
    rows = chain([[120.0 + 17 * k, 500.0, 3000.0 - 41 * k] for k in range(10)])
    rows[4][1] = 550.0
    assert said(["a", "b", "c", "t"], rows) == {}


def test_a_row_copied_twice_is_a_copy_not_a_step():
    grid = loan()
    grid.insert(7, list(grid[6]))
    assert checked(grid) == {}
    grid = sinking()
    grid.insert(5, list(grid[4]))
    assert checked(grid) == {}


def test_a_schedule_of_200_rows_is_read_and_one_of_201_is_left_to_the_other_checks():
    for n, read in ((199, True), (200, False)):
        grid = loan(amount=200000.0, rate=0.004, n=n)
        grid[50][2] = round(grid[50][2] + 9, 2)
        assert bool(checked(grid)) == read


def test_a_roll_forward_rounded_to_thousands_is_off_by_a_step_honestly_and_by_three_it_is_not():
    rows = [[1000.0 * x for x in r[1:]] for r in rollforward()[1:]]
    rows[4][3] += 1000
    assert said(["Beginning", "Additions", "Deductions", "Ending"], rows) == {}
    rows[4][3] += 2000
    assert list(said(["Beginning", "Additions", "Deductions", "Ending"], rows)) == [4]


def test_a_cell_another_check_already_names_is_not_said_again_by_the_schedule():
    grid = loan()
    grid[8][4] = round(grid[8][4] + 396, 2)
    t, rows = scanned(grid)
    assert flagged(rows) == [7]
    assert "schedule" not in {k for k, _ in rows[7]["kinds"]}


def test_a_break_the_row_above_could_have_made_is_not_said_of_the_row_below():
    rows, balance = [], 5000.0
    for k in range(30):
        debit, credit = (300.0 + 20 * k, np.nan) if k % 3 else (np.nan, 150.0 + 10 * k)
        balance += np.nan_to_num(debit) - np.nan_to_num(credit)
        rows.append([debit, credit, balance])
    rows[12][2] += 20
    assert 13 not in said(["Debit", "Credit", "Balance"], rows)


def test_a_roll_forward_beginning_that_is_not_the_last_ending_is_written_back_from_it():
    grid = rollforward()
    true = grid[4][1]
    grid[4][1] = true + 90
    assert checked(grid) == {3: ([f"Beginning {true + 90} should be {true}: Deductions 420 plus Ending 5190 minus Additions 910 is {true}"], {"Beginning": true})}


def test_two_cells_that_cancel_on_a_line_witness_nothing_for_an_equation_read_across_it():
    rows = []
    for k, (amount, kept) in enumerate(zip([700.0, 1400, 1500, 350, 900, 180, 350, 800, 120, 95], [1, -1, 1, 1, -1, 1, 1, -1, 1, -1])):
        rows += [[1.0, amount, 0.0, amount, -amount if k == 6 else amount], [2.0, 0.0, amount, -amount, kept * amount]]
    assert said(["Line", "Debit", "Credit", "Raw", "Signed"], rows) == {}


def test_rows_where_every_cell_of_an_equation_is_zero_witness_nothing():
    rows = chain([[500.0 + 31 * k, 90.0 + 7 * k, 0.0, 0.0, 0.0] for k in range(10)])
    rows[3][2:5] = [50.0, 20.0, 10.0]
    assert said(["a", "b", "c", "d", "e", "t"], rows) == {}


def test_a_plain_table_of_one_row_sums_is_left_to_the_relation_check_and_a_short_loan_with_a_chain_is_read():
    rows = [[1000.0 + 37 * k, 100.0 + 11 * k, 1100.0 + 48 * k] for k in range(8)]
    rows[3][2] += 7
    assert said(["Net", "VAT", "Gross"], rows) == {}
    grid = loan(n=5)
    true = grid[4][2]
    grid[4][2] = round(true + 9, 2)
    assert checked(grid)[3][1] == {"Interest": true}


def test_an_honest_last_payment_is_no_slip_of_a_payment_read_on_the_row_above():
    rows = [[np.nan, np.nan, np.nan, 864000.0], [131947.0, np.nan, np.nan, 732053.0], [131947.0, 51244.0, 80703.0, 651350.0],
            [131947.0, 45594.0, 86353.0, 564997.0], [131947.0, 39550.0, 92397.0, 472600.0], [131947.0, 33082.0, 98865.0, 373735.0],
            [131947.0, 26161.0, 105786.0, 267949.0], [131947.0, 18756.0, 113191.0, 154758.0], [131947.0, 10833.0, 121114.0, 33644.0],
            [35999.0, 2355.0, 33644.0, 0.0]]
    assert said(["Payment", "Interest", "Principal", "Balance"], rows) == {}


def test_a_year_that_repeats_down_a_cast_list_beside_a_zero_is_a_copy_not_a_step():
    start = [2006.0] * 5 + [2008.0] * 4 + [2000.0] + [2006.0] * 2
    shows = [0.0] * 5 + [2.0] + [0.0] * 3 + [1.0, 0.0, 0.0]
    score = [2.5, 3.5, 2.0, 3.0, 1.0, 5.25, 2.75, 1.0, 4.5, 1.0, 3.25, 2.0]
    assert said(["Show Start", "#Shows", "Score"], [list(r) for r in zip(start, shows, score)]) == {}


def test_a_column_within_the_rounding_on_every_row_is_no_term_so_a_plain_budget_is_left_to_the_relation_check():
    rows = [[50000.0 + 913 * k, 47000.0 + 977 * k, 0.0, round(0.11 + 0.07 * k, 2)] for k in range(12)]
    for r in rows:
        r[2] = r[0] - r[1]
    rows[6][1] *= 10
    assert said(["Budget", "Actual", "Variance", "% Complete"], rows) == {}


def test_a_term_a_cent_past_the_rounding_is_read_and_proves_a_slip():
    rows, bal = [], 0.0
    for k in range(10):
        bal = round(bal + 100.25 + 0.03, 2)
        rows.append([100.25, 0.03, bal])
    true = rows[5][2]
    rows[5][2] = round(true + 5, 2)
    got = said(["Deposit", "Interest", "Balance"], rows)
    assert list(got) == [5] and got[5][1] == {"Balance": true}


def test_rows_of_zeros_do_not_lift_three_honest_rows_to_an_equation():
    rows = chain([[500.0 + 31 * k, 90.0 + 7 * k, 0.0, 0.0, 0.0] for k in range(10)])
    for k in (1, 5, 8):
        rows[k][2:5] = [30.0 + k, 20.0, 10.0 + k]
    rows[3][2:5] = [55.0, 20.0, 10.0]
    assert said(["a", "b", "c", "d", "e", "t"], rows) == {}


# AH-423: a cell its own column's rule holds on as typed is no slip, so the schedule writes nothing into it
DEP = ["Year", "Beginning book value", "Rate", "Depreciation", "Accumulated depreciation", "Ending book value"]


def declining(slip=None, delta=0, cost=40000, rate=0.4, n=6, cut=None):
    grid, acc, bv = [DEP], 0, cost
    for k in range(1, n + 1):
        d = round(bv * rate)
        if k == cut:
            d += delta
        a = acc + d + (delta if k == slip else 0)
        grid.append([k, bv, rate, d, a, cost - a])
        acc, bv = a, cost - a
    return grid


def test_an_accumulated_typed_short_and_carried_is_flagged_but_its_rows_depreciation_that_rate_x_book_value_proves_gets_no_value():
    t, rows = scanned(declining(slip=3, delta=-1000))
    assert flagged(rows) == [2] and "Accumulated depreciation 30360 does not match" in rows[2]["reason"], rows[2]
    assert "should be" not in rows[2]["reason"] and not card(t, rows, 2)["changes"]


def test_a_depreciation_typed_wrong_that_breaks_rate_x_book_value_is_still_written_back():
    t, rows = scanned(declining(cut=3, delta=-1000))
    assert "Depreciation 5760" not in rows[2]["reason"]
    t, rows = scanned([r if k != 3 else [r[0], r[1], r[2], r[3] - 1000, r[4], r[5]] for k, r in enumerate(declining())])
    assert "Depreciation 4760 should be 5760" in rows[2]["reason"], rows[2]["reason"]


def sum_of_years(slip=None, delta=0, cost=50000):
    grid, acc = [["Year", "Cost", "Depreciation", "Accumulated", "Book value"]], 0
    for k, d in enumerate([11111, 9722, 8333, 6944, 5556, 4167, 2778, 1389], 1):
        a = acc + d + (delta if k == slip else 0)
        grid.append([2020 + k, cost, d, a, cost - a])
        acc = a
    return grid


def test_a_depreciation_on_its_columns_steady_step_or_rate_of_the_last_book_value_is_pinned_and_gets_no_value():
    t, rows = scanned(sum_of_years(4, -100))
    assert flagged(rows) == [3] and "should be" not in rows[3]["reason"] and not card(t, rows, 3)["changes"], rows[3]["reason"]
    grid, acc, bv = [["Year", "Cost", "Depreciation", "Accumulated", "Book value"]], 0, 50000
    for k in range(1, 9):
        d = round(bv * 0.4)
        a = acc + d + (-100 if k == 4 else 0)
        grid.append([2020 + k, 50000, d, a, 50000 - a])
        acc, bv = a, 50000 - a
    t, rows = scanned(grid)
    assert flagged(rows) == [3] and "should be" not in rows[3]["reason"] and not card(t, rows, 3)["changes"], rows[3]["reason"]


def test_a_value_of_the_wrong_sign_for_its_column_is_never_written():
    grid, acc, bv = [["Year", "Cost", "Depreciation", "Accumulated", "Book value"]], 0, 50000
    for k in range(1, 9):
        d = [5200, 7100, 6400, 4800, 6900, 5300, 4100, 3700][k - 1]
        a = acc + d + (-9000 if k == 8 else 0)
        grid.append([2020 + k, 50000, d, a, 50000 - a])
        acc = a
    t, rows = scanned(grid)
    assert flagged(rows) == [7] and "should be -" not in rows[7]["reason"] and not card(t, rows, 7)["changes"], rows[7]["reason"]


def units_of_production(acc_slip=None, delta=0, carried=True, cost=50000):
    grid, acc = [["Year", "Cost", "Depreciation", "Accumulated", "Book value"]], 0
    for k, d in enumerate([5200, 7100, 6400, 4800, 6900, 5300, 4100, 3700], 1):
        a = acc + d + (delta if k == acc_slip else 0)
        grid.append([2020 + k, cost, d, a, cost - a])
        acc = a if carried else acc + d
    return grid


def test_an_accumulated_mis_added_and_carried_down_where_depreciation_has_no_rule_is_flagged_naming_both_with_no_card():
    # AH-423 (Orchestrator rule): Depreciation 4800 "should be 4700" is as good a story as Accumulated 100 short and carried
    t, rows = scanned(units_of_production(4, -100))
    assert flagged(rows) == [3] and "should be" not in rows[3]["reason"] and not card(t, rows, 3)["changes"], rows[3]["reason"]
    assert "Accumulated 23400 does not match" in rows[3]["reason"] and "Book value 26600 does not match" in rows[3]["reason"]


def test_an_accumulated_typed_wrong_on_its_own_row_only_is_still_written_back_where_depreciation_has_no_rule():
    grid = units_of_production()
    grid[4][3] += 100
    t, rows = scanned(grid)
    assert "Accumulated 23600 should be 23500" in rows[3]["reason"], rows[3]["reason"]
    assert [float(c["new"]) for c in card(t, rows, 3)["changes"]] == [23500]


def test_a_declining_balance_depreciation_typed_wrong_is_written_back_since_its_rate_proves_the_new_value():
    # the break also reads as Accumulated and Book value mis-added and carried, but 0.4 x the last Book value proves 4320
    grid, acc, bv = [["Year", "Cost", "Depreciation", "Accumulated", "Book value"]], 0, 50000
    for k in range(1, 9):
        d = round(bv * 0.4)
        acc, bv = acc + d, 50000 - acc - d
        grid.append([2020 + k, 50000, d - (1000 if k == 4 else 0), acc, bv])
    t, rows = scanned(grid)
    assert "Depreciation 3320 should be 4320" in rows[3]["reason"], rows[3]["reason"]
    assert [float(c["new"]) for c in card(t, rows, 3)["changes"]] == [4320]
