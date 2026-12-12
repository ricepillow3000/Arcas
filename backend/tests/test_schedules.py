"""AH-408: a schedule's own arithmetic, read from its numbers: a loan's Principal = Payment - Interest and Balance = the
row above's less this Principal, a sinking fund's Balance = the row above's + Payment + Interest, a roll-forward's
Ending = Beginning + Additions - Deductions with the next Beginning this Ending. A row that breaks one is flagged, naming
the equation's cells; no value is ever offered (AH-425: one cell that closes a break is no proof it is the slip). Synthetic
sheets only."""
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


def test_a_transposed_interest_is_flagged_by_the_schedule_with_no_value():
    grid = loan()
    assert grid[7][2] == 71.73
    grid[7][2] = 17.73
    assert checked(grid) == {6: ["Principal 994.46 does not match Payment 1066.19 minus Interest 17.73, which is 1048.46"]}
    t, rows = scanned(grid)
    assert flagged(rows) == [6]
    # the card there is the running balance's own digit swap (AH-365), which the schedule's sentence leaves to it
    assert "schedule" not in {k for k, _ in rows[6]["kinds"]} and "two digits swapped" in rows[6]["reason"]


def test_a_wrong_balance_is_flagged_on_its_own_row_only_naming_the_balance_its_arithmetic_gives():
    grid = loan()
    true = grid[8][4]
    grid[8][4] = round(true + 396, 2)
    assert checked(grid) == {7: [f"Balance 5570.62 does not match the row above's Balance 6179.02 minus Principal 1004.4, which is {true}"]}


def test_a_wrong_last_balance_is_still_flagged_on_its_own_row():
    grid = loan()
    grid[-1][4] = 45.0
    assert checked(grid) == {len(grid) - 2: ["Balance 45 does not match the row above's Balance 1055.58 minus Principal 1055.63, which is -0.05"]}

def test_a_sinking_fund_interest_slip_is_flagged_by_its_balance():
    grid = sinking()
    grid[5][2] = round(grid[5][2] + 90, 2)
    assert checked(grid) == {4: ["Fund Balance 27081.61 does not match the row above's Fund Balance 21232.32 plus Deposit 5000 plus Interest Earned 939.29, which is 27171.61"]}


def test_a_roll_forward_ending_that_the_next_beginning_does_not_carry_is_flagged_with_no_card():
    grid = rollforward()
    true = grid[3][4]
    grid[3][4] = true + 555
    t, rows = scanned(grid)
    assert flagged(rows) == [2] and f"which is {true}" in rows[2]["reason"], rows[2]["reason"]
    assert card(t, rows, 2)["changes"] == []


def test_where_two_cells_could_each_close_the_gap_the_row_is_flagged_and_nothing_is_written():
    grid = [["Payment", "Interest", "Principal", "Balance"]] + [[300 + 7 * k, 40 + 3 * k, 260 + 4 * k, 9000 - sum(260 + 4 * j for j in range(k + 1))] for k in range(8)]
    grid[4][0] = 999
    assert said(grid[0], [[float(x) for x in r] for r in grid[1:]]) == {3: [
        "Principal 272 does not match Payment 999 minus Interest 49, which is 950",
        "Balance 7936 does not match the row above's Balance 8208 plus Interest 49 minus Payment 999, which is 7258"]}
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
    """The schedule check alone: {row: reasons} where it says anything (AH-425: it never offers a value)."""
    df = pd.DataFrame(rows, columns=columns, dtype=float)
    out = check(df, {c: "number" for c in columns}, np.zeros(len(df), bool))
    return {i: o for i, o in enumerate(out) if o}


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
    assert checked(grid) == {5: [f"Principal 984.66 does not match Payment 1066.19 minus Interest 81.58, which is {true}"]}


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
    assert got == {3: ["Balance 690 does not match the row above's Balance 800 minus Principal 200, which is 600"]}


