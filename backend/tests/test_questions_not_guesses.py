"""AH-387: a fix is written only where the sheet's own arithmetic proves it; everything else is a question. On 40 real
GitHub and Treasury ledgers a limit built from other rows' amounts called an honest 266,129.69 "weird (limit 8000)" Medium,
a line number added to a quarter was a "running balance", a year had a "sign slip", a vendor in capitals was rewritten, and a
QuickBooks export's account headings and "Beginning Balance" rows were blanks and bad dates. Synthetic sheets only."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bench"))
import blind_ledgers

SURE = ("High", "Medium")
AMOUNTS = [15, 120, 340.5, 560, 780.25, 910, 1500, 2200, 3100, 450, 230, 640, 275, 380, 60, 25, 190, 85, 70, 800]


def pane(columns, rows):
    return blind_ledgers.scan([{"name": "x", "grid": [columns] + [["" if v is None else v for v in r] for r in rows]}])[0]


def scan(columns, rows):
    return pane(columns, rows)["res"]["rows"]


def ledger(amount_at=None, rows=40):
    out = [[f"2026-03-{k % 28 + 1:02d}", f"Account {k % 6}", f"Memo {k}", AMOUNTS[k % 20]] for k in range(rows)]
    for i, v in (amount_at or {}).items():
        out[i][3] = v
    return ["Date", "Account", "Memo", "Amount"], out


def guessed(row):
    return bool(row.get("likely") or row.get("maybe")) or "(maybe" in row["reason"] or "(likely" in row["reason"]


def test_a_ledger_value_unusual_only_in_size_is_a_low_question_with_no_guess():
    for v in (36500, 410000, 31000, 640000):
        out = scan(*ledger({20: v}))
        assert out[20]["severity"] == "Low" and "weird limit" in out[20]["reason"] and not guessed(out[20]), (v, out[20])


def test_the_same_slip_in_a_table_that_is_no_ledger_is_still_a_sure_flag_with_its_guess():
    rows = [[f"S{k}", AMOUNTS[k % 20], AMOUNTS[(k + 7) % 20]] for k in range(40)]
    rows[20][1] = 36500
    out = scan(["Sample", "Weight", "Height"], rows)
    assert out[20]["severity"] in SURE and guessed(out[20]), out[20]


def test_a_ledger_amount_the_rows_own_balance_proves_still_gets_its_card():
    rows = [[f"2026-03-{k + 1:02d}", f"Entry {k}", 100.0 * (k % 5 + 1), 0.0] for k in range(30)]
    total = 0.0
    for r in rows:
        total += r[2]
        r[3] = total
    rows[12][3] = rows[12][3] * 10
    out = scan(["Date", "Description", "Amount", "Balance"], rows)
    assert out[12]["severity"] in SURE and out[12].get("likely"), out[12]


def test_line_numbers_quarters_and_years_on_a_ledger_are_no_money():
    rows = [[f"2026-0{k % 9 + 1}-15", 2026, 1, k % 40 + 1 + (k % 40 >= 30), AMOUNTS[k % 20]] for k in range(120)]
    rows[40][1], rows[40][2] = 1, 2026
    out = scan(["record_date", "record_fiscal_year", "record_fiscal_quarter", "src_line_nbr", "transaction_today_amt"], rows)
    said = " ".join(r["reason"] for r in out)
    assert "does not follow the row above" not in said and "each other's column" not in said, said
    assert not [r for r in out if set((r.get("likely") or {}) | (r.get("maybe") or {})) & {"record_fiscal_year", "record_fiscal_quarter", "src_line_nbr"}]


def test_a_column_named_for_money_is_never_read_as_a_label():
    rows = [[f"2026-03-{k % 28 + 1:02d}", k + 1, 100.0 + 10 * k, 5 * (k % 7)] for k in range(40)]
    rows[20][2] = 5000.0
    out = scan(["Date", "Line No", "Total", "Fee"], rows)
    assert out[20]["severity"] in ("Low", "Medium", "High") and "Total" in out[20]["reason"]


def test_a_variant_of_a_vendor_in_capitals_or_spaces_on_a_ledger_is_a_low_note_with_no_card():
    rows = [[f"2026-03-{k % 28 + 1:02d}", ["Transport Charbonneau", "Acme Corp", "Widget Co", "Bank card"][k % 4], AMOUNTS[k % 20]] for k in range(40)]
    rows[7][1], rows[10][1] = "TRANSPORT CHARBONNEAU", "bank card"
    out = scan(["Date", "Vendor", "Amount"], rows)
    for i in (7, 10):
        assert out[i]["severity"] == "Low" and not out[i].get("likely") and not out[i].get("exact") and not out[i].get("maybe"), out[i]


def test_the_same_variant_in_a_list_that_is_no_ledger_is_still_rewritten():
    rows = [[["Red", "Green", "Blue", "Amber"][k % 4], k % 9] for k in range(40)]
    rows[7][0] = "red "
    out = scan(["Colour", "Level"], rows)
    assert out[7]["severity"] in SURE and out[7].get("likely") == {"Colour": "Red"}, out[7]


def quickbooks(blank_memo_at=()):
    rows, balance = [], 1000.0
    for acct in ("Cash in Bank", "Petty Cash"):
        rows += [[acct, None, None, None, None], [None, "Beginning Balance", None, None, balance]]
        for k in range(14):
            balance = round(balance - AMOUNTS[k], 2)
            rows.append([None, f"10/{k + 1:02d}/2018", "Check", -AMOUNTS[k], balance])
        rows.append([f"Total for {acct}", None, None, None, balance])
    for i in blank_memo_at:
        rows[i][2] = None
    return ["Account", "Date", "Type", "Amount", "Balance"], rows


def test_a_quickbooks_headings_and_beginning_balances_are_layout_not_blanks_or_bad_dates():
    out = scan(*quickbooks())
    layout = [0, 1, 17, 18]
    assert not [(i, out[i]["reason"]) for i in layout if out[i]["severity"] in ("Low", "Medium", "High")], [out[i] for i in layout]


def cash_book():
    cols = ["record_date", "parent_id", "classification_id", "classification_desc", "gross_rcpt_amt", "gross_outly_amt", "dfct_sur_amt", "src_line_nbr", "data_type_cd", "sequence_number_cd"]
    rows, line = [], 0
    for s, (head, year) in enumerate(((100, "FY 2025"), (200, "FY 2026")), 1):
        line += 1
        rows.append(["2026-10-31", None, head, year, None, None, None, line, "S", s])
        for k in range(12):
            line += 1
            got, paid = 1000.0 + 37 * k, 1500.0 + 23 * k
            rows.append(["2026-10-31", head, head + k + 1, f"Month {k + 1}", got, paid, paid - got, line, "D", s + (k + 1) / 100])
    return cols, rows


def test_a_cash_books_section_headings_that_its_rows_name_as_parent_are_layout_not_blanks():
    out = scan(*cash_book())
    assert not [(i, out[i]["reason"]) for i in (0, 13) if out[i]["severity"] in SURE], [out[0], out[13]]


def test_a_cash_book_row_with_its_amounts_wiped_or_one_left_out_is_still_flagged():
    cols, rows = cash_book()
    rows[5][4:7] = [None, None, None]
    rows[8][1], rows[8][4:7] = None, [None, None, None]
    rows[13][5] = 1234.0
    rows[20][4] = None
    out = scan(cols, rows)
    assert all(out[i]["severity"] in SURE for i in (5, 8, 13, 20)), [out[i] for i in (5, 8, 13, 20)]


def test_a_blank_in_an_optional_text_column_of_a_ledger_is_low_and_a_blank_amount_is_still_sure():
    cols, rows = ["Date", "Account", "Reference", "Amount"], [[f"2026-03-{k % 28 + 1:02d}", f"Account {k % 6}", f"REF-{k}", AMOUNTS[k % 20]] for k in range(40)]
    rows[9][2], rows[21][3] = None, None
    rows[30] = [None, None, None, 500.0]
    out = scan(cols, rows)
    assert out[9]["severity"] == "Low" and out[21]["severity"] in SURE and out[30]["severity"], (out[9], out[21], out[30])


def test_a_money_column_whose_header_has_a_year_in_it_keeps_its_running_balance():
    rows, total = [], 5000
    for k in range(40):
        total += 100 * (k % 5 + 1)
        rows.append([f"2026-03-{k % 28 + 1:02d}", f"Entry {k}", 100 * (k % 5 + 1), total])
    rows[20][3] += 70
    out = scan(["Date", "Memo", "Amount", "Balance FY"], rows)
    assert out[20]["severity"] in SURE and "Balance FY" in out[20]["reason"], out[20]


def test_a_column_of_decimals_named_for_a_month_is_money_not_a_label():
    rows, stock = [], 100.5
    for k in range(40):
        got, sold = round(10.5 + 2.25 * (k % 5), 2), round(8.25 + 1.5 * (k % 4), 2)
        stock = round(stock + got - sold, 2)
        rows.append([f"2026-03-{k % 28 + 1:02d}", f"Entry {k}", round(got - sold, 2), got, sold, stock])
    rows[20][5] = round(rows[20][5] + 11.5, 2)
    out = scan(["Date", "Memo", "Amount", "In Month", "Out Month", "Stock Month"], rows)
    assert out[20]["severity"] in SURE and "does not follow the row above" in out[20]["reason"], out[20]


def test_a_ledger_quantity_slip_the_rows_own_arithmetic_solves_is_still_a_sure_flag_with_its_card():
    rows = [[f"2026-03-{k % 28 + 1:02d}", f"Item {k}", k % 7 + 2, 12.5 + k % 6, round((k % 7 + 2) * (12.5 + k % 6), 2)] for k in range(40)]
    rows[20][2] = 90
    out = scan(["Date", "Description", "Quantity", "Price", "Amount"], rows)
    assert out[20]["severity"] in SURE and (out[20].get("likely") or out[20].get("choices")), out[20]


def test_a_plain_table_keeps_its_running_count_and_its_year_column_judged():
    rows = [[f"S{k}", 2026, 1, k % 30 + 1 + (k % 30 >= 20), 100 + k % 9] for k in range(60)]
    out = scan(["sample", "fiscal_year", "fiscal_quarter", "line_nbr", "reading"], rows)
    assert "does not follow the row above" in " ".join(r["reason"] for r in out)


def test_a_plain_tables_one_cell_row_and_blank_text_cell_are_still_flagged():
    rows = [[["Red", "Green", "Blue", "Amber"][k % 4], k % 9, f"note {k}"] for k in range(40)]
    rows[12] = ["Red", None, None]
    rows[25][2] = None
    out = scan(["Colour", "Level", "Notes"], rows)
    assert out[12]["severity"] and out[25]["severity"] in SURE, (out[12], out[25])


def test_a_lone_blank_in_a_free_text_column_and_two_in_a_repeated_category_of_a_ledger_are_low_but_a_lone_category_blank_is_sure():
    cols = ["Date", "Account", "Reference", "Dept", "Amount"]
    rows = [[f"2026-03-{k % 28 + 1:02d}", f"Account {k % 6}", f"REF-{k}", ["Ops", "Sales"][k % 2], AMOUNTS[k % 20]] for k in range(40)]
    rows[9][2], rows[14][3], rows[22][3] = None, None, None
    out = scan(cols, rows)
    assert out[9]["severity"] == "Low" and out[14]["severity"] == "Low" and out[22]["severity"] == "Low", (out[9], out[14], out[22])
    rows[14][3] = "Ops"
    assert scan(cols, rows)[22]["severity"] in SURE


def test_two_blank_text_cells_in_a_plain_table_and_two_blank_amounts_in_a_ledger_are_each_still_flagged():
    rows = [[["Red", "Green", "Blue", "Amber"][k % 4], k % 9, f"note {k}"] for k in range(40)]
    rows[12][2], rows[25][2] = None, None
    out = scan(["Colour", "Level", "Notes"], rows)
    assert out[12]["severity"] in SURE and out[25]["severity"] in SURE, (out[12], out[25])
    cols, rows = ["Date", "Account", "Reference", "Amount"], [[f"2026-03-{k % 28 + 1:02d}", f"Account {k % 6}", f"REF-{k}", AMOUNTS[k % 20]] for k in range(40)]
    rows[9][3], rows[21][3] = None, None
    out = scan(cols, rows)
    assert out[9]["severity"] in SURE and out[21]["severity"] in SURE, (out[9], out[21])


def test_a_ledger_whose_amounts_are_all_alike_still_calls_a_tenfold_one_a_sure_slip_with_its_card():
    rows = [[f"2026-03-{k % 28 + 1:02d}", f"Account {k % 6}", f"Memo {k}", 100 + 3 * (k % 10)] for k in range(40)]
    rows[20][3] = 1300
    out = scan(["Date", "Account", "Memo", "Amount"], rows)
    assert out[20]["severity"] in SURE and guessed(out[20]), out[20]


def test_a_year_and_a_balance_make_an_amortization_schedule_a_ledger_whose_odd_balance_is_a_question():
    balance, rows = 864000, []
    for k in range(14):
        rows.append([2021 + k, 133404, round(balance * 0.07), balance])
        balance = max(balance - 120000 + 9000 * k, 2000 - k)
    rows[8][3] = 20290
    out = scan(["Year", "Payment", "Interest", "Balance"], rows)
    assert not guessed(out[8]) and out[8]["severity"] != "Medium", out[8]


def test_a_ledger_with_few_rows_is_never_given_a_maybe_for_an_odd_price():
    rows = [["May 1", "Beginning Inventory", 150, 300, 45000], ["May 6", "Purchase", 350, 350, 122500], ["May 17", "Purchase", 80, 450, 36000],
            ["May 25", "Purchase", 100, 458, 45800], ["May 30", "Sold", 300, 4100, 420000]]
    out = scan(["Date", "Description", "Qty", "Price per Unit", "Total Amount"], rows)
    assert out[4]["severity"] and not guessed(out[4]), out[4]


def test_a_wide_ledger_price_the_rows_arithmetic_solves_is_still_a_sure_flag_with_its_card():
    prices = [0.05, 0.8, 2.5, 12, 45, 90, 200, 7.5]
    rows = [[f"2026-03-{k % 28 + 1:02d}", f"Item {k}", k % 9 + 1, prices[k % 8], round((k % 9 + 1) * prices[k % 8], 2)] for k in range(40)]
    rows[20][3] = rows[20][3] * 10
    out = scan(["Date", "Description", "Quantity", "Price", "Amount"], rows)
    assert out[20]["severity"] in SURE and (out[20].get("likely") or out[20].get("choices")), out[20]


def test_a_big_debit_with_no_card_is_a_low_question_with_no_guess():
    debits = [5, 8, 12, 15, 18, 22, 25, 30, 34, 40, 48, 60, 75, 90, 3000]
    rows = [[f"2026-03-{k + 1:02d}", f"Payee {k}", d, None] for k, d in enumerate(debits)] + [["2026-03-20", "Payee 15", None, 1700]]
    out = scan(["Date", "Payee", "Debit", "Credit"], rows)
    assert out[14]["severity"] == "Low" and "Debit weird limit" in out[14]["reason"] and not guessed(out[14]), out[14]


def test_a_lone_minus_the_balance_proves_in_a_wide_ledger_still_gets_its_card():
    rows, total = [], 5000.0
    for k in range(40):
        amount = [15, 120, 340.5, 560, 3100, 25, 60, 780.25][k % 8]
        total = round(total + amount, 2)
        rows.append([f"2026-03-{k % 28 + 1:02d}", f"Entry {k}", amount, total])
    rows[20][2] = -rows[20][2]
    out = scan(["Date", "Memo", "Amount", "Balance"], rows)
    assert out[20]["severity"] in SURE and out[20].get("likely") == {"Amount": -rows[20][2]}, out[20]


NARROW = [180, 215.5, 240, 265.25, 290, 310, 335.75, 360, 385, 410.5, 205, 255, 300, 345, 395]
ACCOUNTS = ["Cash", "Receivables", "Inventory", "Prepaid rent", "Equipment", "Payables", "Accrued wages", "Loan", "Capital", "Retained earnings",
            "Sales", "Cost of sales", "Wages", "Rent", "Utilities", "Insurance", "Depreciation", "Interest", "Supplies", "Travel"]


def narrow_ledger(v):
    rows = [[f"2026-03-{k % 28 + 1:02d}", f"Account {k % 6}", f"Memo {k}", NARROW[k % 15]] for k in range(40)]
    rows[20][3] = v
    return ["Date", "Account", "Memo", "Amount"], rows


def trial_balance(v, cols=("Account", "Account Name", "Tax Code", "Beginning Balance", "Ending Balance"), names=ACCOUNTS):
    rows = [[1000 + 10 * k, n, ["GST", "N/A"][k % 2], NARROW[k % 15] * 1000, NARROW[(k + 3) % 15] * 1000] for k, n in enumerate(names)]
    rows[10][4] = v
    return list(cols), rows


def test_a_ledger_value_unusual_only_in_size_with_no_typo_pattern_is_a_low_question_even_in_a_narrow_column():
    for v in (4.99, 2352.65):
        out = scan(*narrow_ledger(v))
        assert out[20]["severity"] == "Low" and "weird limit" in out[20]["reason"] and not guessed(out[20]), (v, out[20])


def test_a_narrow_ledger_value_with_a_typo_pattern_card_is_still_a_sure_flag():
    out = scan(*narrow_ledger(1950))
    assert out[20]["severity"] in SURE and out[20].get("likely") == {"Amount": 195}, out[20]


def test_a_trial_balance_with_no_date_is_an_accounting_sheet_whose_value_unusual_only_in_size_is_a_low_question():
    out = scan(*trial_balance(9876543))
    assert out[10]["severity"] == "Low" and "Ending Balance weird limit" in out[10]["reason"] and not guessed(out[10]), out[10]


def test_the_same_list_with_no_account_or_no_money_header_stays_a_sure_flag():
    for cols in (("Code", "Item", "Group", "Start Balance", "End Balance"), ("Account", "Account Name", "Tax Code", "Start Weight", "End Weight")):
        out = scan(*trial_balance(9876543, cols))
        assert out[10]["severity"] in SURE, (cols, out[10])


def test_a_customer_list_whose_account_column_repeats_a_few_types_is_no_trial_balance_and_stays_a_sure_flag():
    rows = [[f"C{k:03d}", ["Savings", "Checking", "Loan"][k % 3], k % 9 + 18, NARROW[k % 15] * 10] for k in range(40)]
    rows[20][3] = 98765.43
    out = scan(["Customer", "Account Type", "Age", "Balance"], rows)
    assert out[20]["severity"] in SURE and "Balance weird limit" in out[20]["reason"], out[20]


def test_a_minus_sign_under_a_ledger_columns_floor_of_zero_is_still_a_sure_flag_not_a_question_of_size():
    rows = [[f"2026-03-{k % 28 + 1:02d}", f"Memo {k}", NARROW[k % 15], None] if k % 2 else [f"2026-03-{k % 28 + 1:02d}", f"Memo {k}", None, NARROW[k % 15]]
            for k in range(40)]
    rows[5][2], rows[25][2] = -rows[5][2], -rows[25][2]
    out = scan(["Date", "Memo", "Debit", "Credit"], rows)
    assert out[5]["severity"] in SURE and "Debit weird limit" in out[5]["reason"], out[5]


def test_a_big_minus_in_a_ledger_column_that_writes_its_own_minus_signs_is_still_a_low_question():
    cols, rows = narrow_ledger(-2352.65)
    for k in (3, 9, 15, 27, 33, 39):
        rows[k][3] = -rows[k][3]
    out = scan(cols, rows)
    assert out[20]["severity"] == "Low" and "Amount weird limit" in out[20]["reason"] and not guessed(out[20]), out[20]


def test_a_minus_sign_in_a_ledger_column_whose_amounts_span_a_hundredfold_is_still_a_low_question():
    out = scan(*ledger({5: -2200, 25: -3100}))
    assert all(out[k]["severity"] == "Low" and "Amount weird limit is 0" in out[k]["reason"] and not guessed(out[k]) for k in (5, 25)), [out[5], out[25]]


def two_sided(debits):
    rows = [[f"2026-03-{k % 28 + 1:02d}", f"Memo {k}", NARROW[k % 15], None] if k % 2 else [f"2026-03-{k % 28 + 1:02d}", f"Memo {k}", None, NARROW[k % 15]]
            for k in range(40)]
    for k, v in debits.items():
        rows[k][2] = v
    return ["Date", "Memo", "Debit", "Credit"], rows


def test_the_same_minus_written_twice_in_a_ledger_column_is_no_lone_sign_slip():
    out = scan(*two_sided({5: -310, 25: -310}))
    assert all(out[k]["severity"] not in SURE for k in (5, 25)), [out[5], out[25]]


def test_a_big_debit_under_a_label_whose_two_other_rows_hold_one_steady_amount_is_a_sure_flag():
    cols, rows = two_sided({5: 3100})
    for k in (5, 17, 29):
        rows[k][1] = "Office rent"
    rows[17][2] = rows[29][2] = 310
    assert scan(cols, rows)[5]["severity"] in SURE


def test_a_big_debit_under_a_label_with_one_other_row_or_two_far_apart_is_still_a_low_question():
    for others in ((310,), (215.5, 335.75)):
        cols, rows = two_sided({5: 3100})
        rows[5][1] = "Office rent"
        for k, v in zip((17, 29), others):
            rows[k][1], rows[k][2] = "Office rent", v
        out = scan(cols, rows)
        assert out[5]["severity"] == "Low" and not guessed(out[5]), (others, out[5])


def test_a_big_debit_whose_credit_line_beside_it_on_the_same_date_is_a_hundredth_of_it_is_a_sure_flag():
    cols, rows = two_sided({5: 31000})
    rows[6][0], rows[6][2], rows[6][3] = rows[5][0], None, 310
    assert scan(cols, rows)[5]["severity"] in SURE


def test_the_same_credit_line_on_another_date_proves_nothing_and_the_debit_is_a_low_question():
    cols, rows = two_sided({5: 31000})
    rows[6][0], rows[6][2], rows[6][3] = "2026-03-27", None, 310
    out = scan(cols, rows)
    assert out[5]["severity"] == "Low" and not guessed(out[5]), out[5]


def test_an_opening_label_late_in_the_sheet_makes_a_big_debit_a_sure_flag_but_a_label_that_only_names_capital_does_not():
    for memo, sure_flag in (("Opening deposit", True), ("Interest on capital", False)):
        cols, rows = two_sided({5: 3100})
        rows[5][1] = memo
        out = scan(cols, rows)
        assert (out[5]["severity"] in SURE) is sure_flag and out[5]["severity"] in SURE + ("Low",), (memo, out[5])


def test_a_big_debit_under_a_steady_label_is_sure_only_where_it_is_that_amount_times_10_100_or_1000():
    # AH-423: a yearly Rent 3720 among monthly 310s is twelve of them, no slip; 3100 is a zero too many
    for v, sure_flag in ((3720, False), (3100, True), (31000, True)):
        cols, rows = two_sided({5: v})
        for k in (5, 17, 29):
            rows[k][1] = "Office rent"
        rows[17][2] = rows[29][2] = 310
        out = scan(cols, rows)
        assert (out[5]["severity"] in SURE) is sure_flag and out[5]["severity"] in SURE + ("Low",), (v, out[5])


def test_a_capital_contribution_late_in_the_sheet_is_a_low_question_but_a_late_opening_is_sure():
    for memo, sure_flag in (("Owner capital", False), ("Capital contribution", False), ("Interest on the opening loan", False),
                            ("Opening deposit", True)):
        cols, rows = two_sided({25: 3100})
        rows[25][1] = memo
        out = scan(cols, rows)
        assert (out[25]["severity"] in SURE) is sure_flag and out[25]["severity"] in SURE + ("Low",), (memo, out[25])


def written(row):
    """Every value a card of this row would type: the engine's sure fix, its exact one and its guess."""
    return {**(row.get("likely") or {}), **(row.get("exact") or {}), **(row.get("maybe") or {})}


