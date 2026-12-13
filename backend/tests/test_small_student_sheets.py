"""AH-292: small made-up rebuilds of real forum problems from student and beginner accountants (8-25 rows). Each test
is one behaviour, with the honest twin beside the slip. Synthetic sheets only."""
from anomaly_hunter.server import create_app

APP = create_app().test_client()
SURE = ("High", "Medium")


def scan(columns, rows, strength=5, formulas=None):
    r = APP.post("/scan", json={"columns": columns, "rows": rows, "strength": strength, "formulas": formulas})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def sure(out):
    return {i: r["reason"] for i, r in enumerate(out) if r["severity"] in SURE}


# -- A: a bank register fills Payment or Deposit on each row, never both ------------------------------------------
REGISTER = ["Date", "Description", "Payment", "Deposit", "Balance"]


def register(deposits=(5, 7, 11), rows=25):
    balance, out = 5000.0, []
    for i in range(rows):
        if i in deposits:
            pay, dep = None, round(300 + i * 17.35, 2)
            balance += dep
        else:
            pay, dep = round(40 + (i * 37) % 300 + 0.25 * i, 2), None
            balance -= pay
        out.append([f"2024-03-{i + 1:02d}", ("Fuel", "Rent", "Phone", "Supplies")[i % 4], pay, dep, round(balance, 2)])
    return out


def test_an_honest_bank_register_has_no_blank_flagged_on_its_deposit_rows():
    assert sure(scan(REGISTER, register())) == {}


def test_two_deposits_are_enough_to_read_the_layout_and_one_deposit_is_not():
    assert sure(scan(REGISTER, register(deposits=(5, 11)))) == {}
    assert 5 in sure(scan(REGISTER, register(deposits=(5,))))


def test_a_row_with_neither_payment_nor_deposit_is_still_a_blank_to_fill():
    rows = register()
    rows[9][2] = None
    hit = sure(scan(REGISTER, rows))
    assert list(hit) == [9] and "Blank cell in column Payment" in hit[9]


def test_a_blank_balance_is_still_flagged_in_a_register():
    rows = register()
    rows[9][4] = None
    hit = sure(scan(REGISTER, rows))
    assert list(hit) == [9] and "Blank cell in column Balance" in hit[9]


def test_a_row_that_fills_both_amounts_breaks_the_either_or_layout():
    rows = register()
    rows[2][3] = 10.0
    assert {5, 7, 11} <= set(sure(scan(REGISTER, rows)))


# -- B: a typed Totals row says what the rows above add up to ----------------------------------------------------
JOURNAL = ["Date", "Account", "Debit", "Credit"]
ENTRIES = [["2024-05-01", "Cash", 5000.0, None], ["2024-05-01", "Capital", None, 5000.0], ["2024-05-03", "Rent expense", 1200.0, None],
           ["2024-05-03", "Cash", None, 1200.0], ["2024-05-07", "Sales", None, 2300.0], ["2024-05-07", "Cash", 2300.0, None],
           ["2024-05-10", "Electricity expense", None, 180.0], ["2024-05-10", "Bank", 180.0, None]]


def journal(debit, credit, label="Totals"):
    return [list(r) for r in ENTRIES] + [["2024-05-12", label, debit, credit]]


def test_a_journal_totals_row_typed_under_what_its_rows_add_up_to_is_flagged_naming_both_numbers():
    hit = sure(scan(JOURNAL, journal(6680.0, 6680.0)))
    assert list(hit) == [8]
    assert "6680" in hit[8] and "8680" in hit[8] and hit[8].count("rows above") == 2
    assert "likely" not in hit[8]


def test_the_same_journal_with_the_right_totals_has_nothing_flagged():
    out = scan(JOURNAL, journal(8680.0, 8680.0))
    assert sure(out) == {} and out[8]["reason"] == "Totals/summary row - not checked"


def test_a_totals_row_is_judged_in_the_column_that_is_off_and_the_other_stays_quiet():
    hit = sure(scan(JOURNAL, journal(8680.0, 8670.0)))
    assert list(hit) == [8] and "8670" in hit[8] and hit[8].count("rows above") == 1


COSTS = [96, 104, 99, 101, 95, 105, 100, 98, 102, 97, 103, 100]


def costs(slip=None):
    rows = [[f"Item {i}", float(v)] for i, v in enumerate(COSTS)]
    if slip:
        rows[4][1] = slip
    return rows + [["Totals", float(sum(COSTS))]]


