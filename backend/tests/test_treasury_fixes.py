"""AH-383: five slips a real Treasury blind round found but gave no fix card, each proved by arithmetic the sheet already
holds: an Opening Balance that is not the row above's Closing while the row's own Closing carries on from it, two cells typed in
each other's columns (a Deposit and a Withdrawal, a Receipts and an Outlays) that make the rule hold when they change
places, a typed FY total that names the one line with two digits swapped, and a date written day-first with a day past
12. Where the proof is missing the row is flagged and nothing is written. Synthetic sheets only."""
import json
import os
import random
import subprocess

from anomaly_hunter.server import create_app

APP = create_app().test_client()
REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
BRIDGE = os.path.join(REPO, "backend", "bench", "bridge.js")
DEP = [243, 15, 20, 229, 21, 18, 256, 29, 388, 31, 17, 52, 240, 33, 71, 12, 95, 44, 26, 61, 19, 37, 80, 14]
WD = [233, 20, 42, 238, 16, 46, 240, 16, 451, 20, 29, 36, 255, 41, 54, 28, 77, 39, 31, 58, 23, 45, 62, 11]


def node(jobs):
    out = subprocess.run(["node", BRIDGE, os.path.join(REPO, "frontend")], input=json.dumps(jobs), capture_output=True,
                         text=True, check=True)
    return json.loads(out.stdout)


def scanned(grid):
    t = node([{"op": "table", "grid": grid}])[0]
    post = lambda lim: APP.post("/scan", json={"columns": t["columns"], "rows": t["rows"], "limits": lim, "order_by": None}).get_json()
    t["limits"] = {k: list(v) for k, v in post(None)["suggested_limits"].items()}
    return t, post(t["limits"])["rows"]


def written(grid, row, reason=None, likely=None):
    t, rows = scanned(grid)
    i = row - 2
    if likely is not None:
        rows[i] = {**rows[i], "likely": likely}
    job = {"op": "rec", "columns": t["columns"], "rows": t["rows"], "i": i, "limits": t["limits"], "reason": reason or rows[i]["reason"],
           "startRow": t["startRow"], "startCol": t["startCol"], "extra": rows[i], "calc": t["calc"][i] if t.get("calc") else None}
    return rows[i], {c["cell"]: c["new"] for c in node([job])[0]["changes"]}


def cash(open_at=None, swap_at=None, close_off=0, carry_off=0):
    grid, closing = [["Date", "Opening Balance", "Deposits", "Withdrawals", "Closing Balance"]], 743464
    for k, (d, w) in enumerate(zip(DEP, WD)):
        opening, closing = closing, closing + d - w
        if k + 1 == open_at:
            opening += 18
        shown = closing + (close_off if k + 1 == open_at else 0)
        grid.append([f"2024-01-{k + 1:02d}", opening, w if k + 1 == swap_at else d, d if k + 1 == swap_at else w, shown])
    for k, row in enumerate(grid[1:]):
        if swap_at and k + 1 >= swap_at:
            row[4] += carry_off
        if swap_at and k + 1 > swap_at:
            row[1] += carry_off
    return grid


def relation(swap_at=None, nudge=0):
    grid = [["Month", "Receipts", "Outlays", "Surplus"]]
    for k in range(20):
        r, o = 480_000 + 7_310 * k + 90 * k * k, 500_000 + 4_270 * k - 60 * k * k
        grid.append([f"2023-{k % 12 + 1:02d}-28", r, o, r - o + (nudge if k + 1 == swap_at else 0)])
        if k + 1 == swap_at:
            grid[-1][1], grid[-1][2] = o, r
    return grid


