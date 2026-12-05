"""AH-315: a running balance that drifts. A balance column that is the balance above plus one column minus another (or
plus a signed amount) on 8+ rows, and breaks that on exactly one row, flags that row (Medium) naming the balance and its
parts: a student's ledger whose Balance gained 100 from nowhere on one line. Synthetic sheets only."""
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
    return {i: r for i, r in enumerate(out) if "every other row's" in r["reason"]}


def test_a_balance_that_gains_100_from_nowhere_on_one_row_is_flagged_there_naming_its_parts():
    found = drifts(scan(ledger()))
    assert list(found) == [7]
    assert found[7]["severity"] == "Medium"
    assert set(found[7]["cells"]) == {"Balance", "Debit", "Credit"}
    assert "Balance 2440 is not 1900 + Debit 440 = 2340" in found[7]["reason"]


def test_the_same_ledger_with_every_balance_right_has_no_drift():
    assert drifts(scan(ledger(drift_at=()))) == {}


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
    assert drifts(scan(ledger(n=9, drift_at=(5,)))) == {}


def test_two_rows_that_break_the_run_are_no_drift():
    assert drifts(scan(ledger(n=16, drift_at=(5, 11)))) == {}


def test_a_new_account_starting_its_own_balance_is_a_reset_not_a_drift():
    rows = ledger(drift_at=(), account="Cash") + ledger(drift_at=(), account="Supplies", start=200)
    assert drifts(scan(rows)) == {}


def with_total(rows):
    return rows + [["Total", "", sum(r[2] or 0 for r in rows), sum(r[3] or 0 for r in rows), rows[-1][4]]]


def test_a_total_row_under_the_ledger_is_not_a_step_of_the_run():
    assert drifts(scan(with_total(ledger(drift_at=())))) == {}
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
    assert drifts(scan(rows, ["Item", "Opening", "In", "Out", "Closing"])) == {}


def test_rows_that_do_not_move_the_balance_are_not_counted_as_adding_up():
    rows = ledger(n=9, drift_at=(5,))
    rows += [[f"2026-09-{k:02d}", "Cash", None, None, rows[-1][4]] for k in (20, 21, 22)]
    assert drifts(scan(rows)) == {}


def relabel(rows, changes):
    label = 0
    for k, r in enumerate(rows):
        label += k in changes
        r[1] = f"Account {label}"
    return rows


def test_a_column_that_changes_on_a_fifth_of_rows_is_a_group_and_on_more_is_not():
    assert drifts(scan(relabel(ledger(n=21, drift_at=(7,)), {3, 7, 12, 17}))) == {}
    assert list(drifts(scan(relabel(ledger(n=21, drift_at=(7,)), {3, 7, 12, 15, 17})))) == [7]


def test_the_balance_is_looked_for_among_the_first_12_number_columns_only():
    for width, said in ((12, True), (13, False)):
        names = ["Debit", "Credit"] + [f"n{k}" for k in range(width - 3)] + ["Balance"]
        rows = [[r[2], r[3]] + [(37 * i + 11 * k) % 89 + 1000 * (k + 1) for k in range(width - 3)] + [r[4]]
                for i, r in enumerate(ledger())]
        assert (list(drifts(scan(rows, names))) == [7]) == said, width
