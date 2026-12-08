"""AH-292 batch 7: a running total on a short sheet (a 6-month SUTA sheet from a forum post), and a depreciation
schedule's honest Accumulated Depreciation cell that a slip in another column used to colour. Every limit is tested both ways."""
import csv
import io

from anomaly_hunter.agents.scan_agent import scan

SUTA = """Month,Wages,YTD Wages,Taxable Wages,YTD Taxable,SUTA (1.39%)
Jan,2000.00,2000.00,2000.00,2000.00,27.80
Feb,3500.00,5500.00,3500.00,5500.00,48.65
Mar,2400.00,7900.00,2400.00,7900.00,33.36
Apr,2600.00,10500.00,0.00,7700.00,0.00
May,2100.00,12600.00,0.00,7700.00,0.00
Jun,2800.00,15400.00,0.00,7700.00,0.00"""

TWIN = SUTA.replace("2400.00,7900.00,2400.00,7900.00,33.36", "2400.00,7900.00,2200.00,7700.00,30.58")


def sheet(text):
    def cell(t):
        t = t.strip()
        try:
            return float(t) if t else None
        except ValueError:
            return t
    rows = list(csv.reader(io.StringIO(text.strip())))
    return rows[0], [[cell(v) for v in r] for r in rows[1:]]


def cells_by_row(text):
    from anomaly_hunter.server import create_app
    cols, rows = sheet(text)
    out = create_app().test_client().post("/scan", json={"columns": cols, "rows": rows, "strength": 5}).get_json()["rows"]
    return {i: o.get("cells", []) for i, o in enumerate(out) if o["severity"]}


def follows(out):
    return "does not follow" in "".join(o["reason"] for o in out.values())


def flagged(text, header=None, fair=False):
    cols, rows = sheet(text)
    if header:
        cols = [header if c == "YTD Taxable" else c for c in cols]
    return {i: o for i, o in enumerate(scan(cols, rows, fair=fair)[1]) if o["severity"]}


def test_a_short_running_total_that_breaks_on_one_step_says_the_two_rows_disagree_and_colours_the_break_row():
    out = flagged(SUTA)
    assert list(out) == [3]
    cells = cells_by_row(SUTA)
    assert out[3]["severity"] == "Medium"
    assert "YTD Taxable 7700 does not follow YTD Taxable 7900 on the row above (+ Taxable Wages 0 = 7900)" in out[3]["reason"]
    assert "should be" not in out[3]["reason"]
    assert "YTD Taxable" in cells[3]


def test_the_honest_twin_of_that_sheet_is_quiet():
    assert flagged(TWIN) == {}


def test_a_running_total_found_on_a_short_sheet_has_no_early_small_value_called_weird():
    assert not {0, 1} & set(flagged(SUTA))


def test_a_short_column_with_no_running_total_word_in_its_header_is_not_judged():
    assert not follows(flagged(SUTA, header="Taxable Base"))


def test_the_header_words_are_read_whole_and_in_any_case():
    assert list(flagged(SUTA, header="cumulative Taxable")) == [3]
    assert list(flagged(SUTA, header="Taxable To Date")) == [3]
    assert list(flagged(SUTA, header="Running Taxable")) == [3]
    assert not follows(flagged(SUTA, header="Rerunning Taxable"))


def test_a_short_running_total_with_two_steps_that_break_says_nothing_new():
    two = SUTA.replace("Jun,2800.00,15400.00,0.00,7700.00,0.00", "Jun,2800.00,15400.00,0.00,7500.00,0.00")
    assert not follows(flagged(two))


FOUR = """Month,Sales,YTD Sales
Jan,100,100
Feb,200,300
Mar,150,450
Apr,250,700
May,300,950"""


def test_a_short_sheet_is_read_from_three_steps_and_not_from_two():
    assert follows(flagged(FOUR))
    three = "\n".join(FOUR.splitlines()[:5]).replace("Apr,250,700", "Apr,250,650")
    assert follows(flagged(three))
    two = "\n".join(FOUR.splitlines()[:4]).replace("Mar,150,450", "Mar,150,400")
    assert not follows(flagged(two))


HEAD = ["Year", "Beginning Book Value", "Depreciation Expense", "Accumulated Depreciation", "Ending Book Value"]
EXPENSES = [11000, 10500, 12000, 9800, 10200, 11800, 9900, 10100, 10400, 12000]


def schedule(slip_col=None, slip_row=3, head=HEAD):
    rows, begin, total = [], 120000, 0
    for year, expense in enumerate(EXPENSES, 1):
        total += expense
        rows.append([year, begin, expense, total, begin - expense])
        begin -= expense
    if slip_col:
        rows[slip_row][head.index(slip_col)] += 1000
    return rows