def test_a_total_is_not_said_off_when_a_row_above_it_in_the_same_column_is_already_flagged():
    out = scan(["Item", "Cost"], costs(slip=1000.0))
    assert out[4]["severity"] == "Medium" and "rows above" not in out[12]["reason"]


def test_a_total_that_is_off_with_nothing_flagged_above_it_is_still_said():
    out = scan(["Item", "Cost"], costs()[:-1] + [["Totals", 1300.0]])
    assert all(o["severity"] is None for o in out[:12]) and "rows above add up to 1200" in out[12]["reason"]


def test_a_row_above_that_is_only_noted_does_not_hide_a_total_that_is_off():
    out = scan(["Item", "Cost"], costs(slip=200.0))
    assert out[4]["severity"] == "Noted" and "rows above add up to 1305" in out[12]["reason"]


def test_a_blank_cell_above_that_is_flagged_does_not_hide_a_total_that_is_off():
    rows = costs()
    rows[4][1], rows[12][1] = None, 1300.0
    out = scan(["Item", "Cost"], rows)
    assert out[4]["severity"] == "Medium" and "rows above add up to 1105" in out[12]["reason"]


def test_an_error_typed_in_a_row_above_explains_a_total_that_no_longer_adds_up():
    rows = costs()
    rows[4][1] = "#REF!"
    out = scan(["Item", "Cost"], rows)
    assert out[4]["severity"] == "Medium" and "rows above" not in out[12]["reason"]


def test_a_total_in_a_column_with_one_number_above_is_still_judged_beside_a_column_that_is_off():
    rows = [[f"Item {i}", float(v), 7.0 if i == 0 else None] for i, v in enumerate(COSTS)] + [["Totals", 1300.0, 7.0]]
    out = scan(["Item", "Cost", "Fee"], rows)
    assert "Cost 1300 on the totals row, but the rows above add up to 1200" in out[12]["reason"]


def test_a_flagged_row_in_one_column_does_not_hide_a_total_that_is_off_in_the_other():
    rows = [[f"Item {i}", float(v), float(v)] for i, v in enumerate(COSTS)] + [["Totals", 1200.0, 1300.0]]
    rows[4][1] = 1000.0
    out = scan(["Item", "Cost", "Tax"], rows)
    assert out[4]["severity"] == "Medium" and "Tax 1300" in out[12]["reason"] and "Cost 1200 on the totals row" not in out[12]["reason"]


BANK_REC = ["Date", "Description", "Bank amount", "Book amount"]
REC_ROWS = [["2024-06-01", "Opening", 0.0, 0.0], ["2024-06-02", "Bank service charge", -12.0, -12.0],
            ["2024-06-03", "Check 220 Mr Jones", -300.0, -300.0], ["2024-06-03", "Check 220 Mr Jones", -300.0, None],
            ["2024-06-08", "Client payment", 450.0, 450.0]]


def test_a_bank_rec_total_that_counts_a_check_twice_is_flagged_and_the_book_total_that_is_right_is_not():
    hit = sure(scan(BANK_REC, REC_ROWS + [["2024-06-30", "Totals", 138.0, 138.0]]))
    assert "Bank amount" in hit[5] and "-162" in hit[5] and "Book amount" not in hit[5]


def test_a_total_with_no_date_that_is_skipped_as_a_summary_row_today_is_flagged_when_it_is_off():
    items = [["Paper", 64.2], ["Toner", 210.0], ["Postage", 18.5], ["Coffee", 7.8], ["Rent share", 350.0], ["Software", 99.0],
             ["Parking", 12.0], ["Courier", 44.75], ["Printer repair", 85.0], ["Cleaning", 30.0]]
    rows = [[f"2026-03-{1 + i // 2:02d}", *r] for i, r in enumerate(items)]
    hit = sure(scan(["Date", "Item", "Amount"], rows + [["Total", None, 811.25]]))
    assert list(hit) == [10] and "811.25" in hit[10] and "921.25" in hit[10]
    assert sure(scan(["Date", "Item", "Amount"], rows + [["Total", None, 921.25]])) == {}


def test_a_register_totals_row_whose_balance_is_the_closing_balance_is_not_a_sum():
    rows = register(rows=12)
    pay = round(sum(r[2] or 0 for r in rows), 2)
    dep = round(sum(r[3] or 0 for r in rows), 2)
    assert sure(scan(REGISTER, rows + [["2024-03-31", "Totals", pay, dep, rows[-1][4]]])) == {}
    assert 12 in sure(scan(REGISTER, rows + [["2024-03-31", "Totals", pay + 50, dep, rows[-1][4]]]))