def test_a_sinking_fund_balance_slip_is_flagged_on_its_row_with_no_card():
    grid = sinking()
    true = grid[6][3]
    grid[6][3] = round(true + 900, 2)
    t, rows = scanned(grid)
    assert flagged(rows) == [5] and f"which is {true}" in rows[5]["reason"], rows[5]["reason"]
    assert card(t, rows, 5)["changes"] == []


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


def test_a_roll_forward_beginning_that_is_not_the_last_ending_is_flagged_with_no_value():
    grid = rollforward()
    grid[4][1] += 90
    assert checked(grid) == {3: ["Ending 5190 does not match Beginning 4790 plus Additions 910 minus Deductions 420, which is 5280"]}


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
    assert checked(grid) == {3: [f"Principal 2399.76 does not match Payment 2472.48 minus Interest {round(true + 9, 2)}, which is 2390.76"]}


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
    assert list(got) == [5] and got[5][0].endswith(f", which is {true}"), got


def test_rows_of_zeros_do_not_lift_three_honest_rows_to_an_equation():
    rows = chain([[500.0 + 31 * k, 90.0 + 7 * k, 0.0, 0.0, 0.0] for k in range(10)])
    for k in (1, 5, 8):
        rows[k][2:5] = [30.0 + k, 20.0, 10.0 + k]
    rows[3][2:5] = [55.0, 20.0, 10.0]
    assert said(["a", "b", "c", "d", "e", "t"], rows) == {}


# AH-423: a cell its own column's rule holds on as typed is no slip; AH-425: the schedule writes no value at all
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


def test_an_accumulated_typed_short_and_carried_is_flagged_with_no_card():
    t, rows = scanned(declining(slip=3, delta=-1000))
    assert flagged(rows) == [2] and "Ending book value 9640 does not match" in rows[2]["reason"], rows[2]
    assert "should be" not in rows[2]["reason"] and not card(t, rows, 2)["changes"]


def test_a_depreciation_typed_wrong_that_breaks_rate_x_book_value_is_flagged_with_no_card():
    t, rows = scanned(declining(cut=3, delta=-1000))
    assert "Depreciation 5760" not in rows[2]["reason"]
    t, rows = scanned([r if k != 3 else [r[0], r[1], r[2], r[3] - 1000, r[4], r[5]] for k, r in enumerate(declining())])
    assert flagged(rows) == [2] and "minus Depreciation 4760, which is 9640" in rows[2]["reason"], rows[2]["reason"]
    assert not card(t, rows, 2)["changes"]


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
    assert "Accumulated 23400 does not match the row above's Accumulated 18700 plus Depreciation 4800" in rows[3]["reason"]


def test_an_accumulated_typed_wrong_on_its_own_row_only_is_flagged_with_no_card():
    grid = units_of_production()
    grid[4][3] += 100
    t, rows = scanned(grid)
    assert flagged(rows) == [3] and "Book value 26500 does not match Cost 50000 minus Accumulated 23600" in rows[3]["reason"], rows[3]["reason"]
    assert card(t, rows, 3)["changes"] == []


def test_a_declining_balance_depreciation_typed_wrong_is_flagged_with_no_card():
    # AH-425: 0.4 x the last Book value gives 4320, but the break also reads as Accumulated and Book value mis-added and carried
    grid, acc, bv = [["Year", "Cost", "Depreciation", "Accumulated", "Book value"]], 0, 50000
    for k in range(1, 9):
        d = round(bv * 0.4)
        acc, bv = acc + d, 50000 - acc - d
        grid.append([2020 + k, 50000, d - (1000 if k == 4 else 0), acc, bv])
    t, rows = scanned(grid)
    assert flagged(rows) == [3] and "plus Depreciation 3320, which is 42520" in rows[3]["reason"], rows[3]["reason"]
    assert card(t, rows, 3)["changes"] == []


# AH-425: one cell that closes a break is no proof it is the slip, so a schedule's break is flagged with no card
def amortized(slip=None, delta=0.0, amount=8000.0, rate=0.005, n=12):
    pmt, grid, bal = round(amount * rate / (1 - (1 + rate) ** -n), 2), [["Period", "Payment", "Interest", "Principal", "Balance"]], amount
    for k in range(1, n + 1):
        i = round(bal * rate, 2)
        p = round(pmt - i, 2) if k < n else round(bal, 2)
        bal = round(bal - p, 2)
        grid.append([k, round(i + p, 2), i, p, round(bal + (delta if slip is not None and k > slip else 0), 2)])
    return grid


