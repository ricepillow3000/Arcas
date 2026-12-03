"""AH-293: a lone Total that stops short of the row right above it was never judged, because AH-213 only judges a
subtotal that leaves out rows where FULL (2) other subtotals of the column add all of theirs. Rows left out between
the range and the total itself are judged alone; rows left out at the top (an opening balance) stay gated by FULL.
Synthetic sheets only."""
from anomaly_hunter.server import create_app

APP = create_app().test_client()
ITEMS = [["Rent", 1200], ["Utilities", 310.5], ["Supplies", 88.2], ["Insurance", 240], ["Wages", 4100], ["Phone", 75]]


def scan(total_formula):
    rows = [list(r) for r in ITEMS] + [["Total", 5938.7]]
    formulas = [[None, None] for _ in rows]
    formulas[-1][1] = total_formula
    r = APP.post("/scan", json={"columns": ["Account", "Amount"], "rows": rows, "strength": 5, "formulas": formulas})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def said(out):
    return {i: r["reason"] for i, r in enumerate(out) if r.get("severity") and "subtotal" in [k for k, _ in r.get("kinds", [])]}


def test_a_lone_total_that_leaves_out_the_row_right_above_it_is_flagged():
    got = said(scan("=SUM(R[-6]C:R[-2]C)"))
    assert list(got) == [6]
    assert "adds 5 of the 6 rows of its group and leaves out the row right above it" in got[6]


def test_a_lone_total_that_leaves_out_its_last_two_rows_is_flagged():
    got = said(scan("=SUM(R[-6]C:R[-3]C)"))
    assert list(got) == [6]
    assert "adds 4 of the 6 rows of its group and leaves out 2 of them" in got[6]


def test_a_lone_total_that_adds_every_row_says_nothing():
    assert said(scan("=SUM(R[-6]C:R[-1]C)")) == {}


def test_a_lone_total_that_leaves_out_the_first_row_says_nothing_because_that_is_an_opening_balance_layout():
    assert said(scan("=SUM(R[-5]C:R[-1]C)")) == {}


def test_a_running_balance_column_says_nothing():
    rows = [["Opening", 100, 100]] + [[f"Day {k}", 10 + k, 0] for k in range(1, 6)]
    formulas = [[None, None, None]] + [[None, None, "=R[-1]C+RC[-1]"] for _ in range(5)]
    for k in range(1, 6):
        rows[k][2] = rows[k - 1][2] + rows[k][1]
    r = APP.post("/scan", json={"columns": ["Account", "Amount", "Balance"], "rows": rows, "strength": 5, "formulas": formulas})
    assert said(r.get_json()["rows"]) == {}


def test_a_lone_total_that_leaves_out_both_its_first_and_its_last_row_is_flagged_for_the_last_one():
    got = said(scan("=SUM(R[-5]C:R[-2]C)"))
    assert list(got) == [6]
    assert "leaves out the row right above it" in got[6]


def lone(rows, formula):
    formulas = [[None, None] for _ in rows]
    formulas[-1][1] = formula
    r = APP.post("/scan", json={"columns": ["Account", "Amount"], "rows": rows, "strength": 5, "formulas": formulas})
    assert r.status_code == 200, r.get_json()
    return said(r.get_json()["rows"])


def test_a_lone_total_that_skips_a_memo_line_says_nothing_but_a_plain_line_is_flagged():
    items = [["Rent", 1200], ["Utilities", 310.5], ["Supplies", 88.2], ["Insurance", 240], ["Wages", 4100]]
    for label in ("Memo: VAT", "memo", "Less: returns", "Budget", "Note: accrued", "Wages, of which bonus", "OF WHICH VAT",
                  "Memorandum items", "Memorandum: guarantees", "- Less: returns", "(Less) discounts"):
        assert lone(items + [[label, 120], ["Total", 5938.7]], "=SUM(R[-6]C:R[-2]C)") == {}, label
    for label in ("Phone", "Notes payable"):
        assert list(lone(items + [[label, 120], ["Total", 5938.7]], "=SUM(R[-6]C:R[-2]C)")) == [6], label


def test_a_lone_average_that_stops_short_of_a_budget_line_says_nothing():
    rows = [["Jan", 10], ["Feb", 12], ["Mar", 11], ["Apr", 13], ["Budget", 50], ["Average", 11.5]]
    assert lone(rows, "=AVERAGE(R[-5]C:R[-2]C)") == {}


def test_a_word_that_only_starts_like_a_memo_word_is_still_a_row():
    items = [["Rent", 1200], ["Utilities", 310.5], ["Supplies", 88.2], ["Insurance", 240], ["Wages", 4100]]
    assert list(lone(items + [["Notebooks", 120], ["Total", 5938.7]], "=SUM(R[-6]C:R[-2]C)")) == [6]
