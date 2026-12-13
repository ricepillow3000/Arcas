"""AH-386: in double entry the debits equal the credits, per entry and in total, and that proves an amount honest. On real
textbook ledgers a limit built from ten amounts called an honest 36,500 "weird (maybe 3,650)", an honest repeat of an account
and amount in another entry a "Duplicate", and a Debit/Credit layout's empty side a "Blank cell". A slip the balance
points to (two digits swapped, a minus sign, a zero too many) in exactly one cell is proven and gets a card."""
import os
import sys

from anomaly_hunter.server import create_app

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bench"))
import blind_ledgers

APP = create_app().test_client()
SURE = ("High", "Medium")
COLS = ["Date", "Account", "Debit", "Credit"]
ENTRIES = [
    [("Cash", 21000000, None), ("Sales revenue", None, 20930000), ("Unearned revenue", None, 70000)],
    [("Cash", 5200, None), ("Fees earned", None, 5200)],
    [("Rent expense", 1200, None), ("Cash", None, 1200)],
    [("Supplies", 340, None), ("Accounts payable", None, 340)],
    [("Receivable", 500, None), ("Revenue", None, 500)],
    [("Wages expense", 2750, None), ("Cash", None, 2750)],
    [("Receivable", 500, None), ("Revenue", None, 500)],
    [("Insurance expense", 610, None), ("Prepaid insurance", None, 610)],
    [("Utilities expense", 180, None), ("Cash", None, 180)],
    [("Equipment", 9100, None), ("Cash", None, 4100), ("Notes payable", None, 5000)],
    [("Interest expense", 95, None), ("Cash", None, 95)],
    [("Cash", 7300, None), ("Fees earned", None, 7300)],
]


def journal(entries=ENTRIES, change=None):
    rows = []
    for k, lines in enumerate(entries):
        for n, (account, debit, credit) in enumerate(lines):
            rows.append([f"Mar {k + 1}" if n == 0 else None, account, debit, credit])
    for (i, c), v in (change or {}).items():
        rows[i][c] = v
    return rows


