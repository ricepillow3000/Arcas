"""AH-314: a posting slip. Two number columns that agree on every filled row but one (a journal amount 350 typed as 530
in the ledger) flag that row (Medium) naming both cells, as a hand-checked homework sheet would. Needs 8+ agreeing rows
and 5+ distinct values among them (a flag column of 0 and 1 agrees with its twin by chance), and exactly one row apart
(two rows apart is two different columns). Synthetic sheets only."""
from anomaly_hunter.server import create_app

APP = create_app().test_client()
NAMES = ["Date", "Account", "Journal Amount", "Ledger Amount"]
ACCOUNTS = ["Cash", "Supplies", "Rent Expense", "Wages Expense", "Utilities Expense", "Accounts Receivable"]


def sheet(n=10, slips=(5,), amounts=None):
    amounts = amounts or [100 + 50 * k for k in range(n)]
    rows = [[f"2026-09-{k + 1:02d}", ACCOUNTS[k % 6], a, a] for k, a in enumerate(amounts)]
    for k in slips:
        rows[k][3] = int(str(rows[k][2])[::-1]) + 1
    return rows


def scan(rows, columns=NAMES):
    r = APP.post("/scan", json={"columns": columns, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def slips(out):
    return {i: r for i, r in enumerate(out) if "though the two match on every other row" in r["reason"]}


def test_a_ledger_amount_off_on_one_row_is_flagged_naming_both_cells_and_the_swap():
    rows = sheet(slips=())
    rows[5][3] = 530
    found = slips(scan(rows))
    assert list(found) == [5]
    assert found[5]["severity"] == "Medium" and found[5]["cells"] == ["Journal Amount", "Ledger Amount"]
    assert "Ledger Amount 530 is not Journal Amount 350, though the two match on every other row" in found[5]["reason"]
    assert "digits look swapped" in found[5]["reason"]


def test_one_digit_changed_is_how_honest_values_differ_and_never_a_slip():
    rows = sheet(slips=())
    rows[5][3] = 355
    assert slips(scan(rows)) == {}


def test_meaningless_headers_change_nothing():
    rows = sheet(slips=())
    rows[5][3] = 530
    found = slips(scan(rows, ["c1", "c2", "c3", "c4"]))
    assert list(found) == [5] and found[5]["cells"] == ["c3", "c4"]
    assert "c4 530 is not c3 350" in found[5]["reason"]


def test_the_same_sheet_with_both_columns_right_has_no_slip():
    assert slips(scan(sheet(slips=()))) == {}


def test_eight_agreeing_rows_are_enough_and_seven_are_not():
    for n, said in ((9, True), (8, False)):
        rows = sheet(n, slips=())
        rows[5][3] = 530
        assert (list(slips(scan(rows))) == [5]) == said, n


def test_five_distinct_values_are_enough_and_four_are_not():
    for distinct, said in ((5, True), (4, False)):
        rows = sheet(amounts=[100 + 50 * (k % distinct) for k in range(10)], slips=())
        rows[5][3] = rows[5][2] * 10
        assert (list(slips(scan(rows))) == [5]) == said, distinct


def test_two_rows_apart_is_two_different_columns_not_a_slip():
    rows = sheet(slips=())
    rows[5][3], rows[7][3] = 530, 1
    assert slips(scan(rows)) == {}


def test_a_blank_on_one_side_is_a_blank_not_a_slip_and_a_row_blank_on_both_sides_is_no_difference():
    rows = sheet(slips=())
    rows[5][3] = None
    assert slips(scan(rows)) == {}
    rows = sheet(slips=())
    rows[2][2] = rows[2][3] = None
    rows[5][3] = 530
    assert list(slips(scan(rows))) == [5]


def test_the_pairs_are_looked_for_among_the_first_40_number_columns_only():
    for width, said in ((40, True), (41, False)):
        names = [f"n{k}" for k in range(width)]
        rows = [[(7 * i + 3 * k) % 97 + 100 * (k + 1) for k in range(width)] for i in range(10)]
        for r in rows:
            r[width - 1] = r[0]
        rows[5][width - 1] *= 10
        assert (list(slips(scan(rows, names))) == [5]) == said, width


def test_a_total_row_that_is_the_only_row_apart_is_a_wrong_total_not_a_posting_slip():
    rows = sheet(slips=())
    total = sum(r[2] for r in rows)
    rows.append(["2026-09-30", "Total", total, total * 10])
    assert slips(scan(rows)) == {}


def honest(n, first, second, row, value, start=100, step=7):
    rows = [[start + step * (k * 37 % 101), start + step * (k * 37 % 101)] for k in range(n)]
    rows[row][1] = value
    return [first, second], rows


def test_one_honest_difference_no_typo_explains_is_left_alone():
    for columns, rows in (honest(2000, "Qty Ordered", "Qty Shipped", 0, 18, start=21, step=1),
                          honest(30, "Budget", "Actual", 10, 3370, start=3080, step=7),
                          honest(300, "List Price", "Price", 100, 157.22, start=174.69 - 100 * 0.5, step=0.5),
                          honest(5000, "Opening", "Closing", 4000, 47556, start=28056, step=5),
                          honest(400, "Year Built", "Year Renovated", 72, 2015, start=1900, step=1)):
        assert slips(scan(rows, columns)) == {}, (columns, rows[:3])


def test_a_column_of_formula_copies_with_one_value_typed_over_is_left_alone():
    rows = sheet(slips=())
    rows[5][3] = 530
    formulas = [[None, None, None, f"=C{i + 2}"] for i in range(len(rows))]
    formulas[5][3] = None
    r = APP.post("/scan", json={"columns": NAMES, "rows": rows, "formulas": formulas, "strength": 5})
    assert r.status_code == 200, r.get_json()
    assert slips(r.get_json()["rows"]) == {}


def test_a_posting_slip_is_stopped_as_copied_columns_never_as_totals():
    rows = sheet(slips=())
    rows[5][3] = 530
    assert [k for k, _ in slips(scan(rows))[5]["kinds"]] == ["repeated_column"]


def test_a_dropped_digit_and_a_moved_decimal_point_are_typos_too():
    for typed in (150, 15.5):
        rows = sheet(amounts=[1050 + 100 * k for k in range(10)], slips=())
        rows[5][3] = typed
        assert list(slips(scan(rows))) == [5], typed


def one_digit_off(n, first, second, start, step, change):
    rows = [[round(start + step * (k * 37 % 101), 2)] * 2 for k in range(n)]
    k = next(k for k, r in enumerate(rows) if len(str(r[0])) == len(str(round(r[0] + change, 2)))
             and sum(p != q for p, q in zip(str(r[0]), str(round(r[0] + change, 2)), strict=True)) == 1)
    rows[k][1] = round(rows[k][0] + change, 2)
    return [first, second], rows


def test_small_counts_years_and_price_points_one_digit_apart_are_left_alone():
    for columns, rows in (one_digit_off(2000, "Qty Ordered", "Qty Shipped", 1, 1, 1),
                          one_digit_off(500, "Year Hired", "Year Started", 1980, 1, 1),
                          one_digit_off(300, "List", "Price", 9.99, 1, -5),
                          one_digit_off(5000, "Opening", "Closing", 10436, 5, 500)):
        assert slips(scan(rows, columns)) == {}, (columns, [r for r in rows if r[0] != r[1]])


def counts(n, first, second, ordered, shipped):
    rows = [[k % 37 + 1, k % 37 + 1] for k in range(n)]
    rows[n // 2] = [ordered, shipped]
    return rows, [first, second]


def test_a_backorder_on_a_small_count_is_left_alone_though_it_reads_like_a_dropped_digit():
    for ordered, shipped in ((10, 0), (12, 2), (15, 5), (3, 13), (1, 11), (10, 1), (20, 2)):
        assert slips(scan(*counts(40, "Qty Ordered", "Qty Shipped", ordered, shipped))) == {}, (ordered, shipped)


def test_a_dropped_digit_needs_three_digits_left_so_100_for_1000_is_a_slip_and_10_for_100_is_not():
    rows = sheet(amounts=[1050 + 100 * k for k in range(10)], slips=())
    rows[5][2], rows[5][3] = 1000, 100
    assert list(slips(scan(rows))) == [5]
    rows[5][2], rows[5][3] = 100, 10
    assert slips(scan(rows)) == {}


def test_a_flipped_sign_is_not_a_dropped_digit():
    rows = sheet(slips=())
    rows[5][3] = -350
    assert slips(scan(rows)) == {}


def test_a_decimal_point_moved_in_a_value_with_cents_is_a_slip():
    rows = sheet(amounts=[round(2.199 + 0.1 * k, 3) for k in range(10)], slips=())
    rows[8][3] = 29.99
    assert list(slips(scan(rows))) == [8]


def test_a_dropped_zero_is_never_called_swapped_digits():
    rows = sheet(amounts=[1050 + 100 * k for k in range(10)], slips=())
    rows[5][2], rows[5][3] = 2000, 200
    found = slips(scan(rows))
    assert list(found) == [5] and "swapped" not in found[5]["reason"]