def coloured(slip_col, slip_row=3, head=HEAD):
    from anomaly_hunter.server import create_app
    out = create_app().test_client().post("/scan", json={"columns": head, "rows": schedule(slip_col, slip_row, head), "strength": 5}).get_json()["rows"]
    return [(i, c) for i, o in enumerate(out) if o["severity"] for c in o.get("cells", [])]


def test_an_honest_schedule_has_nothing_coloured():
    assert coloured(None) == []


def test_a_slip_in_an_ending_book_value_does_not_colour_the_honest_accumulated_depreciation():
    for row in (1, 3, 8):
        cells = coloured("Ending Book Value", row)
        assert (row, "Ending Book Value") in cells
        assert "Accumulated Depreciation" not in {c for _, c in cells}


def test_a_slip_in_a_closing_stock_does_not_colour_the_honest_used_to_date_where_no_depreciation_check_speaks():
    head = ["Year", "Opening Stock", "Used", "Used To Date", "Closing Stock"]
    for row in (1, 3, 8):
        cells = coloured("Closing Stock", row, head)
        assert (row, "Closing Stock") in cells
        assert "Used To Date" not in {c for _, c in cells}


def test_a_slip_in_a_depreciation_expense_does_not_colour_the_honest_accumulated_depreciation():
    for row in (1, 3, 8):
        cells = coloured("Depreciation Expense", row)
        assert (row, "Depreciation Expense") in cells
        assert "Accumulated Depreciation" not in {c for _, c in cells}


def test_a_slip_in_an_accumulated_depreciation_is_still_caught_on_its_own_cell():
    for row in (1, 3, 8):
        assert (row, "Accumulated Depreciation") in coloured("Accumulated Depreciation", row)


def test_another_rule_excuses_a_break_only_when_it_holds_on_every_step_it_can_be_read_on():
    import numpy as np

    from anomaly_hunter.engine.pipeline import _exact
    x = {"Total": np.array([5.0, 8.0, 10.0, 15.0, 16.0]), "Step": np.array([0.0, 3.0, 2.0, 5.0, 1.0])}
    tol = np.full(4, 0.005)
    assert _exact(x, "Total", "Total", (("Step", 1),), tol)
    x["Total"][3] = 14.0
    assert not _exact(x, "Total", "Total", (("Step", 1),), tol)


LEDGER = """Date,Description,Debit,Credit,Running Balance
2026-01-01,txn 0,252.27,,1252.27
2026-01-02,txn 1,,226.81,1025.46
2026-01-03,txn 2,364.46,,1489.92
2026-01-04,txn 3,,249.49,1140.43
2026-01-05,txn 4,581.86,,1722.29
2026-01-06,txn 5,,44.9,1677.39"""


def balance_cells(text):
    return {i for i, cells in cells_by_row(text).items() if "Running Balance" in cells}


def test_a_short_ledger_with_one_balance_typed_wrong_blames_that_balance_and_not_the_honest_row_below():
    assert balance_cells(LEDGER) == {2}


NET_CHANGE = """Date,Description,Debit,Credit,Running Balance,Net Change
2026-01-01,txn 0,252.27,,1252.27,252.27
2026-01-02,txn 1,,226.81,1025.46,-226.81
2026-01-03,txn 2,364.46,,1389.92,364.46
2026-01-04,txn 3,,249.49,1140.43,-249.49
2026-01-05,txn 4,581.86,,1722.29,581.86
2026-01-06,txn 5,,44.9,1677.39,-44.9
2026-01-07,txn 6,61.19,,1738.58,61.19
2026-01-08,txn 7,,338.24,1500.34,-238.24
2026-01-09,txn 8,270.45,,1670.79,170.45
2026-01-10,txn 9,,109.05,1561.74,-109.05
2026-01-11,txn 10,896.3,,2458.04,896.3
2026-01-12,txn 11,,198.7,2259.34,-198.7
2026-01-13,txn 12,760.99,,3020.33,760.99
2026-01-14,txn 13,,201.01,2819.32,-201.01"""


def test_a_pasted_net_change_that_copies_the_wrong_balance_does_not_excuse_it():
    assert 7 in balance_cells(NET_CHANGE)


YTD_TYPO = """Month,Sales,YTD Sales
Jan,1200,1200
Feb,1350,2550
Mar,1100,3650
Apr,1420,5700
May,1280,6350
Jun,1310,7660"""


def test_a_short_running_total_with_one_cell_typed_wrong_and_the_rows_below_built_on_the_true_total_names_that_cell():
    out = flagged(YTD_TYPO)
    assert "YTD Sales 5700 does not follow the row above" in out[3]["reason"]
    assert 4 not in out


RUNNING_HOURS = """Machine,Shifts,Hours per shift,Running hours per day
M1,2,8,16
M2,3,8,24
M3,1,8,8
M4,2,6,12
M5,3,6,180
M6,2,7,14
M7,1,9,9
M8,3,7,21"""