def journal(names, header=("Account", "Debit", "Credit")):
    """AH-449: a journal of balanced two-line entries, no date column: the names go down the Account column in order."""
    rows = []
    for k in range(0, len(names), 2):
        rows += [[names[k], 100 + 10 * k, None], [names[k + 1], None, 100 + 10 * k]]
    return list(header[:1]) + list(header[1:]), rows


def test_a_capitals_only_difference_in_a_debit_credit_journal_with_no_date_is_at_most_a_note_with_no_card():
    for header in (("Account", "Debit", "Credit"), ("Account", "Dr", "Cr")):
        out = scan(*journal(["Cash", "Sales", "cash", "Rent"], header))
        assert not written(out[2]) and out[2]["severity"] not in SURE, (header, out[2])


def test_a_label_written_only_in_lowercase_among_capitalised_ones_in_a_journal_with_no_date_gets_no_card():
    out = scan(*journal(["Cash", "Sales", "Rent", "wages", "Cash", "Sales"]))
    assert not written(out[3]) and out[3]["severity"] not in SURE, out[3]


def test_a_real_misspelling_in_a_debit_credit_journal_with_no_date_keeps_its_question():
    rows = [["Rent", 50 + k, None] if k % 2 == 0 else ["Cash", None, 50 + k - 1] for k in range(12)]
    rows[4][0] = "Rnet"
    out = scan(["Account", "Debit", "Credit"], rows)
    assert out[4].get("maybe") == {"Account": "Rent"}, out[4]


