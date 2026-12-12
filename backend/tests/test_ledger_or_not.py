"""AH-380: people lay their ledgers out their own way, so Arcas reads what a sheet is from its headers and shape, not from one
layout. A ledger (a journal, GL, bank statement, register, trial balance) is checked in full; a report or form (a statement,
a schedule, a contents page) only for numbers typed as text and a typed total that is wrong. 138 real GitHub sheets: 17
wrong fixes and 232 Medium+ false alarms, most on forms. Synthetic sheets only; the limits are the ones in `ledger.py`."""
import pytest

from anomaly_hunter.engine.ledger import is_ledger, is_report
from anomaly_hunter.engine.load import load_from_records
from anomaly_hunter.engine.pipeline import summary_rows
from anomaly_hunter.server import create_app

APP = create_app().test_client()


def read(cols, rows):
    df, types, _ = load_from_records(cols, rows)
    return df, types


def ledger(cols, rows):
    return is_ledger(*read(cols, rows))


def report(cols, rows):
    df, types, errors = load_from_records(cols, rows)
    return is_report(df, types, summary_rows(df), errors)


def scan(cols, rows):
    r = APP.post("/scan", json={"columns": cols, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def lines(n=10, cells=2):
    return [[f"Item {i}", *[1000 + 10 * i + c for c in range(cells)]] for i in range(n)]


def statement(big=None, total_off=None, text_at=None):
    rows = []
    for k in range(2):
        rows.append([f"Section {k}", "", ""])
        rows += [[f"Item {k}-{j}", 40000 + 1700 * j + 9000 * k, 39000 + 1700 * j + 9000 * k] for j in range(10)]
    if big:
        rows[5][1] = big
    if text_at:
        rows[text_at][2] = str(rows[text_at][2])
    if total_off is not None:
        rows.append(["Total", sum(r[1] for r in rows if r[1] != "") + total_off, sum(int(r[2]) for r in rows if r[2] != "")])
    return rows


@pytest.mark.parametrize("cols", [
    ["Date", "Description", "Debit", "Credit"], ["Credit", "Debit", "Description", "Date"],
    ["日期", "摘要", "借方", "贷方"], ["Date", "Libellé", "Débit", "Crédit"], ["Datum", "Buchungstext", "Soll", "Haben"],
    ["Fecha", "Concepto", "Importe"], ["Account", "Debit", "Credit"], ["Posting Date", "Details", "Balance"],
    ["Date", "Montant"], ["科目", "金额"], ["Konto", "Saldo"], ["Ref", "Amount"],
])
def test_a_ledger_is_known_by_its_headers_in_any_order_and_language(cols):
    rows = [[f"x{i}" if c not in ("Date", "Datum", "Fecha", "日期") else "2026-01-02" for c in cols] for i in range(6)]
    rows = [[v if not (c in ("Debit", "Credit", "Débit", "Crédit", "Soll", "Haben", "Amount", "Montant", "Importe", "Balance", "Saldo", "借方", "贷方", "金额") or c.startswith("Importe")) else 100 + i
             for c, v in zip(cols, r)] for i, r in enumerate(rows)]
    assert ledger(cols, rows)


def test_a_table_with_no_money_word_is_not_a_ledger_whatever_its_other_headers():
    assert not ledger(["Date", "Description", "Qty"], [["2026-01-0%d" % (i + 1), f"Bolt {i}", 5 + i] for i in range(9)])


def test_a_header_that_is_a_sentence_is_no_money_column():
    cols = ["Ageing bucket", "Expected credit loss", "Net carrying amount"]
    assert not ledger(cols, [[f"B{i}", 100 + i, 900 + i] for i in range(9)])
    assert ledger(["Ageing bucket", "Credit loss", "Net amount"], [[f"B{i}", 100 + i, 900 + i] for i in range(9)])


def test_a_chart_of_accounts_with_no_amounts_is_not_a_ledger():
    cols = ["Code", "Account Name", "Type", "Opening Debit", "Opening Credit"]
    assert not ledger(cols, [[1000 + i, f"Account {i}", "Asset", "", ""] for i in range(20)])


def test_a_money_column_needs_a_number_on_one_row_in_five():
    cols = ["Date", "Description", "Amount"]
    rows = lambda filled: [["2026-01-02", f"Sale {i}", 100 + i if i < filled else ""] for i in range(20)]
    assert ledger(cols, rows(4))
    assert not ledger(cols, rows(3))


def test_a_hundred_rows_and_a_money_column_are_a_ledger_whatever_the_headers_say():
    cols = ["Alpha", "Beta", "Gamma"]
    assert ledger(cols, [[f"r{i}", f"s{i}", 100 + i * 37 % 91 + 0.5] for i in range(100)])
    assert not ledger(cols, [[f"r{i}", f"s{i}", 100 + i * 37 % 91 + 0.5] for i in range(99)])


def test_two_ledger_words_need_one_of_them_to_be_money():
    assert not ledger(["Date", "Description", "Reference"], [["2026-01-02", f"a{i}", f"R{i}"] for i in range(9)] and
                      [["2026-01-02", f"a{i}", f"R{i}", 5] for i in range(9)][:0] or [["2026-01-02", f"a{i}", f"R{i}"] for i in range(9)])
    assert not ledger(["Date", "Description", "Total"], [["2026-01-02", f"a{i}", 7 + i] for i in range(9)])
    assert ledger(["Description", "Balance"], [[f"a{i}", 7 + i] for i in range(9)])
    assert not ledger(["Balance", "Qty"], [[7 + i, 3] for i in range(9)])


def test_a_statement_with_two_heading_rows_in_forty_is_a_report_and_in_forty_eight_is_not():
    cols = ["Line", "FY2025", "FY2024"]
    assert report(cols, [["Income", "", ""], ["Costs", "", ""]] + lines(38))
    assert not report(cols, [["Income", "", ""], ["Costs", "", ""]] + lines(46))
    assert not report(cols, [["Income", "", ""]] + lines(9))


def test_a_totals_row_an_excel_error_or_a_placeholder_is_no_heading_but_a_word_in_a_totals_row_is():
    cols = ["Line", "FY2025", "FY2024"]
    title = ["Income", "", ""]
    assert not report(cols, [title, ["Subtotal", "", ""]] + lines(38))
    assert report(cols, [title, ["Subtotal", "see note", "see note"]] + lines(38))
    assert not report(cols, [title, ["Bad", "#N/A", "#N/A"]] + lines(38))
    assert not report(cols, [["A", "ERROR", ""], ["B", "ERROR", ""], ["C", "ERROR", ""]] + lines(37))
    assert report(cols, [["A", "ERROR", ""], ["B", "ERROR", ""]] + lines(38))


def test_a_sheet_with_half_its_cells_empty_is_a_table_and_with_more_is_a_report():
    cols = ["Name", "A", "B", "C"]
    half = [[f"Row {i}", i, "", ""] for i in range(10)]
    assert not report(cols, half)
    half[3][0] = ""
    assert report(cols, half)


def test_two_blank_headers_in_eight_are_a_form_and_in_ten_are_not_and_one_alone_never_is():
    named = ["Name", "A", "B", "C", "D", "E", "F", "G", "H", "I"]
    rows = lambda n: [[f"Row {i}"] + [i] * (n - 1) for i in range(10)]
    assert report(named[:6] + ["", ""], rows(8))
    assert not report(named[:8] + ["", ""], rows(10))
    assert not report(named[:3] + [""], rows(4))


def test_a_table_with_no_header_row_is_not_a_form_because_the_pane_named_every_column_by_its_letter():
    """AH-395: the pane sends Column A, Column B... for a sheet with no header row (AH-298); a quarter of those names
    counted as blank headers, so a filled sales table was a form and its x100 Units and its copied row were not flagged."""
    letters = [f"Column {c}" for c in "ABCDE"]
    rows = [[f"2026-01-{1 + i:02d}", ["East", "West"][i % 2], 20 + i % 7, 2.5 + i % 4, 0] for i in range(30)]
    for r in rows:
        r[4] = round(r[2] * r[3], 2)
    assert not report(letters, rows)
    rows[7][2] *= 100
    rows[24] = list(rows[19])
    out = scan(letters, rows)
    assert 7 in {i for i, r in enumerate(out) if r.get("severity") in ("High", "Medium")}
    assert "Duplicate of row 20" in out[24]["reason"] or "Duplicate of row 21" in out[24]["reason"]


def test_letters_for_only_some_of_the_columns_are_still_blank_headers_of_a_form():
    rows = lambda n: [[f"Row {i}"] + [i] * (n - 1) for i in range(10)]
    assert report(["Name", "A", "B", "C", "D", "E", "Column G", "Column H"], rows(8))
    assert not report(["Name", "A", "B", "C", "D", "E", "F", "G", "Column I", "Column J"], rows(10))
    assert not report(["Column A", "Column B", "Column C", "Column D"], rows(4))


def test_a_contents_page_is_a_report_and_a_list_of_sheets_alone_is_not():
    rows = [[str(i), f"Note {i}", f"Notes {i}"] for i in range(9)]
    assert report(["Ref", "Contents", "Sheet"], rows)
    assert not report(["Ref", "Title", "Sheet"], rows)
    assert not report(["Ref", "Contents", "Page"], rows)


def test_a_ledger_laid_out_like_a_form_is_still_a_ledger():
    cols = ["Date", "Description", "Debit", "Credit"]
    rows = [["", f"Heading {i}", "", ""] if i % 3 == 0 else ["2026-01-02", f"Sale {i}", 100 + i, ""] for i in range(12)]
    assert ledger(cols, rows) and not report(cols, rows)


def test_a_ledger_with_no_date_laid_out_like_a_form_is_still_a_ledger():
    cols = ["Account", "Description", "Debit", "Credit"]
    rows = [["", f"Heading {i}", "", ""] if i % 3 == 0 else [f"Sales {i}", f"Sale {i}", 100 + i, ""] for i in range(12)]
    assert ledger(cols, rows) and not report(cols, rows)


def test_a_table_filled_to_its_edge_and_a_text_only_list_are_never_a_report():
    assert not report(["Item", "Price", "Stock"], [[f"Pen {i}", 3 + i, 40 + i] for i in range(12)])
    assert not report(["City", "Country"], [[f"Town {i}", "Spain"] for i in range(12)])
    assert not report(["Item", "Price"], [])


def test_a_statement_gets_no_limit_vote_and_no_card_and_the_same_numbers_in_a_ledger_do():
    form, books = scan(["Line", "FY2025", "FY2024"], statement(big=5300000)), scan(["Description", "Amount", "Prior"], statement(big=5300000))
    assert all(r["severity"] is None for r in form)
    assert books[5]["severity"] == "Medium" and books[5]["likely"] == {"Amount": 53000.0}


def test_a_report_still_says_a_number_typed_as_text_and_a_total_that_is_wrong_and_never_offers_a_fix():
    out = scan(["Line", "FY2025", "FY2024"], statement(total_off=500, text_at=3))
    said = {i: r for i, r in enumerate(out) if r["severity"]}
    assert set(said) == {3, 22}
    assert "typed as text" in said[3]["reason"] and said[3]["cells"] == ["FY2024"]
    assert "on the totals row" in said[22]["reason"] and "1043000" in said[22]["reason"]
    assert all(not r["likely"] and not r["maybe"] and not r["choices"] and not r["exact"] and not r["formula"] for r in said.values())


def test_a_report_with_everything_right_says_nothing_and_a_total_one_half_cent_out_is_still_said():
    assert all(r["severity"] is None for r in scan(["Line", "FY2025", "FY2024"], statement(total_off=0)))
    assert scan(["Line", "FY2025", "FY2024"], statement(total_off=0.01))[22]["severity"] == "Medium"


def test_the_profile_says_a_report_is_one_and_what_it_checks_and_a_ledger_does_not_say_it():
    r = APP.post("/profile", json={"columns": ["Line", "FY2025", "FY2024"], "rows": statement()}).get_json()
    assert r["lines"] == ["This sheet looks like a report, not a ledger, so Arcas only checks totals and numbers typed as text."]
    r = APP.post("/profile", json={"columns": ["Description", "Amount", "Prior"], "rows": statement()}).get_json()
    assert not r["about"]["report"] and "report" not in r["lines"][0]


def trial(date=False, unique=True, label="Particulars"):
    cols = (["Date"] if date else []) + [label, "Debit", "Credit"]
    rows = [[*(["2026-01-02"] if date else []), f"Account {i if unique else i % 3}", *([40000 + 1700 * i, ""] if i % 2 else ["", 40000 + 1700 * i])] for i in range(24)]
    rows[5][-2] = 5300000
    return cols, rows


def test_a_trial_balance_of_one_row_per_account_does_not_judge_one_account_by_the_others():
    assert not any(r.get("likely") or r.get("maybe") or r["severity"] for r in scan(*trial()))


def test_the_same_amounts_dated_or_one_account_to_many_rows_are_still_judged_by_their_column():
    for kw in ({"date": True}, {"unique": False}, {"label": "Line"}):
        assert any("weird limit" in r["reason"] for r in scan(*trial(**kw))), kw


def balances(month="2026-04-30", repeat=False, company=True, rate=False):
    cols = ["Company", "Month", "G/L acct", "Amount"] + (["Rate"] if rate else [])
    rows = []
    for c in range(3):
        for i in range(40):
            amount = (-1) ** i * round(10 ** (2 + 5 * (((i * 7 + c * 13) % 40) / 39) ** 4), 3)
            rows.append([f"Co {c}" if company else f"Co {c}-{i}", month if isinstance(month, str) else month[c], 100000 + (i % 5 if repeat else i), amount, *([5 + i % 7] if rate else [])])
    rows[50][3] = 90000000
    if rate:
        rows[50][4] = 900
    return cols, rows


def weird(cols, rows, column="Amount"):
    return any(f"{column} weird limit" in r["reason"] for r in scan(cols, rows))


def test_a_list_of_balances_one_row_per_account_in_each_company_is_not_one_population_of_amounts():
    assert not weird(*balances())


def test_balances_of_other_months_accounts_on_many_rows_or_a_row_to_itself_are_still_judged():
    for kw in ({"month": ["2026-04-30", "2026-05-31", "2026-06-30"]}, {"repeat": True}, {"company": False}):
        assert weird(*balances(**kw)), kw


def test_a_list_of_balances_still_judges_a_column_that_is_not_money():
    assert weird(*balances(rate=True), "Rate")


def test_a_statement_reads_the_same_with_or_without_blank_spacer_columns_even_where_they_load_as_numbers():
    rows = [[f"Line {i}", 1000 + 37 * i, 900 + 41 * i] for i in range(12)]
    spaced = [[a, None, b, None, c] for a, b, c in rows]
    df, types, errors = load_from_records(["Item", "", "FY2024", "", "FY2023"], spaced)
    plain = report(["Item", "FY2024", "FY2023"], rows)
    assert report(["Item", "", "FY2024", "", "FY2023"], spaced) == plain
    types = {c: "number" if c != "Item" else t for c, t in types.items()}  # AH-415 fix round 2: a KeyError when typed number
    assert is_report(df, types, summary_rows(df), errors) == plain


def test_a_short_ledger_read_by_its_long_headers_with_two_section_headings_is_still_checked_in_full():
    rows = [[f"2026-03-{k + 1:02d}", 100 + k * 7, "x"] for k in range(24)]
    rows[9][1] = 17000
    rows.insert(3, ["Section A", None, None])
    rows.insert(7, ["Section B", None, None])
    out = scan(["Record Date", "Transaction Today Amt", "Note"], rows)
    assert out[11]["severity"] in ("Medium", "High") and "17000" in out[11]["reason"]
    assert not report(["Record Date", "Transaction Today Amt", "Note"], rows)


def test_the_same_amounts_under_headers_that_do_not_read_as_a_ledger_with_two_section_headings_are_still_a_report():
    rows = [[f"Item {k}", 100 + k * 7, "x"] for k in range(24)]
    rows.insert(3, ["Section A", None, None])
    rows.insert(7, ["Section B", None, None])
    assert report(["Line", "Value", "Note"], rows)


def test_a_row_with_an_excel_error_in_one_cell_and_a_word_in_another_is_no_heading_and_its_error_is_said():
    rows = [[f"S{k}", 10 + k, 20 + k] for k in range(18)] + [["M1", "#DIV/0!", "abc"], ["M2", "#DIV/0!", "abc"]]
    cols = ["Sample", "A", "B"]
    assert not report(cols, rows)
    out = scan(cols, rows)
    assert all("Excel error #DIV/0! in A" in out[i]["reason"] for i in (18, 19))


def memo_balances():
    cols = ["Company", "Month", "G/L acct", "Memo", "Amount"]
    rows = [["Co 0", "2026-04-30", 100000 + a, kind, 100 + 7 * a + (3 if kind == "Posted" else 0)] for a in range(20) for kind in ("Posted", "Pending")]
    rows[11][4] = 90000000
    return cols, rows


def test_a_memo_that_only_tells_two_rows_of_one_account_apart_does_not_make_the_list_one_row_per_account():
    assert weird(*memo_balances())


def test_a_list_whose_company_column_is_headed_entity_is_still_one_row_per_account_in_each():
    cols, rows = balances()
    cols[0] = "Entity"
    assert not weird(cols, rows)


def test_a_report_whose_total_row_fills_only_one_of_its_two_years_still_says_a_wrong_total():
    cols = ["Line", "FY2025", "FY2024"]
    rows = [["Revenue", "", ""]] + [[f"Item {i}", 100 + i * 10, 90 + i * 9] for i in range(9)] + [["Expenses", "", ""]]
    rows += [[f"Cost {i}", 50 + i * 3, 40 + i * 2] for i in range(9)]
    rows.append(["Total", sum(r[1] for r in rows if r[1] != "") + 45, None])
    assert report(cols, rows)
    out = scan(cols, rows)
    assert out[-1]["severity"] in ("Medium", "High") and "FY2025" in out[-1]["reason"] and not out[-1].get("likely")


def test_a_report_with_section_headings_still_says_total_assets_that_is_not_liabilities_plus_equity():
    rows = [["Assets", None], ["Cash", 60], ["Receivables", 40], ["Total Assets", 110], ["Liabilities", None], ["Payables", 60],
            ["Total Liabilities", 60], ["Equity", None], ["Capital", 40], ["Total Equity", 40]]
    assert report(["Line", "FY2025"], rows)
    assert "Total Assets is 110 but Total Liabilities 60 + Total Equity 40 make 100, off by 10" in scan(["Line", "FY2025"], rows)[3]["reason"]


def test_a_two_year_report_says_total_assets_only_for_the_year_that_is_off():
    rows = [["Assets", None, None], ["Cash", 60, 50], ["Receivables", 40, 30], ["Total Assets", 110, 80], ["Liabilities", None, None],
            ["Payables", 60, 50], ["Total Liabilities", 60, 50], ["Equity", None, None], ["Capital", 40, 30], ["Total Equity", 40, 30]]
    out = scan(["Line", "FY2025", "FY2024"], rows)
    assert "Total Assets is 110 but Total Liabilities 60 + Total Equity 40 make 100" in out[3]["reason"] and "80 but" not in out[3]["reason"]



def saved_weird_high(cols, rows, high):
    r = APP.post("/scan", json={"columns": cols, "rows": rows, "strength": 5, "limits": {"Amount": [-1e9, high, -1e9, high]}})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def test_a_weird_high_the_user_saved_on_a_one_period_account_listing_is_still_judged():
    rows = [[f"Co {c}", f"Acct {i}", 10 + (i * 7) % 60] for c in range(3) for i in range(10)]
    rows[5][2] = 200
    out = saved_weird_high(["Company", "Account", "Amount"], rows, 100)
    assert "Amount weird limit" in out[5]["reason"] and out[5]["severity"] in ("Medium", "High")
    assert not out[5].get("likely") and not out[5].get("maybe")


def test_the_same_account_listing_with_a_saved_limit_nobody_crosses_says_nothing():
    rows = [[f"Co {c}", f"Acct {i}", 10 + (i * 7) % 60] for c in range(3) for i in range(10)]
    rows[5][2] = 200
    assert all(r["severity"] is None for r in saved_weird_high(["Company", "Account", "Amount"], rows, 500))


def test_limits_sent_back_as_the_engine_suggested_them_are_not_a_users_saved_limits():
    # the fix checker re-scans with every limit the first scan used: an account amount column the engine exempts from
    # its own weird limit stayed exempt on the first scan but was judged on the re-scan (Service Revenue 36500 flagged)
    from anomaly_hunter.server import create_app
    body = {"columns": ["", "Debit", "Credit"], "strength": 5, "rows": [
        ["Retained Earnings", "", 6100], ["Service Revenue", "", 36500], ["Interest Revenue", "", 600],
        ["Salaries Expense", 18360, ""], ["Rent Expense", 1200, ""], ["Utilities Expense", 500, ""],
        ["Supplies Expense", 300, ""], ["Depreciation Expense", 900, ""], ["Insurance Expense", 650, ""],
        ["Advertising Expense", 400, ""], ["Telephone Expense", 250, ""], ["Repairs Expense", 300, ""]]}
    app = create_app().test_client()
    first = app.post("/scan", json=body).get_json()
    again = app.post("/scan", json={**body, "limits": first["suggested_limits"]}).get_json()
    assert [r["reason"] for r in again["rows"]] == [r["reason"] for r in first["rows"]]
