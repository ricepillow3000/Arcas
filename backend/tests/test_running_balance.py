"""AH-315: a running balance that drifts. A balance column that is the balance above plus one column minus another (or
plus a signed amount) on 8+ rows, and breaks that on exactly one row, flags that row (Medium) naming the balance and its
parts: a student's ledger whose Balance gained 100 from nowhere on one line. Synthetic sheets only."""
import random

import pandas as pd
from anomaly_hunter.engine.pipeline import running_drift
from anomaly_hunter.server import create_app

APP = create_app().test_client()
NAMES = ["Date", "Account", "Debit", "Credit", "Balance"]


def ledger(n=12, drift_at=(7,), account="Cash", start=1000):
    rows, balance = [], start
    for k in range(n):
        debit, credit = (300 + 20 * k, None) if k % 3 else (None, 150 + 10 * k)
        balance += (debit or 0) - (credit or 0)
        if k in drift_at:
            balance += 100
        rows.append([f"2026-09-{k + 1:02d}", account, debit, credit, balance])
    return rows


def scan(rows, columns=NAMES):
    r = APP.post("/scan", json={"columns": columns, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def drifts(out):
    return {i: r for i, r in enumerate(out) if "every other row's" in r["reason"] or "does not follow the row above" in r["reason"]}


def direct(rows, columns=NAMES):
    df = pd.DataFrame(rows, columns=columns)
    types = {c: "number" if pd.api.types.is_numeric_dtype(df[c]) else "text" for c in columns}
    df["Date" if "Date" in columns else columns[0]] = pd.to_datetime(df["Date" if "Date" in columns else columns[0]])
    types["Date" if "Date" in columns else columns[0]] = "date"
    return [i for i, r in enumerate(running_drift(df, types)) if r]


def ours(out):
    return {i: r for i, r in enumerate(out) if "every other row's" in r["reason"]}


def test_a_balance_that_gains_100_from_nowhere_on_one_row_is_flagged_there_naming_its_parts():
    found = drifts(scan(ledger()))
    assert list(found) == [7]
    assert found[7]["severity"] == "Medium"
    assert set(found[7]["cells"]) == {"Balance", "Debit"}
    assert "Balance 2440 is not 1900 + Debit 440 = 2340" in found[7]["reason"]


def test_the_same_ledger_with_every_balance_right_has_no_drift():
    assert ours(scan(ledger(drift_at=()))) == {}


def test_meaningless_headers_change_nothing():
    assert list(drifts(scan(ledger(), ["c1", "c2", "c3", "c4", "c5"]))) == [7]


def test_a_balance_kept_with_one_signed_amount_column_drifts_the_same_way():
    rows = [[r[0], (r[2] or 0) - (r[3] or 0), r[4]] for r in ledger()]
    assert list(drifts(scan(rows, ["Date", "Amount", "Balance"]))) == [7]


def test_a_credit_balance_that_grows_with_credits_drifts_the_same_way():
    rows = [[d, a, c, dr, b] for d, a, dr, c, b in ledger()]
    assert list(drifts(scan(rows))) == [7]


def test_eight_rows_that_add_up_are_enough_and_seven_are_not():
    assert list(drifts(scan(ledger(n=10, drift_at=(5,))))) == [5]
    assert ours(scan(ledger(n=9, drift_at=(5,)))) == {}


def test_two_separate_rows_that_break_the_run_are_each_flagged_and_a_rule_most_rows_break_is_none():
    assert direct(ledger(n=16, drift_at=(5, 11))) == [5, 11]
    assert direct(ledger(n=16, drift_at=(2, 4, 6, 8, 10, 12))) == []


def test_a_balance_that_follows_its_rule_on_four_steps_for_each_one_it_breaks_is_a_rule_and_three_is_not():
    assert direct(ledger(n=16, drift_at=(3, 6, 9))) == [3, 6, 9]
    assert direct(ledger(n=20, drift_at=(3, 6, 9, 12))) == []
    assert direct(ledger(n=21, drift_at=(3, 6, 9, 12))) == [3, 6, 9, 12]
    assert direct(ledger(n=16, drift_at=(5,))) == [5]


def test_a_new_account_starting_its_own_balance_is_a_reset_not_a_drift():
    rows = ledger(drift_at=(), account="Cash") + ledger(drift_at=(), account="Supplies", start=200)
    assert ours(scan(rows)) == {}


def with_total(rows):
    return rows + [["Total", "", sum(r[2] or 0 for r in rows), sum(r[3] or 0 for r in rows), rows[-1][4]]]


def test_a_total_row_under_the_ledger_is_not_a_step_of_the_run():
    assert ours(scan(with_total(ledger(drift_at=())))) == {}
    assert list(drifts(scan(with_total(ledger())))) == [7]


def test_a_parameter_row_above_the_ledger_is_not_a_step_of_the_run():
    rows = [["", "Credit limit", None, None, 5000, ""]] + [r + ["ok"] for r in ledger()]
    formulas = [[None] * 6] + [[None] * 5 + ['=IF(RC5>R5C5,"over","ok")'] for _ in range(12)]
    r = APP.post("/scan", json={"columns": NAMES + ["Status"], "rows": rows, "formulas": formulas, "start_row": 3, "strength": 5})
    assert r.status_code == 200, r.get_json()
    assert list(drifts(r.get_json()["rows"])) == [8]


def test_a_closing_column_worked_out_on_each_row_alone_is_not_a_running_balance():
    rows = [[f"Item {k}", 500 + 37 * k, 40 + 9 * k, 25 + 4 * k, 500 + 37 * k + 40 + 9 * k - 25 - 4 * k] for k in range(12)]
    rows[6][4] += 100
    assert ours(scan(rows, ["Item", "Opening", "In", "Out", "Closing"])) == {}


def test_rows_that_do_not_move_the_balance_are_not_counted_as_adding_up():
    rows = ledger(n=9, drift_at=(5,))
    rows += [[f"2026-09-{k:02d}", "Cash", None, None, rows[-1][4]] for k in (20, 21, 22)]
    assert ours(scan(rows)) == {}


def relabel(rows, changes):
    label = 0
    for k, r in enumerate(rows):
        label += k in changes
        r[1] = f"Account {label}"
    return rows


def test_a_column_that_changes_on_a_fifth_of_rows_is_a_group_and_on_more_is_not():
    assert ours(scan(relabel(ledger(n=21, drift_at=(7,)), {3, 7, 12, 17}))) == {}
    assert list(drifts(scan(relabel(ledger(n=21, drift_at=(7,)), {3, 7, 12, 15, 17})))) == [7]
    assert direct(relabel(ledger(n=21, drift_at=(7,)), {3, 7, 12, 17})) == []
    assert direct(relabel(ledger(n=21, drift_at=(7,)), {3, 7, 12, 15, 17})) == [7]


def test_the_balance_is_looked_for_among_the_first_12_number_columns_only():
    for width, said in ((12, True), (13, False)):
        names = ["Debit", "Credit"] + [f"n{k}" for k in range(width - 3)] + ["Balance"]
        rows = [[r[2], r[3]] + [(37 * i + 11 * k) % 89 + 1000 * (k + 1) for k in range(width - 3)] + [r[4]]
                for i, r in enumerate(ledger())]
        assert (list(drifts(scan(rows, names))) == [7]) == said, width


def test_a_drift_in_the_second_of_two_accounts_is_flagged_and_the_switch_between_them_is_not():
    rows = ledger(drift_at=(), account="Cash") + ledger(account="Supplies", start=200)
    assert list(drifts(scan(rows))) == [19]


def student(drift_at=(7,)):
    rows = [["2026-08-31", "Opening balance", None, None, 1000]] + ledger(drift_at=drift_at)
    return rows + [["", "Totals", sum(r[2] or 0 for r in rows), sum(r[3] or 0 for r in rows), rows[-1][4]]]


def test_a_totals_row_that_carries_the_last_balance_down_is_a_totals_row_not_a_step_or_a_slip():
    assert {i: r["reason"] for i, r in enumerate(scan(student(drift_at=()))) if r["severity"] in ("High", "Medium")} == {}
    assert list(drifts(scan(student()))) == [8]


def test_a_totals_row_with_a_wrong_sum_beside_the_carried_balance_is_still_checked():
    rows = student(drift_at=())
    rows[13][3] += 10
    assert "Credit 790 on the totals row, but the rows above add up to 780" in scan(rows)[13]["reason"]


def test_without_the_word_total_a_row_of_sums_that_repeats_the_balance_is_still_a_record():
    rows = student(drift_at=())
    rows[13][1] = ""
    assert scan(rows)[13]["reason"] != "Totals/summary row - not checked"


def test_a_fee_that_shows_up_once_in_its_own_column_is_no_drift():
    rows, balance = [], 5000
    for k in range(14):
        deposit, withdrawal, fee = (None, None, 15) if k == 9 else (400 + 30 * k, None, None) if k % 2 else (None, 120 + 11 * k, None)
        balance += (deposit or 0) - (withdrawal or 0) - (fee or 0)
        rows.append([f"2026-09-{k + 1:02d}", deposit, withdrawal, fee, balance])
    assert ours(scan(rows, ["Date", "Deposits", "Withdrawals", "Fees", "Balance"])) == {}


def test_a_balance_that_moved_with_nothing_beside_it_names_only_the_balance():
    rows = ledger(drift_at=())
    rows[7][2] = None
    found = drifts(scan(rows))
    assert list(found) == [7]
    assert found[7]["cells"] == ["Balance"]
    assert found[7]["reason"].startswith("Balance 2340 is not 1900, though")


def test_small_rates_are_judged_to_the_decimals_they_are_typed_in():
    for seed in range(10):
        draw = random.Random(seed).uniform
        rows = [[f"R{k}", round(draw(0.001, 0.004), 5), round(draw(0.001, 0.004), 5)] for k in range(15)]
        assert ours(scan(rows, ["Ref", "Rate1", "Rate2"])) == {}, seed


def cents(drift=0.0):
    rows, balance = [], 1000.1
    for k in range(12):
        debit, credit = (300.1 + 20.2 * k, None) if k % 3 else (None, 150.3 + 10.7 * k)
        balance += (debit or 0) - (credit or 0) + (drift if k == 7 else 0)
        rows.append([f"2026-09-{k + 1:02d}", "Cash", debit, credit, round(balance, 2)])
    return rows


def test_a_cent_of_drift_in_a_ledger_kept_in_cents_is_caught_and_its_honest_cents_are_not():
    assert ours(scan(cents())) == {}
    assert list(drifts(scan(cents(drift=0.01)))) == [7]


def test_one_balance_cell_typed_wrong_is_flagged_on_its_row_and_the_next_row_is_not():
    rows = ledger(drift_at=())
    rows[7][4] += 100
    found = drifts(scan(rows))
    assert list(found) == [7]
    assert "Balance 2440 does not follow the row above: Balance 1900 + Debit - Credit = 2340, and the row below starts from 2340 too" in found[7]["reason"]
    assert found[7]["likely"] == {"Balance": 2340}


def test_two_breaks_in_a_row_that_do_not_cancel_are_no_drift():
    rows = ledger(drift_at=())
    rows[7][4] += 100
    for r in rows[8:]:
        r[4] += 40
    assert ours(scan(rows)) == {}


def big(fee):
    rows, balance, draw = [], 12_345_678.91, random.Random(0).uniform
    for k in range(20):
        amount = fee if k == 9 else round(draw(-500, 500), 2)
        balance = round(balance + amount, 2)
        rows.append([f"2026-09-{k + 1:02d}", amount, balance])
    return rows


def test_a_five_cent_fee_on_a_balance_of_millions_is_judged_against_the_balance_not_the_fee():
    assert ours(scan(big(0.05), ["Date", "Amount", "Balance"])) == {}
    rows = big(0.05)
    rows[9][2] = round(rows[9][2] + 0.01, 2)
    for r in rows[10:]:
        r[2] = round(r[2] + 0.01, 2)
    assert list(drifts(scan(rows, ["Date", "Amount", "Balance"]))) == [9]


def year_to_date(drift_at=None):
    rows = []
    for year in (2025, 2026):
        ytd = 0
        for k, month in enumerate("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()):
            sales = 1000 + 37 * k + 11 * (year - 2025)
            ytd += sales + (100 if (year, k) == drift_at else 0)
            rows.append([f"{month} {year}", sales, ytd])
    return rows


def test_a_year_to_date_column_that_starts_again_each_january_is_a_reset_not_a_drift():
    assert ours(scan(year_to_date(), ["Month", "Sales", "YTD"])) == {}
    assert list(drifts(scan(year_to_date(drift_at=(2026, 5)), ["Month", "Sales", "YTD"]))) == [17]


BANK = ["Date", "Deposits", "Withdrawals", "Fees", "Balance"]


def bank(fee_at=None, fee=15, drift_at=None, empty=0):
    return scan(bank_rows(fee_at, fee, drift_at, empty), BANK)


def bank_rows(fee_at=None, fee=15, drift_at=None, empty=0):
    rows, balance = [], 5000
    for k in range(14):
        deposit, withdrawal = (400 + 30 * k, empty) if k % 2 else (empty, 120 + 11 * k)
        charge = fee if k == fee_at else empty
        if k == fee_at:
            deposit = withdrawal = empty
        balance += (deposit or 0) - (withdrawal or 0) - (charge or 0) + (100 if k == drift_at else 0)
        rows.append([f"2026-09-{k + 1:02d}", deposit, withdrawal, charge, balance])
    return rows


def test_a_fee_in_a_column_filled_with_zeros_is_no_drift_like_one_in_a_blank_column():
    assert drifts(bank(fee_at=9)) == {}
    assert drifts(bank(fee_at=9, empty=None)) == {}


def test_a_one_off_number_that_does_not_close_the_gap_does_not_hide_a_drift():
    assert list(drifts(bank(fee_at=9, drift_at=9, empty=None))) == [9]
    assert list(drifts(bank(fee_at=9, drift_at=9))) == [9]
    assert "does not follow the row above" in bank(fee_at=9, drift_at=9)[9]["reason"]
    assert direct(bank_rows(fee_at=9, drift_at=9, empty=None), BANK) == [9]
    assert direct(bank_rows(fee_at=9, drift_at=9), BANK) == [9]


def test_a_column_with_a_number_on_every_row_never_explains_a_break_however_close_it_comes():
    rows, balance = [], 5000
    for k in range(14):
        deposit, withdrawal = (400 + 30 * k, 0) if k % 2 else (0, 120 + 11 * k)
        balance += deposit - withdrawal - (8 + k if k in (5, 9) else 0)
        rows.append([f"2026-09-{k + 1:02d}", deposit, withdrawal, 8 + k, balance])
    assert list(drifts(scan(rows, ["Date", "Deposits", "Withdrawals", "Tax", "Balance"]))) == [5, 9]


def one_off_rows(sign, typed=15):
    rows, balance = [], 5000
    for k in range(14):
        deposit, withdrawal = (400 + 30 * k, 0) if k % 2 else (0, 120 + 11 * k)
        balance += deposit - withdrawal + (sign * abs(typed) if k == 9 else 0)
        rows.append([f"2026-09-{k + 1:02d}", deposit, withdrawal, typed if k == 9 else 0, balance])
    return rows


def one_off(header, sign, typed=15, sides=("Deposits", "Withdrawals")):
    return drifts(scan(one_off_rows(sign, typed), ["Date", *sides, header, "Balance"]))


def test_a_fee_added_to_the_balance_where_it_should_be_taken_away_is_flagged():
    assert one_off("Fees", -1) == {}
    assert list(one_off("Fees", +1)) == [9]
    assert list(one_off("Charges", +1)) == [9]


def test_a_dividend_taken_from_the_balance_where_it_should_be_added_is_flagged():
    assert one_off("Dividends", +1) == {}
    assert list(one_off("Dividends", -1)) == [9]
    assert list(one_off("Refund", -1)) == [9]


def test_each_balance_check_on_its_own_flags_a_fee_or_dividend_moved_the_wrong_way():
    for header, sign in (("Fees", 1), ("Dividends", -1)):
        names = ["Date", "Deposits", "Withdrawals", header, "Balance"]
        assert "does not follow the row above" in scan(one_off_rows(sign), names)[9]["reason"]
        df = pd.DataFrame(one_off_rows(sign), columns=names).assign(Date=lambda d: pd.to_datetime(d["Date"]))
        said = running_drift(df, {"Date": "date", **{c: "number" for c in names[1:]}})
        assert [i for i, r in enumerate(said) if r] == [9]


def test_on_a_card_whose_balance_is_money_owed_a_fee_that_adds_to_it_is_never_flagged():
    def card(spent):
        rows, owed = [], 800
        for k in range(14):
            charge, payment = (60 + 7 * k, 0) if k % 2 else (0, 40 + 5 * k)
            owed += charge - payment + (25 if k == 9 else 0)
            rows.append([f"2026-09-{k + 1:02d}", charge, payment, 25 if k == 9 else 0, owed])
        return drifts(scan(rows, ["Date", spent, "Payments", "Fees", "Balance"]))
    assert card("Charges") == {}
    assert card("Purchases") == {}


def test_a_fee_typed_as_a_negative_number_and_taken_away_is_honest():
    assert one_off("Fees", -1, typed=-15) == {}
    assert one_off("Tax", -1, typed=-15) == {}
    assert list(one_off("Fees", +1, typed=-15)) == [9]


def test_a_ledger_of_credits_and_debits_may_be_money_owed_so_its_one_off_fee_counts_either_way():
    assert one_off("Fees", +1, sides=("Credit", "Debit")) == {}
    assert one_off("Fees", -1, sides=("Credit", "Debit")) == {}


def test_a_header_of_more_than_one_word_names_no_direction_since_a_second_word_can_turn_it_round():
    for header in ("Charge reversal", "Tax rebate", "Fee waived", "Charge back", "Deposit returned", "Interest charged", "Late fee"):
        assert one_off(header, +1) == {} and one_off(header, -1) == {}, header


def test_interest_names_no_direction_since_overdraft_interest_takes_away_what_interest_earned_adds():
    assert one_off("Interest", +1) == {}
    assert one_off("Interest", -1) == {}


def test_a_one_off_column_whose_header_names_no_direction_explains_a_break_either_way():
    assert one_off("Adjustment", -1) == {}
    assert one_off("Adjustment", +1) == {}


def test_the_running_balance_sentence_names_only_the_cells_with_numbers():
    df = pd.DataFrame(bank_rows(drift_at=4), columns=BANK).assign(Date=lambda d: pd.to_datetime(d["Date"]))
    said = running_drift(df, {"Date": "date", **{c: "number" for c in BANK[1:]}})
    assert [i for i, r in enumerate(said) if r] == [4] and set(said[4][0].cols) == {"Balance", "Withdrawals"}


def test_a_drift_the_carry_check_already_says_is_said_once_in_its_words():
    out = bank(drift_at=4)
    assert ours(out) == {} and out[4]["severity"] == "Medium"
    assert out[4]["reason"].count("Balance 5594") == 1 and "does not follow the row above" in out[4]["reason"]


def test_a_balance_that_forgot_the_balance_above_is_caught_and_only_a_new_month_starts_again():
    rows = ledger(drift_at=())
    for r in rows[7:]:
        r[4] -= rows[6][4]
    assert list(drifts(scan(rows))) == [7]


def test_a_column_of_zeros_with_one_interest_payment_is_never_read_as_taken_away():
    rows, balance = [], 4000
    for k in range(16):
        amount, interest = (0, 3.21) if k == 11 else ((250 + 13 * k) if k % 2 else -(140 + 9 * k), 0)
        balance = round(balance + amount + interest, 2)
        rows.append([f"2026-09-{k + 1:02d}", amount, interest, balance])
    assert drifts(scan(rows, ["Date", "Amount", "Interest", "Balance"])) == {}


def test_a_fiscal_year_to_date_that_starts_again_each_july_is_a_reset_not_a_drift():
    rows, ytd = [], 0
    for k in range(24):
        year, month = 2024 + (k + 6) // 12, (k + 6) % 12 + 1
        sales = 1000 + 37 * (k % 12) + 11 * (k // 12)
        ytd = sales if month == 7 else ytd + sales
        rows.append([f"{year}-{month:02d}-01", sales, ytd])
    assert ours(scan(rows, ["Month", "Sales", "YTD"])) == {}


def test_items_numbered_with_codes_each_start_their_own_balance():
    rows = []
    for item, start in ((5001, 40), (5002, 90)):
        on_hand = start
        for k in range(10):
            received, issued = (20 + k, None) if k % 3 == 0 else (None, 5 + k)
            on_hand += (received or 0) - (issued or 0)
            rows.append([item, received, issued, on_hand])
    assert ours(scan(rows, ["Item", "Received", "Issued", "OnHand"])) == {}


def test_a_year_typed_as_a_number_starts_a_year_to_date_again():
    rows = [[r[0][-4:], k % 12 + 1, r[1], r[2]] for k, r in enumerate(year_to_date())]
    rows = [[int(y), m, s, t] for y, m, s, t in rows]
    assert ours(scan(rows, ["Year", "Month", "Sales", "YTD"])) == {}


def cycle(labels, laps):
    rows = []
    for lap in range(laps):
        total = 0
        for k, label in enumerate(labels):
            amount = 600 + 13 * k + 7 * lap
            total += amount
            rows.append([label, amount, total])
    return rows


def test_a_year_to_date_beside_months_with_no_year_starts_again_when_the_months_come_round():
    months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    for laps in (2, 3):
        assert ours(scan(cycle(months, laps), ["Month", "Sales", "YTD Sales"])) == {}
        assert ours(scan(cycle(list(range(1, 13)), laps), ["Month", "Sales", "YTD Sales"])) == {}
        assert ours(scan(cycle([f"Week {w}" for w in range(1, 14)], laps), ["Week", "Units", "QTD Units"])) == {}
    assert ours(scan(cycle("Mon Tue Wed Thu Fri".split(), 2), ["Day", "Sales", "WTD Sales"])) == {}


def test_a_balance_that_forgot_the_balance_above_is_caught_though_its_label_repeats_the_first_rows():
    rows = [[f"R{k}" if k != 7 else "R0", *r[2:]] for k, r in enumerate(ledger(drift_at=()))]
    for r in rows[7:]:
        r[3] -= rows[6][3]
    assert list(drifts(scan(rows, ["Ref", "Debit", "Credit", "Balance"]))) == [7]


def test_a_cash_book_that_forgot_the_balance_above_on_one_monday_is_caught_though_its_days_come_round():
    rows, balance = [], 5000
    for k in range(20):
        receipts, payments = 400 + 11 * k, 150 + 3 * k
        balance = receipts - payments if k == 10 else balance + receipts - payments
        rows.append(["Mon Tue Wed Thu Fri".split()[k % 5], receipts, payments, balance])
    assert list(drifts(scan(rows, ["Day", "Receipts", "Payments", "Cash"]))) == [10]


def debit_and_credit_ledger(typed, carried, at=13, n=30):
    rows, balance = [], 5000
    for k in range(n):
        debit, credit = (typed if k == at else 120 + (k * 53) % 400), 80 + (k * 29) % 300
        balance += (carried if k == at else debit) - credit
        rows.append([f"2026-09-{k + 1:02d}", "Cash", debit, credit, balance])
    return rows


def test_a_half_debit_the_running_balance_carries_is_not_called_not_a_whole_number():
    out = scan(debit_and_credit_ledger(412.5, 412.5))
    assert out[13]["severity"] in (None, "") and not out[13]["reason"]


def test_a_lone_decimal_debit_the_running_balance_does_not_carry_is_still_flagged():
    out = scan(debit_and_credit_ledger(7.3, 73))
    assert out[13]["severity"] in ("Low", "Medium")
    assert "Debit" in out[13]["cells"]


def test_a_lone_decimal_in_a_column_the_balance_does_not_read_keeps_its_whole_number_note():
    rows = [r + [10 + k % 7] for k, r in enumerate(debit_and_credit_ledger(200, 200))]
    rows[13][5] = 7.3
    out = scan(rows, [*NAMES, "Units"])
    assert out[13]["severity"] == "Low" and "Units 7.3 is not a whole number" in out[13]["reason"]


def test_a_half_debit_a_formula_balance_carries_is_still_called_not_a_whole_number_since_a_formula_is_no_witness():
    rows = debit_and_credit_ledger(7.3, 7.3)
    formulas = [[None] * 4 + ["=R[-1]C+RC[-2]-RC[-1]" if k else None] for k in range(30)]
    r = APP.post("/scan", json={"columns": NAMES, "rows": rows, "strength": 5, "formulas": formulas})
    assert r.status_code == 200, r.get_json()
    assert "Debit 7.3 is not a whole number" in r.get_json()["rows"][13]["reason"]


def long_ledger(n=30, sign_flip=(), balance_typo=(), text_debit=()):
    rows, balance = [], 1000
    for k in range(n):
        debit, credit = (300 + 20 * k, None) if k % 3 else (None, 150 + 10 * k)
        balance += (debit or 0) - (credit or 0)
        shown = balance + 70 if k in balance_typo else balance
        rows.append([f"2026-09-{k + 1:02d}", "Cash", "1,200 CHF" if k in text_debit else debit, -credit if k in sign_flip else credit, shown])
    return rows


def test_three_separate_slips_in_one_ledger_are_each_flagged_on_their_own_row():
    out = scan(long_ledger(sign_flip=(21,), balance_typo=(13,), text_debit=(5,)))
    found = drifts(out)
    assert sorted(found) == [5, 13]
    assert all(r["severity"] == "Medium" and "Balance" in r["cells"] for r in found.values())
    assert out[21]["severity"] == "Medium" and "Credit -360 has a minus sign" in out[21]["reason"]


def test_a_credit_with_the_wrong_sign_is_named_with_its_own_cell_and_its_sign_back_while_the_balance_has_other_slips():
    out = scan(long_ledger(sign_flip=(21,), balance_typo=(13,), text_debit=(5,)))
    assert set(out[21]["cells"]) == {"Credit"} and out[21]["likely"] == {"Credit": 360}


def test_one_balance_typo_among_other_slips_is_one_flag_not_two():
    found = drifts(scan(long_ledger(sign_flip=(21,), balance_typo=(13,), text_debit=(5,))))
    assert 13 in found and 14 not in found


def test_a_balance_that_follows_its_rule_on_only_six_rows_in_ten_gets_no_balance_flags():
    rows = long_ledger()
    for k in range(30):
        if k % 5 in (1, 3):
            rows[k][4] += 10 * (k + 1)
    assert direct(rows) == []
    assert ours(scan(rows)) == {}


def test_a_column_with_a_number_on_every_row_that_closes_a_break_does_not_turn_it_into_a_fee():
    rows, balance = [], 5000
    for k in range(14):
        deposit, withdrawal = (400 + 30 * k, 0) if k % 2 else (0, 120 + 11 * k)
        balance += deposit - withdrawal - (8 + k if k in (5, 9) else 0)
        rows.append([f"2026-09-{k + 1:02d}", deposit, withdrawal, 8 + k, balance])
    found = drifts(scan(rows, ["Date", "Deposits", "Withdrawals", "Fees", "Balance"]))
    assert list(found) == [5, 9]
    assert all("does not follow the row above" in found[i]["reason"] for i in (5, 9))