def test_a_rate_column_that_repeats_on_the_totals_row_is_not_a_sum():
    rows = [[f"2024-04-{1 + i:02d}", f"Sale {i}", 100.0 + 10 * i, 0.2, round((100.0 + 10 * i) * 0.2, 2)] for i in range(8)]
    net = sum(r[2] for r in rows)
    vat = round(sum(r[4] for r in rows), 2)
    assert sure(scan(["Date", "Item", "Net", "VAT rate", "VAT"], rows + [["2024-04-30", "Totals", net, 0.2, vat]])) == {}


def test_a_share_column_whose_totals_cell_is_smaller_than_a_row_above_is_not_a_sum():
    rows = [[f"2024-04-{1 + i:02d}", f"Sale {i}", 100.0 + 10 * i, 0.1 + 0.02 * i] for i in range(8)]
    assert sure(scan(["Date", "Item", "Net", "Margin"], rows + [["2024-04-30", "Total", sum(r[2] for r in rows), 0.17]])) == {}


def test_a_totals_row_to_the_cent_over_float_noise_is_clean_and_one_cent_off_is_flagged():
    rows = [[f"2024-04-{1 + i:02d}", f"Sale {i}", 0.1 * (i + 1) + 0.01 * i] for i in range(9)]
    total = round(sum(r[2] for r in rows), 2)
    cols = ["Date", "Item", "Amount"]
    assert sure(scan(cols, rows + [["2024-04-30", "Totals", total]])) == {}
    assert "rows above add up to" in sure(scan(cols, rows + [["2024-04-30", "Totals", round(total + 0.01, 2)]]))[9]


def test_a_total_that_follows_a_subtotal_is_not_judged_against_the_rows_after_the_subtotal():
    rows = [[f"2024-04-{1 + i:02d}", f"Sale {i}", 100.0 + 10 * i] for i in range(6)]
    first, second = sum(r[2] for r in rows[:3]), sum(r[2] for r in rows[3:])
    sheet = rows[:3] + [["2024-04-30", "Subtotal", first]] + rows[3:] + [["2024-04-30", "Total", first + second]]
    assert not any("rows above" in r["reason"] for r in scan(["Date", "Item", "Amount"], sheet))


def test_a_trial_balance_totals_cell_is_said_once_by_the_ledger_check_not_again_here():
    rows = [["Cash", 5200, None], ["Equipment", 12000, None], ["Accounts Payable", None, 2100], ["Owner's Capital", None, 15100], ["Totals", 17100, 17200]]
    hit = sure(scan(["Account", "Debit", "Credit"], rows))
    assert list(hit) == [4] and "rows above" not in hit[4]


# -- C: a date typed with its day and month swapped, in a column sorted by date -------------------------------------
def dated(days, odd=None, newest_first=False):
    """one row a day from 2024-03-01 for `days` rows; odd = {row: typed text}."""
    rows = [[f"2024-03-{k + 1:02d}", "Sales", 100.0 + 5 * k] for k in range(days)]
    for k, text in (odd or {}).items():
        rows[k][0] = text
    return rows[::-1] if newest_first else rows


DATES = ["Date", "Account", "Amount"]


def guessed(out):
    return any(r.get("likely") or r.get("maybe") or "swapped" in r["reason"] for r in out)


def test_a_date_typed_with_day_and_month_swapped_gets_a_question_when_the_swap_fits_between_its_neighbours():
    for days, at, typed, fixed in ((28, 11, "2024-12-03", "2024-03-12"), (12, 6, "2024-07-03", "2024-03-07")):
        out = scan(DATES, dated(days, {at: typed}))
        assert list(sure(out)) == [at] and fixed in out[at]["reason"], out[at]["reason"]
        assert out[at]["maybe"] == {"Date": fixed} and not out[at]["likely"]


def test_a_newest_first_column_is_never_given_a_likely_swap():
    assert not any(r.get("likely") for r in scan(DATES, dated(12, {6: "2024-07-03"}, newest_first=True)))


def test_a_date_that_does_not_fit_when_swapped_or_has_no_swap_gets_no_card():
    for typed in ("2024-05-12", "2024-03-25", "2024-12-31"):
        assert not guessed(scan(DATES, dated(28, {11: typed}))), typed


