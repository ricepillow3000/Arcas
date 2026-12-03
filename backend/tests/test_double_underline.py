"""AH-296: accountants put a double underline under a schedule's final total, and nowhere else. The pane reads each
bottom border of a money column that holds a total and sends `borders`: {"money": [columns], "double": [[row,
column]]}. The engine says a final total with none, and a double underline under a row that is no total, Low, never a
fix. Synthetic sheets only."""
from anomaly_hunter.server import create_app

APP = create_app().test_client()
COLS = ["Item", "Amount"]
ITEMS = [("Rent", 1200.0), ("Power", 310.5), ("Phones", 95.25), ("Paper", 41.0), ("Travel", 560.75), ("Repairs", 220.0)]
ROWS = [[a, b] for a, b in ITEMS] + [["Total", round(sum(b for _, b in ITEMS), 2)]]
SUM = [[None, None]] * 6 + [[None, "=SUM(R[-6]C:R[-1]C)"]]
TOTAL = {"money": [1], "double": [[6, 1]]}


def scan(borders, rows=ROWS, formulas=SUM):
    r = APP.post("/scan", json={"columns": COLS, "rows": rows, "strength": 5, "formulas": formulas, "borders": borders},
                 headers={"Origin": "https://127.0.0.1:5055"})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def flagged(out):
    return {i: r for i, r in enumerate(out) if r.get("severity") in ("Low", "Medium", "High")}


def test_a_final_total_with_no_double_underline_is_said_low_on_its_own_cell_with_no_fix():
    out = flagged(scan({"money": [1], "double": []}))
    assert list(out) == [6]
    r = out[6]
    assert r["severity"] == "Low" and r["cells"] == ["Amount"]
    assert r["reason"] == "Amount's final total has no double underline under it"
    assert not r["likely"] and not r["maybe"] and not r["formula"] and not r["exact"] and not r["choices"]


def test_a_final_total_with_its_double_underline_says_nothing():
    assert not flagged(scan(TOTAL))


def test_a_double_underline_under_a_row_that_is_no_total_is_said_low_with_no_fix():
    out = flagged(scan({"money": [1], "double": [[6, 1], [3, 1]]}))
    assert list(out) == [3]
    r = out[3]
    assert r["severity"] == "Low" and r["cells"] == ["Amount"]
    assert r["reason"] == "Amount 41 has a double underline under it, but only a final total gets one"
    assert not r["likely"] and not r["maybe"] and not r["formula"]


def test_both_slips_in_one_sheet_are_each_said_on_their_own_row():
    assert set(flagged(scan({"money": [1], "double": [[0, 1]]}))) == {0, 6}


def test_a_sheet_sent_with_no_borders_says_nothing():
    assert not flagged(scan(None))


def test_a_column_with_no_money_format_says_nothing():
    assert not flagged(scan({"money": [], "double": []}))
    assert not flagged(scan({"money": [], "double": [[3, 1]]}))


def test_a_column_with_no_total_formula_says_nothing_either_way():
    typed = [[None, None]] * 7
    assert not flagged(scan({"money": [1], "double": []}, formulas=typed))
    assert not flagged(scan({"money": [1], "double": [[3, 1]]}, formulas=typed))


def test_a_total_with_rows_of_data_under_it_is_no_final_total():
    rows = ROWS + [["Misc", 14.0]]
    formulas = SUM + [[None, None]]
    assert not flagged(scan({"money": [1], "double": []}, rows, formulas))


def test_the_last_of_several_totals_is_the_final_one():
    rows = ROWS[:3] + [["Subtotal", 1605.75]] + ROWS[3:6] + [["Grand total", 2427.5]]
    formulas = [[None, None]] * 3 + [[None, "=SUBTOTAL(9,R[-3]C:R[-1]C)"]] + [[None, None]] * 3 + [[None, "=SUBTOTAL(9,R[-7]C:R[-1]C)"]]
    out = flagged(scan({"money": [1], "double": []}, rows, formulas))
    assert list(out) == [7] and out[7]["reason"] == "Amount's final total has no double underline under it"


def test_a_double_underline_under_a_typed_subtotal_row_is_left_alone():
    rows = ROWS[:3] + [["", 1605.75]] + ROWS[3:6] + [["Grand total", 2427.5]]
    formulas = [[None, None]] * 7 + [[None, "=SUM(R[-7]C:R[-1]C)"]]
    assert not flagged(scan({"money": [1], "double": [[3, 1], [7, 1]]}, rows, formulas))


def test_an_average_row_is_no_total_to_underline():
    rows = ROWS[:6] + [["Average", 404.58]]
    formulas = [[None, None]] * 6 + [[None, "=AVERAGE(R[-6]C:R[-1]C)"]]
    assert not flagged(scan({"money": [1], "double": []}, rows, formulas))