def test_a_header_with_running_inside_a_phrase_that_is_no_running_total_keeps_its_limits():
    assert "weird limit" in flagged(RUNNING_HOURS)[4]["reason"]


def test_a_short_ledger_with_two_balances_typed_wrong_is_not_blamed_on_a_rule_that_reads_only_some_steps():
    wrong = LEDGER.replace("1025.46", "1125.46").replace("1140.43", "1240.43")
    assert balance_cells(wrong) == set()


LAST_ROW = """Month,Sales,YTD Sales
Jan,1200,1200
Feb,1350,2550
Mar,1100,3650
Apr,1420,5070
May,1280,6350
Jun,1310,7860"""
CARRIED_ON = """Month,Sales,YTD Sales
Jan,1200,1200
Feb,1350,2550
Mar,1100,3650
Apr,1420,5700
May,1280,6980
Jun,1310,8290"""
STEP_SLIP = """Month,Sales,YTD Sales
Jan,1200,1200
Feb,1350,2550
Mar,11000,3650
Apr,1420,5070
May,1280,6350
Jun,1310,7660"""
PARETO = """Cause,Count,Share %,Cumulative %
Late,5,45.5,45.5
Damaged,3,27.3,72.7
Wrong item,2,18.2,90.9
Other,1,9.1,100.0"""
PARETO6 = """Cause,Count,Share %,Cumulative %
Late,50,45.5,45.5
Damaged,30,27.3,72.7
Wrong item,20,18.2,90.9
Lost,6,5.5,96.4
Other,4,3.6,100.0"""
HOURS = """Machine,Shifts,Hours per shift,Running hours per day
M1,2,8,16
M2,3,8,24
M3,1,8,8
M4,2,6,12
M5,3,6,18"""
NC_DEBIT = """Date,Description,Debit,Credit,Running Balance,Net Change
2026-01-01,txn 0,252.27,,1252.27,252.27
2026-01-02,txn 1,,226.81,1025.46,-226.81
2026-01-03,txn 2,364.46,,1389.92,364.46
2026-01-04,txn 3,,249.49,1140.43,-249.49
2026-01-05,txn 4,581.86,,1722.29,581.86
2026-01-06,txn 5,,44.9,1677.39,-44.9
2026-01-07,txn 6,161.19,,1738.58,61.19
2026-01-08,txn 7,,338.24,1400.34,-338.24
2026-01-09,txn 8,270.45,,1670.79,270.45
2026-01-10,txn 9,,109.05,1561.74,-109.05
2026-01-11,txn 10,896.3,,2458.04,896.3
2026-01-12,txn 11,,198.7,2259.34,-198.7
2026-01-13,txn 12,760.99,,3020.33,760.99
2026-01-14,txn 13,,201.01,2819.32,-201.01"""


def test_a_single_break_colours_only_the_break_row_and_never_an_honest_row_above_it():
    assert set(cells_by_row(LAST_ROW)) == {5}
    assert set(cells_by_row(CARRIED_ON)) == {3}
    assert 1 not in cells_by_row(STEP_SLIP)


def test_a_cumulative_share_rounded_one_by_one_is_no_break_but_a_real_gap_still_is():
    assert not follows(flagged(PARETO))
    assert not follows(flagged(PARETO6))
    assert follows(flagged(PARETO.replace("100.0", "104.0")))


def test_a_header_with_running_in_a_phrase_on_an_honest_five_row_sheet_is_quiet():
    assert flagged(HOURS) == {}


def test_a_debit_typed_wrong_beside_a_pasted_net_change_is_still_caught_on_its_own_row():
    cells = cells_by_row(NC_DEBIT)
    assert any("Debit" in c for c in cells.values())
    assert not any("Running Balance" in c for c in cells.values())


def test_on_8_rows_too_few_for_the_sum_rule_a_debit_slip_the_net_change_does_not_share_is_named_by_the_balance_alone():
    text = "\n".join(NC_DEBIT.split("\n")[:9])
    cols, rows = sheet(text)
    from anomaly_hunter.server import create_app
    out = create_app().test_client().post("/scan", json={"columns": cols, "rows": rows, "strength": 5}).get_json()["rows"][6]
    assert "the slip is in Debit or Credit" in out["reason"] and out["cells"] == ["Debit", "Credit"]


FIRST_ROW = """Month,Sales,YTD Sales
Jan,1200,12000
Feb,1350,2550
Mar,1100,3650
Apr,1420,5070
May,1280,6350
Jun,1310,7660"""


def test_a_first_row_that_breaks_the_step_below_it_colours_both_rows_since_either_may_be_wrong():
    assert set(cells_by_row(FIRST_ROW)) == {0, 1}
