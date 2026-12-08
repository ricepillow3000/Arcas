import re
from pathlib import Path

import pytest

from anomaly_hunter.engine.ledger import side
from anomaly_hunter.server import create_app

APP = create_app().test_client()
SURE = ("High", "Medium")
TB_COLS = ["Account", "Debit", "Credit"]
JOURNAL_COLS = ["Date", "Account", "Debit", "Credit"]

TRIAL_BALANCE = [
    ["Cash", 5200, None], ["Accounts Receivable", 1800, None], ["Supplies", 400, None],
    ["Prepaid Insurance", 600, None], ["Equipment", 12000, None],
    ["Accumulated Depreciation - Equipment", None, 2000], ["Accounts Payable", None, 2100],
    ["Unearned Revenue", None, 500], ["Owner's Capital", None, 10000], ["Owner's Drawings", 1000, None],
    ["Service Revenue", None, 10750], ["Sales Returns and Allowances", 300, None],
    ["Rent Expense", 1200, None], ["Wages Expense", 2500, None], ["Utilities Expense", 350, None],
]

JOURNAL_LINES = [
    ("Cash", 3000, None), ("Cash", 2200, None), ("Accounts Receivable", 1800, None), ("Supplies", 400, None),
    ("Prepaid Insurance", 600, None), ("Equipment", 12000, None),
    ("Accumulated Depreciation - Equipment", None, 2000), ("Accounts Payable", None, 1100),
    ("Accounts Payable", None, 1000), ("Unearned Revenue", None, 500), ("Owner's Capital", None, 10000),
    ("Owner's Drawings", 1000, None), ("Service Revenue", None, 6000), ("Service Revenue", None, 4750),
    ("Sales Returns and Allowances", 300, None), ("Rent Expense", 600, None), ("Rent Expense", 600, None),
    ("Wages Expense", 1250, None), ("Wages Expense", 1250, None), ("Utilities Expense", 250, None),
    ("Utilities Expense", 150, None), ("Utilities Expense", None, 50),
]


def with_totals(rows):
    debit = sum(r[1] or 0 for r in rows)
    credit = sum(r[2] or 0 for r in rows)
    return rows + [["Totals", debit, credit]]


def trial_balance(**changes):
    rows = [list(r) for r in TRIAL_BALANCE]
    for r in rows:
        if r[0] in changes:
            r[1], r[2] = changes[r[0]]
    return with_totals(rows)


def journal():
    return [[f"2026-03-{1 + i:02d}", a, d, c] for i, (a, d, c) in enumerate(JOURNAL_LINES)]