def year(slip=None, total_off=0):
    months = [300_417.35, 312_290.8, 326_851.2, 342_187.65, 360_116.4, 379_730.1, 401_548.9, 424_063.25, 449_872.5, 476_395.7, 505_218.05, 535_944.6]
    grid = [["Month", "Receipts"]] + [[f"2022-{k + 1:02d}-28", v] for k, v in enumerate(months)]
    grid.append(["FY2022 Total", round(sum(months) + total_off, 2)])
    grid += [[f"2023-{k + 1:02d}-28", round(310_000 + 9_000 * k, 2)] for k in range(8)]
    if slip:
        grid[slip[0]][1] = slip[1]
    return grid


def test_an_opening_balance_that_is_not_the_closing_above_gets_the_closing_above_when_the_rows_own_closing_carries_on_from_it():
    row, changes = written(cash(open_at=9), 10)
    assert row["severity"] == "Medium"
    assert changes == {"B10": str(cash()[9][1])}


def test_an_opening_balance_whose_row_does_not_carry_the_closing_above_on_is_flagged_but_gets_no_fix():
    row, changes = written(cash(open_at=9, close_off=7), 10)
    assert row["severity"] == "Medium"
    assert changes == {}


def test_deposits_and_withdrawals_typed_in_each_others_column_swap_back_when_the_balance_carries_on_from_the_swap():
    grid = cash(swap_at=5)
    row, changes = written(grid, 6)
    assert row["severity"] == "Medium"
    assert changes == {"C6": str(grid[5][3]), "D6": str(grid[5][2])}


def test_a_balance_that_follows_neither_order_of_the_two_cells_is_flagged_but_gets_no_fix():
    row, changes = written(cash(swap_at=5, carry_off=1), 6)
    assert row["severity"] == "Medium"
    assert changes == {}


def test_receipts_and_outlays_typed_in_each_others_column_swap_back_when_the_surplus_holds_with_the_swap():
    grid = relation(swap_at=7)
    row, changes = written(grid, 8)
    assert row["severity"] == "Medium"
    assert changes == {"B8": str(grid[7][2]), "C8": str(grid[7][1])}


def test_a_surplus_one_off_the_swapped_cells_is_flagged_but_gets_no_fix():
    row, changes = written(relation(swap_at=7, nudge=1), 8)
    assert changes == {}


def test_a_typed_year_total_names_the_one_month_whose_two_digits_swapped_and_writes_nothing():
    # AH-429: the total may be the slip as well, so the month is named beside it as a question, with no value
    true = year()[5][1]
    t = str(true)
    bad = float(t[1] + t[0] + t[2:])
    row, changes = written(year(slip=(5, bad)), 6)
    assert changes == {}
    total, changes = written(year(slip=(5, bad)), 14)
    assert total["severity"] == "Medium" and changes == {}
    assert "the total or Receipts 630116.4 may be the slip" in total["reason"], total["reason"]


def test_a_year_total_two_months_could_close_is_flagged_but_gets_no_fix():
    grid = year(total_off=0)
    grid[2][1], grid[3][1] = grid[3][1], grid[2][1]
    row, changes = written(grid, 3)
    assert changes == {}


def dated(text):
    grid = [["Date", "Amount"]] + [[f"2024-08-{k + 1:02d}", 100 + 7 * k] for k in range(12)]
    grid[7][0] = text
    return grid


def test_a_date_written_day_first_with_a_day_past_12_is_typed_the_way_its_column_writes_dates():
    row, changes = written(dated("31.08.2024"), 8)
    assert changes == {"A8": "2024-08-31"}


def asked(grid, row):
    """-> (the card's words, {cell: new value}) for sheet row `row`."""
    t, rows = scanned(grid)
    i = row - 2
    job = {"op": "rec", "columns": t["columns"], "rows": t["rows"], "i": i, "limits": t["limits"], "reason": rows[i]["reason"],
           "startRow": t["startRow"], "startCol": t["startCol"], "extra": rows[i], "calc": None}
    rec = node([job])[0]
    return rec["explanation"], {c["cell"]: c["new"] for c in rec["changes"]}