def test_a_swapped_date_that_meets_its_next_neighbour_fits_and_one_a_day_past_it_does_not():
    on = dated(14)
    on[11], on[12] = ["2024-12-03", "Sales", 160.0], ["2024-03-12", "Sales", 165.0]
    assert scan(DATES, on)[11]["maybe"] == {"Date": "2024-03-12"}
    past = dated(14)
    past[11], past[12] = ["2024-12-03", "Sales", 160.0], ["2024-03-11", "Sales", 165.0]
    assert not guessed(scan(DATES, past))


def test_eight_dates_are_enough_to_know_the_order_and_seven_are_not():
    assert scan(DATES, dated(8, {4: "2024-05-03"}))[4]["maybe"] == {"Date": "2024-03-05"}
    assert not guessed(scan(DATES, dated(7, {4: "2024-05-03"})))


def test_a_column_with_two_dates_out_of_order_is_not_a_sorted_column_with_a_swap():
    assert not guessed(scan(DATES, dated(20, {5: "2024-06-03", 14: "2024-12-03"})))


def test_an_honest_date_sorted_column_has_no_swap_flagged():
    assert not any("swapped" in r["reason"] for r in scan(DATES, dated(28)))


# -- D: a column that is the exact sum or difference of others on a small sheet ----------------------------------
VAT = ["Item", "Gross", "VAT rate", "Net", "VAT"]
VAT_ROWS = [["Pens", 12.0, 0.2, 10.0, 2.0], ["Paper", 18.99, 0.2, 15.83, 3.16], ["Toner", 27.49, 0.2, 22.91, 4.58], ["Stapler", 9.6, 0.2, 8.0, 1.6],
            ["Folder", 14.4, 0.2, 12.0, 2.4], ["Ink", 60.0, 0.2, 50.0, 10.0], ["Desk lamp", 36.0, 0.2, 30.0, 6.0], ["Tape", 4.8, 0.2, 4.0, 0.8],
            ["Binder", 24.0, 0.2, 20.0, 4.0], ["Calculator", 31.2, 0.2, 26.0, 5.2], ["Whiteboard", 48.0, 0.2, 40.0, 8.0], ["Bin", 7.2, 0.2, 6.0, 1.2]]


def vat(rows=12, net=None):
    out = [list(r) for r in VAT_ROWS[:rows]]
    if net is not None:
        out[1][3] = net
    return out


def test_a_vat_table_of_12_rows_with_one_net_that_does_not_make_the_gross_is_flagged_on_that_row():
    out = scan(VAT, vat(net=15.19))
    assert list(sure(out)) == [1] and "does not add up" in out[1]["reason"]
    assert all(c in out[1]["cells"] for c in ("Gross", "Net", "VAT"))
    assert out[1].get("likely") in (None, {})


def test_the_same_vat_table_with_every_row_adding_up_has_nothing_flagged():
    assert sure(scan(VAT, vat())) == {}


PAY = ["Employee", "Gross pay", "Tax", "Social Security", "Medicare", "Other", "Total deductions", "Net pay"]
PAY_ROWS = [["Ada Lin", 1200.0, 144.0, 74.4, 17.4, 25.0, 260.8, 939.2], ["Ben Ortiz", 980.0, 117.6, 60.76, 14.21, 25.0, 217.57, 762.43],
            ["Cara Diaz", 1500.0, 180.0, 93.0, 21.75, 25.0, 319.75, 1180.25], ["Dev Patel", 760.0, 91.2, 47.12, 11.02, 25.0, 174.34, 585.66],
            ["Eve Brooks", 1100.0, 132.0, 68.2, 15.95, 25.0, 241.15, 858.85], ["Femi Adeyemi", 640.0, 76.8, 39.68, 9.28, 25.0, 150.76, 489.24],
            ["Gus Walker", 1320.0, 158.4, 81.84, 19.14, 25.0, 284.38, 1035.62], ["Hana Kim", 890.0, 106.8, 55.18, 12.91, 25.0, 199.89, 690.11],
            ["Ivan Petrov", 1050.0, 126.0, 65.1, 15.23, 25.0, 231.33, 818.67], ["Jo Nakamura", 700.0, 84.0, 43.4, 10.15, 25.0, 162.55, 537.45]]


def test_a_payroll_of_10_rows_with_one_total_deductions_off_is_flagged_on_that_row_naming_its_parts():
    rows = [list(r) for r in PAY_ROWS]
    rows[3][6] = 163.32
    out = scan(PAY, rows)
    assert list(sure(out)) == [3] and "Total deductions 163.32 does not add up: Tax + Social Security + Medicare + Other = 174.34" in out[3]["reason"]
    assert sure(scan(PAY, PAY_ROWS)) == {}