def no_card_anywhere(grid):
    t, rows = scanned(grid)
    cards = [card(t, rows, i) for i in flagged(rows)]
    return t, rows, [c for k in cards if not k["guess"] for c in k["changes"]]  # a sure card; a "maybe" guess is asked


def test_a_loan_balance_mis_subtracted_and_carried_down_is_flagged_on_its_own_row_and_never_written_from_the_row_above():
    for delta in (9, -100):
        t, rows, written = no_card_anywhere(amortized(slip=1, delta=delta))
        assert 1 in flagged(rows) and "Balance" in rows[1]["reason"], rows[1]
        assert 0 not in flagged(rows) and written == [], (rows[0]["reason"], written)
    # the schedule alone: the one closing cell is the row above's Balance, but its flag goes on the break's own row, and an
    # honest last payment stays unflagged
    assert checked(amortized(slip=1, delta=9)) == {1: ["Balance 6708.7 does not match the row above's Balance 7351.47 minus Principal 651.77, which is 6699.7"]}


def test_a_book_value_typed_wrong_on_its_own_row_is_flagged_with_no_card():
    for typed in (13343, 13353):
        grid = [["Year", "Depreciation", "Accumulated", "Book value"], [2021, 10000, 10000, 20000], [2022, 6667, 16667, typed],
                [2023, 4444, 21111, 8889], [2024, 2963, 24074, 5926], [2025, 1975, 26049, 3951], [2026, 1317, 27366, 2634]]
        t, rows = scanned(grid)
        assert flagged(rows) == [1] and f"Book value {typed} does not match" in rows[1]["reason"], rows[1]
        assert card(t, rows, 1)["changes"] == []


def test_a_straight_line_book_value_mis_subtracted_and_carried_is_flagged_on_its_row_not_the_row_above():
    grid = [["Year", "Depreciation", "Accumulated", "Book value"]] + [[2021 + k, 5000, 5000 * (k + 1), 35000 - 5000 * k + (1000 if k else 0)] for k in range(8)]
    t, rows = scanned(grid)
    assert flagged(rows) == [1] and "Book value 31000 does not match" in rows[1]["reason"], rows[1]
    assert card(t, rows, 1)["changes"] == []


def test_a_last_payment_with_two_digits_swapped_is_flagged_with_no_card():
    grid = [["Period", "Payment", "Interest", "Principal", "Balance"], [1, 1045.52, 80.0, 965.52, 7034.48], [2, 1045.52, 70.34, 975.18, 6059.3],
            [3, 1045.52, 60.59, 984.93, 5074.37], [4, 1045.52, 50.74, 994.78, 4079.59], [5, 1045.52, 40.8, 1004.72, 3074.87],
            [6, 1045.52, 30.75, 1014.77, 2060.1], [7, 1045.52, 20.6, 1024.92, 1035.18], [8, 1045.53, 10.35, 1035.18, 0.0]]
    assert flagged(scanned(grid)[1]) == []
    for typed in (1045.35, 1054.53):
        grid[8][1] = typed
        t, rows = scanned(grid)
        assert flagged(rows) == [7] and f"Payment {typed}" in rows[7]["reason"] and "does not match" in rows[7]["reason"], rows[7]
        assert card(t, rows, 7)["changes"] == []


def labelled(grid):
    """The schedule check alone on a sheet with text columns: {row: reasons}."""
    df = pd.DataFrame(grid[1:], columns=grid[0])
    types = {c: "date" if c == "Date" else "number" if pd.api.types.is_numeric_dtype(df[c]) else "text" for c in df.columns}
    out = check(df, types, np.zeros(len(df), bool))
    return {i: o for i, o in enumerate(out) if o}