def test_a_day_first_date_with_a_one_digit_month_and_a_four_digit_year_is_still_typed_the_way_its_column_writes_dates():
    assert written(dated("31.8.2024"), 8)[1] == {"A8": "2024-08-31"}
    assert written(dated("31-08-2024"), 8)[1] == {"A8": "2024-08-31"}


def test_a_date_with_a_two_digit_year_among_year_first_dates_is_asked_naming_both_readings_with_no_card():
    # AH-437: "24/08/31" got a card for 2031-08-24, where it is as likely 2024-08-31 written year first
    for typed, day, year in (("24/08/31", "2031-08-24", "2024-08-31"), ("13.08.24", "2024-08-13", "2013-08-24"), ("24/8/20", "2020-08-24", "2024-08-20")):
        words, changes = asked(dated(typed), 8)
        assert changes == {}, (typed, changes)
        assert f'"{typed}" writes its year in two digits' in words and f"it reads two ways: {day} (day-first) or {year} (year first)?" in words, words


def test_a_month_first_date_with_a_two_digit_year_is_asked_with_no_card():
    words, changes = asked(dated("08/31/24"), 8)
    assert changes == {} and "it may be 2024-08-31 (month-first)" in words, words


def test_a_date_typed_with_a_time_in_a_column_of_dates_is_asked_and_never_loses_its_time():
    words, changes = asked(dated("13/8/2024 10:30"), 8)
    assert changes == {}, changes
    assert "is the date 2024-08-13 with a time, 10:30" in words and "Accept would drop the time" in words, words


def test_a_date_that_could_be_read_either_way_gets_no_fix():
    row, changes = written(dated("03.08.2024"), 8)
    assert changes == {}


def test_a_date_in_a_column_that_writes_slashes_is_not_typed_with_dashes():
    grid = [["Date", "Amount"]] + [[f"2024/08/{k + 1:02d}", 100 + 7 * k] for k in range(12)]
    grid[7][0] = "31.08.2024"
    row, changes = written(grid, 8)
    assert row["severity"] == "Medium"
    assert changes == {}


def test_the_pane_writes_nothing_for_a_swap_or_an_opening_the_engine_did_not_prove():
    grid = cash(swap_at=5)
    assert written(grid, 6, likely={})[1] == {}
    said = "Deposits 16 and Withdrawals 21 look odd together"
    assert written(grid, 6, reason=said, likely={"Deposits": 21.0, "Withdrawals": 16.0})[1] == {}
    grid = cash(open_at=9)
    plain = "Opening Balance 743462 does not follow the row above (the Closing Balance of the row above, 743444), where it does on 22 of 23 rows"
    assert written(grid, 10, reason=plain, likely={"Opening Balance": 743444.0})[1] == {}


def test_a_name_before_total_is_no_year_total_and_names_no_month():
    grid = year(slip=(5, 630116.4))
    grid[13][0] = "Plan Total"
    row, changes = written(grid, 6)
    assert changes == {}
    total, _ = written(grid, 14)
    assert "Receipts 630116.4 may be the slip" not in total["reason"], total["reason"]


def test_receipts_and_outlays_typed_in_each_others_column_swap_back_when_the_sum_check_already_speaks():
    rng = random.Random(3)
    grid = [["Month", "Receipts", "Outlays", "Surplus/Deficit (-)"]]
    for k in range(1, 51):
        r, o = round(rng.uniform(2.5e11, 5e11), 2), round(rng.uniform(4.4e11, 6e11), 2)
        grid.append([f"FY{2021 + k // 13} Total", r * 12, o * 12, round(r * 12 - o * 12, 2)] if k % 13 == 0 else [f"2021-{k % 12 + 1:02d}-28", r, o, round(r - o, 2)])
    grid[30][1], grid[30][2] = grid[30][2], grid[30][1]
    row, changes = written(grid, 31)
    assert "does not add up" in row["reason"]
    assert changes == {"B31": str(grid[30][2]), "C31": str(grid[30][1])}
