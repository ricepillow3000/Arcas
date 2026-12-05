"""AH-290: a balance sheet whose Total Assets is not Total Liabilities + Total Equity is flagged on the Total Assets row,
naming both sides and the gap. Which side is wrong is unknown, so never a fix. Synthetic sheets only."""
from anomaly_hunter.server import create_app

APP = create_app().test_client()
COLS = ["Account", "Amount"]


def scan(cols, rows):
    r = APP.post("/scan", json={"columns": cols, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def sheet(cash=30000, assets=None, liabilities=20000, equity=30000, equity_label="Total Equity"):
    return [["Cash", cash], ["Accounts Receivable", 20000], ["Total Assets", assets if assets is not None else cash + 20000],
            ["Accounts Payable", liabilities - 8000], ["Notes Payable", 8000], ["Total Liabilities", liabilities],
            ["Common Stock", equity - 10000], ["Retained Earnings", 10000], [equity_label, equity]]


def said(out):
    return {i: r["reason"] for i, r in enumerate(out) if "Total Assets" in r["reason"]}


def test_total_assets_that_is_not_liabilities_plus_equity_is_flagged_on_the_total_assets_row():
    out = scan(COLS, sheet(cash=35000))
    assert set(said(out)) == {2}
    assert ("Total Assets is 55000 but Total Liabilities 20000 + Total Equity 30000 make 50000, off by 5000"
            in out[2]["reason"])
    assert out[2]["severity"] in ("Medium", "High") and out[2]["cells"] == ["Amount"] and not out[2].get("likely")


def test_a_balanced_sheet_says_nothing():
    assert said(scan(COLS, sheet())) == {}


def test_a_sheet_off_by_exactly_half_a_cent_is_flagged_and_one_just_under_is_not():
    assert set(said(scan(COLS, sheet(cash=30000.005, assets=50000.005)))) == {2}
    assert said(scan(COLS, sheet(cash=30000.004, assets=50000.004))) == {}


def test_a_two_year_sheet_flags_only_the_year_that_is_off():
    rows = [r + [r[1] + (5000 if r[0] == "Total Assets" else 0)] for r in sheet()]
    out = scan(["Account", "2025", "2024"], rows)
    assert set(said(out)) == {2}
    assert out[2]["cells"] == ["2024"] and "is 55000" in out[2]["reason"]


def test_a_total_liabilities_and_equity_row_is_what_total_assets_is_held_against():
    rows = sheet()[:5] + [["Total Liabilities and Stockholders' Equity", 45000]]
    out = scan(COLS, rows)
    assert "Total Assets is 50000 but Total Liabilities and Stockholders' Equity is 45000, off by 5000" in out[2]["reason"]


def test_a_total_liabilities_and_equity_row_wins_over_the_two_totals_it_sits_below():
    rows = sheet() + [["Total Liabilities and Equity", 45000]]
    out = scan(COLS, rows)
    assert "Total Assets is 50000 but Total Liabilities and Equity is 45000" in out[2]["reason"]


def test_every_name_for_total_equity_is_read():
    for label in ("Total Stockholders' Equity", "Total Shareholders' Equity", "Total Owner's Equity", "total owners' equity"):
        assert set(said(scan(COLS, sheet(cash=35000, equity_label=label)))) == {2}, label


def test_a_sheet_with_no_total_equity_says_nothing():
    assert said(scan(COLS, sheet(cash=35000)[:-1])) == {}


def test_a_sheet_with_two_total_equity_rows_says_nothing():
    assert said(scan(COLS, sheet(cash=35000) + [["Total Equity", 1]])) == {}


def test_a_sales_list_with_a_total_row_says_nothing():
    rows = [["North", 100], ["South", 200], ["East", 300], ["West", 400], ["Total", 1000]]
    assert said(scan(COLS, rows)) == {}


def test_a_sheet_with_no_total_assets_says_nothing():
    assert said(scan(COLS, sheet(cash=35000)[3:])) == {}


def test_a_year_where_total_equity_is_blank_is_not_judged_but_the_other_year_is():
    rows = [r + [r[1] if r[0] != "Total Equity" else None] for r in sheet(cash=35000)]
    out = scan(["Account", "2025", "2024"], rows)
    assert out[2]["cells"] == ["2025"] and said(out)[2].count("Total Assets is") == 1