SCHEDULE = ["Year", "Opening value", "Depreciation", "Closing value"]


def schedule(life=10, cost=5000.0, salvage=500.0, closing=None):
    step, rows, opening = (cost - salvage) / life, [], cost
    for y in range(1, life + 1):
        rows.append([y, opening, step, opening - step])
        opening -= step
    if closing is not None:
        rows[-1][3] = closing
    return rows


def test_a_depreciation_schedule_whose_last_closing_value_is_off_by_ten_is_flagged():
    out = scan(SCHEDULE, schedule(closing=510.0))
    assert list(sure(out)) == [9] and "Closing value 510 does not add up: Opening value - Depreciation = 500" in out[9]["reason"]
    assert sure(scan(SCHEDULE, schedule())) == {}


def test_three_assets_over_six_to_ten_years_are_read_the_same_way():
    book = ["Asset", "Year", "Opening value", "Depreciation", "Closing value"]
    rows = [[name, *r] for name, life, cost, salvage in (("Van", 6, 3600.0, 0.0), ("Press", 8, 2400.0, 400.0), ("Tractor", 10, 5000.0, 500.0))
            for r in schedule(life, cost, salvage)]
    assert sure(scan(book, rows)) == {}
    rows[13][4] += 10
    assert list(sure(scan(book, rows))) == [13]


def test_a_relation_needs_9_rows_and_exactly_one_that_breaks_it():
    assert list(sure(scan(VAT, vat(9, net=15.19)))) == [1]
    assert sure(scan(VAT, vat(8, net=15.19))) == {}
    two = vat(12, net=15.19)
    two[5][3] = 52.0
    assert sure(scan(VAT, two)) == {}


def test_rows_of_all_zeros_are_not_rows_a_relation_holds_on():
    unused = [[f"Spare {i}", 0.0, 0.2, 0.0, 0.0] for i in range(4)]
    assert sure(scan(VAT, vat(8, net=15.19) + unused)) == {}
    assert list(sure(scan(VAT, vat(9, net=15.19) + unused))) == [1]
    assert list(sure(scan(VAT, vat(8, net=15.19) + [["Gift card", 25.0, 0.0, 25.0, 0.0]] + unused))) == [1]


def test_ten_rows_of_unrelated_numbers_get_no_arithmetic_flag():
    import random
    for seed in range(40):
        rng = random.Random(seed)
        rows = [[f"r{i}", *(rng.randint(1, 60) for _ in range(5))] for i in range(10)]
        assert not any("does not add up" in r["reason"] for r in scan(["Id", "A", "B", "C", "D", "E"], rows)), seed


# -- E: the entry that opens the books is not a slip ---------------------------------------------------------------
LEDGER = ["Date", "Description", "Debit", "Credit"]
LEDGER_ROWS = [["2026-01-02", "Opening deposit", 5000.0, None], ["2026-01-05", "Office rent", 1200.0, None], ["2026-01-09", "Client receipt", None, 2400.0],
               ["2026-01-14", "Software subscription", 89.0, None], ["2026-02-01", "Office rent", 1200.0, None], ["2026-02-06", "Client receipt", None, 1850.0],
               ["2026-02-11", "Phone bill", 64.5, None], ["2026-02-20", "Supplies", 132.75, None], ["2026-03-02", "Office rent", 1200.0, None],
               ["2026-03-10", "Client receipt", None, 2100.0], ["2026-03-16", "Insurance", 310.0, None], ["2026-03-22", "Client receipt", None, 975.0]]


def test_an_opening_deposit_on_the_first_row_is_no_slip_and_gets_no_guess_of_a_tenth():
    out = scan(LEDGER, LEDGER_ROWS)
    assert out[0]["severity"] is None and not any(r.get("maybe") for r in out)
    assert not any("weird limit" in r["reason"] for r in scan(LEDGER, LEDGER_ROWS, strength=10))


def test_the_same_5000_on_a_row_that_does_not_open_the_books_is_still_flagged():
    rows = [list(r) for r in LEDGER_ROWS]
    rows[0][1], rows[0][2] = "Office rent", 12000.0  # AH-423: ten times the steady rent; an honest 5000 is a Low question
    assert 0 in sure(scan(LEDGER, rows))
    late = [list(r) for r in LEDGER_ROWS]
    late[0][1], late[0][2], late[4][1], late[4][2] = "Office rent", 1200.0, "Opening deposit", 5000.0
    assert 4 in sure(scan(LEDGER, late))