def scan(columns, rows):
    r = APP.post("/scan", json={"columns": columns, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def sure(out):
    return {i: r["reason"] for i, r in enumerate(out) if r["severity"] in SURE}


def ledger_rows(out):
    return {i for i, r in enumerate(out) if any(k == "ledger" for k, _ in r.get("kinds", []))}


def plain(text):
    return re.sub(r"(?<=\d),(?=\d)", "", text).lower()


def test_a_clean_trial_balance_with_contra_accounts_has_no_sure_flag():
    assert sure(scan(TB_COLS, trial_balance())) == {}


def test_a_clean_journal_with_one_refund_line_has_no_sure_flag():
    assert sure(scan(JOURNAL_COLS, journal())) == {}


def test_accounts_payable_ending_in_a_debit_is_flagged_on_its_row_naming_the_account_and_the_side():
    rows = trial_balance(**{"Accounts Payable": (2100, None), "Cash": (1000, None)})
    hit = sure(scan(TB_COLS, rows))
    row = [r[0] for r in rows].index("Accounts Payable")
    assert row in hit
    assert "accounts payable" in plain(hit[row]) and "debit" in plain(hit[row])


def test_rent_expense_ending_in_a_credit_is_flagged_on_its_row_naming_the_account_and_the_side():
    rows = trial_balance(**{"Rent Expense": (None, 1200), "Cash": (7600, None)})
    hit = sure(scan(TB_COLS, rows))
    row = [r[0] for r in rows].index("Rent Expense")
    assert row in hit
    assert "rent expense" in plain(hit[row]) and "credit" in plain(hit[row])


def test_cash_ending_in_a_credit_is_flagged_on_its_row():
    rows = trial_balance(Cash=(None, 5200), **{"Accounts Receivable": (1800 + 10400, None)})
    hit = sure(scan(TB_COLS, rows))
    assert [r[0] for r in rows].index("Cash") in hit


def test_a_trial_balance_whose_debit_total_is_not_its_credit_total_names_both_totals():
    rows = trial_balance(**{"Wages Expense": (2050, None)})
    hit = sure(scan(TB_COLS, rows))
    assert list(hit) == [len(rows) - 1]
    assert "24900" in plain(hit[len(rows) - 1]) and "25350" in plain(hit[len(rows) - 1])


def test_a_totals_row_typed_wrong_is_never_an_account_and_names_the_real_totals_on_its_own_row():
    rows = trial_balance(**{"Wages Expense": (2050, None)})
    rows[-1][1] = 25000
    hit = sure(scan(TB_COLS, rows))
    assert list(hit) == [len(rows) - 1]
    assert "24900" in plain(hit[len(rows) - 1]) and "25350" in plain(hit[len(rows) - 1])


def test_contra_accounts_are_not_flagged_on_their_own_rows():
    rows = trial_balance()
    out = scan(TB_COLS, rows)
    contra = ["Accumulated Depreciation - Equipment", "Owner's Drawings", "Sales Returns and Allowances"]
    assert [out[[r[0] for r in rows].index(a)]["severity"] for a in contra] == [None, None, None]


def test_one_refund_line_on_an_expense_is_not_flagged_while_its_total_is_a_debit():
    out = scan(JOURNAL_COLS, journal())
    refund = next(i for i, r in enumerate(JOURNAL_LINES) if r[0] == "Utilities Expense" and r[2] == 50)
    assert out[refund]["severity"] is None


def test_a_trial_balance_off_by_one_cent_is_flagged_and_one_off_by_float_noise_is_not():
    off = [["Cash", 100.01, None], ["Owner's Capital", None, 100.0]]
    assert any("100.01" in plain(t) for t in sure(scan(TB_COLS, off)).values())
    noise = [["Cash", 0.1, None], ["Accounts Receivable", 0.2, None], ["Owner's Capital", None, 0.3]]
    assert sure(scan(TB_COLS, noise)) == {}


def test_an_account_the_rules_do_not_know_is_never_judged_while_the_known_ones_still_are():
    rows = trial_balance(**{"Accounts Payable": (2100, None), "Cash": (1000, None)})
    rows.insert(0, ["Misc Holdings", None, 40])
    rows[-1][1:] = [rows[-1][1], rows[-1][2] + 40]
    hit = sure(scan(TB_COLS, rows))
    assert [r[0] for r in rows].index("Accounts Payable") in hit and 0 not in hit


def test_cash_over_and_short_with_a_credit_total_is_not_judged():
    rows = trial_balance()
    rows[-1][1] += 15
    rows[-1][2] += 15
    rows[:0] = [["Petty Cash", 15, None], ["Cash Over and Short", None, 15]]
    assert scan(TB_COLS, rows)[1]["severity"] is None


def test_a_bank_statement_with_a_debit_and_a_credit_column_is_no_ledger():
    rows = [["Coffee shop", 40, None], ["Salary", None, 2000], ["Landlord", 90, None], ["Gym", 30, None],
            ["Refund from Tom", None, 25], ["Groceries", 60, None]]
    assert sure(scan(["Account", "Debit", "Credit"], rows)) == {}


def test_the_account_sides_file_is_packaged_for_the_wheel_and_the_exe():
    root = Path(__file__).resolve().parents[2]
    assert "engine/account_sides.json" in (root / "pyproject.toml").read_text(encoding="utf-8")
    spec = (root / "packaging" / "AnomalyHunter.spec").read_text(encoding="utf-8")
    assert '"account_sides.json"), "anomaly_hunter/engine")' in spec


def test_a_clean_trial_balance_of_cost_sales_tax_interest_and_loss_accounts_has_no_flag():
    rows = with_totals([
        ["Cash", 3000, None], ["Cost of Goods Sold", 1200, None], ["Cost of Sales", 300, None],
        ["Interest Expense", 100, None], ["Loss on Sale of Equipment", 150, None],
        ["Sales Tax Payable", None, 80], ["Interest Income", None, 70], ["Investment Income", None, 300],
        ["Owner's Capital", None, 2000], ["Sales", None, 2300]])
    assert sure(scan(TB_COLS, rows)) == {}


def test_a_correct_trial_balance_has_no_row_flagged_not_even_its_totals_row():
    rows = with_totals([
        ["Cash", 7000, None], ["Accounts Receivable", 2500, None], ["Supplies", 800, None],
        ["Equipment", 12000, None], ["Accumulated Depreciation", None, 1200], ["Accounts Payable", None, 600],
        ["Unearned Revenue", None, 1000], ["Owner's Capital", None, 15000], ["Owner's Drawings", 1500, None],
        ["Service Revenue", None, 9800], ["Rent Expense", 1200, None], ["Wages Expense", 2600, None]])
    out = scan(TB_COLS, rows)
    assert rows[-1][1:] == [27600, 27600]
    assert sure(out) == {}


def test_a_vendor_named_total_wine_with_its_own_amounts_stays_a_data_row():
    rows = [[f"Vendor {i}", 100 + i, None] for i in range(10)] + [["Total Wine", 5000, 5000]]
    out = scan(TB_COLS, rows)
    assert out[-1]["reason"] != "Totals/summary row - not checked"
    assert "totals row" not in out[-1]["reason"], out[-1]["reason"]


def test_a_journal_amount_a_thousand_times_the_rest_is_still_judged_by_its_limits():
    lines = []
    for k in range(40):
        lines += [[f"2026-03-{1 + k % 28:02d}", "Cash", 900 + k * 7, None], [f"2026-03-{1 + k % 28:02d}", "Service Revenue", None, 900 + k * 7]]
    lines[10][2] = 900000
    assert 20 in sure(scan(JOURNAL_COLS, lines)) or 10 in sure(scan(JOURNAL_COLS, lines))


def test_a_total_row_that_fills_more_cells_than_the_rows_above_is_still_a_summary_row():
    rows = [[f"Shop {i}", 100 + 3 * i, None] if i % 2 else [f"Shop {i}", None, 100 + 3 * i] for i in range(10)]
    rows.append(["Total", sum(r[1] or 0 for r in rows), sum(r[2] or 0 for r in rows)])
    out = scan(["Shop", "Online", "Counter"], rows)
    assert out[-1]["reason"] == "Totals/summary row - not checked"


def test_a_march_journal_paying_an_old_bill_is_not_read_as_a_trial_balance():
    rows = [["2026-03-01", "Accounts Payable", 500, None], ["2026-03-01", "Cash", None, 500],
            ["2026-03-02", "Rent Expense", 300, None], ["2026-03-02", "Cash", None, 300],
            ["2026-03-05", "Accounts Receivable", None, 200], ["2026-03-05", "Cash", 200, None]]
    assert ledger_rows(scan(JOURNAL_COLS, rows)) == set()


def test_one_account_s_ledger_card_with_a_balance_column_is_not_read_as_a_trial_balance():
    rows = [["2026-03-01", "Cash", 5000, None, 5000], ["2026-03-02", "Cash", None, 300, 4700],
            ["2026-03-03", "Cash", None, 1200, 3500], ["2026-03-04", "Cash", 800, None, 4300],
            ["2026-03-05", "Cash", None, 400, 3900]]
    assert ledger_rows(scan(["Date", "Account", "Debit", "Credit", "Balance"], rows)) == set()


def test_a_dated_bank_statement_with_an_account_column_is_not_read_as_a_trial_balance():
    rows = [["2026-03-01", "Deposit", "Sales", None, 3000], ["2026-03-02", "Landlord", "Rent Expense", 1200, None],
            ["2026-03-03", "Staples", "Supplies", 90, None], ["2026-03-04", "PG&E", "Utilities Expense", 150, None],
            ["2026-03-05", "Owner", "Owner's Drawings", 500, None],
            ["2026-03-06", "Owner", "Owner's Capital", None, 2000]]
    assert ledger_rows(scan(["Date", "Description", "Account", "Debit", "Credit"], rows)) == set()


NAMES = {
    "Sales Salaries Expense": "D", "Sales Commissions Expense": "D", "Sales Tax Expense": "D", "Cash Short and Over": "",
    "Cash Over/Short": "", "Cash Over & Short": "", "Dividends Payable": "C", "Cash Dividends Payable": "C",
    "Dividend Revenue": "C", "Dividends Income": "C", "Stock Dividends Distributable": "C",
    "Common Stock Dividend Distributable": "C", "Discount on Bonds Payable": "D", "Premium on Bonds Payable": "C",
    "Obligations under Capital Lease": "C", "Capital Lease Obligation": "C", "Owner's Drawing": "D",
    "Owner, Withdrawal": "D", "Sales Ret. & Allow.": "D", "Preferred Stock": "C", "Notes Receivable": "D",
    "Allowance for Doubtful Accounts": "C", "Loss Contingency Liability": "C", "Interest Revenue": "C",
    "Purchases Returns and Allowances": "C", "Accounts Payable": "C", "Wages Payable": "C",
    "Accumulated Depreciation\u2014Equipment": "C", "Depreciation Expense": "D", "Owner's Investments": "C",
    "Retained Earnings": "C", "Treasury Stock": "D", "Paid-in Capital in Excess of Par": "C", "Cash Equivalents": "D",
    "Petty Cash": "D", "Cost of Sales": "D", "Cost of Goods Sold": "D", "Sales Tax Payable": "C",
    "Interest Income": "C", "Interest Expense": "D", "Loss on Sale of Equipment": "D", "Gain on Sale of Equipment": "C",
    "Assets under Capital Lease": "D", "Paid-in Capital from Treasury Stock": "C", "Discount on Notes Payable": "D",
    "Discount on Notes Receivable": "C", "Purchase Discounts Lost": "D", "Sales Discounts Forfeited": "C", "Service Revenue": "C", "Unearned Revenue": "C", "Sales Discounts": "D",
}


@pytest.mark.parametrize("name,expected", NAMES.items())
def test_an_account_name_reads_as_its_textbook_side(name, expected):
    assert side(name) == expected


def test_credits_typed_as_negative_numbers_are_read_as_credits():
    rows = [[a, d, -c if c else c] for a, d, c in trial_balance()]
    assert sure(scan(TB_COLS, rows)) == {}


def test_one_negative_credit_among_positive_ones_is_not_flipped():
    rows = trial_balance()
    rows[5][2] = -rows[5][2]
    assert 5 in sure(scan(TB_COLS, rows))


def sheet_with_known_share(known, unknown):
    rows = [["Cash", 1000, None], ["Accounts Payable", 200, None], ["Owner's Capital", None, 1200], ["Rent Expense", 100, None],
            ["Wages Expense", 100, None], ["Service Revenue", None, 200]][:known]
    rows += [[f"Widgets {i}", 100, None] for i in range(unknown)]
    return rows


def test_a_sheet_whose_account_names_are_exactly_sixty_percent_known_is_read():
    assert 1 in ledger_rows(scan(TB_COLS, sheet_with_known_share(3, 2)))


def test_a_sheet_whose_account_names_are_just_under_sixty_percent_known_is_not_read():
    assert ledger_rows(scan(TB_COLS, sheet_with_known_share(4, 3))) == set()


def test_a_learned_ignore_of_the_account_sides_check_is_accepted_and_silences_it():
    rows = trial_balance(**{"Accounts Payable": (2100, None), "Cash": (1000, None)})
    r = APP.post("/scan", json={"columns": TB_COLS, "rows": rows, "strength": 5, "learned": {"ignore": [["ledger", "Debit"]]}})
    assert r.status_code == 200
    assert not any(row["severity"] in SURE and "accounts payable" in row["reason"].lower() for row in r.get_json()["rows"])


def test_an_account_on_two_rows_is_no_trial_balance_even_without_dates():
    rows = [["Accounts Payable", 500, None], ["Cash", None, 500], ["Rent Expense", 300, None], ["Cash", None, 300],
            ["Owner's Capital", None, 800], ["Cash", 800, None]]
    assert ledger_rows(scan(TB_COLS, rows)) == set()


def test_a_sheet_with_a_third_amount_column_is_no_trial_balance():
    rows = [[a, d, c, 100] for a, d, c in trial_balance(**{"Accounts Payable": (2100, None), "Cash": (1000, None)})]
    assert ledger_rows(scan(["Account", "Debit", "Credit", "Balance"], rows)) == set()


def quarter_sheet(typed):
    rows = [[f"Region {i}", 1000 + 37 * i, 900 + 41 * i, 800 + 29 * i] for i in range(12)]
    totals = [sum(r[k] for r in rows) for k in (1, 2, 3)]
    totals[0] = typed or totals[0]
    return rows + [["Total"] + totals], sum(r[1] for r in rows)


def test_a_total_typed_a_little_off_its_column_s_sum_is_still_flagged_on_a_wide_total_row():
    rows, real = quarter_sheet(None)
    rows, real = quarter_sheet(real + 43)
    out = scan(["Region", "Q1", "Q2", "Q3"], rows)
    assert out[-1]["severity"] in SURE and out[-1]["reason"] != "Totals/summary row - not checked"


def test_a_totals_cell_typed_off_the_accounts_it_adds_is_flagged_naming_the_cell_and_the_real_sum():
    rows = trial_balance()
    rows[-1][1:] = [25400, 25400]
    hit = sure(scan(TB_COLS, rows))
    assert len(rows) - 1 in hit
    assert "25400" in plain(hit[len(rows) - 1]) and "25350" in plain(hit[len(rows) - 1])


def test_a_total_typed_to_the_cent_over_cents_amounts_is_still_a_summary_row():
    rows = [[f"Shop {i}", round(10.1 * (i + 1) + 0.07 * i, 2), None] if i % 2 else [f"Shop {i}", None, round(10.1 * (i + 1) + 0.07 * i, 2)] for i in range(10)]
    rows.append(["Total", round(sum(r[1] or 0 for r in rows), 2), round(sum(r[2] or 0 for r in rows), 2)])
    assert scan(["Shop", "Online", "Counter"], rows)[-1]["reason"] == "Totals/summary row - not checked"


def two_blocks(second_q1):
    first = [[f"Region {i}", 1000 + 37 * i, 900 + 41 * i] for i in range(6)]
    second = [[f"Region {i}", 1000 + 37 * i, 900 + 41 * i] for i in range(6, 12)]
    total = lambda rows, k: sum(r[k] for r in rows)
    return first + [["Total", total(first, 1), total(first, 2)]] + second + [["Total", second_q1(total(second, 1)), total(second, 2)]]


def test_a_second_total_typed_a_little_off_one_column_s_sum_is_flagged_and_an_exact_one_is_not():
    cols = ["Region", "Q1", "Q2"]
    assert scan(cols, two_blocks(lambda v: v))[-1]["reason"] == "Totals/summary row - not checked"
    off = scan(cols, two_blocks(lambda v: round(v * 1.003)))[-1]
    assert off["severity"] in SURE and off["reason"] != "Totals/summary row - not checked"


def test_a_second_total_typed_to_the_cent_over_cents_amounts_is_still_a_summary_row():
    shops = lambda a: [[f"Shop {i}", round(10.1 * (i + 1) + 0.07 * i + 0.095, 2), round(5.3 * (i + 1) + 0.11 * i + 2.093, 2)] for i in range(a, a + 6)]
    first, second = shops(0), shops(6)
    total = lambda rows: ["Total", round(sum(r[1] for r in rows), 2), round(sum(r[2] for r in rows), 2)]
    assert any(sum(r[k] for r in second) != round(sum(r[k] for r in second), 2) for k in (1, 2))
    assert scan(["Shop", "Online", "Counter"], first + [total(first)] + second + [total(second)])[-1]["reason"] == "Totals/summary row - not checked"


def test_one_undated_journal_entry_is_not_read_as_a_trial_balance():
    assert ledger_rows(scan(TB_COLS, [["Accounts Payable", 500, None], ["Cash", None, 500]])) == set()


def test_undated_adjusting_entries_are_not_read_as_a_trial_balance():
    rows = [["Supplies Expense", 300, None], ["Supplies", None, 300], ["Depreciation Expense", 200, None],
            ["Accumulated Depreciation", None, 200], ["Unearned Revenue", 400, None], ["Service Revenue", None, 400]]
    assert ledger_rows(scan(TB_COLS, rows)) == set()


def test_a_trial_balance_with_retained_earnings_and_no_capital_row_is_read():
    rows = trial_balance(**{"Accounts Payable": (2100, None), "Cash": (1000, None)})
    rows[[r[0] for r in rows].index("Owner's Capital")][0] = "Retained Earnings"
    assert [r[0] for r in rows].index("Accounts Payable") in ledger_rows(scan(TB_COLS, rows))


def test_a_trial_balance_with_common_stock_and_no_capital_row_is_read():
    rows = trial_balance(**{"Accounts Payable": (2100, None), "Cash": (1000, None)})
    rows[[r[0] for r in rows].index("Owner's Capital")][0] = "Common Stock"
    assert [r[0] for r in rows].index("Accounts Payable") in ledger_rows(scan(TB_COLS, rows))


def test_account_titles_in_the_plural_is_an_account_column():
    rows = trial_balance(**{"Accounts Payable": (2100, None), "Cash": (1000, None)})
    assert [r[0] for r in rows].index("Accounts Payable") in ledger_rows(scan(["Account Titles", "Debit", "Credit"], rows))


def test_a_correct_trial_balance_with_credits_typed_negative_has_its_totals_row_left_alone():
    rows = [[a, d, -c if c else c] for a, d, c in trial_balance()]
    assert sure(scan(TB_COLS, rows)) == {}
