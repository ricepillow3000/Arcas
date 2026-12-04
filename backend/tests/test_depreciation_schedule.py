import re

from anomaly_hunter.server import create_app

APP = create_app().test_client()
FIVE = ["Year", "Beginning Book Value", "Depreciation Expense", "Accumulated Depreciation", "Ending Book Value"]
ONE_BOOK = ["Year", "Depreciation Expense", "Accumulated Depreciation", "Book Value"]


def schedule(cost, expenses, salvage=0):
    """Rows of Year, Beginning, Expense, Accumulated, Ending, all honest."""
    rows, begin, total = [], cost, 0
    for year, expense in enumerate(expenses, 1):
        total += expense
        rows.append([year, begin, expense, total, begin - expense])
        begin -= expense
    return rows


def without_beginning(rows):
    return [[r[0], r[2], r[3], r[4]] for r in rows]


def flagged(columns, rows):
    r = APP.post("/scan", json={"columns": columns, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    out = r.get_json()["rows"]
    return {i: x["reason"] for i, x in enumerate(out) if any(k == "depreciation" for k, _ in x.get("kinds", []))}


def plain(text):
    return re.sub(r"(?<=\d),(?=\d)", "", text).lower()


FIVE_YEARS = schedule(50000, [9000] * 5)


def test_an_accumulated_depreciation_that_forgot_a_year_is_flagged_in_that_year_only():
    rows = [list(r) for r in FIVE_YEARS]
    rows[3][3] = 27000
    got = flagged(FIVE, rows)
    assert list(got) == [3]
    assert "accumulated depreciation 27000 in year 4" in plain(got[3]) and "36000" in plain(got[3])


def test_a_wrong_accumulated_depreciation_carried_on_by_every_later_year_is_flagged_in_its_first_year_only():
    rows = [list(r) for r in FIVE_YEARS]
    rows[3][3], rows[4][3] = 27000, 36000
    got = flagged(FIVE, rows)
    assert list(got) == [3]
    assert "accumulated depreciation 27000 in year 4" in plain(got[3])


def test_an_ending_book_value_that_is_not_beginning_less_expense_is_flagged_in_that_year_only():
    rows = [list(r) for r in FIVE_YEARS]
    rows[2][4] = 22000
    got = flagged(FIVE, rows)
    assert list(got) == [2]
    assert "ending book value 22000 in year 3" in plain(got[2]) and "23000" in plain(got[2])


def test_a_book_value_that_does_not_add_to_the_cost_with_the_accumulated_depreciation_is_flagged_when_there_is_one_book_column():
    rows = without_beginning([list(r) for r in FIVE_YEARS])
    rows[2][3] = 22000
    got = flagged(ONE_BOOK, rows)
    assert list(got) == [2]
    assert "book value 22000 in year 3" in plain(got[2]) and "23000" in plain(got[2])


def test_a_wrong_accumulated_depreciation_is_found_beside_one_book_column_too():
    rows = without_beginning([list(r) for r in FIVE_YEARS])
    rows[3][2] = 27000
    assert list(flagged(ONE_BOOK, rows)) == [3]


def test_clean_schedules_of_five_and_twenty_years_have_no_flag_from_this_check():
    assert flagged(FIVE, FIVE_YEARS) == {}
    assert flagged(FIVE, schedule(200000, [9500] * 20)) == {}
    assert flagged(ONE_BOOK, without_beginning(FIVE_YEARS)) == {}


def test_a_half_year_schedule_with_a_smaller_first_and_last_year_has_no_flag():
    assert flagged(FIVE, schedule(60000, [6000, 12000, 12000, 12000, 12000, 6000])) == {}


def test_a_declining_balance_schedule_with_a_different_expense_each_year_has_no_flag():
    cost, rows, begin, total = 50000, [], 50000, 0
    for year in range(1, 6):
        expense = round(begin * 0.4)
        total += expense
        rows.append([year, begin, expense, total, begin - expense])
        begin -= expense
    assert flagged(FIVE, rows) == {}


def test_a_totals_row_under_the_schedule_is_not_judged():
    rows = [list(r) for r in FIVE_YEARS] + [["Total", None, 45000, None, None]]
    assert flagged(FIVE, rows) == {}


def test_a_running_total_with_headers_that_are_not_depreciation_is_not_judged():
    columns = ["Month", "Sales Expense", "Accumulated Sales", "Balance"]
    rows = [[1, 100, 100, 5000], [2, 200, 300, 4000], [3, 150, 450, 7000], [4, 90, 100, 1000], [5, 10, 999, 20]]
    assert flagged(columns, rows) == {}


def test_a_gap_of_one_dollar_is_rounding_and_two_dollars_is_flagged():
    one = [list(r) for r in FIVE_YEARS]
    one[3][3] += 1
    one[4][3] += 1
    assert flagged(FIVE, one) == {}
    two = [list(r) for r in FIVE_YEARS]
    two[3][3] += 2
    two[4][3] += 2
    assert list(flagged(FIVE, two)) == [3]


def test_the_usual_ways_a_textbook_words_the_headers_are_read():
    rows = [list(r) for r in FIVE_YEARS]
    rows[3][3] = 27000
    assert list(flagged(["Year", "Opening Book Value", "Annual Depreciation", "Accum. Depr.", "Closing Book Value"], rows)) == [3]
    opening = [list(r) for r in FIVE_YEARS]
    opening[3][1] = 24000
    assert list(flagged(["Year", "Opening Book Value", "Depreciation", "Acc Dep", "Closing Book Value"], opening)) == [3]
    book = without_beginning([list(r) for r in FIVE_YEARS])
    book[2][3] = 22000
    assert list(flagged(["Year", "Depreciation", "Acc Dep", "NBV"], book)) == [2]
    assert list(flagged(["Year", "Depreciation", "Accumulated Depreciation", "Carrying Amount"], book)) == [2]


def test_one_header_that_is_not_depreciation_is_enough_to_leave_the_sheet_alone():
    one = without_beginning([list(r) for r in FIVE_YEARS])
    one[3][2] = 27000
    assert flagged(["Year", "Depreciation Expense", "Accumulated Sales", "Book Value"], one) == {}
    assert flagged(["Year", "Sales Expense", "Accumulated Depreciation", "Book Value"], one) == {}


def test_three_years_are_enough_to_judge_and_two_are_not():
    three = [list(r) for r in schedule(30000, [9000] * 3)]
    three[2][3] = 20000
    assert list(flagged(FIVE, three)) == [2]
    two = [list(r) for r in schedule(30000, [9000] * 2)]
    two[1][3] = 12000
    assert flagged(FIVE, two) == {}


def test_a_cost_that_only_half_the_years_agree_on_is_no_cost_and_three_of_five_is():
    four = without_beginning(schedule(50000, [9000] * 4))
    four[2][3] -= 1000
    four[3][3] -= 1000
    assert flagged(ONE_BOOK, four) == {}
    five = without_beginning(schedule(50000, [9000] * 5))
    five[3][3] -= 1000
    five[4][3] -= 1000
    assert list(flagged(ONE_BOOK, five)) == [3, 4]


def test_an_expense_slip_that_the_book_value_agrees_with_is_named_as_the_expense_not_the_accumulated_depreciation():
    one = without_beginning([list(r) for r in FIVE_YEARS])
    one[1][1] = 900
    got = flagged(ONE_BOOK, one)
    assert list(got) == [1]
    assert "depreciation expense 900 in year 2" in plain(got[1]) and "9000" in plain(got[1])


def test_a_schedule_with_only_expense_and_accumulated_flags_the_year_the_total_stopped_adding_up():
    rows = [[r[0], r[2], r[3]] for r in FIVE_YEARS]
    rows[3][2], rows[4][2] = 27000, 36000
    got = flagged(["Year", "Depreciation Expense", "Accumulated Depreciation"], rows)
    assert list(got) == [3]
    assert "accumulated depreciation 27000 in year 4" in plain(got[3])


def test_on_a_schedule_in_trillions_a_gap_under_a_billionth_of_the_amounts_is_noise_and_a_bigger_one_is_not():
    for gap, expected in ((2000, []), (20000, [3])):
        rows = [list(r) for r in schedule(10 * 10**12, [2 * 10**12] * 5)]
        rows[3][3] += gap
        rows[4][3] += gap
        assert list(flagged(FIVE, rows)) == expected


def test_a_year_typed_as_text_is_quoted_as_typed_and_never_fails_the_scan():
    for label in ("FY{}", "20{}-2{}"):
        rows = [[label.format(20 + r[0], 21 + r[0]) if "-" not in label else label.format(20 + r[0], 1 + r[0])] + list(r[1:]) for r in FIVE_YEARS]
        rows[3][3] = 27000
        got = flagged(FIVE, rows)
        assert list(got) == [3] and str(rows[3][0]) in got[3]


def test_a_totals_row_with_numbers_filled_is_not_judged_and_does_not_fail_the_scan():
    assert flagged(FIVE, [list(r) for r in FIVE_YEARS] + [["Total", 50000, 45000, 45000, 5000]]) == {}


def test_two_assets_stacked_under_the_same_headers_are_judged_each_on_its_own():
    first, second = schedule(50000, [9000] * 5), schedule(20000, [4000] * 4)
    assert flagged(FIVE, first + second) == {}
    assert flagged(ONE_BOOK, without_beginning(first) + without_beginning(second)) == {}
    assert flagged(["Asset"] + FIVE, [["Truck"] + r for r in first] + [["Desk"] + r for r in second]) == {}
    two_assets = [["Truck"] + list(r) for r in first] + [["Desk"] + list(r) for r in second]
    two_assets[7][5] = 9999  # the desk's ending book value in its year 3
    assert list(flagged(["Asset"] + FIVE, two_assets)) == [7]


def test_an_asset_column_that_changes_starts_a_new_schedule_even_when_the_accumulated_depreciation_keeps_rising():
    first, second = schedule(50000, [9000] * 5), schedule(90000, [18000] * 5)
    rows = [["Truck"] + r[1:] for r in first] + [["Plant"] + [r[1], r[2], r[3] + 45000, r[4]] for r in second]
    assert flagged(["Asset"] + FIVE[1:], rows) == {}


def test_a_contra_accumulated_depreciation_typed_negative_or_both_depreciation_columns_negative_are_read_by_their_size():
    assert flagged(FIVE, [[r[0], r[1], r[2], -r[3], r[4]] for r in FIVE_YEARS]) == {}
    assert flagged(FIVE, [[r[0], r[1], -r[2], -r[3], r[4]] for r in FIVE_YEARS]) == {}
    rows = [[r[0], r[1], -r[2], -r[3], r[4]] for r in FIVE_YEARS]
    rows[3][3] = -27000
    got = flagged(FIVE, rows)
    assert list(got) == [3] and "-27000" in got[3] and "-36000" in got[3]


def test_a_schedule_sorted_newest_year_first_is_read_bottom_to_top():
    newest_first = FIVE_YEARS[::-1]
    assert flagged(FIVE, newest_first) == {}
    broken = [list(r) for r in newest_first]
    broken[1][3] = 27000
    assert list(flagged(FIVE, broken)) == [1]


def test_a_blank_year_breaks_the_chain_and_nothing_is_compared_across_it():
    blank_expense = [list(r) for r in FIVE_YEARS]
    blank_expense[2][2] = None
    assert flagged(FIVE, blank_expense) == {}
    blank_accumulated = [list(r) for r in FIVE_YEARS]
    blank_accumulated[2][3] = None
    assert flagged(FIVE, blank_accumulated) == {}


def test_an_asset_written_off_in_its_last_row_with_nothing_left_is_not_judged_but_a_wrong_last_row_is():
    assert flagged(FIVE, [list(r) for r in FIVE_YEARS[:3]] + [[4, 23000, 0, 27000, 0]]) == {}
    wrong = [list(r) for r in FIVE_YEARS]
    wrong[4][4] = 4000
    assert list(flagged(FIVE, wrong)) == [4]


def test_a_negative_column_with_a_zero_in_it_is_still_read_by_its_size():
    rows = [[0, 50000, 0, 0, 50000]] + [[r[0], r[1], -r[2], -r[3], r[4]] for r in FIVE_YEARS]
    assert flagged(FIVE, rows) == {}
    rows[4][3] = -27000
    assert list(flagged(FIVE, rows)) == [4]


def test_a_blank_ending_book_value_leaves_no_gap_to_compare_the_next_beginning_across():
    rows = [list(r) for r in FIVE_YEARS]
    rows[2][4] = None
    assert flagged(FIVE, rows) == {}


def test_three_separate_slips_in_one_schedule_are_each_flagged_and_are_no_misreading():
    rows = [list(r) for r in FIVE_YEARS]
    rows[1][2], rows[2][4], rows[3][3] = 900, 22000, 27000
    rows[4][3] = 36000
    assert list(flagged(FIVE, rows)) == [1, 2, 3]


def test_an_accumulated_depreciation_that_falls_back_is_a_slip_unless_the_row_starts_a_new_asset():
    rows = [list(r) for r in FIVE_YEARS]
    rows[3][3] = 3600
    got = flagged(FIVE, rows)
    assert list(got) == [3] and "accumulated depreciation 3600 in year 4" in plain(got[3])
    zero = [list(r) for r in FIVE_YEARS]
    zero[1][3] = 0
    got = flagged(FIVE, zero)
    assert list(got) == [1] and "in year 2" in got[1]
    carried = [list(r) for r in FIVE_YEARS]
    for k in range(1, 5):
        carried[k][3] = 3000 + 9000 * (k - 1)
    got = flagged(FIVE, carried)
    assert list(got) == [1] and "in year 2" in got[1]


def test_a_total_that_never_adds_the_year_and_a_beginning_that_is_never_carried_are_flagged_in_each_year():
    never = [[r[0], r[1], r[2], 9000, r[4]] for r in FIVE_YEARS]
    assert list(flagged(FIVE, never)) == [1, 2, 3, 4]
    not_carried = [[r[0], 50000, r[2], r[3], r[4]] for r in FIVE_YEARS]
    assert list(flagged(FIVE, not_carried)) == [1, 2, 3, 4]


def test_a_slip_in_the_first_year_is_blamed_on_the_first_year_and_not_on_the_correct_second():
    for years in (5, 3):
        rows = [list(r) for r in schedule(9000 * years, [9000] * years)]
        rows[0][3] = 900
        got = flagged(FIVE, rows)
        assert list(got) == [0], years
        assert "accumulated depreciation 900 in year 1" in plain(got[0]) and "is 9000" in plain(got[0])


def test_a_description_that_is_different_on_every_row_is_not_an_asset():
    rows = [[f"Year {r[0]} dep"] + list(r) for r in FIVE_YEARS]
    rows[3][4] = 27000
    assert list(flagged(["Description"] + FIVE, rows)) == [3]


def test_a_blank_year_cell_says_this_row_and_not_an_empty_year():
    rows = [list(r) for r in FIVE_YEARS]
    rows[3][3] = 27000
    for blank in (None, "  "):
        rows[3][0] = blank
        got = flagged(FIVE, rows)
        assert list(got) == [3] and "in this row, but" in got[3]
    texts = [[f"FY{r[0]}"] + r[1:] for r in rows]
    texts[3][0] = "  "
    got = flagged(FIVE, texts)
    assert list(got) == [3] and "in this row, but" in got[3]


def holds(text):
    """The arithmetic a sentence spells out ("X + Y is Z", "X - Y is Z", "X less Y is Z") is true as written."""
    tokens = re.findall(r"-?\d+(?:\.\d+)?|(?<=\s)[+-](?=\s)|\bless\b", plain(text).split(", but ", 1)[1].split(";")[0])
    if len(tokens) != 4:
        return True
    x, op, y, z = tokens
    x, y, z = float(x), float(y), float(z)
    return abs({"+": x + y, "-": x - y, "less": x - y}[op] - z) < 1e-6


def test_the_arithmetic_a_sentence_spells_out_is_true_as_written_in_every_layout():
    def slip(rows, i, j, v):
        rows = [list(r) for r in rows]
        rows[i][j] = v
        return rows
    contra = [[r[0], r[1], r[2], -r[3], r[4]] for r in FIVE_YEARS]
    negative = [[r[0], r[1], -r[2], -r[3], r[4]] for r in FIVE_YEARS]
    cases = [(FIVE, slip(FIVE_YEARS, 3, 3, 27000)), (FIVE, slip(FIVE_YEARS, 2, 4, 22000)), (FIVE, slip(FIVE_YEARS, 3, 1, 24000)),
             (FIVE, slip(FIVE_YEARS, 1, 2, 900)), (FIVE, slip(contra, 3, 3, -27000)), (FIVE, slip(negative, 3, 3, -27000)),
             (FIVE, slip(negative, 2, 4, 22000)), (FIVE, slip(negative, 3, 1, 24000)), (FIVE, slip(negative, 1, 2, -900)),
             (FIVE, slip(FIVE_YEARS, 3, 3, 27000)[::-1]), (FIVE, slip(contra, 3, 3, -27000)[::-1]),
             (FIVE, slip(FIVE_YEARS, 0, 3, 900)), (FIVE, slip(contra, 0, 3, -900)), (ONE_BOOK, without_beginning(slip(FIVE_YEARS, 3, 3, 27000))), (ONE_BOOK, without_beginning(slip(FIVE_YEARS, 1, 2, 900)))]
    seen = 0
    for columns, rows in cases:
        for text in flagged(columns, rows).values():
            seen += 1
            assert holds(text), text
    assert seen >= len(cases)


def lifetime(cost, expenses, first_year=1, accumulated=0):
    """Rows of a schedule that may start part-way through the asset's life (first_year above 1)."""
    rows, begin, total = [], cost, accumulated
    for year, expense in enumerate(expenses, first_year):
        total += expense
        rows.append([year, begin, expense, total, begin - expense])
        begin -= expense
    return rows


def test_a_schedule_that_starts_part_way_through_the_assets_life_never_blames_its_honest_first_row():
    mid = lifetime(23000, [4000] * 4, 4, 27000)
    assert flagged(FIVE, mid) == {}
    slipped = [list(r) for r in mid]
    for k in range(1, 4):
        slipped[k][3] -= 1000
    got = flagged(FIVE, slipped)
    assert list(got) == [1] and "in year 5" in got[1]
    one = flagged(ONE_BOOK, without_beginning(slipped))  # three years agree on a cost 1000 low: one cell explains it, said as arithmetic that holds
    assert len(one) == 1 and all(holds(t) for t in one.values())


def test_two_assets_stacked_with_no_label_are_split_where_the_year_starts_over():
    small, big = lifetime(8000, [2000] * 4), lifetime(60000, [10000] * 4)
    for columns, rows in ((FIVE, small + big), (ONE_BOOK, without_beginning(small + big))):
        assert flagged(columns, rows) == {}
    assert flagged(FIVE, schedule(50000, [9000] * 5) + lifetime(23000, [4000] * 4, 4, 27000)) == {}
    assert flagged(FIVE, schedule(50000, [9000] * 4) + schedule(50000, [9000] * 4)) == {}
    slip = [list(r) for r in small + big]
    slip[6][3] = 25000
    assert list(flagged(FIVE, slip)) == [6]


def test_a_contra_column_with_one_cell_of_the_other_sign_flags_that_cell_alone():
    rows = [[r[0], r[1], r[2], -r[3], r[4]] for r in FIVE_YEARS]
    rows[3][3] = 36000
    got = flagged(FIVE, rows)
    assert list(got) == [3] and holds(got[3])


def test_a_totals_row_with_no_year_whose_expense_is_the_sum_above_it_is_not_judged():
    assert flagged(FIVE, [list(r) for r in FIVE_YEARS] + [[None, None, 45000, 45000, None]]) == {}
    one = without_beginning([list(r) for r in FIVE_YEARS]) + [[None, 45000, 45000, None]]
    assert flagged(ONE_BOOK, one) == {}
    other = [list(r) for r in FIVE_YEARS] + [[None, None, 44000, 45000, None]]
    assert list(flagged(FIVE, other)) == [5]


def test_two_assets_stacked_with_no_year_and_no_label_are_split_where_the_total_falls_back_to_the_new_assets_expense():
    first, second = schedule(50000, [9000] * 5), schedule(20000, [4000] * 4)
    stacked = [r[1:] for r in first + second]
    assert flagged(FIVE[1:], stacked) == {}
    slip = [list(r) for r in stacked]
    slip[7][2] = 11000
    assert list(flagged(FIVE[1:], slip)) == [7]