def test_a_real_x10_slip_in_a_normal_row_of_that_ledger_is_still_caught():
    rows = [list(r) for r in LEDGER_ROWS]
    rows[4][2] = 12000.0
    out = scan(LEDGER, rows)
    assert 4 in sure(out) and out[0]["severity"] is None


def test_an_opening_label_counts_on_the_first_two_rows_and_not_on_the_third():
    for at, flagged in ((1, False), (2, True)):
        rows = [list(r) for r in LEDGER_ROWS]
        rows.insert(at, rows.pop(0))
        assert (at in sure(scan(LEDGER, rows))) is flagged, at


JOURNAL_SMALL = [["2024-05-01", "Cash", 5000.0, None], ["2024-05-01", "Owner capital", None, 5000.0], ["2024-05-03", "Rent expense", 900.0, None],
                 ["2024-05-03", "Cash", None, 900.0], ["2024-05-07", "Supplies", 150.0, None], ["2024-05-07", "Cash", None, 150.0],
                 ["2024-05-10", "Electricity expense", 180.0, None], ["2024-05-10", "Cash", None, 180.0]]


def test_a_tiny_journals_opening_capital_and_its_cash_side_are_no_slips_but_a_later_x100_is():
    assert sure(scan(JOURNAL, JOURNAL_SMALL)) == {}
    slip = [list(r) for r in JOURNAL_SMALL]
    slip[2][2] = 90000.0
    assert 2 in sure(scan(JOURNAL, slip))


# -- the limits of each guard, at the very edge -----------------------------------------------------------------------
def test_an_overdrawn_registers_closing_balance_on_its_totals_row_is_a_copy_not_a_sum():
    rows = [[f"2024-03-{i + 1:02d}", f"Bill {i}", 100.0 + 5 * i, None, round(100.0 - sum(100.0 + 5 * k for k in range(i + 1)), 2)] for i in range(10)]
    pay = sum(r[2] for r in rows)
    assert sure(scan(REGISTER, rows + [["2024-03-31", "Totals", pay, None, rows[-1][4]]])) == {}


def test_a_total_rounded_to_the_dollar_over_cents_is_flagged_because_there_is_no_rounding_allowance():
    rows = [[f"2024-04-{1 + i:02d}", f"Sale {i}", amount] for i, amount in enumerate((10.25, 20.5, 30.1, 15.35, 8.2, 16.0))]
    cols = ["Date", "Item", "Amount"]
    assert sum(r[2] for r in rows) == 100.4
    assert "rows above add up to 100.4" in scan(cols, rows + [["2024-04-30", "Totals", 100.0]])[6]["reason"]
    assert not any("rows above" in r["reason"] for r in scan(cols, rows + [["2024-04-30", "Totals", 100.4]]))
    assert "rows above add up to 100.4" in scan(cols, rows + [["2024-04-30", "Totals", 101.0]])[6]["reason"]


def test_a_total_after_an_unlabelled_subtotal_is_not_judged_against_the_rows_after_it():
    rows = [[f"2024-04-{1 + i:02d}", f"Sale {i}", 100.0 + 10 * i] for i in range(6)]
    first, second = sum(r[2] for r in rows[:3]), sum(r[2] for r in rows[3:])
    sheet = rows[:3] + [[None, None, first]] + rows[3:] + [["2024-04-30", "Total", first + second]]
    assert not any("rows above" in r["reason"] for r in scan(["Date", "Item", "Amount"], sheet))


def test_a_totals_row_needs_two_rows_above_it_and_two_numbers_in_a_column():
    cols = ["Date", "Item", "Amount"]
    assert not any("rows above" in r["reason"] for r in scan(cols, [["2024-04-01", "Sale", 100.0], ["2024-04-30", "Totals", 170.0]]))
    assert 2 in sure(scan(cols, [["2024-04-01", "Sale", 100.0], ["2024-04-02", "Sale", 50.0], ["2024-04-30", "Totals", 160.0]]))
    one = [[f"2024-04-{1 + i:02d}", f"Sale {i}", 100.0 + 10 * i, 5.0 if i == 3 else None] for i in range(8)]
    total = sum(r[2] for r in one)
    assert not any("rows above" in r["reason"] for r in scan(["Date", "Item", "Amount", "Fee"], one + [["2024-04-30", "Totals", total, 9.0]]))


def test_a_totals_cell_that_holds_a_formula_is_left_to_the_formula_check():
    rows = journal(6680.0, 6680.0)
    formulas = [[None] * 4 for _ in rows]
    formulas[8][2:] = ["=SUM(R[-5]C:R[-1]C)", "=SUM(R[-5]C:R[-1]C)"]
    assert not any("rows above" in r["reason"] for r in scan(JOURNAL, rows, formulas=formulas))