def accounts(opening=(0, 0), slip=None):
    """A balance list in two blocks, Cash then Bank, each carrying its own Balance from its opening; slip: (row, amount)."""
    grid, k = [["Date", "Account", "Amount", "Balance"]], 0
    for name, start, moves in (("Cash", opening[0], [500, -120, 250, -80, 300]), ("Bank", opening[1], [2000, -450, 600, -300, 700, -150])):
        bal = start
        for m in moves:
            k += 1
            bal += m
            grid.append([f"2024-01-{k:02d}", name, m, bal])
    if slip:
        grid[slip[0]][2] = slip[1]
    return grid


def test_a_new_account_block_starts_its_own_balance_and_raises_no_flag():
    # AH-437: the first Bank row was flagged for not carrying on from the Cash row above it
    for grid in (accounts(), accounts((100, 500))):
        assert labelled(grid) == {} and flagged(scanned(grid)[1]) == [], grid
    interleaved = [["Date", "Account", "Amount", "Balance"], ["2024-04-01", "Petty cash", -620, 230], ["2024-04-02", "Petty cash", 950, 1180],
                   ["2024-04-03", "Petty cash", -570, 610], ["2024-04-04", "Petty cash", 200, 810], ["2024-04-05", "Bank", 1171, 2671],
                   ["2024-04-06", "Bank", 670, 3341], ["2024-04-07", "Bank", 308, 3649], ["2024-04-08", "Bank", 30, 3679],
                   ["2024-04-09", "Bank", -323, 3356], ["2024-04-10", "Petty cash", 440, 1250], ["2024-04-11", "Bank", 1070, 4426],
                   ["2024-04-12", "Bank", 755, 5181]]
    assert labelled(interleaved) == {} and flagged(scanned(interleaved)[1]) == []


def test_a_break_inside_one_account_block_is_still_flagged():
    grid = accounts((100, 500), slip=(8, 650))  # Bank's third Amount 600 typed 650 under a Balance that adds 600
    assert list(labelled(grid)) == [7], labelled(grid)
    assert 7 in flagged(scanned(grid)[1])


def test_a_cash_book_whose_description_changes_on_most_rows_or_whose_note_is_mostly_blank_is_still_one_chain():
    grid, bal = [["Date", "Description", "Note", "Amount", "Balance"]], 1000
    for k, (d, m) in enumerate([("Sales", 400), ("Rent", -300), ("Sales", 250), ("Fees", 120), ("Fees", -60), ("Supplies", -90),
                                ("Sales", 310), ("Wages", -280), ("Sales", 150), ("Rent", -300), ("Fees", 90), ("Sales", 220)], 1):
        bal += m
        grid.append([f"2024-05-{k:02d}", d, "", m, bal])
    grid[7][2] = "see receipt"
    grid[7][4] += 40  # Balance 40 too high on Sales 310's row, carried on below
    for r in grid[8:]:
        r[4] += 40
    assert list(labelled(grid)) == [6], labelled(grid)
    assert flagged(scanned(grid)[1]) == [6]



GL = [("Cash", [(5000, 0), (0, 1200), (800, 0), (0, 350), (0, 600)]), ("Accounts receivable", [(2400, 0), (0, 900), (1300, 0), (0, 700)]),
      ("Supplies", [(450, 0), (120, 0), (0, 200), (80, 0)])]


def ledger(openings=(0, 0, 0), name_once=True, opening_rows=False, slip=None):
    """A general ledger of three accounts in blocks, each Balance carried from its own opening; name_once: the account is
    named on its block's first row only; opening_rows: each block opens with a row of its balance alone; slip: (row, Debit)."""
    grid, k = [["Date", "Account", "Debit", "Credit", "Balance"]], 0
    for (name, moves), bal in zip(GL, openings):
        rows = ([[None, None, bal]] if opening_rows else []) + [[d or None, c or None, None] for d, c in moves]
        for n, (d, c, _) in enumerate(rows):
            k += 1
            bal += (d or 0) - (c or 0)
            grid.append([f"2024-03-{k:02d}", name if n == 0 or not name_once else "", d, c, bal])
    if slip:
        grid[slip[0]][2] = slip[1]
    return grid


