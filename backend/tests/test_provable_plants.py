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


def test_the_right_value_in_the_planted_cell_is_a_fix_whatever_arcas_names_its_column():
    from test_ledger_scorecard import grade
    d = {"planted": [dict(plant(4, "Units", true=1800), ci=1)], "totals": [], "dup_sources": []}
    t = {"startRow": 1, "startCol": 0, "rows": [{}] * 4, "columns": ["Column A", "Column B", "Column C"]}
    res = {"rows": [{"severity": "Low", "reason": ""}] * 3 + [{"severity": "Medium", "reason": "x"}]}
    out = grade(d, t, res, {"rows": [4], "recs": [{"changes": [{"cell": "B5", "new": "1800"}]}]})
    assert out["fixed"][4] is True and out["wrong"] == []


def test_the_right_value_in_the_wrong_column_is_still_wrong():
    from test_ledger_scorecard import grade
    d = {"planted": [dict(plant(4, "Units", true=1800), ci=1)], "totals": [], "dup_sources": []}
    t = {"startRow": 1, "startCol": 0, "rows": [{}] * 4, "columns": ["Column A", "Units", "Cost"]}
    res = {"rows": [{"severity": "Low", "reason": ""}] * 3 + [{"severity": "Medium", "reason": "x"}]}
    out = grade(d, t, res, {"rows": [4], "recs": [{"changes": [{"cell": "C5", "new": "1800"}]}]})
    assert out["fixed"][4] is False and len(out["wrong"]) == 1


def test_a_key_that_says_provable_is_kept():
    assert not provable.mark(BAL, [dict(plant(3, "Balance", true=300), provable=False)])[0]["provable"]


def test_fixed_counts_only_provable_plants_and_fixed_of_all_stays_shown():
    books = [{"name": "n", "planted": [dict(plant(1, "A", true=1), provable=True), dict(plant(2, "A", true=2), provable=False)]}]
    graded = [{"found": {1: True, 2: True}, "fixed": {1: True, 2: False}, "wrong": [], "fa": [], "fa_unplanted": []}]
    r = tally(books, graded)
    assert (r["fixed"], r["fixed_all"]) == (100, 50)


JOURNAL = [["Date", "Account", "Debit", "Credit"], ["Mar 1", "Cash", 4100, None], [None, "Rent", 900, None], [None, "Revenue", None, 5000],
           ["Mar 2", "Supplies", 340, None], [None, "Payable", None, 340], ["Mar 3", "Cash", 700, None], [None, "Fees", None, 700]]


def planted_journal(row, col, value):
    g = [list(r) for r in JOURNAL]
    g[row][col] = value
    return g


def test_two_digits_swapped_in_the_one_cell_that_mends_its_entry_are_provable():
    assert provable.mark(planted_journal(1, 2, 1400), [plant(1, "Debit", "transposed_digits", 4100)])[0]["provable"]


def test_a_minus_sign_in_the_one_cell_that_mends_its_entry_is_provable():
    assert provable.mark(planted_journal(3, 3, -5000), [plant(3, "Credit", "wrong_sign", 5000)])[0]["provable"]


def test_a_zero_too_many_in_the_one_cell_that_mends_its_entry_is_provable():
    assert provable.mark(planted_journal(3, 3, 50000), [plant(3, "Credit", "wrong_sign", 5000)])[0]["provable"]


def test_a_slip_whose_value_is_not_the_one_that_mends_the_entry_is_not_provable():
    assert not provable.mark(planted_journal(1, 2, 1400), [plant(1, "Debit", "transposed_digits", 4000)])[0]["provable"]


def test_a_slip_in_an_entry_that_never_balanced_is_not_provable():
    g = planted_journal(1, 2, 1400)
    g[1][2], g[2][2] = 1400, 800
    assert not provable.mark(g, [plant(1, "Debit", "transposed_digits", 4100)])[0]["provable"]


def test_two_cells_that_could_each_mend_the_entry_leave_the_slip_unprovable():
    g = [["Date", "Account", "Debit", "Credit"], ["Mar 1", "Cash", 4010, None], [None, "Revenue", None, 4100],
         ["Mar 2", "Cash", 100, None], [None, "Fees", None, 100], ["Mar 3", "Cash", 200, None], [None, "Fees", None, 200]]
    assert not provable.mark(g, [plant(1, "Debit", "transposed_digits", 4100)])[0]["provable"]


def test_a_trial_balance_whose_columns_were_equal_proves_the_one_cell_that_breaks_them():
    g = [["Account", "Debit", "Credit"], ["Cash", 5010, None], ["Rent", 1400, None], ["Revenue", None, 6500], ["Fees", None, 0]]
    assert provable.mark(g, [plant(1, "Debit", "transposed_digits", 5100)])[0]["provable"]
