"""AH-402, AH-403: a small posted journal (entry number, account, Dr, Cr, memo; zeros written on the empty side). Its
entries are read by the column that names them (je_number) or whose values are entry numbers (JE-1, JE-1, JE-2...), so an
entry that does not balance is said, and a line with an amount on both sides is asked about. A memo is what a person
wrote: its capitals are no accounting mistake and get no card. Synthetic sheets only."""
from anomaly_hunter.server import create_app

APP = create_app().test_client()
COLS = ["je_number", "account", "dr", "cr", "memo"]


def scan(cols, rows):
    r = APP.post("/scan", json={"columns": cols, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def said(out, word):
    return {i: r["reason"] for i, r in enumerate(out) if word in r["reason"]}


def cards(out):
    return {i: {**r.get("likely", {}), **r.get("maybe", {}), **r.get("exact", {})} for i, r in enumerate(out)
            if r.get("likely") or r.get("maybe") or r.get("exact")}


def journal(ids=lambda k: f"JE-{201 + k}"):
    lines = [[("Wages expense", 61200, 0, "June wages"), ("Wages payable", 0, 61200, "")],
             [("Rent expense", 4300, 0, "June rent"), ("Cash", 0, 4300, "")],
             [("Supplies expense", 0, 1870, "Supplies used"), ("Supplies", 1870, 0, "")],
             [("Utilities expense", 950, 0, "Power bill"), ("Accounts payable", 0, 950, "")]]
    return [[ids(k), a, dr, cr, memo] for k, entry in enumerate(lines) for a, dr, cr, memo in entry]


def test_a_balanced_four_entry_journal_says_nothing():
    out = scan(COLS, journal())
    assert {i: r["reason"] for i, r in enumerate(out) if r["severity"]} == {} and cards(out) == {}


def test_an_entry_whose_debit_and_credit_are_two_digits_swapped_is_said_on_its_first_line_with_no_card():
    rows = journal()
    rows[3][3] = 3400
    out = scan(COLS, rows)
    assert set(said(out, "off by 900")) == {2}
    assert "The lines of je_number JE-202 add to dr 4300 and cr 3400, off by 900 (a gap that divides by 9" in out[2]["reason"]
    assert cards(out) == {}


def test_entry_numbers_under_a_header_that_names_no_entry_are_read_by_their_shape():
    rows = [r[:4] + ["Posted"] for r in journal()]
    rows[3][3] = 3400
    assert set(said(scan(["ref", "account", "dr", "cr", "memo"], rows), "off by 900")) == {2}


def test_plain_numbers_under_a_header_that_names_no_entry_are_not_four_entries():
    rows = [r[:4] + ["Posted"] for r in journal(lambda k: 201 + k)]
    rows[3][3] = 3400
    assert said(scan(["ref", "account", "dr", "cr", "memo"], rows), "off by") == {}


def test_an_entry_one_swap_of_one_cell_closes_gets_that_cell_as_its_card():
    rows = journal()
    rows[2:4] = [["JE-202", "Equipment", 3000, 0, "Printer"], ["JE-202", "Cash", 0, 1250, ""],
                 ["JE-202", "Notes payable", 0, 1570, ""]]
    out = scan(COLS, rows)
    assert cards(out) == {4: {"cr": 1750}}


def test_a_line_with_an_amount_on_both_sides_is_asked_about_with_no_card():
    rows = journal()
    rows[6][3], rows[7][3] = 150, 800
    out = scan(COLS, rows)
    assert set(said(out, "both")) == {6}
    assert "dr 950 and cr 150" in out[6]["reason"] and cards(out) == {}


def test_a_sheet_whose_every_line_has_both_sides_is_how_it_is_written():
    rows = [[f"JE-{201 + k // 2}", f"Account {k}", [100, 50][k % 2] + k // 2, [50, 100][k % 2] + k // 2, ""] for k in range(8)]
    rows[3][3] = 109
    out = scan(COLS, rows)
    assert said(out, "both") == {} and said(out, "off by") == {}


def test_two_lines_with_both_sides_are_how_the_journal_is_written():
    rows = journal()
    rows[2][3], rows[3][3] = 300, 4000
    rows[6][3], rows[7][3] = 150, 800
    assert said(scan(COLS, rows), "both") == {}


def test_a_journals_memo_in_lowercase_gets_no_capitals_card():
    rows = journal()
    rows[4][4] = "supplies used"
    out = scan(COLS, rows)
    assert said(out, "memo") == {} and cards(out) == {}


def test_a_description_column_outside_a_journal_keeps_its_capitals_card():
    rows = [[f"Item {k}", ["Red", "Blue", "Green", "Black"][k % 4], 10 + k] for k in range(12)]
    rows[5][1] = "blue"
    out = scan(["Item", "description", "Qty"], rows)
    assert cards(out).get(5) == {"description": "Blue"}


def test_four_one_sided_lines_are_enough_to_ask_about_a_line_with_both_sides_and_three_are_not():
    four = [["JE-1", "Cash", 500, 0, ""], ["JE-1", "Sales", 0, 500, ""], ["JE-2", "Rent", 300, 40, ""],
            ["JE-2", "Cash", 0, 260, ""], ["JE-3", "Fees", 0, 0, ""]]
    assert set(said(scan(COLS, four + [["JE-3", "Bank", 0, 70, ""]]), "both on this line")) == {2}
    assert said(scan(COLS, four), "both on this line") == {}


def test_a_journals_account_names_keep_their_capitals_card():
    rows = journal()
    rows[3][1] = "cash"
    assert cards(scan(COLS, rows)) == {3: {"account": "Cash"}}


def test_a_journals_memo_that_repeats_its_words_gets_no_capitals_card_either():
    rows = journal()
    for i, r in enumerate(rows):
        r[4] = ["Accrual", "Payment"][i // 4]
    rows[7][4] = "payment"
    assert cards(scan(COLS, rows)) == {}


def test_a_journals_unnamed_column_of_free_text_gets_no_capitals_card():
    rows = journal()
    notes = ["Paid in June", "Owed to staff", "Lease", "Bank", "Used up", "Stock", "City power", "Due July"]
    out = scan(COLS[:4] + ["remark"], [r[:4] + [n] for r, n in zip(rows, notes[:4] + ["used up"] + notes[5:])])
    assert cards(out) == {}


def test_a_journals_repeated_label_column_keeps_its_capitals_card():
    rows = [r[:4] + [["Ops", "Admin"][i % 2]] for i, r in enumerate(journal())]
    rows[5][4] = "admin"
    assert cards(scan(COLS[:4] + ["dept"], rows)) == {5: {"dept": "Admin"}}


def test_an_entry_off_by_a_swap_is_said_when_a_minus_explains_another_entry():
    rows = [["Dec 1", "Cash", 10000, ""], ["", "Notes Payable", "", 10000],
            ["Dec 31", "Interest Expense", 75, ""], ["", "Interest Payable", "", 57],
            ["Mar 1", "Notes Payable", 10000, ""], ["", "Interest Payable", 75, ""], ["", "Interest Expense", -150, ""],
            ["", "Cash", "", 10225]]
    out = scan(["Date", "Account", "Debit", "Credit"], rows)
    off = said(out, "add to Debit 75 and Credit 57, off by 18")
    assert set(off) == {2}, [r["reason"] for r in out]
    assert not cards(out).get(2) and not cards(out).get(3), cards(out)


def test_a_positive_amount_half_an_entrys_gap_is_no_minus_sign_and_still_counts_the_entry_off():
    # Postage 50 is half of Jan 2's gap of 100, but it is no minus sign: Jan 2 stays off, and three of five entries off
    # are how this journal is, so nothing is said (Reviewer #21: a positive amount was excused like a minus sign)
    entries = [[("Cash", 500, ""), ("Sales", "", 500)], [("Supplies", 250, ""), ("Postage", 50, ""), ("Cash", "", 200)],
               [("Rent", 900, ""), ("Cash", "", 800)], [("Wages", 640, ""), ("Cash", "", 460)],
               [("Cash", 300, ""), ("Fees", "", 300)]]
    rows = [[f"Jan {k + 1}" if j == 0 else "", a, d, c] for k, e in enumerate(entries) for j, (a, d, c) in enumerate(e)]
    assert said(scan(["Date", "Account", "Debit", "Credit"], rows), "add to") == {}


def test_the_same_entry_booked_again_a_year_later_with_its_note_line_is_no_paste():
    # a stock-option expense booked each Dec 31 repeats both lines and its working note; the new date on the first line
    # makes it a new entry, and the note line carries no amount to call it a pasted posting
    rows = [["Dec 31, 2020", "Compensation expense", 100000, ""], ["", "Contributed surplus", "", 100000],
            ["", "(10,000x$20x1/2)", "", ""], ["Dec 31, 2021", "Compensation expense", 100000, ""],
            ["", "Contributed surplus", "", 100000], ["", "(10,000x$20x1/2)", "", ""],
            ["Jan 1, 2023", "Cash", 238000, ""], ["", "Contributed surplus", 140000, ""], ["", "Common shares", "", 378000]]
    assert said(scan(["Date", "Account", "Debit", "Credit"], rows), "Duplicate") == {}


def test_a_clean_journal_that_types_every_credit_as_a_negative_is_not_flagged():
    amounts = [160, 420, 75, 980, 310, 55]
    rows = [r for k, a in enumerate(amounts) for r in ([f"Mar {k + 1}", f"JE{k + 1:03d}", "Cash", a, ""],
                                                       [f"Mar {k + 1}", f"JE{k + 1:03d}", "Revenue", "", -a])]
    out = scan(["Date", "Entry", "Account", "Debit", "Credit"], rows)
    assert not said(out, "add to Debit"), [r["reason"] for r in out]
