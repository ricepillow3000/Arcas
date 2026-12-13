"""AH-394: the three wrong fixes left on real ledgers (students' sheets and a payables export). A card is written only where the
sheet's own arithmetic proves it: a misspelt payee is a question on a ledger, a tax a transposed amount explains is a question
about two cells, and a second line of the header is no row of values. Synthetic sheets only."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bench"))
import blind_ledgers

AMOUNTS = [15, 120, 340.5, 560, 780.25, 910, 1500, 2200, 3100, 450, 230, 640, 275, 380, 60, 25, 190, 85, 70, 800]


def cards(grid):
    """-> (the scan's rows, {cell: new value} each card writes)."""
    done = blind_ledgers.scan([{"name": "x", "grid": grid}])[0]
    return done["res"]["rows"], {c["cell"]: c["new"] for rec in done["recs"]["recs"] for c in rec["changes"]}


def bank(payee, rows=40):
    out, balance = [], 1000.0
    for k in range(rows):
        got = k % 3 == 0
        amount = AMOUNTS[k % 20]
        balance += amount if got else -amount
        out.append([f"2026-03-{k % 28 + 1:02d}", "Deposit" if got else ["Rent", "Wages", "Fuel"][k % 3], "", None if got else amount, amount if got else None, round(balance, 2)])
    out[12][1] = payee
    return [["DATE", "OTHER PARTY", "DETAILS", "MONEY OUT", "MONEY IN", "BALANCE"]] + [["" if v is None else v for v in r] for r in out]


def test_a_misspelt_payee_on_a_bank_statement_is_a_flag_with_no_card():
    rows, written = cards(bank("Depost"))
    assert "misspelling" in rows[12]["reason"], rows[12]
    assert not [c for c in written if c.startswith("B")], written


def test_the_same_misspelling_in_a_table_that_is_no_ledger_still_gets_its_card():
    grid = [["Sample", "Kind", "Weight"]] + [[f"S{k}", ["Deposit", "Rent", "Wages"][k % 3], AMOUNTS[k % 20]] for k in range(40)]
    grid[13][1] = "Depost"
    rows, written = cards(grid)
    assert written.get("B14") == "Deposit", (rows[12], written)


def payables(amount_at=None, tax_at=None, rows=60):
    out = []
    for k in range(rows):
        amount = round(1000 + 37.31 * k + (k % 7) * 113.17, 2)
        out.append(["Riviere-Nord", f"Vendor {k % 6}", "invoice", f"INV-{7000 + k}", f"2026-02-{k % 28 + 1:02d}", amount, round(amount * 0.13, 2), "paid"])
    for i, v in (amount_at or {}).items():
        out[i][5] = v
    for i, v in (tax_at or {}).items():
        out[i][6] = v
    return [["buyer", "vendor", "doc_type", "invoice_number", "doc_date", "amount", "tax", "status"]] + out


def test_a_tax_a_transposed_amount_explains_is_no_card_for_the_tax():
    amount = round(1000 + 37.31 * 30 + (30 % 7) * 113.17, 2)
    swapped = float(f"{amount:.2f}"[1] + f"{amount:.2f}"[0] + f"{amount:.2f}"[2:])
    assert swapped != amount
    rows, written = cards(payables({30: swapped}))
    assert rows[30]["severity"] in ("Medium", "High") and "tax" in rows[30]["reason"], rows[30]
    assert "G32" not in written, written


def test_a_tax_that_is_the_slip_with_no_swap_of_its_amount_to_blame_still_gets_its_card():
    amount = round(1000 + 37.31 * 30 + (30 % 7) * 113.17, 2)
    rows, written = cards(payables(tax_at={30: round(amount * 0.13 + 23.4, 2)}))
    assert written.get("G32") == str(round(amount * 0.13, 2)), (rows[30], written)


def amortization(second, rows=12):
    out = [["", "Payment", "Interest", "Reduction in", ""], second]
    balance = 600000
    for k in range(rows):
        out.append([f"Dec 31, {2021 + k}", 45500 + k, 51000 + 10 * k, 5500 + 7 * k, balance := balance - 5500 - 7 * k])
    return out


def test_a_second_line_of_the_header_is_no_row_of_values():
    rows, written = cards(amortization(["Date", "7%", "@ 8%", "Carrying Amount", "Balance"]))
    assert not [c for c in written if c.endswith("2")], written


def test_a_rate_typed_as_text_in_a_row_of_numbers_still_gets_its_card():
    grid = amortization(["Dec 31, 2020", 45500, 51000, 5500, 600000])
    grid[5][1] = "45,501"
    rows, written = cards(grid)
    assert written.get("B6") == "45501", (rows, written)


def asked_of_seven_percent(grid):
    """AH-425: "7%" over a column of payments is read as a row of values when it is flagged as text; its card is a
    question (7 or 0.07?), since nothing proves the column's scale."""
    rows, written = cards(grid)
    assert "B2" not in written, written
    return any('Payment "7%" is typed as text' in r["reason"] for r in rows)


def test_one_word_over_a_column_of_numbers_is_not_yet_a_second_header_line():
    assert asked_of_seven_percent(amortization(["Date", "7%", "@ 8%", "", ""]))


def test_a_row_with_a_real_number_in_it_is_a_value_row_even_with_words_over_numbers():
    rows, written = cards(amortization(["Dec 31, 2020", "45,501", "tbd", "tbd", 600000]))
    assert written.get("B2") == "45501", (rows, written)


def test_a_second_header_line_over_two_rows_of_numbers_is_read_and_over_one_is_not():
    for numbers, values in ((2, False), (1, True)):
        grid = amortization(["Date", "7%", "@ 8%", "Carrying Amount", "Balance"])
        for row in grid[2 + numbers:]:
            row[2:] = ["", "", ""]
        assert asked_of_seven_percent(grid) == values, numbers


def test_a_second_header_line_over_columns_of_numbers_with_one_stray_word_is_still_read():
    grid = amortization(["Date", "7%", "@ 8%", "Carrying Amount", "Balance"], rows=15)
    grid[4][3], grid[9][4] = "see note", "see note"
    assert "B2" not in cards(grid)[1]


def test_words_over_columns_that_are_mostly_text_are_no_second_header_line():
    grid = amortization(["Date", "7%", "@ 8%", "Carrying Amount", "Balance"], rows=10)
    for r in range(3, 8):
        grid[r][2], grid[r][3] = f"memo {r}", f"note {r}"
    assert asked_of_seven_percent(grid)


def test_a_misspelt_name_the_rows_own_account_code_proves_still_gets_its_card_on_a_ledger():
    names = ["Accounts Payable", "Office Rent", "Wages", "Fuel", "Insurance", "Telephone", "Repairs", "Sales", "Interest", "Travel"]
    grid = [["Date", "Account", "Account Name", "Debit", "Credit"]]
    for k in range(80):
        code = 2000 + k % 10
        grid.append([f"2026-03-{k % 28 + 1:02d}", code, names[k % 10], AMOUNTS[k % 20] if k % 2 else "", "" if k % 2 else AMOUNTS[k % 20]])
    grid[11][2] = "Acounts Payable"
    rows, written = cards(grid)
    assert written.get("C12") == "Accounts Payable", (rows[10], written)


def test_two_words_over_columns_of_numbers_are_the_second_line_of_the_header_and_a_rate_in_it_is_no_text_number():
    assert not asked_of_seven_percent(amortization(["Date", "7%", "@ 8%", "Balance", ""]))


def test_a_column_four_in_five_numbers_still_carries_a_second_header_line_and_three_in_five_does_not():
    for strays, values in ((1, False), (2, True)):
        grid = amortization(["Date", "7%", "@ 8%", "Carrying Amount", "Balance"], rows=5)
        for j in (2, 3, 4):
            for s in range(strays):
                grid[2 + j - 2 + s][j] = "see note"
        assert asked_of_seven_percent(grid) == values, strays
