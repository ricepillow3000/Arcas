"""AH-305: which common accounting-student slips Arcas catches and which it misses. SCORECARD is the measured answer:
a "missed" slip is a gap to close later, not a pass to hide. Synthetic homework sheets only, one planted slip each."""
import pytest
from anomaly_hunter.server import create_app

APP = create_app().test_client()
SURE = ("High", "Medium")

SCORECARD = {
    "journal_amount_transposed_in_the_ledger": "missed",
    "running_balance_that_drifts": "missed",
    "debit_typed_in_the_credit_column": "caught",
    "typed_total_a_little_off": "caught",
    "entry_posted_twice": "caught",
    "trial_balance_that_does_not_balance": "caught",
}

ACCOUNTS = ["Cash", "Supplies", "Rent Expense", "Wages Expense", "Utilities Expense", "Accounts Receivable"]


def scan(columns, rows):
    r = APP.post("/scan", json={"columns": columns, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def sure_rows(out):
    return {i for i, r in enumerate(out) if r["severity"] in SURE}


def posting(slip):
    rows = [[f"2026-09-{k + 1:02d}", ACCOUNTS[k % 6], 100 + 50 * k, 100 + 50 * k] for k in range(10)]
    if slip:
        rows[5][3] = 530
    return ["Date", "Account", "Journal Amount", "Ledger Amount"], rows, 5, "Ledger Amount"


def drift(slip):
    rows, balance = [], 1000
    for k in range(12):
        debit, credit = (300 + 20 * k, None) if k % 3 else (None, 150 + 10 * k)
        balance += (debit or 0) - (credit or 0)
        if slip and k == 7:
            balance += 100
        rows.append([f"2026-09-{k + 1:02d}", "Cash", debit, credit, balance])
    return ["Date", "Account", "Debit", "Credit", "Balance"], rows, 7, "Balance"


TRIAL = [["Cash", 5200, None], ["Accounts Receivable", 1800, None], ["Supplies", 400, None],
         ["Equipment", 12000, None], ["Accounts Payable", None, 2100], ["Owner's Capital", None, 15000],
         ["Service Revenue", None, 4000], ["Rent Expense", 1200, None], ["Wages Expense", 500, None]]


def with_totals(rows):
    return rows + [["Totals", sum(r[1] or 0 for r in rows), sum(r[2] or 0 for r in rows)]]


def wrong_column(slip):
    rows = [list(r) for r in TRIAL]
    if slip:
        rows[2][1], rows[2][2] = None, 400
    return ["Account", "Debit", "Credit"], with_totals(rows), 2, "Credit"


def total_off(slip):
    rows = [[a, 100 + 40 * k] for k, a in enumerate(["Rent", "Wages", "Supplies", "Utilities", "Insurance", "Fuel", "Repairs", "Travel"])]
    total = sum(r[1] for r in rows)
    return ["Expense", "Amount"], rows + [["Total", total + 10 if slip else total]], 8, "Amount"


def twice(slip):
    rows = [[f"2026-09-{k + 1:02d}", ["Cash", "Accounts Receivable"][k % 2], 120 + 45 * k, None] for k in range(10)]
    rows += [[r[0], "Service Revenue", None, r[2]] for r in rows[:10]]
    if slip:
        rows.insert(5, list(rows[4]))
    return ["Date", "Account", "Debit", "Credit"], rows, 5, "Debit"


def unbalanced(slip):
    rows = [list(r) for r in TRIAL]
    if slip:
        rows[8][1] = 5000
    return ["Account", "Debit", "Credit"], with_totals(rows), 9, "Debit"


SHEETS = {
    "journal_amount_transposed_in_the_ledger": posting,
    "running_balance_that_drifts": drift,
    "debit_typed_in_the_credit_column": wrong_column,
    "typed_total_a_little_off": total_off,
    "entry_posted_twice": twice,
    "trial_balance_that_does_not_balance": unbalanced,
}


def test_the_scorecard_and_the_sheets_list_the_same_slips():
    assert set(SCORECARD) == set(SHEETS)


@pytest.mark.parametrize("slip", SCORECARD)
def test_arcas_flags_or_misses_each_planted_student_slip_as_the_scorecard_says(slip):
    columns, rows, planted, column = SHEETS[slip](True)
    out = scan(columns, rows)
    caught = planted in sure_rows(out) and column in out[planted]["cells"]
    assert caught == (SCORECARD[slip] == "caught"), (out[planted]["severity"], out[planted]["reason"], sure_rows(out))


@pytest.mark.parametrize("slip", SCORECARD)
def test_the_same_homework_sheet_without_the_slip_has_no_sure_flag(slip):
    columns, rows, _, _ = SHEETS[slip](False)
    out = scan(columns, rows)
    assert sure_rows(out) == set(), {i: out[i]["reason"] for i in sure_rows(out)}