def scan(columns, rows):
    r = APP.post("/scan", json={"columns": columns, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def sure(out):
    return {i: r["reason"] for i, r in enumerate(out) if r["severity"] in SURE}


def guesses(out):
    return {i: {**r.get("likely", {}), **r.get("maybe", {})} for i, r in enumerate(out) if r.get("likely") or r.get("maybe")}


def test_a_balanced_journal_with_one_entry_a_hundred_times_the_rest_has_no_sure_flag_and_no_guess():
    out = scan(COLS, journal())
    assert sure(out) == {} and guesses(out) == {}


def test_a_trial_balance_fragment_under_an_unnamed_account_column_judges_no_amount_by_its_neighbours():
    rows = [["Service revenue", None, 36500], ["Interest revenue", None, 600], ["Retained earnings", None, 6100],
            ["Salaries expense", 18360, None], ["Rent expense", 1200, None], ["Utilities expense", 500, None],
            ["Insurance expense", 200, None], ["Supplies expense", 7000, None], ["Depreciation expense", 750, None]]
    out = scan(["", "Debit", "Credit"], rows)
    assert sure(out) == {} and guesses(out) == {}


def test_an_account_and_amount_that_repeat_in_two_balanced_entries_are_no_duplicate():
    assert not any("Duplicate" in r["reason"] for r in scan(COLS, journal()))


def test_a_line_typed_twice_inside_an_entry_still_says_duplicate_because_it_breaks_the_entry():
    rows = journal()
    rows.insert(7, list(rows[6]))
    assert "Duplicate of row 8" in scan(COLS, rows)[7]["reason"]


def test_a_one_sided_layout_balanced_overall_leaves_no_blank_cell_flag():
    rows = [["Income summary", 268050, None]] + [[a, None, v] for a, v in (
        ("Sales discounts", 2000), ("Cost of goods sold", 159000), ("Commissions", 10000), ("Advertising", 7000),
        ("Salaries", 20000), ("Rent sales", 12000), ("Rent office", 12000), ("Office salaries", 40000), ("Utilities", 5000),
        ("Interest", 50), ("Sales returns", 1000))] + [["To close contra-revenue and expense accounts.", None, None]]
    assert not any("Blank" in r["reason"] for r in scan(["Account", "Debit", "Credit"], rows))


def test_a_column_that_is_blank_on_every_row_is_not_called_otherwise_filled_where_an_account_repeats():
    rows = [[None, a, d, c, None] for a, d, c in
            [("Construction in progress", 20000000, None), ("Materials, payables, cash", None, 20000000), ("To record construction costs.", None, None),
             ("Accounts receivable", 18000000, None), ("Billings on construction", None, 18000000), ("To record billings.", None, None),
             ("Cash", 17000000, None), ("Accounts receivable", None, 17000000), ("To record collections.", None, None),
             ("Construction in progress", 3333333, None), ("Construction expenses", 20000000, None), ("Revenue", None, 23333333),
             ("To recognize revenue.", None, None)]]
    out = scan(["Date", "Account/Explanation", "Debit", "Credit", "F"], rows)
    assert not any("otherwise filled" in r["reason"] for r in out)


def test_a_blank_under_a_column_with_no_header_is_the_layout_and_no_slip():
    rows = [["Jan 1 Purchase", 300, 10], ["Jan 2 Purchase", 200, 15], ["Jan 11 Purchase", 100, 17], ["Jan 18 Purchase", 300, 20],
            ["Jan 20 Purchase", 50, 12], ["Jan 21 Purchase", 60, 11], [None, 70, 13], ["Jan 24 Purchase", 80, 14]]
    assert not any("Blank" in r["reason"] for r in scan(["", "Units", "Cost"], rows))


def amortization(balance=154759):
    left = balance - 121114
    return [[2021, None, None, None, 864000], [2021, 131947, None, None, 732053], [2022, 131947, 51244, 80703, 651350],
            [2023, 131947, 45594, 86353, 564997], [2024, 131947, 39550, 92397, 472600], [2025, 131947, 33082, 98865, 373735],
            [2026, 131947, 26161, 105786, 267949], [2027, 131947, 18756, 113191, balance], [2028, 131947, 10833, 121114, left],
            [2029, left + 2355, 2355, left, 0]]


def test_a_balance_one_unit_off_in_a_schedule_of_rounded_values_is_rounding_and_no_flag():
    out = scan(["Year", "Payment", "Interest", "Principal", "Balance"], amortization(154759))
    assert not any("Balance" in r["reason"] for r in out if r["severity"] in SURE)


def test_a_balance_ten_units_off_in_the_same_schedule_is_still_flagged():
    out = scan(["Year", "Payment", "Interest", "Principal", "Balance"], amortization(154768))
    assert any("Balance" in r["reason"] for r in out if r["severity"] in SURE)


def test_two_digits_swapped_in_the_one_cell_that_can_balance_an_entry_get_a_card_for_that_cell():
    assert guesses(scan(COLS, journal(change={(20, 3): 1400}))).get(20) == {"Credit": 4100.0}


def test_a_minus_sign_typed_where_one_cell_balances_the_entry_is_flagged_with_no_card():
    out = scan(COLS, journal(change={(21, 3): -5000}))  # AH-419: another line typed wrong could close the same gap
    assert "Credit -5000 has a minus sign" in out[21]["reason"] and 21 not in guesses(out)
    assert not card_at(journal(change={(21, 3): -5000}), 21)


def test_a_zero_too_many_on_one_side_of_a_two_line_entry_is_flagged_with_no_card_as_a_dropped_zero_closes_it_too():
    # AH-423: Debit 2750 / Credit 27500 is a zero too many on the Credit or a zero dropped from the Debit, so neither is proven
    out = scan(COLS, journal(change={(12, 3): 27500}))
    assert "off by 24750" in out[11]["reason"] and out[11]["severity"] in SURE
    assert guesses(out) == {} and not card_at(journal(change={(12, 3): 27500}), 12)


def test_a_zero_too_many_where_one_cell_balances_the_entry_gets_a_card_for_that_cell():
    assert guesses(scan(COLS, journal(change={(20, 3): 41000}))).get(20) == {"Credit": 4100.0}


def test_a_zero_dropped_where_one_cell_balances_the_entry_gets_a_card_for_that_cell():
    out = scan(COLS, journal(change={(20, 3): 410}))
    assert guesses(out).get(20) == {"Credit": 4100.0} and "a zero dropped" in out[20]["reason"]


def test_an_entry_off_by_a_swap_two_cells_could_make_is_flagged_and_no_card_is_offered():
    out = scan(COLS, journal() + [["Mar 13", "Cash", 3280, None], [None, "Revenue", None, 3820]])
    assert set(sure(out)) & {26, 27} and guesses(out) == {}


SMALL = [[("Cash", 4100, None), ("Rent", 900, None), ("Revenue", None, 5000)], [("Supplies", 340, None), ("Payable", None, 340)],
         [("Cash", 700, None), ("Fees", None, 700)]]


def test_three_entries_are_enough_to_read_a_journal_and_two_are_not():
    assert guesses(scan(COLS, journal(SMALL, {(0, 2): 1400}))).get(0) == {"Debit": 4100.0}
    assert guesses(scan(COLS, journal(SMALL[:2], {(0, 2): 1400}))) == {}


def test_an_entry_that_does_not_balance_is_still_read_when_one_other_of_four_is_off_too():
    four = SMALL + [[("Cash", 200, None), ("Fees", None, 200)]]
    out = scan(COLS, journal(four, {(0, 2): 1400, (4, 3): 360}))
    assert guesses(out).get(0) == {"Debit": 4100.0}


def test_a_journal_whose_entries_mostly_do_not_balance_is_no_journal_to_read():
    out = scan(COLS, journal(SMALL, {(0, 2): 1400, (3, 2): 430, (5, 2): 770}))
    assert guesses(out) == {}


def test_an_entry_a_minus_sign_balances_gets_no_card_on_the_negative_cell_nor_the_positive_one_beside_it():
    out = scan(COLS, journal() + [["Mar 13", "Utilities", 190, None], [None, "Cash", None, -190]])
    assert {26, 27}.isdisjoint(guesses(out)) and "Credit -190 has a minus sign" in out[27]["reason"]


def test_a_swap_that_a_minus_sign_closes_the_same_entry_as_gets_no_card():
    # AH-419: Wages 4500 typed 5400, or a Credit 450 typed -450: either closes it, so neither is proven
    out = scan(COLS, journal() + [["Mar 13", "Wages", 5400, None], [None, "Cash", None, 4950], [None, "Refund", None, -450]])
    assert {26, 27, 28}.isdisjoint(guesses(out))


def test_a_zero_too_many_is_read_on_any_amount_ending_in_zero():
    out = scan(COLS, journal() + [["Mar 13", "Stamp duty", 51, None], [None, "Postage", 10, None], [None, "Cash", None, 610]])
    assert guesses(out).get(28) == {"Credit": 61.0}


def test_a_doubled_first_line_of_an_entry_is_still_a_duplicate_because_its_source_entry_lost_its_credit():
    rows = journal()
    rows.insert(6, list(rows[5]))
    assert "Duplicate of row 7" in scan(COLS, rows)[6]["reason"]


def test_an_honest_repeat_in_a_trial_balance_that_balances_is_no_duplicate():
    rows = [["Cash", 100, None], ["Fees", None, 50], ["Fees", None, 50]]
    assert not any("Duplicate" in r["reason"] for r in scan(["Account", "Debit", "Credit"], rows))


def test_a_trial_balance_half_a_cent_off_cannot_prove_a_repeat_honest():
    rows = [["Cash", 100.4, None], ["Fees", None, 50], ["Fees", None, 50]]
    assert any("Duplicate" in r["reason"] for r in scan(["Account", "Debit", "Credit"], rows))


def test_a_blank_in_a_column_both_sides_fill_is_still_flagged_when_the_sheet_does_not_balance():
    rows = [[f"A{i}", 10 * i + 5, 7 * i + 3] for i in range(1, 13)]
    rows[5][2] = None
    out = scan(["Account", "Debit", "Credit"], rows)
    assert "Blank cell in column Credit" in out[5]["reason"]


def test_a_minus_sign_in_a_trial_balance_with_no_account_header_is_still_flagged():
    rows = [["Service revenue", None, 36500], ["Interest revenue", None, 600], ["Retained earnings", None, 6100],
            ["Salaries expense", 18360, None], ["Rent expense", -9000, None], ["Utilities expense", 500, None],
            ["Insurance expense", 200, None], ["Supplies expense", 7000, None], ["Depreciation expense", 750, None],
            ["Advertising", 900, None], ["Wages", 2500, None], ["Travel", 640, None], ["Repairs", 820, None]]
    assert 4 in pane_sure(["", "Debit", "Credit"], rows)


def test_a_trial_balance_fragment_with_one_repeated_account_still_judges_no_amount_by_its_neighbours():
    rows = [["Service revenue", None, 36500], ["Interest revenue", None, 600], ["Retained earnings", None, 6100],
            ["Salaries expense", 18360, None], ["Rent expense", 1200, None], ["Utilities expense", 500, None],
            ["Insurance expense", 200, None], ["Supplies expense", 7000, None], ["Supplies expense", 7000, None]]
    out = scan(["", "Debit", "Credit"], rows)
    assert guesses(out) == {} and not [i for i in sure(out) if i != 8]


def test_the_same_label_on_every_row_is_no_row_for_each_account_and_the_big_amount_is_still_judged():
    rows = [["Cash", 100 + 3 * i, None] for i in range(12)] + [["Cash", 1000, None], ["Cash", None, 1700], ["Cash", None, 5]]
    assert 12 in pane_sure(["", "Debit", "Credit"], rows)


def pane(columns, rows):
    return blind_ledgers.scan([{"name": "x", "grid": [columns] + [["" if v is None else v for v in r] for r in rows]}])[0]


def card_at(rows, i):
    out = pane(COLS, rows)
    rec = dict(zip(out["recs"]["rows"], out["recs"]["recs"])).get(out["table"]["startRow"] + 1 + i)
    return [c["new"] for c in rec["changes"]] if rec else None


def pane_sure(columns, rows):
    return {i for i, r in enumerate(pane(columns, rows)["res"]["rows"]) if r["severity"] in SURE}


def test_the_pane_writes_the_value_the_entrys_balance_proves_into_the_cell_it_names():
    assert card_at(journal(change={(20, 3): 1400}), 20) == ["4100"]
    assert card_at(journal(change={(20, 3): 41000}), 20) == ["4100"]


def test_the_pane_writes_nothing_where_two_cells_could_each_mend_the_entry():
    rows = journal() + [["Mar 13", "Cash", 3280, None], [None, "Revenue", None, 3820]]
    assert not card_at(rows, 26) and not card_at(rows, 27)


def test_a_decimal_point_slip_is_no_zero_too_many_and_gets_no_card():
    out = scan(COLS, journal() + [["Mar 13", "Stamp duty", 2755, None], [None, "Cash", None, 275.5]])
    assert guesses(out) == {} and set(sure(out)) & {26, 27}


def test_a_list_of_payees_with_a_debit_and_a_credit_still_judges_how_big_an_amount_is():
    rows = [[f"Payee {i}", 100 + 3 * i, None] for i in range(12)] + [["Payee 12", 1000, None], ["Payee 13", None, 1700], ["Payee 14", None, 5]]
    assert 12 in pane_sure(["Payee", "Debit", "Credit"], rows)


def test_a_running_balance_that_breaks_under_a_debit_and_a_credit_is_still_flagged():
    rows, left = [], 1000
    for i in range(12):
        d, c = (None, 30 + i) if i % 2 else (50 + i, None)
        left += (d or 0) - (c or 0)
        rows.append([f"2026-03-{i + 1:02d}", d, c, left + (400 if i == 7 else 0) if i < 8 else left + 400])
    out = pane_sure(["Date", "Debit", "Credit", "Balance"], rows)
    assert 7 in out


def test_a_big_amount_in_an_entry_that_does_not_balance_is_flagged_but_never_guessed():
    entries = [[("Cash", 21000000, None), ("Sales revenue", None, 20900000), ("Unearned revenue", None, 70000)],
               [("Unearned revenue", 23333, None), ("Sales revenue", None, 23333)], [("Warranty expense", 12000, None), ("Cash", None, 12000)],
               [("Unearned revenue", 23333, None), ("Sales revenue", None, 23333)], [("Warranty expense", 30000, None), ("Cash", None, 30000)],
               [("Unearned revenue", 23333, None), ("Sales revenue", None, 23333)], [("Warranty expense", 35000, None), ("Cash", None, 35000)]]
    out = pane(COLS, journal(entries))["res"]["rows"]
    assert out[0]["severity"] in SURE and "weird limit" in out[0]["reason"]
    assert not out[0].get("maybe") and not out[0].get("likely") and "(maybe" not in out[0]["reason"] and "(likely" not in out[0]["reason"]


def test_a_ledger_whose_debit_column_holds_a_stray_word_still_offers_no_guess_for_an_honest_credit():
    rows = [["Jan. 1", "Balance brought forward", None, None, 61000], ["July 1", "Traded for new auto", None, 16000, None],
            [None, "New auto", 31000, None, None], [None, "Accumulated depreciation", "Automobile", None, None],
            ["Jan. 1", "Balance brought forward", None, None, 12000], ["July 1", "One-half year's depreciation", None, 2000, 14000],
            [None, "Auto traded", 14000, None, None], ["Dec. 31", "One-half year's depreciation", None, 4000, 4000]]
    out = pane(["Date", "Automobile", "Debit", "Credit", "Balance"], rows)["res"]["rows"]
    assert out[1]["severity"] == "Low" and not out[1].get("maybe") and not out[1].get("likely") and "(maybe" not in out[1]["reason"]


def test_a_tenfold_credit_beside_a_debit_column_holding_a_stray_word_is_a_low_question_with_no_guess():
    rows = [[f"2026-03-{k + 1:02d}", f"Entry {k}", None, 100 + 3 * (k % 10)] for k in range(24)]
    rows[5][2], rows[12][3] = "Automobile", 1300
    out = pane(["Date", "Memo", "Debit", "Credit"], rows)["res"]["rows"]
    assert out[12]["severity"] == "Low" and not out[12].get("likely") and "(likely" not in out[12]["reason"], out[12]


SIDED = [["Retained earnings", None, -6100], ["Service revenue", None, 36500], ["Interest revenue", None, 600],
         ["Salaries expense", 81360, None], ["Rent expense", 1200, None], ["Utilities expense", 500, None],
         ["Insurance expense", 200, None], ["Supplies expense", 7000, None], ["Depreciation expense", 750, None]]
SIDE_SAYS = "Credit -6100 has a minus sign, but this Credit column writes every other amount as a positive number"


def sided_card(rows, columns=("", "Debit", "Credit")):
    out = pane(list(columns), rows)
    rec = dict(zip(out["recs"]["rows"], out["recs"]["recs"])).get(out["table"]["startRow"] + 1)
    return out["res"]["rows"][0], [c["new"] for c in rec["changes"]] if rec else None


BALANCED = SIDED + [["Owner capital", None, 47810]]  # debits 91010 = credits 91010 only with the Credit 6100 unsigned


def test_a_minus_sign_in_a_credit_column_that_the_trial_balance_closes_is_a_low_question_with_no_card():
    row, card = sided_card(BALANCED)  # AH-419: one sum of lines, which another line typed wrong could close as well
    assert row["severity"] == "Low" and SIDE_SAYS in row["reason"] and not row.get("likely") and not card


def test_a_minus_sign_no_equation_of_the_sheet_proves_is_a_low_question_with_no_card():
    row, card = sided_card(SIDED)  # AH-413 fix round 2: the column's habit alone is no proof
    assert row["severity"] == "Low" and SIDE_SAYS in row["reason"] and not row.get("likely") and not card


def test_two_other_credits_are_enough_to_say_how_the_column_writes_its_amounts_and_one_is_not():
    assert SIDE_SAYS in sided_card(SIDED)[0]["reason"]
    row, card = sided_card(SIDED[:2] + SIDED[3:])
    assert SIDE_SAYS not in row["reason"] and card != ["6100"]


def test_a_credit_column_that_writes_two_amounts_negative_is_its_own_way_and_no_slip():
    rows = [r[:] for r in SIDED] + [["Unearned revenue", None, 900]]
    rows[2][2] = -600
    row, _ = sided_card(rows)
    assert "has a minus sign, but this Credit column" not in row["reason"]


def test_a_minus_sign_in_a_sheet_without_both_sides_is_not_read_as_a_side_slip():
    rows = [[a, d if d is not None else c] for a, d, c in SIDED]
    out = scan(["Account", "Amount"], rows)
    assert not any("writes every other amount as a positive number" in r["reason"] for r in out)


def test_a_minus_sign_whose_twin_in_the_other_column_sits_more_than_three_rows_away_is_still_a_side_slip():
    rows = [r[:] for r in SIDED]
    rows[8][1] = -6100
    row, _ = sided_card(rows)
    assert SIDE_SAYS in row["reason"]


# AH-413: a minus sign the sheet's own arithmetic carries as typed is a correction written that way, never a slip to undo
RUN_COLS = ["Date", "Description", "Debit", "Credit", "Balance"]
RUN = [(1000, None), (None, 200), (350, None), (-100, None), (500, None), (None, 75), (220, None), (None, 310), (140, None),
       (None, 60), (410, None), (None, 90)]
ENTRY_COLS = ["Entry", "Account", "Debit", "Credit"]
DISCOUNT = [["JE-1", "Cash", 500, None], ["JE-1", "Discount", -100, None], ["JE-1", "AR", None, 400],
            ["JE-2", "Rent", 900, None], ["JE-2", "Cash", None, 900], ["JE-3", "Supplies", 250, None], ["JE-3", "Cash", None, 250],
            ["JE-4", "Cash", 700, None], ["JE-4", "Sales", None, 700]]
DEBIT_SAYS = "Debit -100 has a minus sign, but this Debit column writes every other amount as a positive number"


def running(amounts, typed=None):
    rows, bal = [], 0
    for k, (d, c) in enumerate(amounts):
        bal += (d or 0) - (c or 0)
        rows.append([f"2024-01-{k + 1:02d}", f"item {k}", d, c, bal])
    for k, (d, c) in (typed or {}).items():
        rows[k][2:4] = [d, c]
    return rows


def row_and_card(columns, rows, i):
    out = pane(columns, rows)
    rec = dict(zip(out["recs"]["rows"], out["recs"]["recs"])).get(out["table"]["startRow"] + 1 + i)
    return out["res"]["rows"][i], [c["new"] for c in rec["changes"]] if rec else []


def test_a_minus_debit_the_running_balance_takes_off_as_typed_is_a_correction_with_no_flag_and_no_card():
    row, card = row_and_card(RUN_COLS, running(RUN), 3)
    assert DEBIT_SAYS not in row["reason"] and not row.get("likely") and card == []


def test_a_minus_debit_that_breaks_the_running_balance_is_still_flagged_with_the_amount_without_it():
    honest = [(100, None) if k == 3 else a for k, a in enumerate(RUN)]
    row, card = row_and_card(RUN_COLS, running(honest, {3: (-100, None)}), 3)
    assert row["severity"] == "Medium" and DEBIT_SAYS in row["reason"] and card == ["100"]


def test_a_minus_debit_its_entry_balances_only_with_is_a_contra_line_with_no_flag_and_no_card():
    row, card = row_and_card(ENTRY_COLS, DISCOUNT, 1)
    assert DEBIT_SAYS not in row["reason"] and not row.get("likely") and card == []


def test_a_minus_debit_that_leaves_its_entry_off_is_flagged_with_no_card():
    rows = [r[:] for r in DISCOUNT]
    rows[0][2] = 300  # AH-419: AR typed 400 for 200 closes JE-1 just as well
    row, card = row_and_card(ENTRY_COLS, rows, 1)
    assert row["severity"] in ("Low", "Medium") and DEBIT_SAYS in row["reason"] and not row.get("likely") and card == []


# AH-413 fix round 2: a balance proves the sign only where it is read: a short cash book's, and each account's in one list
def test_a_minus_debit_a_six_or_eight_row_cash_book_carries_as_typed_has_no_flag_and_no_card():
    for n in (6, 8):
        row, card = row_and_card(RUN_COLS, running(RUN[:n]), 3)
        assert DEBIT_SAYS not in row["reason"] and not row.get("likely") and card == [], n


def test_a_minus_debit_that_breaks_a_six_row_cash_book_between_two_balances_that_hold_is_flagged_with_the_amount_without_it():
    honest = [(100, None) if k == 3 else a for k, a in enumerate(RUN[:6])]
    row, card = row_and_card(RUN_COLS, running(honest, {3: (-100, None)}), 3)
    assert row["severity"] == "Medium" and card == ["100"]


def accounts_in_turn(minus=True):
    rows, bal = [], {"Cash": 0, "Bank": 0}
    for k, (g, d, c) in enumerate([("Cash", 500, None), ("Bank", 800, None), ("Cash", None, 120), ("Bank", None, 200), ("Cash", 100, None),
                                   ("Bank", 300, None), ("Cash", 250, None), ("Bank", None, 90), ("Cash", None, 60), ("Bank", 150, None),
                                   ("Cash", 70, None), ("Bank", None, 40)]):
        d = -d if minus and k == 4 else d
        bal[g] += (d or 0) - (c or 0)
        rows.append([f"2024-02-{k + 1:02d}", g, d, c, bal[g]])
    return rows


def test_a_minus_debit_its_own_accounts_balance_carries_among_another_accounts_lines_has_no_flag_and_no_card():
    row, card = row_and_card(["Date", "Account", "Debit", "Credit", "Balance"], accounts_in_turn(), 4)
    assert DEBIT_SAYS not in row["reason"] and not row.get("likely") and card == []


def test_a_minus_debit_that_breaks_its_own_accounts_balance_is_flagged_with_the_amount_without_it():
    rows = accounts_in_turn(minus=False)
    rows[4][2] = -100
    row, card = row_and_card(["Date", "Account", "Debit", "Credit", "Balance"], rows, 4)
    assert row["severity"] == "Medium" and card == ["100"]



def test_a_minus_debit_its_own_entry_closes_is_asked_with_no_card_where_another_entry_is_off_too():
    rows = [r[:] for r in DISCOUNT]
    rows[0][2], rows[8][3] = 300, 650  # AH-419: JE-1 is one sum of lines, which proves no one of them
    row, card = row_and_card(ENTRY_COLS, rows, 1)
    assert row["severity"] == "Low" and DEBIT_SAYS in row["reason"] and card == []


def test_a_minus_debit_its_own_entry_balances_with_as_typed_is_not_asked_where_another_entry_is_off():
    rows = [r[:] for r in DISCOUNT]
    rows[8][3] = 650  # the sheet's debits = credits says nothing; JE-1 balances with the -100 as typed
    row, card = row_and_card(ENTRY_COLS, rows, 1)
    assert DEBIT_SAYS not in row["reason"] and card == []


# a journal that dates only each entry's first line: its entry proves the sign where another entry leaves the sheet off
DATED = [["May 4", "Accounts Receivable", -30000, None], [None, "Sales Revenue", None, 30000], [None, "To record a sale on credit", None, None],
         ["May 4", "Cost of goods sold", 18000, None], [None, "Merchandise Inventory", None, 18000], [None, "To record its cost", None, None],
         ["May 21", "Cash", 20000, None], [None, "Sales Revenue", None, 20000], [None, "To record a sale for cash", None, None],
         ["May 21", "Cost of goods sold", 15000, None], [None, "Merchandise Inventory", None, 15000], [None, "To record its cost", None, None]]


def test_a_minus_debit_its_dated_entry_closes_is_asked_with_no_card_where_another_entry_is_off_too():
    rows = [r[:] for r in DATED]
    rows[4][3] = 81000  # 18000 typed 81000, and a line typed twice: neither the sheet's debits = credits nor every
    rows.insert(9, rows[9][:])  # other date's proves anything now; the first entry's own lines still do
    row, card = row_and_card(["Date", "Account", "Debit", "Credit"], rows, 0)
    assert row["severity"] in ("Low", "Medium") and "Debit -30000 has a minus sign" in row["reason"] and not row.get("likely") and card == []


def test_a_minus_debit_its_dated_entry_balances_with_as_typed_is_neither_flagged_nor_asked():
    rows = [["May 4", "Accounts Receivable", 50000, None], [None, "Sales returns", -20000, None], [None, "Sales Revenue", None, 30000]]
    rows += [[None, "To record a sale net of returns", None, None]] + [r[:] for r in DATED[3:]]
    rows[5][3] = 81000  # with a line typed twice, neither the sheet's debits = credits nor every other date's says
    rows.insert(10, rows[10][:])  # anything; May 4's entry balances with the -20000 as typed
    row, card = row_and_card(["Date", "Account", "Debit", "Credit"], rows, 1)
    assert "Debit -20000 has a minus sign" not in row["reason"] and card == []


# AH-417: a balance carries over every line since the one it was last typed on, so a line whose Balance was left blank still moves it
def blank_balance_above(minus):
    amounts = [(1000, None), (None, 200), (350, None), (200, None), (100, None), (500, None), (None, 75), (220, None), (None, 310),
               (140, None), (None, 60), (410, None), (None, 90)]
    if not minus:
        amounts[4] = (-100, None)  # a refund of half the sale above, written as a minus and taken off the balance
    rows = running(amounts, {4: (-100, None)} if minus else None)
    rows[3][4] = None  # the sale's Balance left blank
    return rows


def test_a_minus_debit_the_balance_takes_off_after_a_line_whose_balance_was_left_blank_has_no_card():
    row, card = row_and_card(RUN_COLS, blank_balance_above(minus=False), 4)
    assert DEBIT_SAYS not in row["reason"] and not row.get("likely") and card == []


def test_a_minus_debit_that_breaks_the_balance_after_a_line_whose_balance_was_left_blank_is_asked_with_no_card():
    row, card = row_and_card(RUN_COLS, blank_balance_above(minus=True), 4)  # AH-419: the blank line's amount could be the slip
    assert row["severity"] == "Low" and DEBIT_SAYS in row["reason"] and card == []


# AH-417: an entry or a trial balance is one sum no other equation pins: the minus proves it only as the one slip that closes it
CONTRA_TB = [["Cash", 15000, None], ["Accounts receivable", 8000, None], ["Equipment", 20000, None], ["Accumulated depreciation", -2000, None],
             ["Supplies", 1200, None], ["Accounts payable", None, 6000], ["Notes payable", None, 10000], ["Capital", None, 23000],
             ["Revenue", None, 14200], ["Rent expense", 3000, None], ["Wages expense", 4000, None]]


def test_a_contra_accounts_minus_debit_in_a_trial_balance_another_line_leaves_off_is_asked_with_no_card():
    row, card = row_and_card(["Account", "Debit", "Credit"], CONTRA_TB, 3)  # Capital 23000 typed for 19000: the same gap
    assert row["severity"] == "Low" and "Debit -2000 has a minus sign" in row["reason"] and card == []


def swap_tb(payable):
    return [["Cash", 15000, None], ["Accounts receivable", 8000, None], ["Supplies", -1350, None], ["Rent expense", 3000, None],
            ["Wages expense", 4000, None], ["Accounts payable", None, payable], ["Capital", None, 10000], ["Revenue", None, 21350 - payable]]


def test_a_minus_debit_in_a_trial_balance_where_another_lines_swap_closes_the_same_gap_has_no_card():
    row, card = row_and_card(["Account", "Debit", "Credit"], swap_tb(6300), 2)  # 6300 for 3600 closes it too
    assert "Debit -1350 has a minus sign" in row["reason"] and card == []


def test_a_minus_debit_in_a_trial_balance_that_only_its_sign_closes_as_one_slip_is_asked_with_no_card():
    row, card = row_and_card(["Account", "Debit", "Credit"], swap_tb(6200), 2)  # AH-419: an amount typed wrong closes it too
    assert row["severity"] in ("Low", "Medium") and "Debit -1350 has a minus sign" in row["reason"] and not row.get("likely") and card == []


# AH-417: a cash book's receipts and payments have no reason to balance, and a cheque Ref column is no entry
RECEIPTS = [["2024-03-01", "Rent", None, 400], ["2024-03-02", "Sales", 250, None], ["2024-03-03", "Customer refund", -150, None],
            ["2024-03-04", "Wages", None, 300], ["2024-03-05", "Sales", 800, None], ["2024-03-06", "Power", None, 90],
            ["2024-03-07", "Sales", 120, None], ["2024-03-08", "Phone", None, 60], ["2024-03-09", "Sales", 500, None],
            ["2024-03-10", "Sales", 210, None], ["2024-03-11", "Transfer to savings", None, 1180]]


def test_a_minus_debit_on_a_cash_books_receipts_that_net_to_twice_it_by_chance_has_no_card():
    row, card = row_and_card(["Date", "Description", "Debit", "Credit"], RECEIPTS, 2)
    assert "Debit -150 has a minus sign" in row["reason"] and card == []


def test_a_minus_debit_where_a_cheque_ref_column_would_cut_entries_has_no_card():
    rows = [r[:3] + [r[3], ref] for r, ref in zip(RECEIPTS[:10], ["101", "", "", "102", "", "103", "", "104", "", ""])]
    rows[8][2] = 170  # the "entry" from cheque 104 on now nets to -2 x 150
    row, card = row_and_card(["Date", "Description", "Debit", "Credit", "Ref"], rows, 2)
    assert "Debit -150 has a minus sign" in row["reason"] and card == []


def test_a_minus_debit_its_entry_numbered_on_the_first_line_closes_is_asked_with_no_card():
    rows = [["1", "Cash", 500, None], ["", "Sales", None, 500], ["2", "Rent", 900, None], ["", "Cash", None, 900],
            ["3", "Supplies", -250, None], ["", "Cash", None, 250], ["4", "Cash", 700, None], ["", "Sales", None, 700],
            ["5", "Wages", 300, None], ["", "Cash", None, 300]]
    row, card = row_and_card(["Entry", "Account", "Debit", "Credit"], rows, 4)
    assert row["severity"] in ("Low", "Medium") and "Debit -250 has a minus sign" in row["reason"] and not row.get("likely") and card == []


def test_a_minus_debit_after_a_line_with_no_balance_and_an_error_or_na_for_its_debit_has_no_card():
    for unknown in ("#VALUE!", "NA"):  # what that line moved is unknown, never 0, so the balance across it proves nothing
        rows = blank_balance_above(minus=False)
        rows[3][2] = unknown
        _, card = row_and_card(RUN_COLS, rows, 4)
        assert card == [], unknown


def test_a_minus_debit_its_entry_numbered_on_the_first_line_balances_with_is_not_asked_where_most_entries_are_off():
    rows = [["1", "Cash", 500, None], ["", "Sales discount", -100, None], ["", "Sales", None, 400], ["2", "Rent", 900, None],
            ["", "Cash", None, 950], ["3", "Supplies", 250, None], ["", "Cash", None, 260], ["4", "Cash", 700, None], ["", "Sales", None, 720]]
    row, card = row_and_card(["Entry", "Account", "Debit", "Credit"], rows, 1)  # entry 1 balances with the -100: a contra written so
    assert "Debit -100 has a minus sign" not in row["reason"] and card == []


# AH-419: a sign is proven only from both sides of a running balance: the balance before row i typed on the line before it,
# the one after typed on the line after and carrying on from row i's as typed, and the minus row i's only amount
HONEST = [(100, None) if k == 3 else a for k, a in enumerate(RUN)]
SHORT = 8  # an 8-row cash book: the balance check's own 8-step rule says nothing there, so only the sign's proof speaks


def debit_card(rows, i):
    row, _ = row_and_card(RUN_COLS, rows, i)
    return row, row.get("likely", {}).get("Debit")


def test_a_minus_debit_that_breaks_a_newest_first_running_balance_between_two_that_hold_is_flagged_with_the_amount_without_it():
    for n in (SHORT, len(HONEST)):
        rows = running(HONEST[:n], {3: (-100, None)})[::-1]
        row, card = row_and_card(RUN_COLS, rows, n - 4)
        assert row["severity"] == "Medium" and DEBIT_SAYS in row["reason"] and card == ["100"], n


def test_a_minus_debit_that_breaks_an_eight_row_cash_book_between_two_balances_that_hold_is_flagged_with_the_amount_without_it():
    row, card = row_and_card(RUN_COLS, running(HONEST[:SHORT], {3: (-100, None)}), 3)
    assert row["severity"] == "Medium" and DEBIT_SAYS in row["reason"] and card == ["100"]


def test_a_contra_accounts_minus_debit_in_a_trial_balance_that_balances_with_it_is_neither_flagged_nor_asked():
    rows = [r[:] for r in CONTRA_TB]
    rows[7][2] = 19000
    row, card = row_and_card(["Account", "Debit", "Credit"], rows, 3)
    assert "Debit -2000 has a minus sign" not in row.get("reason", "") and card == []


def test_a_minus_debit_on_the_last_line_of_a_running_balance_is_asked_with_no_card():
    amounts = HONEST[:SHORT - 1] + [(220, None)]
    row, fix = debit_card(running(amounts, {SHORT - 1: (-220, None)}), SHORT - 1)  # no line after it to show its balance is right
    assert "Debit -220 has a minus sign" in row["reason"] and fix is None


def test_a_minus_debit_whose_next_line_has_no_balance_is_asked_with_no_card():
    rows = running(HONEST[:SHORT], {3: (-100, None)})
    rows[4][4] = None
    row, fix = debit_card(rows, 3)
    assert DEBIT_SAYS in row["reason"] and fix is None


def test_a_right_minus_debit_whose_own_balance_is_typed_off_by_twice_it_gets_no_card_for_its_sign():
    rows = running(RUN[:SHORT])
    rows[3][4] += 200  # the balance is the slip: the line after does not carry on from it
    row, fix = debit_card(rows, 3)
    assert fix is None


def test_a_minus_debit_on_a_line_that_also_has_a_credit_gets_no_card_for_its_sign_in_a_short_book_or_a_long_one():
    amounts = [(100, 40) if k == 3 else a for k, a in enumerate(RUN)]
    assert debit_card(running(amounts, {3: (-100, 40)}), 3)[1] is None  # the long book's balance check names it, no card
    amounts = [(100, 40) if k == 3 else a for k, a in enumerate(RUN[:SHORT])]
    row, fix = debit_card(running(amounts, {3: (-100, 40)}), 3)  # which side is the slip is unknown
    assert fix is None


def test_a_right_refund_on_a_cash_book_day_that_nets_to_zero_without_its_minus_gets_no_card():
    rows = [["2024-03-01", "Cash sales", 600, None], ["", "Rent", None, 450], ["", "Postage", None, 20],
            ["2024-03-02", "Cash sales", 400, None], ["", "Customer refund", -150, None], ["", "Supplies", None, 550],
            ["2024-03-03", "Cash sales", 720, None], ["", "Wages", None, 300], ["2024-03-04", "Cash sales", 380, None],
            ["", "Fuel", None, 65], ["", "Phone", None, 48], ["2024-03-05", "Cash sales", 510, None], ["", "Bank deposit", None, 900]]
    row, card = row_and_card(["Date", "Description", "Debit", "Credit"], rows, 4)
    assert "Debit -150 has a minus sign" in row["reason"] and card == []


def test_a_contra_written_negative_in_a_trial_balance_another_line_leaves_off_gets_no_card_whatever_its_name():
    for name in ("Accum. Depr.", "Acc. depreciation - equipment", "Accum depn", "Provision for doubtful debts"):
        rows = [r[:] for r in CONTRA_TB]
        rows[3][0] = name  # Capital 23000 typed for 19000 leaves the same gap
        row, card = row_and_card(["Account", "Debit", "Credit"], rows, 3)
        assert "Debit -2000 has a minus sign" in row["reason"] and card == [], name


def blank_span(amounts, typed, blank):
    rows = running(amounts, typed)
    rows[blank][4] = None
    return rows


SPAN = [(1000, None), (None, 200), (350, None), (315, None), (-90, None), (500, None), (None, 75), (220, None), (None, 310),
        (140, None), (None, 60), (410, None), (None, 90)]


def test_a_right_refund_after_a_line_with_no_balance_whose_sale_was_swapped_gets_no_card():
    row, card = row_and_card(RUN_COLS, blank_span(SPAN, {3: (135, None)}, 3), 4)  # 135 for 315 closes the same gap
    assert "Debit -90 has a minus sign" in row["reason"] and card == []


def test_a_right_refund_with_no_balance_before_a_swapped_sale_gets_no_card():
    amounts = SPAN[:3] + [(-90, None), (315, None)] + SPAN[5:]
    row, card = row_and_card(RUN_COLS, blank_span(amounts, {4: (135, None)}, 3), 3)
    assert "Debit -90 has a minus sign" in row["reason"] and card == []


def test_a_minus_debit_whose_balance_its_sign_alone_does_not_mend_gets_no_card():
    amounts = [(150, None) if k == 3 else a for k, a in enumerate(RUN[:SHORT])]
    row, fix = debit_card(running(amounts, {3: (-100, None)}), 3)  # 150 typed -100: no sign slip puts it right
    assert fix is None


def test_a_swap_that_closes_an_entry_beside_a_debit_half_its_gap_still_gets_its_card():
    # Wages 4500 typed 5400; Postage 450 is a positive amount, so no minus sign of it could be the slip
    out = scan(COLS, journal() + [["Mar 13", "Wages", 5400, None], [None, "Postage", 450, None], [None, "Cash", None, 4950]])
    assert guesses(out).get(26) == {"Debit": 4500.0}


def test_a_right_refund_under_a_balance_typed_short_by_twice_it_gets_no_card_for_its_sign():
    for n in (SHORT, len(RUN)):
        rows = running(RUN[:n])
        rows[2][4] -= 200  # the balance above is the slip: it does not carry on from the line before it
        assert debit_card(rows, 3)[1] is None, n


def test_a_minus_debit_whose_cheque_ref_run_nets_to_zero_as_typed_is_still_asked():
    rows = [r[:3] + [r[3], ref] for r, ref in zip(RECEIPTS[:10], ["101", "", "", "102", "", "103", "", "104", "", ""])]
    rows[1][2] = 550  # Rent 400, Sales 550, refund -150 from cheque 101 net to 0: a cheque run is no entry, so it carries nothing
    row, card = row_and_card(["Date", "Description", "Debit", "Credit", "Ref"], rows, 2)
    assert "Debit -150 has a minus sign" in row["reason"] and card == []


def test_a_minus_debit_after_a_line_whose_amount_is_an_error_is_asked_even_where_the_balance_carries_it_with_that_line_at_zero():
    for unknown in ("#VALUE!", "NA"):  # what that line moved is unknown, never 0
        rows = running([(0, None) if k == 3 else a for k, a in enumerate(RUN[:3] + [(0, None)] + RUN[3:])])
        rows[3][2], rows[3][4] = unknown, None
        row, card = row_and_card(RUN_COLS, rows, 4)
        assert DEBIT_SAYS in row["reason"] and card == [], unknown


def test_a_balance_break_that_a_swap_of_either_amount_on_its_line_closes_gets_no_card():
    amounts = [(130, 130) if k == 5 else a for k, a in enumerate(RUN)]  # 310 for 130, or 130 for 310: either closes it
    row, _ = row_and_card(RUN_COLS, running(amounts, {5: (310, 130)}), 5)
    assert not row.get("likely")


# AH-425: where a cell on either side could close an entry, neither is proven, whichever amount the sheet writes elsewhere
def sure_cards(columns, rows):
    done = blind_ledgers.scan([{"name": "x", "grid": [columns] + [["" if v is None else v for v in r] for r in rows]}])[0]
    return done["res"]["rows"], [c for rec in done["recs"]["recs"] if not rec.get("guess") for c in rec["changes"]]


def test_an_entry_two_swaps_could_close_is_flagged_with_no_card_though_one_amount_is_written_elsewhere():
    entries = [("Cash", 20000, None, "Capital"), ("Rent expense", 500, None, "Cash"), ("Equipment", 5000, None, "Cash"),
               ("Supplies", 640, None, "Cash"), ("Accounts receivable", 1200, None, "Service revenue"), ("Utilities expense", 180, None, "Cash"),
               ("Cash", 900, None, "Accounts receivable"), ("Wages expense", 1500, None, "Cash"), ("Advertising", 460, None, "Cash"),
               ("Cash", 2300, None, "Service revenue")]
    rows = []
    for n, (debit, amount, _, credit) in enumerate(entries, 1):
        rows += [[n, f"2024-01-{n + 1:02}", debit, 460 if debit == "Supplies" else amount, None], ["", "", credit, None, amount]]
    found, written = sure_cards(["Entry", "Date", "Account", "Debit", "Credit"], rows)
    assert written == [], written
    assert any("The lines of Entry 4 add to Debit 460 and Credit 640" in r["reason"] for r in found), [r["reason"] for r in found]


def test_a_date_first_line_journal_whose_debit_matches_another_entrys_amount_gets_no_card():
    entries = [("Cash", 20000, "Capital", 20000), ("Rent expense", 2150, "Cash", 1250), ("Equipment", 5400, "Cash", 5400),
               ("Supplies", 350, "Accounts payable", 350), ("Accounts receivable", 2150, "Service revenue", 2150),
               ("Utilities expense", 180, "Cash", 180), ("Cash", 900, "Accounts receivable", 900), ("Wages expense", 1500, "Cash", 1500),
               ("Rent expense", 1200, "Cash", 1200)]
    rows = [r for k, (a, dr, b, cr) in enumerate(entries) for r in ([f"2024-01-{k + 2:02}", a, dr, None], [None, b, None, cr])]
    found, written = sure_cards(COLS, rows)
    assert written == [], written
    assert any("add to Debit 2150 and Credit 1250" in r["reason"] for r in found), [r["reason"] for r in found]


def test_a_whole_entry_pasted_again_with_its_date_is_a_duplicate_on_both_of_its_lines_though_the_journal_still_balances():
    rows = journal()
    rows[11:11] = [list(r) for r in rows[9:11]]
    out = scan(COLS, rows)
    assert "Duplicate of row 11" in out[11]["reason"] and "Duplicate of row 12" in out[12]["reason"]


def test_a_third_entry_with_the_same_two_lines_on_another_date_is_still_no_duplicate():
    rows = journal()
    rows[11:11] = [["Mar 6", "Receivable", 500, None], [None, "Revenue", None, 500]]
    assert not any("Duplicate" in r["reason"] for r in scan(COLS, rows))
