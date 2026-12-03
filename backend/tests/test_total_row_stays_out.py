"""AH-289: a trial balance's last row, "TOTAL" with a blank Account Name and the Debit and Credit sums, fills as many cells
as any account, so it was no sparse summary row: "Debit is 90750 above limit 59000" and a card "Change 90750 to 9075?"
that would wreck the total. A row labelled Total whose numbers equal the sum of the rows above it is a total, however full."""
from anomaly_hunter.agents.scan_agent import scan

COLUMNS = ["Account No", "Account Name", "Debit", "Credit"]
DEBITS = [12500, 8200, 15300, 22000, 9800, 3600, 11250, 5340, 1800, 960]
CREDITS = [6400, 2100, 15000, 20000, 5400, 30000, 8000]


def book(label="TOTAL"):
    rows = [[1000 + i, f"Debit account {i}", d, ""] for i, d in enumerate(DEBITS)]
    rows += [[2000 + i, f"Credit account {i}", "", c] for i, c in enumerate(CREDITS)]
    rows.append([label, "", sum(DEBITS), sum(CREDITS)])
    return rows


def test_a_full_total_row_that_adds_up_the_rows_above_is_left_out_with_no_flag():
    out = scan(COLUMNS, book(), fair=False)[1]
    assert out[-1]["reason"] == "Totals/summary row - not checked"
    assert out[-1]["severity"] is None


def test_a_grand_total_row_is_left_out_too():
    assert scan(COLUMNS, book("Grand Total"), fair=False)[1][-1]["reason"] == "Totals/summary row - not checked"


def test_an_account_called_total_assets_clearing_among_the_rows_is_still_checked():
    rows = book()[:-1]
    rows.insert(5, ["1900", "Total Assets Clearing", 4100, ""])
    out = scan(COLUMNS, rows, fair=False)[1]
    assert out[5]["reason"] != "Totals/summary row - not checked"


def test_a_row_labelled_total_whose_numbers_do_not_add_up_the_rows_above_is_still_checked():
    rows = book()
    rows[-1][2] = sum(DEBITS) * 10
    assert scan(COLUMNS, rows, fair=False)[1][-1]["reason"] != "Totals/summary row - not checked"


def test_a_full_row_not_labelled_total_is_never_taken_for_one_however_it_adds_up():
    assert scan(COLUMNS, book("Closing balance"), fair=False)[1][-1]["reason"] != "Totals/summary row - not checked"


def test_a_total_that_is_half_a_percent_off_its_rows_is_still_left_out_and_past_that_it_is_checked():
    near, far = book(), book()
    near[-1][3] = round(sum(CREDITS) * 1.004)
    far[-1][3] = round(sum(CREDITS) * 1.006)
    assert scan(COLUMNS, near, fair=False)[1][-1]["reason"] == "Totals/summary row - not checked"
    assert scan(COLUMNS, far, fair=False)[1][-1]["reason"] != "Totals/summary row - not checked"