def test_a_swap_is_read_on_the_12th_and_not_on_the_first_or_last_row():
    december = [[f"2024-12-{k + 1:02d}", "Sales", 100.0 + 5 * k] for k in range(12)]
    december[3][0] = "2024-04-12"
    assert scan(DATES, december)[3]["maybe"] == {"Date": "2024-12-04"}
    first, last = dated(12, {0: "2024-01-03"}), dated(12, {11: "2024-12-03"})
    assert not guessed(scan(DATES, first) + scan(DATES, last))


def test_a_date_with_a_time_in_it_is_never_given_a_swapped_date():
    rows = dated(12, {6: "2024-07-03 08:30:00"})
    for k, r in enumerate(rows):
        if k != 6:
            r[0] += " 08:30:00"
    assert not any(r.get("likely") for r in scan(DATES, rows))


def test_a_column_of_formula_dates_is_never_given_a_swapped_date():
    formulas = [["=R[-1]C+1", None, None] for _ in range(12)]
    assert not guessed(scan(DATES, dated(12, {6: "2024-07-03"}), formulas=formulas))


def small_vat(n, wrong=None):
    rows = []
    for i in range(n):
        net = round(10 + 2.5 * i, 2)
        vat = round(net * 0.2, 2)
        rows.append([f"Item {i}", round(net + vat, 2), 0.2, net, vat])
    if wrong is not None:
        rows[3][3] = wrong
    return rows


def test_the_small_sheet_check_reads_19_rows_and_leaves_20_to_the_row_arithmetic_checks_that_say_it_once():
    nineteen = scan(VAT, small_vat(19, 99.0))
    assert [r["reason"].count("does not add up") for r in nineteen if r["severity"] in SURE] == [1]
    twenty = scan(VAT, small_vat(20, 99.0))
    assert [r["reason"].count("does not add up") for r in twenty if r["severity"] in SURE and "does not add up" in r["reason"]] == [1]


def test_a_part_that_is_nonzero_on_three_rows_makes_a_rule_and_on_two_does_not():
    def fees(rows_with_fee):
        rows = [[f"Item {i}", 100.0 + 7 * i, 5.0 if i in rows_with_fee else 0.0] for i in range(10)]
        for r in rows:
            r.append(r[1] + r[2])
        rows[6][3] += 20.0
        return rows
    cols = ["Item", "Amount", "Fee", "Total"]
    assert list(sure(scan(cols, fees({1, 4, 8})))) == [6]
    assert sure(scan(cols, fees({1, 4}))) == {}


def test_a_relation_is_exact_to_the_cent_a_cent_off_is_rounding_and_two_cents_are_a_slip():
    rows = vat(12)
    rows[1][4] = 3.17
    assert sure(scan(VAT, rows)) == {}
    rows[1][4] = 3.18
    found = scan(VAT, rows)
    assert list(sure(found)) == [1]
    assert "Gross - Net" in found[1]["reason"]


def test_an_opening_is_read_from_its_own_words_beginning_capital_and_owners_capital():
    for label in ("Beginning balance", "Capital", "Owner's capital", "OPENING deposit"):
        rows = [list(r) for r in LEDGER_ROWS]
        rows[0][1] = label
        assert scan(LEDGER, rows)[0]["severity"] is None, label


def test_an_opening_row_does_not_free_another_row_that_only_shares_a_zero_with_it():
    rows = [list(r) for r in LEDGER_ROWS]
    rows[0][1], rows[0][2], rows[0][3] = "Opening deposit", 0.0, 5000.0
    rows[1][2], rows[1][3] = 12000.0, 0.0  # AH-423: ten times the steady rent
    assert 1 in sure(scan(LEDGER, rows))


def test_float_noise_below_a_billionth_is_no_mismatch_even_on_tiny_sums():
    rows = [[f"2024-04-{1 + i:02d}", f"Sale {i}", amount] for i, amount in enumerate((0.1, 0.2, 0.3))]
    assert not any("rows above" in r["reason"] for r in scan(["Date", "Item", "Amount"], rows + [["2024-04-30", "Totals", 0.6]]))