def test_a_capitals_only_difference_in_a_list_with_no_debit_credit_pair_is_still_rewritten():
    rows = [[["Cash", "Sales", "Rent", "Wages"][k % 4], 10 + k] for k in range(40)]
    rows[6][0] = "cash"
    out = scan(["Account", "Amount"], rows)
    assert out[6].get("likely") == {"Account": "Cash"}, out[6]


def workings(costs, total=True):
    rows = [[name, c] for name, c in zip(("Plant", "Fittings", "Tools", "Van", "Desk"), costs)]
    return ["Item", "Cost"], rows + ([["Total", sum(costs)]] if total else [])


def test_the_biggest_correct_number_of_a_workings_sheet_with_3_or_4_numbers_is_no_medium_flag_and_writes_nothing():
    for costs in ((243000, 18000, 9500), (243000, 18000, 9500, 12000)):
        out = scan(*workings(costs))
        assert out[0]["severity"] in (None, "Low", "Noted") and not written(out[0]), (costs, out[0])
        assert "(maybe" not in out[0]["reason"] and "(likely" not in out[0]["reason"], out[0]


def test_a_value_odd_only_in_size_writes_no_digit_drop_card_in_a_column_of_under_5_numbers():
    rows = [["Plant", 243000], ["Fittings", 18000], ["Tools", 9500], ["Van", 12000]]
    out = scan(["Item", "Cost"], rows)
    assert not written(out[0]) and "(maybe" not in out[0]["reason"] and "(likely" not in out[0]["reason"], out[0]


