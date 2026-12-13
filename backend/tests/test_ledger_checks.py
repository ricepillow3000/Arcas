"""AH-287: what an accountant checks first. A document number (Invoice No, Check No) used on two different rows is a
double payment; a journal entry whose debits and credits differ is wrong whatever the gap; a trial balance whose
Debit and Credit totals differ is not a trial balance. None names a cell to change: which one is wrong is unknown.
Synthetic sheets only."""
import datetime

from anomaly_hunter.server import create_app

APP = create_app().test_client()


def scan(cols, rows):
    r = APP.post("/scan", json={"columns": cols, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def said(out, word):
    return {i: r["reason"] for i, r in enumerate(out) if word in r["reason"]}


INVOICE = ["Invoice No", "Vendor", "Invoice Date", "Amount"]


def invoices(n=40):
    day = datetime.date(2026, 3, 2)
    return [[f"INV-{10001 + k}", ["Acme", "Birch", "Cedar", "Dunmore", "Elm"][k % 5],
             (day + datetime.timedelta(days=k)).isoformat(), round(120 + k * 37.31 % 900, 2)] for k in range(n)]


def test_two_different_invoices_with_one_invoice_number_are_a_double_payment_to_check():
    rows = invoices()
    rows[25][0] = rows[9][0]
    out = scan(INVOICE, rows)
    assert set(said(out, "is used twice")) == {25}
    assert "Invoice No INV-10010 is used twice: here and on row 11" in out[25]["reason"]
    assert out[25]["severity"] in ("Medium", "High") and "Invoice No" in out[25]["cells"]
    assert not out[25].get("likely")


def test_a_number_used_three_times_says_three_times_not_twice():
    rows = invoices()
    rows[25][0] = rows[30][0] = rows[9][0]
    out = scan(INVOICE, rows)
    assert "Invoice No INV-10010 is used 3 times, first on row 11" in out[30]["reason"]
    assert "Invoice No INV-10010 is used 3 times, first on row 11" in out[25]["reason"]


def test_a_list_where_every_invoice_number_is_used_once_says_nothing_about_numbers():
    assert said(scan(INVOICE, invoices()), "is used ") == {}


def test_a_number_used_by_three_rows_in_forty_is_how_the_sheet_is_but_two_is_a_slip():
    rows = invoices()
    rows[25][0], rows[30][0] = rows[9][0], rows[12][0]
    assert set(said(scan(INVOICE, rows), "is used ")) == {25, 30}
    rows[35][0] = rows[15][0]
    assert said(scan(INVOICE, rows), "is used ") == {}


def test_twenty_invoices_are_enough_to_tell_and_nineteen_are_not():
    rows = invoices(20)
    rows[15][0] = rows[3][0]
    assert set(said(scan(INVOICE, rows), "is used ")) == {15}
    rows = invoices(19)
    rows[15][0] = rows[3][0]
    assert said(scan(INVOICE, rows), "is used ") == {}


def test_a_whole_row_typed_twice_is_the_duplicate_rows_and_not_a_second_sentence():
    rows = invoices()
    rows[25] = list(rows[9])
    out = scan(INVOICE, rows)
    assert "Duplicate of row 11" in out[25]["reason"] and "is used " not in out[25]["reason"]


def test_a_name_or_an_address_that_repeats_is_no_document_number():
    rows = [[f"{10 + k * 3} Oak Street", f"Person {k}", 100 + k] for k in range(40)]
    rows[30][0] = rows[5][0]
    rows[31][1] = rows[6][1]
    assert said(scan(["Address", "Customer", "Visits"], rows), "is used ") == {}


def test_a_category_that_repeats_is_no_document_number():
    rows = invoices()
    assert said(scan(INVOICE, rows), "is used ") == {}
    assert len({r[1] for r in rows}) == 5


JOURNAL = ["Entry No", "Line", "Date", "Account", "Debit", "Credit"]


def journal(entries=40):
    rows = []
    for k in range(entries):
        day = (datetime.date(2026, 1, 2) + datetime.timedelta(days=k % 90)).isoformat()
        revenue = round(1000 + k * 431.17 % 6000, 2)
        vat = round(revenue * 0.2, 2)
        no = f"JE-{1001 + k}"
        rows += [[no, 1, day, "Receivable", round(revenue + vat, 2), None], [no, 2, day, "Revenue", None, revenue],
                 [no, 3, day, "VAT", None, vat]]
    return rows


def test_journal_lines_that_share_an_entry_number_on_purpose_are_not_repeats():
    assert said(scan(JOURNAL, journal()), "is used ") == {}


def test_an_entry_off_by_250_is_flagged_with_both_totals_and_the_gap_and_no_fix():
    rows = journal()
    rows[31][5] = round(rows[31][5] + 250, 2)
    revenue = rows[31][5]
    out = scan(JOURNAL, rows)
    want = f"The lines of Entry No JE-1011 add to Debit {rows[30][4]:g} and Credit {round(revenue + rows[32][5], 2):g}, off by 250"
    assert said(out, "off by") == {30: want}
    assert out[30]["severity"] == "Medium" and out[30]["cells"] == ["Debit", "Credit"]
    assert not out[30].get("likely") and "divides by 9" not in out[30]["reason"]


def test_an_entry_off_by_a_gap_that_divides_by_9_says_two_digits_may_be_swapped():
    rows = journal()
    rows[31][5] = round(rows[31][5] + 270, 2)
    out = scan(JOURNAL, rows)
    assert "off by 270 (a gap that divides by 9 is often two digits swapped)" in out[30]["reason"]
    assert not out[30].get("likely")


def test_a_gap_of_a_few_cents_that_divides_by_9_in_cents_says_it_too():
    rows = journal()
    rows[31][5] = round(rows[31][5] + 0.09, 2)
    assert "off by 0.09 (a gap that divides by 9" in scan(JOURNAL, rows)[30]["reason"]


def test_balanced_entries_that_share_an_entry_number_are_not_flagged():
    assert said(scan(JOURNAL, journal()), "off by") == {}


TRIAL = ["Account No", "Account Name", "Debit", "Credit"]


def trial_balance(extra=0):
    debits = [4210.5, 18300.0, 2750.25, 960.0, 5120.75, 12875.0, 3340.0, 7800.0]
    credits = [9500.0, 14250.5, 6200.0, 8100.0, 5960.0]
    credits.append(round(sum(debits) - sum(credits), 2))
    debits[0] = round(debits[0] + extra, 2)
    rows = [[str(1000 + 10 * k), f"Debit account {k}", d, None] for k, d in enumerate(debits)]
    rows += [[str(2000 + 10 * k), f"Credit account {k}", None, c] for k, c in enumerate(credits)]
    return rows + [[None, "TOTAL", round(sum(debits), 2), round(sum(credits), 2)]]


def test_a_trial_balance_whose_debit_total_is_250_over_its_credit_total_is_flagged_on_the_total_row():
    out = scan(TRIAL, trial_balance(250))
    total = len(out) - 1
    assert set(said(out, "off by")) == {total}
    assert (f"Debit adds up to {trial_balance(250)[-1][2]:g} and Credit to {trial_balance(250)[-1][3]:g} over the rows "
            "above, off by 250") in out[total]["reason"]
    assert out[total]["severity"] == "Medium" and {"Debit", "Credit"} <= set(out[total]["cells"])


def test_a_trial_balance_off_by_a_gap_that_divides_by_9_says_two_digits_may_be_swapped():
    assert "off by 270 (a gap that divides by 9 is often two digits swapped)" in scan(TRIAL, trial_balance(270))[-1]["reason"]


def test_a_balanced_trial_balance_is_not_flagged():
    assert said(scan(TRIAL, trial_balance()), "off by") == {}


def test_a_trial_balance_off_by_less_than_half_a_cent_is_balanced():
    assert said(scan(TRIAL, trial_balance(0.004)), "off by") == {}


def test_a_dated_statement_whose_debits_and_credits_differ_is_a_ledger_not_a_trial_balance():
    rows = [[f"2026-04-{1 + k:02d}", f"Payment {k}", 100.0 + k if k % 2 else None, 80.0 + k if k % 2 == 0 else None]
            for k in range(14)]
    rows.append([None, "TOTAL", sum(r[2] or 0 for r in rows), sum(r[3] or 0 for r in rows)])
    assert said(scan(["Date", "Description", "Debit", "Credit"], rows), "off by") == {}


def test_two_debit_columns_are_no_pair_to_balance():
    rows = [[r[0], r[1], r[2], r[2], r[3]] for r in trial_balance(250)]
    out = scan(["Account No", "Account Name", "Opening Debit", "Closing Debit", "Credit"], rows)
    assert said(out, "off by") == {}


def test_a_sheet_with_no_total_row_has_nowhere_to_say_it():
    assert said(scan(TRIAL, trial_balance(250)[:-1]), "off by") == {}


def test_a_total_row_labelled_in_the_account_no_column_with_a_debit_typed_90_too_high_is_flagged():
    rows = [r for r in trial_balance(90) if r[1] != "TOTAL"]
    rows.append(["TOTAL", None, round(sum(r[2] or 0 for r in rows), 2), round(sum(r[3] or 0 for r in rows), 2)])
    out = scan(TRIAL, rows)
    assert set(said(out, "off by")) == {len(rows) - 1}
    assert "off by 90 (a gap that divides by 9 is often two digits swapped)" in out[-1]["reason"]



def test_a_column_of_words_with_no_digits_that_repeats_is_no_document_number():
    rows = [[f"{chr(65 + k // 26)}{chr(97 + k % 26)}ford", 100 + k] for k in range(40)]
    rows[30][0] = rows[5][0]
    assert said(scan(["Place", "Visits"], rows), "is used ") == {}


def test_a_gap_that_is_not_a_whole_number_of_cents_has_no_swap_hint():
    rows = journal()
    rows[31][5] = rows[31][5] + 0.090001
    out = scan(JOURNAL, rows)
    assert "off by 0.090001" in out[30]["reason"] and "divides by 9" not in out[30]["reason"]


def test_a_total_row_the_scan_leaves_out_of_every_check_still_says_the_sides_differ():
    rows = [r[:2] + ["Asset", r[2], r[3]] for r in trial_balance(250)]
    rows[-1][2] = None
    out = scan(["Account No", "Account Name", "Type", "Debit", "Credit"], rows)
    assert "off by 250" in out[-1]["reason"] and out[-1]["severity"] == "Medium"


def test_a_student_trial_balance_the_account_check_reads_says_its_gap_once():
    import test_student_ledger as student
    rows = student.trial_balance(**{"Wages Expense": (2050, None)})
    reason = scan(student.TB_COLS, rows)[-1]["reason"]
    assert reason.count("off by") == 1 and "a trial balance needs both the same" in reason


def test_a_vendor_list_with_no_credits_above_a_total_named_row_is_not_judged_as_a_trial_balance():
    rows = [[f"Vendor {i}", 100 + i, None] for i in range(10)] + [["Total Wine", 5000, 5000]]
    assert "over the rows above" not in scan(["Account", "Debit", "Credit"], rows)[-1]["reason"]


def test_an_invoice_number_used_twice_with_one_other_cell_changed_is_said_once():
    rows = invoices()
    rows[25][:3] = rows[9][:3]
    out = scan(INVOICE, rows)
    assert out[25]["reason"].count("INV-10010") == 1


def test_a_typed_twice_entry_on_another_column_is_kept_beside_a_repeated_invoice_number():
    rows = [r + [f"PAY-{k:04d}" if k < 10 else ""] for k, r in enumerate(invoices())]
    rows[25] = [rows[9][0]] + rows[3][1:]
    reason = scan(INVOICE + ["Ref"], rows)[25]["reason"]
    assert "Invoice No INV-10010 is used twice" in reason and "Ref PAY-0003 is on row 5 too" in reason


def test_two_code_columns_typed_twice_are_said_once():
    day = datetime.date(2026, 3, 2)
    rows = [[f"PAY-{5001 + k}", f"INV-{10001 + k}", "Acme", (day + datetime.timedelta(days=k)).isoformat(), round(120 + k * 37.31 % 900, 2)] for k in range(40)]
    rows[25] = rows[9][:4] + [rows[25][4]]
    reason = scan(["Payment Ref", "Invoice No", "Vendor", "Paid", "Amount"], rows)[25]["reason"]
    assert "typed twice" not in reason and "PAY-5010" in reason and "INV-10010" in reason


def test_a_trial_balance_total_off_by_a_credit_is_said_once():
    rows = trial_balance()
    rows[8][3] = round(rows[8][3] + 180, 2)
    reason = scan(TRIAL, rows)[-1]["reason"]
    assert "off by 180" in reason and "a difference of 180" not in reason


def test_a_wrong_total_in_another_column_is_kept_beside_a_trial_balance_gap():
    rows = [r + [10] for r in trial_balance()]
    rows[8][3] = round(rows[8][3] + 180, 2)
    rows[-1][4] = 999
    reason = scan(TRIAL + ["Units"], rows)[-1]["reason"]
    assert "off by 180" in reason and "Units 999 on the totals row" in reason


def test_a_second_slip_in_a_trial_balance_total_is_kept_beside_the_gap():
    rows = trial_balance()
    rows[8][3] = round(rows[8][3] + 180, 2)
    rows[-1][2] = round(rows[-1][2] - 360, 2)
    reason = scan(TRIAL, rows)[-1]["reason"]
    assert "off by" in reason and "a difference of 360" in reason


HOMEWORK = ["Entry No", "Date", "Account", "Debit", "Credit"]
ACCOUNTS = [("Cash", "Service Revenue"), ("Rent Expense", "Cash"), ("Supplies", "Accounts Payable"),
            ("Accounts Receivable", "Service Revenue"), ("Utilities Expense", "Cash")]


def homework(entries, entry_no, short=None):
    rows = []
    for k in range(entries):
        debit, credit = ACCOUNTS[k % 5]
        amount = 200 + k * 35
        day = f"2026-09-{k % 28 + 1:02d}"
        rows += [[entry_no(k), day, debit, amount, None],
                 [entry_no(k), day, credit, None, amount - 90 if k == short else amount]]
    return rows


OFF_BY_90 = "The lines of Entry No {} add to Debit {} and Credit {}, off by 90 (a gap that divides by 9 is often two digits swapped)"


def test_a_six_entry_homework_journal_with_whole_number_entry_numbers_names_the_entry_that_is_90_short():
    out = scan(HOMEWORK, homework(6, lambda k: 1001 + k, short=3))
    assert said(out, "off by") == {6: OFF_BY_90.format(1004, 305, 215)}


def test_a_six_entry_homework_journal_with_JE_entry_numbers_names_the_entry_that_is_90_short():
    out = scan(HOMEWORK, homework(6, lambda k: f"JE-{1001 + k}", short=3))
    assert said(out, "off by") == {6: OFF_BY_90.format("JE-1004", 305, 215)}


def test_a_balanced_six_entry_homework_journal_says_nothing_about_its_entries():
    for entry_no in (lambda k: 1001 + k, lambda k: f"JE-{1001 + k}"):
        assert said(scan(HOMEWORK, homework(6, entry_no)), "off by") == {}


def test_five_entries_are_enough_to_read_a_debit_and_credit_journal_and_four_are_not():
    unnamed = ["Ref"] + HOMEWORK[1:]
    assert len(said(scan(unnamed, homework(5, lambda k: 1001 + k, short=2)), "off by")) == 1
    assert said(scan(unnamed, homework(4, lambda k: 1001 + k, short=2)), "off by") == {}
    assert len(said(scan(HOMEWORK, homework(4, lambda k: 1001 + k, short=2)), "off by")) == 1


def test_two_entries_off_in_six_are_how_the_journal_is_and_say_nothing():
    rows = homework(6, lambda k: 1001 + k, short=1)
    rows[9][4] -= 90
    assert said(scan(HOMEWORK, rows), "off by") == {}


def test_a_sheet_whose_two_number_columns_are_not_named_debit_and_credit_is_no_journal_whatever_the_entry_numbers():
    rows = homework(6, lambda k: 1001 + k, short=3)
    assert said(scan(["Order No", "Date", "Item", "Owed", "Paid"], rows), "off by") == {}
    assert said(scan(["Order No", "Date", "Item", "Owed", "Paid"], homework(6, lambda k: f"ORD-{k}", short=3)), "off by") == {}


def test_twenty_five_orders_with_whole_number_order_numbers_and_no_debit_or_credit_are_no_journal_either():
    rows = homework(25, lambda k: 1001 + k, short=3)
    assert said(scan(["Order No", "Date", "Item", "Owed", "Paid"], rows), "off by") == {}


def test_in_a_balanced_homework_journal_two_other_number_columns_that_agree_in_all_but_one_entry_are_not_a_pair_to_read():
    rows = [r + [None, None] for r in homework(6, lambda k: 1001 + k)]
    for k in range(6):
        rows[2 * k][5], rows[2 * k + 1][6] = 10 + k, 10 + k - (90 if k == 3 else 0)
    assert said(scan(HOMEWORK + ["Tax", "Fee"], rows), "off by") == {}


def numbered(n=12, head="Sales Invoice No"):
    day = datetime.date(2026, 3, 2)
    return [head, "Customer", "Date", "Amount", "Balance"], [[88000 + 7 * k, "Acme", (day + datetime.timedelta(days=k)).isoformat(),
                                                          100.0 + k, 1000.0 + k * k] for k in range(n)]


def test_an_invoice_number_typed_as_a_plain_number_on_two_rows_of_a_short_ledger_names_the_first():
    cols, rows = numbered()
    rows[8][0], rows[8][2], rows[8][3] = rows[6][0], "2026-06-20", rows[6][3]
    out = scan(cols, rows)
    assert set(said(out, "is used twice")) == {8}
    assert "Sales Invoice No 88042 is used twice: here and on row 8" in out[8]["reason"]
    assert out[8]["severity"] in ("Medium", "High") and not out[8].get("likely")


def test_a_repeated_number_in_a_column_whose_header_is_no_document_word_is_left_alone():
    cols, rows = numbered(head="Order Qty")
    rows[8][0], rows[8][3] = rows[6][0], rows[6][3]
    assert said(scan(cols, rows), "is used ") == {}


def test_a_number_ledger_of_seven_invoices_is_too_short_to_tell_and_eight_are_enough():
    for n, hit in ((7, {}), (8, {6})):
        cols, rows = numbered(n)
        rows[6][0], rows[6][3] = rows[4][0], rows[4][3]
        assert set(said(scan(cols, rows), "is used ")) == set(hit), n


def test_an_invoice_that_comes_back_with_other_amounts_is_a_split_or_a_payment_and_not_a_double_entry():
    cols, rows = numbered()
    rows[8][0], rows[8][3] = rows[6][0], -50.0
    assert said(scan(cols, rows), "is used ") == {}


def test_a_five_entry_journal_with_an_unnamed_whole_number_column_is_balanced_entry_by_entry():
    unnamed = ["Ref"] + HOMEWORK[1:]
    out = scan(unnamed, homework(5, lambda k: 1001 + k, short=2))
    assert said(out, "off by") == {4: OFF_BY_90.replace("Entry No", "Ref").format(1003, 270, 180)}


def test_one_huge_whole_number_in_an_invoice_column_does_not_fail_the_whole_scan():
    rows = [[f"2026-03-{k % 28 + 1:02d}", 100 + 17 * k % 800, (k * 37) % 101 * 13 + 500] for k in range(40)]
    rows[5][2] = 1e20
    scan(["Date", "Amount", "Invoice Ref"], rows)


def test_an_invoice_number_just_under_two_to_the_sixty_third_typed_twice_is_still_a_double_payment():
    cols, rows = numbered()
    for r in rows:
        r[0] = float(6 * 10 ** 18 + 1024 * r[0])
    rows[8][0], rows[8][3] = rows[6][0], rows[6][3]
    assert set(said(scan(cols, rows), "is used twice")) == {8}


def test_an_invoice_number_on_two_rows_with_other_amounts_is_no_double_entry_just_because_the_balance_is_the_same():
    cols, rows = numbered()
    rows[8][0], rows[8][3] = rows[6][0], -50.0
    rows[8][4] = rows[6][4]
    assert said(scan(cols, rows), "is used ") == {}


def test_an_invoice_number_on_two_rows_with_the_same_amount_is_still_a_double_entry_whatever_the_balance_does():
    cols, rows = numbered()
    rows[8][0], rows[8][3] = rows[6][0], rows[6][3]
    assert set(said(scan(cols, rows), "is used twice")) == {8}


def outline(codes):
    names = ["Senate", "House", "Joint Items", "Capitol Police", "Budget Office", "Architect", "Library", "Printing",
             "Accountability", "Tax Court", "Other Agencies", "Receipts", "Transfers", "Total", "Courts", "Defenders"]
    return [[code, names[k % len(names)], round(1000 + k * 731.37 % 9000, 2)] for k, code in enumerate(codes)]


def test_an_outline_number_ten_read_as_one_repeats_no_number():
    # Treasury's 1.10 after 1.9, read as the number 1.1, is the outline going on, never 1.1 used twice (round4 r09)
    codes = [f"{a}.{b}{s}" for a in (1, 2, 3) for b in range(1, 15) for s in (("", ".1", ".2") if b == 2 else ("",))]
    rows = outline(["1.1" if c == "1.10" else c for c in codes])
    assert said(scan(["Line", "Name", "Amount"], rows), "is used") == {}


def test_a_line_number_typed_again_away_from_where_the_outline_goes_is_still_used_twice():
    codes = [f"{a}.{b}{s}" for a in (1, 2, 3) for b in range(1, 15) for s in (("", ".1", ".2") if b == 2 else ("",))]
    rows = outline(codes)
    rows[24][0] = rows[4][0]
    assert set(said(scan(["Line", "Name", "Amount"], rows), "is used twice")) == {24}


def test_an_invoice_number_ending_in_a_superscript_digit_does_not_stop_the_scan():
    rows = invoices(60)
    rows[20][0] = "INV.²"
    rows[21][0] = rows[5][0]
    assert set(said(scan(INVOICE, rows), "is used twice")) == {21}


def test_an_invoice_number_typed_again_with_one_amount_shared_and_another_not_is_still_used_twice():
    cols, rows = numbered()
    cols, rows = cols[:4] + ["Fee"] + cols[4:], [r[:4] + [5.0 + k % 3] + r[4:] for k, r in enumerate(rows)]
    rows[8][0], rows[8][2], rows[8][3] = rows[6][0], "2026-06-20", rows[6][3]
    assert set(said(scan(cols, rows), "is used twice")) == {8}