def test_a_swap_that_fits_only_one_neighbour_at_either_end_is_no_card():
    last = [[f"2024-12-02", "Sales", 100.0 + k] for k in range(7)] + [["2024-03-12", "Sales", 120.0]]
    assert not guessed(scan(DATES, last))
    first = [["2024-12-03", "Sales", 120.0]] + [["2024-03-12", "Sales", 100.0 + k] for k in range(7)]
    assert not guessed(scan(DATES, first))


def test_a_small_register_with_an_opening_row_gets_no_new_blank_flag_on_its_sparse_column():
    rows = register(deposits=(3, 5, 8), rows=12)
    rows[0][2] = None
    assert not any("column Deposit" in r["reason"] for r in scan(REGISTER, rows))


def test_a_far_year_beside_a_sorted_date_column_scans_without_crashing():
    rows = [[f"2024-03-{d:02d}", d] for d in range(1, 11)] + [["2955-03-14", 11], ["2024-03-12", 12]]
    out = scan(["Date", "Amount"], rows)
    assert len(out) == 12


CARRIED = ["Date", "Description", "Debit", "Credit", "Balance"]


def carried_in(first="Opening balance", undated=None):
    rows, balance = [[None, first, None, None, 1000]], 1000
    moves = [(250, None), (None, 120), (400, None), (None, 75), (None, 300), (180, None), (None, 60), (90, None), (None, 210), (500, None)]
    for i, (debit, credit) in enumerate(moves, 1):
        balance += (debit or 0) - (credit or 0)
        rows.append([None if i == undated else f"2026-01-{2 * i:02d}", f"Entry {i}", debit, credit, balance])
    return rows


def test_an_opening_balance_row_with_no_date_is_not_called_a_blank_date():
    assert sure(scan(CARRIED, carried_in())) == {}


def test_an_entry_with_no_date_under_an_opening_balance_row_is_still_a_blank_date():
    assert sure(scan(CARRIED, carried_in(undated=5))) == {5: "Blank cell in column Date, which is otherwise filled"}


def test_a_first_row_with_no_date_whose_words_do_not_open_the_books_is_still_a_blank_date():
    assert sure(scan(CARRIED, carried_in(first="Rent"))) == {0: "Blank cell in column Date, which is otherwise filled"}


def test_an_opening_balance_row_is_excused_only_its_date_and_a_blank_in_another_column_is_still_flagged():
    rows = [r + ["Ops"] for r in carried_in()]
    rows[0][5] = None
    assert sure(scan(CARRIED + ["Dept"], rows)) == {0: "Blank cell in column Dept, which is otherwise filled"}


def test_a_deposit_row_keeps_its_blank_payment_to_the_layout_where_one_row_in_all_fills_both():
    rows = register()
    rows[2][3] = 10.0
    hit = sure(scan(REGISTER, rows))
    assert all(hit[i].startswith("Blank cell in column Payment") for i in (5, 7, 11))


def test_a_typed_total_a_billionth_of_its_size_over_the_rows_above_is_no_mismatch_beside_a_subtotal():
    rows = [["2024-04-01", "Sales", 1000.0], ["2024-04-02", "Sales returns", -100.0], ["2024-04-03", "Net sales", 900.0],
            ["2024-04-04", "Rent", 50.0], ["2024-04-05", "Wages", 70.0]]
    columns = ["Date", "Item", "Amount"]
    assert not any("rows above" in r["reason"] for r in scan(columns, rows + [["2024-04-30", "Total", 1920.0000005]]))
    assert any("rows above" in r["reason"] for r in scan(columns, rows + [["2024-04-30", "Total", 1920.1]]))


def test_the_opening_entrys_cash_side_is_left_entirely_alone_not_even_a_check():
    out = scan(JOURNAL, JOURNAL_SMALL)
    assert [r["severity"] for r in out[:2]] == [None, None] and out[0]["reason"] == ""


def test_a_gross_typed_ten_times_over_is_fixed_from_net_plus_vat_never_from_the_flat_rate():
    nets = [10.0, 15.83, 22.91, 8.0, 12.0, 50.0, 30.0, 4.0, 20.0, 26.0, 40.0, 6.0, 14.5, 33.0, 18.0,
            9.5, 44.0, 27.0, 11.0, 16.0, 21.0, 35.0, 7.5, 13.0, 19.0, 24.0, 28.0, 31.0, 37.0, 42.0]
    rows = [[f"Item {k}", round(n * 1.2, 2), 0.2, n, round(round(n * 1.2, 2) - n, 2)] for k, n in enumerate(nets)]
    rows[0][1] = 120.0
    out = scan(VAT, rows)
    assert out[0].get("likely") == {"Gross": 12.0}, out[0]
