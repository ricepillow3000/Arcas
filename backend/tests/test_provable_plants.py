"""AH-384: a planted slip counts toward "fixed right" only when the sheet's own arithmetic can prove the true value."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bench"))
import provable
from test_ledger_scorecard import tally

BAL = [["Who", "Amt", "Balance"], ["A", 100, 100], ["B", 5, 5], ["A", 200, 300], ["B", 7, 12], ["A", -50, 250], ["B", 3, 15]]
PAY = [["Line", "Payee", "Amount"]] + [[i, "P%d" % (i % 3), 100.5 + 7 * i] for i in range(1, 12)]


def plant(row, col, kind="transposed_digits", true=None):
    return {"row": row, "col": col, "kind": kind, "true": true}


def test_a_balance_that_follows_its_amounts_proves_a_slip_in_either_column_per_group():
    for p in (plant(3, "Balance", true=300), plant(4, "Amt", true=7)):
        assert provable.mark(BAL, [p])[0]["provable"]


def test_a_newest_first_balance_proves_a_slip():
    g = [["Amount", "Balance"]] + [[a, b] for a, b in [(4, 14), (3, 10), (5, 7), (2, 2)]]
    assert provable.mark(g, [plant(2, "Amount", true=3)])[0]["provable"]


def test_a_typed_total_proves_a_slip_in_the_rows_it_adds():
    g = [["Item", "Cost"], ["a", 10], ["b", 20.5], ["c", 4], ["Total", 34.5]]
    assert provable.mark(g, [plant(2, "Cost", true=20.5)])[0]["provable"]


def test_a_row_identity_proves_a_slip():
    g = [["Gross", "Refunds", "Net"]] + [[100 + i * 9, i, 100 + i * 8] for i in range(1, 8)]
    assert provable.mark(g, [plant(3, "Gross", true=127)])[0]["provable"]


def test_a_plain_payment_list_proves_nothing():
    assert not provable.mark(PAY, [plant(4, "Amount", true=128.5)])[0]["provable"]


def test_a_number_typed_as_text_is_always_provable():
    assert provable.mark(PAY, [plant(4, "Amount", "number_as_text", 128.5)])[0]["provable"]


def test_a_duplicated_row_has_no_value_to_write_so_it_is_no_provable_fix():
    p = {"row": 2, "col": "", "ci": None, "kind": "duplicated_row", "true": None}
    assert provable.mark(PAY, [p])[0]["provable"] is False


def test_a_repeated_header_is_read_at_the_column_the_key_names():
    g = [["Item", "Cost", "Cost"], ["a", 3.3, 10], ["b", 7.1, 20.5], ["c", 1.9, 4], ["Total", None, 34.5]]
    assert provable.mark(g, [dict(plant(2, "Cost", true=20.5), ci=2)])[0]["provable"]


def test_a_slip_outside_the_table_arcas_read_counts_as_missed():
    from test_ledger_scorecard import grade
    d = {"planted": [plant(2, "Amt", true=5)], "totals": [], "dup_sources": []}
    t = {"startRow": 3, "rows": [{}], "columns": ["Amt"]}
    res = {"rows": [{"severity": "Low", "reason": ""}]}
    out = grade(d, t, res, {"rows": [], "recs": []})
    assert out["found"][2] is False and out["fixed"][2] is False


def test_a_key_that_says_provable_is_kept():
    assert not provable.mark(BAL, [dict(plant(3, "Balance", true=300), provable=False)])[0]["provable"]


def test_fixed_counts_only_provable_plants_and_fixed_of_all_stays_shown():
    books = [{"name": "n", "planted": [dict(plant(1, "A", true=1), provable=True), dict(plant(2, "A", true=2), provable=False)]}]
    graded = [{"found": {1: True, 2: True}, "fixed": {1: True, 2: False}, "wrong": [], "fa": [], "fa_unplanted": []}]
    r = tally(books, graded)
    assert (r["fixed"], r["fixed_all"]) == (100, 50)