def test_borders_are_checked_before_any_work_at_their_limit():
    many = [[k % 7, 1] for k in range(1000)]  # server.INVALID
    assert scan({"money": [1], "double": many}) is not None
    for bad in ({"money": [1], "double": [*many, [0, 0]]}, {"money": [2], "double": []}, {"money": [-1], "double": []},
                {"money": [True], "double": []}, {"money": [1, 1, 1], "double": []}, {"money": [1], "double": [[7, 1]]},
                {"money": [1], "double": [[0, 2]]}, {"money": [1], "double": [[0.0, 1]]}, {"money": [1], "double": [[0]]},
                {"money": [1]}, {"double": []}, [], "x", {"money": [1], "double": [], "more": 1}):
        r = APP.post("/scan", json={"columns": COLS, "rows": ROWS, "strength": 5, "formulas": SUM, "borders": bad},
                     headers={"Origin": "https://127.0.0.1:5055"})
        assert r.status_code == 400 and "'borders'" in r.get_json()["error"], bad
    assert APP.post("/scan", json={"columns": COLS, "rows": ROWS, "strength": 5, "formulas": SUM, "borders": {"money": [0, 1], "double": [[6, 1], [0, 0]]}},
                    headers={"Origin": "https://127.0.0.1:5055"}).status_code == 200


INCOME = [["Sales", 5000.0], ["Fees", 1200.0], ["Interest", 300.0], ["Total revenue", 6500.0], ["Rent", 1500.0],
          ["Wages", 2500.0], ["Power", 400.0], ["Total expenses", 4400.0], ["Net income", 2100.0]]
N = [None, None]
INCOME_F = [N, N, N, [None, "=SUM(R[-3]C:R[-1]C)"], N, N, N, [None, "=SUM(R[-3]C:R[-1]C)"], [None, "=R[-5]C-R[-1]C"]]


def test_a_net_income_line_under_the_totals_is_the_final_one():
    out = flagged(scan({"money": [1], "double": [[8, 1]]}, INCOME, INCOME_F))
    assert not out
    out = flagged(scan({"money": [1], "double": []}, INCOME, INCOME_F))
    assert list(out) == [8] and out[8]["reason"] == "Amount's final total has no double underline under it"


def test_a_balance_sheet_total_of_liabilities_and_equity_is_the_final_one():
    rows = [["Cash", 900.0], ["Stock", 600.0], ["Total assets", 1500.0], ["Loans", 500.0], ["Total liabilities", 500.0],
            ["Equity", 1000.0], ["Total liabilities and equity", 1500.0]]
    formulas = [N, N, [None, "=SUM(R[-2]C:R[-1]C)"], N, [None, "=SUM(R[-1]C:R[-1]C)"], N, [None, "=R[-2]C+R[-1]C"]]
    assert not flagged(scan({"money": [1], "double": [[6, 1]]}, rows, formulas))
    assert list(flagged(scan({"money": [1], "double": []}, rows, formulas))) == [6]


def test_a_balance_sheet_with_a_check_row_under_its_two_double_lines_says_nothing():
    rows = [["Cash", 900.0], ["Stock", 600.0], ["Total assets", 1500.0], ["Loans", 500.0], ["Total liabilities", 500.0],
            ["Equity", 1000.0], ["Total liabilities and equity", 1500.0], ["Check", 0.0]]
    formulas = [N, N, [None, "=SUM(R[-2]C:R[-1]C)"], N, [None, "=SUM(R[-1]C:R[-1]C)"], N, [None, "=R[-2]C+R[-1]C"],
                [None, "=R[-5]C-R[-1]C"]]
    assert not flagged(scan({"money": [1], "double": [[2, 1], [6, 1]]}, rows, formulas))


def test_an_income_statement_stacked_over_a_schedule_with_its_own_final_total_says_nothing():
    rows = [["Sales", 5000.0], ["Rent", 1500.0], ["Wages", 2500.0], ["Total expenses", 4000.0], ["Net income", 1000.0],
            ["Opening retained earnings", 3000.0], ["Add net income", 1000.0], ["Less dividends", -200.0],
            ["Closing retained earnings", 3800.0]]
    formulas = [N, N, N, [None, "=SUM(R[-2]C:R[-1]C)"], [None, "=R[-4]C-R[-1]C"], N, [None, "=R[-2]C"], N,
                [None, "=SUM(R[-3]C:R[-1]C)"]]
    assert not flagged(scan({"money": [1], "double": [[4, 1], [8, 1]]}, rows, formulas))
