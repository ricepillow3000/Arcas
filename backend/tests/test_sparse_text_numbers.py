"""AH-401: a number typed as text in a sparse money column, one that holds only 1-3 real numbers among blanks and labels
(a trial balance's Credit column, an inventory card's Cost, an aging bucket). It was flagged nowhere: one text number
beside one real number is half the column, not under half (`TEXT_SHARE`), and a heading or label repeated down the
column made it a text column, so the number check never ran on it."""
from anomaly_hunter.server import create_app

C = create_app().test_client()
SAID = "is typed as text, so Excel's SUM and AVERAGE skip it"


def said(cols, rows):
    out = C.post("/scan", json={"columns": cols, "rows": rows}).get_json()["rows"]
    return {i: o["reason"] for i, o in enumerate(out) if SAID in o["reason"]}


def trial_balance(credit):
    return ["Account", "Debit", "Credit"], [["Cash", 4200, ""], ["Supplies", 350, ""], ["Equipment", 9100, ""],
                                            ["Rent expense", 1200, ""], ["Wages expense", 2600, ""],
                                            ["Service revenue", "", credit], ["Notes payable", "", 5000]]


def test_one_text_number_beside_one_real_number_in_a_credit_column_is_flagged():
    cols, rows = trial_balance("12450.00")
    hits = said(cols, rows)
    assert list(hits) == [5] and 'Credit "12450.00" ' + SAID in hits[5]


def test_a_label_cell_in_the_column_does_not_hide_a_text_number():
    cols = ["Account", "Debit", "Credit"]
    rows = [["Sales", "", "S40"], ["Sales discounts", 18, ""], ["Purchases", 600, ""], ["Purchase discounts", "", 12],
            ["Freight", "", 9], ["Purchase returns", "", "24.00"], ["Transportation-in", 36, ""]]
    assert list(said(cols, rows)) == [5]


def test_a_money_header_carries_a_column_whose_labels_outnumber_its_numbers():
    cols = ["Date", "Description", "Debit", "Credit"]
    rows = [["July 5", "Sale", "5000.00", ""], ["July 15", "Payment", "", 5000], ["Account: Blue", "", "", ""],
            ["Date", "Description", "Debit", "Credit"], ["July 15", "Sale", 7000, ""]]
    assert list(said(cols, rows)) == [0]


def test_an_unnamed_column_mostly_numbers_is_flagged_but_its_labels_are_not():
    cols = ["Customer", "Total", "Bucket"]
    rows = [["", "", "61 - 90"], ["X", 5000, ""], ["Z", 400, "200.00"], ["Others", 9000, 600],
            ["Rate", "", "x 25%"], ["Estimate", 2400, 200], ["Total", 16800, 800]]
    assert list(said(cols, rows)) == [2]


def test_an_unnamed_column_with_more_labels_than_numbers_is_left_alone():
    cols = ["Item", "Qty", "Note"]
    rows = [["Pens", 4, "blue"], ["Ink", 2, "black"], ["Pads", 9, "lined"], ["Clips", 7, 30], ["Tape", 1, "45"]]
    assert said(cols, rows) == {}


def test_codes_typed_as_text_all_through_are_how_the_column_is_written():
    cols = ["Account no", "Account", "Balance"]
    rows = [["101", "Cash", 4200], ["112", "Receivables", 1800], ["201", "Payables", 900], ["301", "Capital", 5100]]
    assert said(cols, rows) == {}


def test_an_id_column_of_zero_padded_codes_is_left_alone():
    cols = ["Item", "Cost", "Code"]
    rows = [["Pens", 4, "00123"], ["Ink", 2, 7], ["Pads", 9, 8], ["Clips", 7, 9]]
    assert said(cols, rows) == {}


def test_five_text_numbers_with_few_real_ones_are_the_columns_way_of_writing():
    cols = ["Account", "Amount"]
    rows = [[f"Acct {k}", f"{100 * k}.00"] for k in range(1, 6)] + [["Other", "Memo"], ["Cash", 50], ["Bank", 75],
                                                                      ["Loan", 90], ["Fees", 20], ["Tax", 35]]
    assert said(cols, rows) == {}


def test_four_text_numbers_beside_as_many_real_ones_are_each_a_slip():
    cols = ["Account", "Amount"]
    rows = [[f"Acct {k}", f"{100 * k}.00"] for k in range(1, 5)] + [["Other", "Memo"], ["Cash", 50], ["Bank", 75],
                                                                      ["Loan", 90], ["Fees", 20]]
    assert list(said(cols, rows)) == [0, 1, 2, 3]


def test_more_text_numbers_than_real_ones_in_a_text_column_are_left_alone():
    cols = ["Account", "Amount"]
    rows = [["A", "100.00"], ["B", "200.00"], ["C", "Memo"], ["D", 50]]
    assert said(cols, rows) == {}


def test_a_formula_written_as_text_is_no_number():
    cols = ["Account", "Debit", "Credit"]
    rows = [["Cash (8 x $550.00)", "(8 x $550.00)", ""], ["Sales", "", 4400], ["Rent", 900, ""], ["Wages", "Debit", ""]]
    assert said(cols, rows) == {}


def test_two_text_numbers_beside_one_real_number_are_the_columns_way_of_writing():
    cols = ["Account", "Amount"]
    rows = [["A", "100.00"], ["B", "200.00"], ["C", ""], ["D", 50]]
    assert said(cols, rows) == {}


def test_a_column_with_as_many_labels_as_numbers_and_no_money_header_is_left_alone():
    cols = ["Item", "Qty", "Note"]
    rows = [["Pens", 4, "blue"], ["Ink", 2, "black"], ["Pads", 9, 30], ["Clips", 7, 45], ["Tape", 1, "60"]]
    assert said(cols, rows) == {}
