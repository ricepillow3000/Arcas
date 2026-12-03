"""AH-295: one cell of a money column that is not shown as money. The pane sends each column's number formats top to
bottom as runs (/scan's `formats`: [[format, how many rows], ...] a column); when 80%+ of a column's numbers share one
money look ($, EUR, GBP...), a cell shown another way ("General": 1200.5 for $1,200.50; "0%": 120050%) is said Low on
that cell, never a fix. Synthetic sheets only."""
from itertools import groupby

from anomaly_hunter.server import create_app

APP = create_app().test_client()
COLS = ["Date", "Account", "Amount"]
MONEY = "$#,##0.00"
ROWS = [[f"2026-01-{1 + k % 28:02d}", ("Sales", "Rent", "Fees", "Tax")[k % 4], 1000 + (k * 37) % 400 + 0.5] for k in range(40)]


def runs(shown):
    return [[f, len(list(g))] for f, g in groupby(shown)]


def amounts_shown(shown, rows=ROWS):
    return [runs(["yyyy-mm-dd"] * len(rows)), runs(["@"] * len(rows)), runs(shown)]


def post(formats, rows=ROWS, cols=COLS):
    return APP.post("/scan", json={"columns": cols, "rows": rows, "strength": 5, "formats": formats},
                    headers={"Origin": "https://127.0.0.1:5055"})


def said(out):
    return [r["reason"] for r in out if "shows as" in r["reason"]]


def one_line_in(shown, at=7, value=1200.5):
    rows = [list(r) for r in ROWS]
    rows[at][2] = value
    return post(amounts_shown(shown, rows), rows).get_json()["rows"], at


def test_a_line_shown_as_general_in_a_dollar_column_is_named_low_on_its_own_cell_with_no_fix():
    shown = [MONEY] * 40
    shown[7] = "General"
    out, at = one_line_in(shown)
    assert out[at]["severity"] == "Low" and out[at]["cells"] == ["Amount"]
    assert 'Amount 1200.5 shows as "General" where the rest of Amount uses "$#,##0.00"' in out[at]["reason"]
    assert ["format", "Amount"] in out[at]["kinds"] and not out[at]["likely"] and not out[at]["maybe"]
    assert len(said(out)) == 1


def test_a_line_shown_as_a_percent_in_a_dollar_column_is_named_low_on_its_own_cell_with_no_fix():
    shown = [MONEY] * 40
    shown[12] = "0%"
    out, at = one_line_in(shown, 12)
    assert out[at]["severity"] == "Low" and out[at]["cells"] == ["Amount"]
    assert 'Amount 1200.5 shows as "0%" where the rest of Amount uses "$#,##0.00"' in out[at]["reason"]
    assert not out[at]["likely"] and not out[at]["maybe"] and len(said(out)) == 1


def test_every_way_of_writing_a_dollar_amount_counts_as_the_same_money_look():
    mixed = [MONEY, "$#,##0.00_);($#,##0.00)", "_($* #,##0.00_);_($* (#,##0.00);_($* \"-\"??_);_(@_)", "$#,##0", "[Red]$#,##0.00"]
    out, _ = one_line_in([mixed[k % 5] for k in range(40)])
    assert not said(out)


def test_a_column_with_no_clear_money_majority_says_nothing():
    shown = [MONEY] * 31 + ["General"] * 9
    assert not said(one_line_in(shown)[0])
    assert not said(one_line_in(["General"] * 39 + [MONEY])[0])


def test_a_column_where_money_is_just_80_percent_still_names_the_other_cells():
    shown = [MONEY] * 32 + ["General"] * 8
    assert len(said(one_line_in(shown)[0])) == 8


def test_a_ratio_row_shown_as_a_percent_in_every_money_column_says_nothing():
    cols = ["Line", "Q1", "Q2", "Q3"]
    rows = [[name, 1000 + 10 * k, 1100 + 10 * k, 1200 + 10 * k] for k, name in enumerate(
        ["Revenue", "Cost of sales", "Rent", "Wages", "Marketing", "Fees", "Utilities", "Travel", "Software", "Insurance"])]
    rows[5] = ["Gross margin %", 0.42, 0.43, 0.44]
    shown = [[MONEY] * 10 for _ in range(3)]
    for col in shown:
        col[5] = "0%"
    out = post([runs(["@"] * 10), *map(runs, shown)], rows, cols).get_json()["rows"]
    assert not said(out)
    shown[1][5] = MONEY
    out = post([runs(["@"] * 10), *map(runs, shown)], rows, cols).get_json()["rows"]
    assert sum(r.count("shows as") for r in said(out)) == 2


def test_a_ratio_row_across_just_two_money_columns_says_nothing_and_a_lone_money_column_still_names_its_cell():
    cols = ["Line", "Q1", "Q2"]
    rows = [[f"Line {k}", 1000 + 10 * k, 1100 + 10 * k] for k in range(10)]
    rows[5] = ["Gross margin %", 0.42, 0.43]
    shown = [[MONEY] * 10, [MONEY] * 10]
    shown[0][5] = shown[1][5] = "0%"
    assert not said(post([runs(["@"] * 10), *map(runs, shown)], rows, cols).get_json()["rows"])
    alone = [[MONEY] * 10, ["General"] * 10]
    alone[0][5] = "0%"
    assert sum(r.count("shows as") for r in said(post([runs(["@"] * 10), *map(runs, alone)], rows, cols).get_json()["rows"])) == 1