def test_a_general_ledger_naming_each_account_once_starts_each_accounts_balance_again_and_raises_no_flag():
    # AH-442: "Balance 2400 is not 3650 + Debit 2400" on the first Accounts receivable row of a ledger naming it once
    for grid in (ledger(), ledger((1000, 500, 90)), ledger((1000, 500, 90), opening_rows=True), ledger(name_once=False)):
        assert labelled(grid) == {} and flagged(scanned(grid)[1]) == [], grid


def test_a_break_inside_an_account_named_once_is_still_flagged():
    grid = ledger((1000, 500, 90), slip=(8, 1400))  # Accounts receivable's third Debit 1300 typed 1400 under a Balance that adds 1300
    assert 8 - 1 in flagged(scanned(grid)[1]), [r["reason"] for r in scanned(grid)[1]]


def cash_book(opening_word):
    """Two cash book sections, each opening with a row of its balance alone; opening_word: that row's Description."""
    grid, k = [["Date", "Description", "Receipts", "Payments", "Balance"]], 0
    for bal, moves in ((800, [(400, 0), (0, 120), (250, 0), (0, 90), (310, 0)]), (2500, [(0, 300), (150, 0), (0, 220), (90, 0), (0, 60)])):
        k += 1
        grid.append([f"2024-04-{k:02d}", opening_word, None, None, bal])
        for n, (r, p) in enumerate(moves):
            k += 1
            bal += r - p
            grid.append([f"2024-04-{k:02d}", ["Sales", "Rent", "Fees", "Wages", "Supplies"][n], r or None, p or None, bal])
    return grid


def test_a_balance_brought_down_row_starts_the_balance_again_and_a_plain_row_does_not():
    for word in ("Balance b/d", "Opening balance", "Balance brought forward"):
        grid = cash_book(word)
        assert labelled(grid) == {} and flagged(scanned(grid)[1]) == [], word
    rows = scanned(cash_book("Balance"))[1]
    assert 6 in flagged(rows), [r["reason"] for r in rows]


def test_a_label_named_once_per_block_fills_down_or_up_from_the_bottom_and_a_column_blank_at_both_ends_stays_as_it_is():
    from anomaly_hunter.engine.schedules import named_once
    assert list(named_once(pd.Series(["Cash", None, "", "Bank", ""]))) == ["Cash", "Cash", "Cash", "Bank", "Bank"]
    assert list(named_once(pd.Series(["", None, "Cash", "", "Bank"]))) == ["Cash", "Cash", "Cash", "Bank", "Bank"]  # read from the bottom
    assert list(named_once(pd.Series(["", "", "cheque 101", "", ""]))) == ["", "", "cheque 101", "", ""]


def test_two_assets_stacked_with_no_label_leave_the_next_assets_first_year_unflagged_by_the_schedule_check():
    columns = ["Year", "Opening value", "Depreciation", "Closing value"]

    def asset(life, cost, salvage):
        step, opening, rows = (cost - salvage) / life, cost, []
        for y in range(1, life + 1):
            rows.append([y, opening, step, opening - step])
            opening -= step
        return rows

    stacked = asset(6, 3600.0, 0.0) + asset(8, 2400.0, 400.0) + asset(10, 5000.0, 500.0)
    assert said(columns, stacked) == {}
    stacked[9][3] += 10
    assert list(said(columns, stacked)) == [9]


def test_a_sinking_fund_slip_is_still_flagged_beside_an_unrelated_column_of_a_trillion():
    grid = sinking()
    grid[5][2] = round(grid[5][2] + 90, 2)
    grid[0].append("Cost")
    for row in grid[1:]:
        row.append(1e12)
    assert checked(grid) == {4: ["Fund Balance 27081.61 does not match the row above's Fund Balance 21232.32 plus Deposit 5000 plus Interest Earned 939.29, which is 27171.61"]}


def test_a_schedule_of_billions_holds_to_float_noise_of_its_own_cells():
    grid = sinking(pmt=5e9, rate=0.037, n=10)
    grid[5][3] = grid[5][3] * (1 + 1e-10)
    assert checked(grid) == {}