def test_a_value_odd_only_in_size_in_a_column_of_5_numbers_keeps_its_guess():
    rows = [["Plant", 243000], ["Fittings", 18000], ["Tools", 9500], ["Van", 12000], ["Desk", 7000]]
    out = scan(["Item", "Cost"], rows)
    assert out[0]["severity"] in SURE and written(out[0]), out[0]


def entry_journal(accounts, header=("Entry", "Account", "Dr", "Cr")):
    """AH-449 round 1: a journal numbered by entry, no date: the accounts go down the Account column in order, two lines an entry."""
    rows = []
    for k in range(0, len(accounts), 2):
        rows += [[k // 2 + 1, accounts[k], 100 + 10 * k, None], [k // 2 + 1, accounts[k + 1], None, 100 + 10 * k]]
    return list(header), rows


def test_a_capital_in_the_middle_of_a_name_only_is_no_card_even_in_a_journal_numbered_by_entry():
    names = ["Inventory", "Bank Loan", "Office Expenses", "Bank Account", "Salaries", "Accounts Payable", "Donations", "Bank account", "Fundraising", "Accounts payable"]
    out = scan(*entry_journal(names))
    assert not written(out[7]) and not written(out[9]) and out[7]["severity"] not in SURE and out[9]["severity"] not in SURE, (out[7], out[9])


def test_a_lowercase_first_letter_in_a_journal_numbered_by_entry_keeps_its_capitals_card_where_a_bare_list_does_not():
    names = ["Cash", "Sales", "Rent", "Cash", "Wages", "Sales", "Cash", "Rent"]
    names[6] = "cash"
    out = scan(*entry_journal(names))
    assert written(out[6]) == {"Account": "Cash"}, out[6]
    out = scan(*journal(names))
    assert not written(out[6]), out[6]


TINY = ["Date", "Account", "Debit", "Credit"]


def test_a_slip_the_entrys_own_balance_proves_stays_a_sure_flag_in_a_column_of_4_numbers_where_a_bare_size_does_not():
    base = [["2024-05-01", "Cash", 4000.0, None], ["2024-05-01", "Capital", None, 4000.0], ["2024-05-03", "Rent expense", 800.0, None],
            ["2024-05-03", "Cash", None, 800.0], ["2024-05-09", "Supplies", 120.0, None], ["2024-05-09", "Cash", None, 120.0],
            ["2024-05-12", "Phone expense", 95.0, None], ["2024-05-12", "Cash", None, 95.0]]
    slip = [list(r) for r in base]
    slip[2][2] = 80000.0
    assert scan(TINY, slip)[2]["severity"] in SURE
    alone = [list(r) for r in slip]
    alone[3][3] = 80000.0
    assert all(r["severity"] not in SURE for r in scan(TINY, alone))