def test_blank_cells_text_cells_and_a_totals_row_are_never_named():
    rows = [list(r) for r in ROWS]
    rows[3][2], rows[9][2], rows[20][2] = "", "n/a", ""
    rows.append(["", "Total", sum(r[2] for r in rows if isinstance(r[2], float))])
    shown = [MONEY] * 41
    shown[3], shown[9], shown[20], shown[40] = "General", "General", "@", "General"
    assert not said(post(amounts_shown(shown, rows), rows).get_json()["rows"])


def test_a_dollar_column_with_a_cell_of_another_currency_names_it():
    shown = [MONEY] * 40
    shown[5] = "[$EUR] #,##0.00"
    out, _ = one_line_in(shown, 5)
    assert 'shows as "[$EUR] #,##0.00" where the rest of Amount uses "$#,##0.00"' in out[5]["reason"]


def test_when_no_formats_come_with_the_scan_nothing_is_said():
    assert not said(post(None).get_json()["rows"])
    assert not said(APP.post("/scan", json={"columns": COLS, "rows": ROWS}, headers={"Origin": "https://127.0.0.1:5055"}).get_json()["rows"])


def test_formats_are_checked_before_any_work_at_their_limit():
    good = amounts_shown([MONEY] * 40)
    assert post(good).status_code == 200
    for bad in ([], good[:2], [*good, []], "General", {"0": 1}, [[["@", 40]], [["@", 40]], [["x" * 256, 40]]],
                [[["@", 40]], [["@", 40]], [["@", 39]]], [[["@", 40]], [["@", 40]], [["@", 41]]],
                [[["@", 40]], [["@", 40]], [["@", 0]]], [[["@", 40]], [["@", 40]], [["@", True]]],
                [[["@", 40]], [["@", 40]], [[1, 40]]], [[["@", 40]], [["@", 40]], [["@", 40, 1]]],
                [[["@", 40]], [["@", 40]], [["@", 20.0], ["@", 20]]], [[["@", 40]], [["@", 40]], "A"]):
        r = post(bad)
        assert r.status_code == 400 and "'formats'" in r.get_json()["error"], bad
    assert post([[["@", 40]], [["@", 40]], [["x" * 255, 40]]]).status_code == 200


def test_a_table_may_send_5000_runs_and_not_one_more():
    def runs_of(rows, n):  # n runs of rows, the last one longer
        return [[("General", "0.00")[k % 2], 1] for k in range(n - 1)] + [[("General", "0.00")[(n - 1) % 2], rows - n + 1]]

    cols = [f"C{k}" for k in range(5)]
    rows = [[k + 1 + c for c in range(5)] for k in range(1000)]  # server.FORMAT_RUNS
    assert post([runs_of(1000, 1000)] * 5, rows, cols).status_code == 200
    rows.append([1, 2, 3, 4, 5])
    r = post([runs_of(1001, 1001), *[runs_of(1001, 1000)] * 4], rows, cols)
    assert r.status_code == 400 and "'formats'" in r.get_json()["error"]
    assert post([runs_of(1001, 1000)] * 5, rows, cols).status_code == 200


def test_a_sign_written_in_quotes_or_after_a_backslash_is_still_the_money_look():
    quoted = [MONEY] * 40
    for k in (3, 9, 15, 21):
        quoted[k] = '"$"#,##0.00'
    assert not said(one_line_in(quoted)[0])
    escaped = ["\\$#,##0.00" if k % 2 else MONEY for k in range(40)]
    assert not said(one_line_in(escaped)[0])
    escaped[7] = "General"
    out, at = one_line_in(escaped)
    assert len(said(out)) == 1 and "Amount 1200.5 shows as" in out[at]["reason"]
    euros = ['#,##0.00\\ "€"'] * 40
    euros[7] = "General"
    out, at = one_line_in(euros)
    assert len(said(out)) == 1 and "Amount 1200.5 shows as" in out[at]["reason"]


def test_a_format_that_holds_quotes_is_not_wrapped_in_quotes_again():
    shown = ['"$"#,##0.00'] * 40
    shown[7] = "General"
    out, at = one_line_in(shown)
    assert "\"\"" not in out[at]["reason"]
    assert "uses '\"$\"#,##0.00'" in out[at]["reason"]


def test_ten_times_the_rows_of_money_columns_with_a_fifth_shown_as_percent_take_far_less_than_ten_squared_the_time():
    import time

    import pandas as pd

    from anomaly_hunter.engine.pipeline import mixed_formats

    def best_of_three(n):
        cols = [f"C{k}" for k in range(10)]
        df = pd.DataFrame({c: [1000.5 + i for i in range(n)] for c in cols})
        top = n * 4 // 5
        shown = [[[MONEY, top], ["0%", n - top]] for _ in cols]
        best = float("inf")
        for _ in range(3):
            t = time.perf_counter()
            mixed_formats(df, {c: "number" for c in cols}, shown)
            best = min(best, time.perf_counter() - t)
        return best

    assert best_of_three(20000) < 20 * best_of_three(2000)
