import random
import re

import numpy as np
import pandas as pd
from anomaly_hunter.engine.depreciation import _step, check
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


def test_a_wrong_accumulated_depreciation_carried_on_by_every_later_year_proves_nothing_so_nothing_is_named():
    rows = [list(r) for r in FIVE_YEARS]
    rows[3][3], rows[4][3] = 27000, 36000
    assert flagged(FIVE, rows) == {}


def test_an_ending_book_value_that_is_not_beginning_less_expense_is_flagged_in_that_year_only():
    rows = [list(r) for r in FIVE_YEARS]
    rows[2][4] = 21000
    got = flagged(FIVE, rows)
    assert list(got) == [2]
    assert "ending book value 21000 in year 3" in plain(got[2]) and "23000" in plain(got[2])


def test_a_book_value_beside_one_book_column_sits_in_no_equation_so_it_is_never_named():
    rows = without_beginning([list(r) for r in FIVE_YEARS])
    rows[2][3] = 22000
    assert flagged(ONE_BOOK, rows) == {}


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
    rows, begin, total = [], 50000, 0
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
    assert flagged(FIVE, one) == {}
    two = [list(r) for r in FIVE_YEARS]
    two[3][3] += 2
    assert list(flagged(FIVE, two)) == [3]


def test_the_usual_ways_a_textbook_words_the_headers_are_read():
    rows = [list(r) for r in FIVE_YEARS]
    rows[3][3] = 27000
    assert list(flagged(["Year", "Opening Book Value", "Annual Depreciation", "Accum. Depr.", "Closing Book Value"], rows)) == [3]
    opening = [list(r) for r in FIVE_YEARS]
    opening[3][1] = 21000
    assert list(flagged(["Year", "Opening Book Value", "Depreciation", "Acc Dep", "Closing Book Value"], opening)) == [3]
    ending = [list(r) for r in FIVE_YEARS]
    ending[2][4] = 21000
    for word in ("NBV", "Carrying Amount", "Net Book Value"):
        assert list(flagged(["Year", "Beginning Book Value", "Depreciation", "Accumulated Depreciation", word], ending)) == [2]


def test_one_header_that_is_not_depreciation_is_enough_to_leave_the_sheet_alone():
    one = without_beginning([list(r) for r in FIVE_YEARS])
    one[3][2] = 27000
    assert flagged(["Year", "Depreciation Expense", "Accumulated Sales", "Book Value"], one) == {}
    assert flagged(["Year", "Sales Expense", "Accumulated Depreciation", "Book Value"], one) == {}


def test_three_years_are_enough_to_judge_and_two_are_not():
    three = [list(r) for r in schedule(30000, [9000] * 3)]
    three[1][4] = 10000
    assert list(flagged(FIVE, three)) == [1]
    two = [list(r) for r in schedule(30000, [9000] * 2)]
    two[1][1] = 25000
    assert flagged(FIVE, two) == {}


def test_two_assets_of_the_same_cost_stacked_with_no_label_give_no_flag_at_the_seam_in_the_one_book_layout():
    cheap = schedule(60000, [24000, 14400, 8640, 5184, 7776])  # fully written down: the seam breaks the chain by the cost
    other = schedule(60000, [14285, 11428, 8571, 5714, 20002])
    stacked = without_beginning(cheap) + without_beginning(other)
    assert flagged(ONE_BOOK, stacked) == {}
    stacked[6][2] -= 3000
    assert flagged(ONE_BOOK, stacked) == {}  # the years start over: nothing proves these rows are one schedule


def test_an_expense_slip_is_never_named_as_the_accumulated_depreciation_and_the_book_value_it_sits_beside_are_one_fact():
    one = without_beginning([list(r) for r in FIVE_YEARS])
    one[1][1] = 900
    assert flagged(ONE_BOOK, one) == {}
    two = [list(r) for r in FIVE_YEARS]
    two[1][2] = 900
    assert flagged(FIVE, two) == {}  # an extra charge in the total and the book value together breaks both the same way


def test_a_schedule_with_no_book_value_column_cannot_be_proved_to_be_one_schedule_and_says_nothing():
    columns = ["Year", "Depreciation Expense", "Accumulated Depreciation"]
    rows = [[r[0], r[2], r[3]] for r in FIVE_YEARS]
    rows[3][2] = 27000
    assert flagged(columns, rows) == {}  # nothing says these rows are not two assets stacked
    assert list(flagged(columns + ["Book Value"], [r + [FIVE_YEARS[k][4]] for k, r in enumerate(rows)])) == [3]


def test_on_a_schedule_in_trillions_a_gap_under_a_billionth_of_the_amounts_is_noise_and_a_bigger_one_is_not():
    for gap, expected in ((2000, []), (20000, [3])):
        rows = [list(r) for r in schedule(10 * 10**12, [2 * 10**12] * 5)]
        rows[3][3] += gap
        assert list(flagged(FIVE, rows)) == expected


def test_a_year_typed_as_text_is_quoted_as_typed_and_never_fails_the_scan():
    for label in ("FY{}", "20{}-2{}"):
        rows = [[label.format(20 + r[0], 21 + r[0]) if "-" not in label else label.format(20 + r[0], 1 + r[0])] + list(r[1:]) for r in FIVE_YEARS]
        rows[3][3] = 27000
        got = flagged(FIVE, rows)
        assert list(got) == [3] and str(rows[3][0]) in got[3]


def test_a_date_in_the_year_column_is_quoted_as_typed_not_as_the_loader_reads_it():
    rows = [[f"12/31/{2020 + k}"] + list(r[1:]) for k, r in enumerate(FIVE_YEARS)]
    rows[3][3] = 27000
    got = flagged(FIVE, rows)
    assert list(got) == [3] and "in year 12/31/2023," in got[3] and "00:00:00" not in got[3]


def test_a_year_already_worded_as_a_label_is_not_given_a_second_word_year():
    for label in ("Year {}", "FY{}"):
        rows = [[label.format(k + 1)] + list(r[1:]) for k, r in enumerate(FIVE_YEARS)]
        rows[3][3] = 27000
        got = flagged(FIVE, rows)
        assert list(got) == [3] and f"in {label.format(4)}," in got[3] and "year " + label.format(4) not in got[3].lower()


def test_a_sentence_never_writes_plus_a_negative_in_any_layout():
    negative = [[r[0], r[1], -r[2], -r[3], r[4]] for r in FIVE_YEARS]
    negative[3][3] = -27000
    got = flagged(FIVE, negative)
    assert list(got) == [3] and "+ -" not in got[3] and "- -" not in got[3] and holds(got[3])
    for column, value in ((2, 21000), (1, 21000)):
        books = [list(r) for r in negative]
        books[3][column] = value
        for text in flagged(FIVE, books).values():
            assert "+ -" not in text and "- -" not in text and holds(text), text


def test_a_sentence_follows_the_columns_own_time_word():
    monthly = [list(r) for r in FIVE_YEARS]
    monthly[3][3] = 27000
    got = flagged(["Period"] + FIVE[1:], monthly)
    assert list(got) == [3] and "the period before" in got[3] and "this period" in got[3] and "year" not in got[3].replace("in year", "")
    assert "in period 4," in got[3]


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
    contra = [[r[0], r[1], r[2], -r[3], r[4]] for r in FIVE_YEARS]
    contra[3][3] = -27000
    got = flagged(FIVE, contra)
    assert list(got) == [3] and "-36000" in got[3]


def test_a_schedule_sorted_newest_year_first_is_read_bottom_to_top():
    newest_first = FIVE_YEARS[::-1]
    assert flagged(FIVE, newest_first) == {}
    broken = [list(r) for r in newest_first]
    broken[1][3] = 27000
    assert list(flagged(FIVE, broken)) == [1]


def test_a_blank_year_names_nothing_and_misleads_nothing_beside_it():
    blank_expense = [list(r) for r in FIVE_YEARS]
    blank_expense[2][2] = None
    assert flagged(FIVE, blank_expense) == {}
    blank_accumulated = [list(r) for r in FIVE_YEARS]
    blank_accumulated[2][3] = None
    assert flagged(FIVE, blank_accumulated) == {}


def test_an_asset_written_off_in_its_last_row_with_nothing_left_names_nothing():
    assert flagged(FIVE, [list(r) for r in FIVE_YEARS[:3]] + [[4, 23000, 0, 27000, 0]]) == {}


def test_a_negative_column_with_a_zero_in_it_is_still_read_by_its_size():
    rows = [[0, 50000, 0, 0, 50000]] + [[r[0], r[1], -r[2], -r[3], r[4]] for r in FIVE_YEARS]
    assert flagged(FIVE, rows) == {}
    rows[4][3] = -27000
    assert list(flagged(FIVE, rows)) == [4]


def test_a_blank_ending_book_value_names_nothing_beside_it():
    rows = [list(r) for r in FIVE_YEARS]
    rows[2][4] = None
    assert flagged(FIVE, rows) == {}


def test_three_separate_slips_in_one_schedule_are_each_named():
    rows = schedule(80000, [9000] * 8)
    rows[1][3], rows[3][4], rows[6][3] = 15000, 21000, 72000
    assert list(flagged(FIVE, rows)) == [1, 3, 6]


def test_a_slip_whose_neighbour_year_is_also_wrong_is_not_named_from_the_neighbour():
    rows = [list(r) for r in FIVE_YEARS]
    rows[1][3], rows[2][4], rows[3][3] = 15000, 21000, 27000  # year 3's ending value is wrong too, so year 3 has no tie to name
    assert list(flagged(FIVE, rows)) == [1, 3]


def test_an_accumulated_depreciation_that_falls_back_is_named_when_the_next_year_proves_it():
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
    assert flagged(FIVE, carried) == {}


def test_a_total_that_never_adds_up_proves_no_cell_but_a_beginning_the_ending_disproves_twice_is_named():
    never = [[r[0], r[1], r[2], 9000, r[4]] for r in FIVE_YEARS]
    assert flagged(FIVE, never) == {}
    not_carried = [[r[0], 50000, r[2], r[3], r[4]] for r in FIVE_YEARS]
    assert list(flagged(FIVE, not_carried)) == [1, 2, 3, 4]  # here the ending and the year before's ending do prove each one


def test_a_first_year_total_that_is_not_its_own_expense_is_named_in_no_layout_and_never_the_correct_second():
    for years in (5, 3):
        rows = [list(r) for r in schedule(9000 * years, [9000] * years)]
        rows[0][3] = 900
        assert flagged(FIVE, rows) == {}
        assert flagged(ONE_BOOK, without_beginning(rows)) == {}  # one equation holds the first year's total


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
    cases = [(FIVE, slip(FIVE_YEARS, 3, 3, 27000)), (FIVE, slip(FIVE_YEARS, 2, 4, 21000)), (FIVE, slip(FIVE_YEARS, 3, 1, 21000)),
             (FIVE, slip(contra, 3, 3, -27000)), (FIVE, slip(negative, 3, 3, -27000)),
             (FIVE, slip(negative, 2, 4, 21000)), (FIVE, slip(negative, 3, 1, 21000)),
             (FIVE, slip(FIVE_YEARS, 3, 3, 27000)[::-1]), (FIVE, slip(contra, 3, 3, -27000)[::-1]),
             (ONE_BOOK, without_beginning(slip(FIVE_YEARS, 3, 3, 27000))), (ONE_BOOK, without_beginning(slip(contra, 3, 3, -27000)))]
    seen = 0
    for columns, rows in cases:
        for text in flagged(columns, rows).values():
            seen += 1
            assert holds(text), text
    assert seen >= 8


def lifetime(cost, expenses, first_year=1, accumulated=0):
    """Rows of a schedule that may start part-way through the asset's life (first_year above 1)."""
    rows, begin, total = [], cost, accumulated
    for year, expense in enumerate(expenses, first_year):
        total += expense
        rows.append([year, begin, expense, total, begin - expense])
        begin -= expense
    return rows


def test_a_schedule_that_starts_part_way_through_the_assets_life_names_only_the_proven_year():
    mid = lifetime(23000, [4000] * 4, 4, 27000)
    assert flagged(FIVE, mid) == {}
    slipped = [list(r) for r in mid]
    slipped[1][3] -= 3000
    got = flagged(FIVE, slipped)
    assert list(got) == [1] and "in year 5" in got[1] and "35000" in got[1]


def test_two_assets_stacked_with_no_label_say_nothing_where_the_year_starts_over():
    small, big = lifetime(8000, [2000] * 4), lifetime(60000, [10000] * 4)
    for columns, rows in ((FIVE, small + big), (ONE_BOOK, without_beginning(small + big))):
        assert flagged(columns, rows) == {}
    assert flagged(FIVE, schedule(50000, [9000] * 5) + lifetime(23000, [4000] * 4, 4, 27000)) == {}
    assert flagged(FIVE, schedule(50000, [9000] * 4) + schedule(50000, [9000] * 4)) == {}
    slip = [list(r) for r in small + big]
    slip[6][3] = 25000
    assert flagged(FIVE, slip) == {}


def test_a_contra_column_with_one_cell_of_the_other_sign_flags_that_cell_alone():
    rows = [[r[0], r[1], r[2], -r[3], r[4]] for r in FIVE_YEARS]
    rows[3][3] = 36000
    got = flagged(FIVE, rows)
    assert list(got) == [3] and holds(got[3])


def test_a_totals_row_with_no_year_names_nothing_as_each_of_its_cells_is_in_one_equation():
    assert flagged(FIVE, [list(r) for r in FIVE_YEARS] + [[None, None, 45000, 45000, None]]) == {}
    one = without_beginning([list(r) for r in FIVE_YEARS]) + [[None, 45000, 45000, None]]
    assert flagged(ONE_BOOK, one) == {}
    assert flagged(FIVE, [list(r) for r in FIVE_YEARS] + [[None, None, 44000, 45000, None]]) == {}


def test_two_assets_stacked_with_no_year_and_no_label_say_nothing_where_the_total_falls_back():
    first, second = schedule(50000, [9000] * 5), schedule(20000, [4000] * 4)
    stacked = [r[1:] for r in first + second]
    assert flagged(FIVE[1:], stacked) == {}
    slip = [list(r) for r in stacked]
    slip[7][2] = 9000
    assert flagged(FIVE[1:], slip) == {}


def test_a_calendar_year_schedule_blames_no_honest_row_for_a_first_year_slip():
    rows = [[2020 + r[0]] + list(r[1:]) for r in FIVE_YEARS]
    rows[0][3] = 900
    for columns, sheet in ((FIVE, rows), (ONE_BOOK, without_beginning(rows))):
        got = flagged(columns, sheet)
        assert set(got) <= {0} and all("9000" in t for t in got.values())


def test_two_flipped_signs_in_a_contra_column_name_nothing_the_arithmetic_does_not_prove():
    rows = [[r[0], r[1], r[2], -r[3], r[4]] for r in FIVE_YEARS]
    rows[0][3], rows[1][3] = 9000, 18000
    assert flagged(FIVE, rows) == {}


def test_a_monthly_table_with_the_same_year_on_every_row_says_nothing_and_one_numbered_by_period_is_judged():
    rows = [[2024] + list(r[1:]) for r in schedule(36000, [1000] * 12)]
    rows[5][3] -= 3000
    assert flagged(FIVE, rows) == {}  # the year repeats: nothing proves the order
    rows = [[k] + r[1:] for k, r in enumerate(rows, 1)]
    got = flagged(["Period"] + FIVE[1:], rows)
    assert list(got) == [5] and "5000" in plain(got[5])


def test_a_table_is_one_schedule_only_when_every_year_steps_by_exactly_one_the_same_way_down():
    def slipped(years):
        rows = [[y] + list(r[1:]) for y, r in zip(years, FIVE_YEARS)]
        rows[3][3] = 27000
        return flagged(FIVE, rows)
    assert list(slipped([1, 2, 3, 4, 5])) == [3]
    newest = [[y] + list(r[1:]) for y, r in zip([5, 4, 3, 2, 1], FIVE_YEARS[::-1])]
    newest[1][3] = 27000
    assert list(flagged(FIVE, newest)) == [1]
    assert slipped([1, 2, 4, 5, 6]) == {}  # a year skipped
    assert slipped([2, 4, 6, 8, 10]) == {}  # a step of two is not a step of one
    assert slipped([1, 2, 2, 3, 4]) == {}  # a year repeated
    assert slipped([1, 2, 3, 2, 1]) == {}  # the direction changes
    assert slipped([1, 2, 3, 1, 2]) == {}  # the years start over
    blank = [[y] + list(r[1:]) for y, r in zip([1, 2, 3, None, 5], FIVE_YEARS)]
    blank[3][3] = 27000
    assert list(flagged(FIVE, blank)) == [3]  # a blank year does not break the count


def test_with_no_year_the_rows_are_read_top_down_only_when_the_accumulated_never_falls_leaving_out_one_cell():
    columns = ["Depreciation Expense", "Accumulated Depreciation", "Book Value"]
    rows = [[r[2], r[3], r[4]] for r in FIVE_YEARS]
    rows[3][1] = 10000  # one cell that falls below the years before: left out, the rest never fall
    assert list(flagged(columns, rows)) == [3]
    spike = [[r[2], r[3], r[4]] for r in FIVE_YEARS]
    spike[2][1] = 60000  # a cell that rises above the next one: left out, the rest never fall
    assert list(flagged(columns, spike)) == [2]
    seam = [[r[2], r[3], r[4]] for r in FIVE_YEARS[:4]] + [[5000, 5000, 0]]
    seam[2][1] = 20000  # a slip two proofs would name, in a table that ends with one row of another asset
    assert flagged(columns, seam) == {}  # the fall at the end is not one cell to leave out: the last row is no cell of this schedule
    assert flagged(columns, [r for r in rows[::-1]]) == {}  # newest first: the accumulated falls all the way down
    rows[1][1] = 5000  # two cells fall
    assert flagged(columns, rows) == {}


def test_two_schedules_apart_by_a_blank_row_are_one_table_and_say_nothing_where_the_years_start_over():
    first, second = [list(r) for r in schedule(50000, [9000] * 5)], [list(r) for r in schedule(50000, [9000] * 5)]
    second[3][3] = 27000
    assert flagged(FIVE, first + [[None] * 5] + second) == {}
    assert list(flagged(FIVE, second)) == [3]


def test_two_assets_stacked_with_years_that_run_on_are_told_apart_by_the_beginning_value_that_rises():
    stacked = schedule(50000, [9000] * 5) + lifetime(20000, [4000] * 4, 6)
    assert flagged(FIVE, stacked) == {}
    stacked[7][3] = 9000
    assert flagged(FIVE, stacked) == {}


def test_with_no_year_a_book_value_that_rises_is_taken_for_another_asset_and_nothing_is_said():
    columns = FIVE[1:]
    rows = [[r[1], r[2], r[3], r[4]] for r in FIVE_YEARS]
    rows[3][2] = 27000
    assert list(flagged(columns, rows)) == [3]
    rows[2][0] += 12000
    rows[3][0] += 30000  # a beginning value that rises twice, more than the rounding allowance
    assert flagged(columns, rows) == {}
    one = [[r[2], r[3], r[4]] for r in FIVE_YEARS]
    one[3][1] = 27000
    assert list(flagged(["Depreciation Expense", "Accumulated Depreciation", "Book Value"], one)) == [3]
    one[2][2], one[3][2] = 40000, 60000  # the ending book value rises twice
    assert flagged(["Depreciation Expense", "Accumulated Depreciation", "Book Value"], one) == {}


# AH-299 root-cause round: the guard against patching one more guess. Honest schedules of every shape the reviews found
# (and some they did not) must give no flag; a slip planted in one cell may be named only as that cell, with its true
# value, or not at all.
SHAPES = 400
FIELDS = {"b": "Beginning Book Value", "e": "Depreciation Expense", "a": "Accumulated Depreciation", "n": "Ending Book Value"}


def lifetime_expenses(rng, cost, years):
    salvage = rng.choice([0, 0, cost // 10])
    base = cost - salvage
    method = rng.choice(["straight", "declining", "sum", "half"])
    if method == "half":
        whole = base // years
        return [whole // 2] + [whole] * (years - 1) + [base - whole // 2 - whole * (years - 1)]
    if method == "sum":
        parts = [base * (years - k) * 2 // (years * (years + 1)) for k in range(years)]
    elif method == "declining":
        parts, left = [], cost
        for _ in range(years - 1):
            parts.append(min(round(left * 2 / years), left - salvage))
            left -= parts[-1]
        parts.append(left - salvage)
    else:
        parts = [base // years] * years
    parts[-1] += base - sum(parts)
    return parts


def honest_schedule(rng):
    layout = rng.choice(["two", "one", "none"])
    style = rng.choice(["plain", "calendar", "fy", "monthly"])
    assets = rng.choice([1, 1, 2, 3])
    labelled = assets > 1 and rng.random() < 0.5
    rows = []  # [asset, begin, expense, accumulated, ending, impairment]
    wrote_down = False
    rounding = rng.choice([1, 1, 1, 10, 100, 1000])  # each amount rounded on its own to the nearest 10, 100 or 1000
    mode = rng.choice(["acc", "col", "book"])  # a write-down in the accumulated depreciation, in a column of its own, or in the book value only
    for k in range(assets):
        years = rng.randint(12, 24) if style == "monthly" else rng.randint(4, 9)
        cost = rng.randint(2, 90) * 1000 * rng.choice([1, 10])
        todo = lifetime_expenses(rng, cost, years)
        down = rng.randrange(1, years - 2) if rng.random() < 0.3 else None
        if k == 0 and assets > 1 and rng.random() < 0.3:
            todo = [0] * rng.randint(1, 3)  # an asset not yet in use: only its write-down, then the next asset
            down = None
        begin, total, made = cost, 0, []
        while todo:
            e = todo.pop(0)
            e += rng.uniform(-rounding / 2, rounding / 2) if rounding > 1 and e else 0  # an idle year has no expense to round
            if down == len(made) and rng.random() < 0.4:
                todo.insert(0, e)
                e = 0  # a year with only the write-down in it
            total += e
            end, w = begin - e, 0
            if down == len(made) and end > 4:
                wrote_down = True
                w = rng.randint(1, int(end) // 2)  # the rest of the book value is spread over the years left
                end -= w
                total += w if mode != "book" else 0
                todo = lifetime_expenses(rng, int(end), len(todo)) if int(end) > 0 else []
            made.append([f"Asset {k + 1}", begin, e, total, end, w if mode == "col" else 0])
            begin = end
        if k < assets - 1 and begin > 4 and rng.random() < 0.4:
            w = rng.randint(1, int(begin) // 2)  # a year with no expense, only a write-down, just before the next asset's first row
            wrote_down = True
            made.append([f"Asset {k + 1}", begin, 0, total + (w if mode != "book" else 0), begin - w, w if mode == "col" else 0])
        if rng.random() < 0.3 and len(made) > 5:
            made = made[rng.randint(1, 2):]  # starts part-way through the asset's life
        rows += [(r, i + 1) for i, r in enumerate(made)]
    if rng.random() < 0.25:
        r, _ = rows[-1]
        rows[-1] = ([r[0], r[1], 0, r[3] - r[2], 0, r[5]], rows[-1][1])  # written off in the last row, nothing left
    if rounding > 1:
        rows = [([r[0]] + [round(x / rounding) * rounding for x in r[1:]], i) for r, i in rows]
    first_year = rng.choice([1, 2021])
    run_on = rng.random() < 0.5  # the years of the next asset go on from the last one's
    counted = [k + 1 for k in range(len(rows))] if run_on else [i for _, i in rows]
    labels = [{"plain": i, "calendar": first_year + i - 1, "fy": f"FY{2020 + i}", "monthly": 2024}[style] for i in counted]
    data = [list(r) for r, _ in rows]
    blocks = [[k for k, (r, _) in enumerate(rows) if r[0] == f"Asset {a + 1}"] for a in range(assets)]  # each asset's rows in time order
    newest_first = style != "monthly" and rng.random() < 0.25  # every asset's years newest first, the assets stacked in that order too
    contra = rng.choice(["none", "none", "accumulated", "both"])
    for r in data:
        if contra != "none":
            r[3] = -r[3]
        if contra == "both":
            r[2] = -r[2]
    sheet = [[label] + r[1:] for label, r in zip(labels, data)]
    keep = {"two": [0, 1, 2, 3, 4], "one": [0, 2, 3, 4], "none": [0, 2, 3]}[layout] + ([5] if mode == "col" and layout != "none" else [])
    sheet = [[r[k] for k in keep] for r in sheet]
    names = [["Year", "Beginning Book Value", "Depreciation Expense", "Accumulated Depreciation", "Ending Book Value", "Impairment"][k] for k in keep]
    if layout == "one":
        names[names.index("Ending Book Value")] = "Book Value"
    if labelled:
        sheet = [[r0[0]] + r for r0, r in zip(data, sheet)]
        names = ["Asset"] + names
    if newest_first:
        sheet.reverse()
        blocks = [[len(sheet) - 1 - k for k in block] for block in blocks]
    elif rng.random() < 0.3:
        total = [None] * len(names)
        total[names.index("Year") + 0] = rng.choice([None, "Total"])
        total[names.index("Depreciation Expense")] = sum(abs(r[names.index("Depreciation Expense")]) for r in sheet) * (-1 if contra == "both" else 1)
        total[names.index("Accumulated Depreciation")] = sheet[-1][names.index("Accumulated Depreciation")]
        sheet.append(total)
    if rng.random() < 0.2:
        blank = rng.choice([k for k, n in enumerate(names) if n in FIELDS.values()])
        sheet[rng.randrange(len(sheet))][blank] = None  # one blank cell, which the check must not take for a slip
    return names, sheet, blocks, wrote_down


def says_about(text, true, names, sheet):
    """The value a sentence gives is the arithmetic's: the honest cell itself, or off by a rounding step in a rounded table."""
    money = [k for k, c in enumerate(names) if c in FIELDS.values()]
    amounts = np.array([abs(r[k]) for r in sheet for k in money if r[k]])
    return abs(float(re.findall(r"-?\d+(?:\.\d+)?", str(text))[-1]) - true) <= _step(amounts) if len(amounts) else True


def as_frame(names, sheet):
    df = pd.DataFrame(sheet, columns=names)
    types = {c: "number" if pd.api.types.is_numeric_dtype(df[c]) and df[c].notna().any() else "text" for c in names}
    return df, types


def test_honest_schedules_of_every_shape_give_no_flag_and_one_planted_slip_is_named_as_itself_or_not_at_all():
    rng = random.Random(299)
    planted = named = 0
    for shape in range(SHAPES):
        names, sheet, _, wrote_down = honest_schedule(rng)
        df, types = as_frame(names, sheet)
        assert not any(check(df, types, np.zeros(len(df), dtype=bool))), (shape, names, sheet)
        if wrote_down:
            continue  # an unmodelled write-down next to a slip of about its size can look like a proof: honest tables only
        cells = [(i, c) for i, r in enumerate(sheet) for c in names if c in FIELDS.values() and r[names.index(c)] is not None
                 and not (isinstance(r[names.index("Year")], str) and r[names.index("Year")] == "Total") and r[names.index("Year")] is not None]
        for _ in range(3):
            i, column = rng.choice(cells)
            true = sheet[i][names.index(column)]
            bad = rng.choice([true * 10, true // 10, true + rng.randint(3, 3000), true - rng.randint(3, 3000)])
            if abs(bad - true) <= 2:
                continue
            slipped = [list(r) for r in sheet]
            slipped[i][names.index(column)] = bad
            df, types = as_frame(names, slipped)
            found = check(df, types, np.zeros(len(df), dtype=bool))
            planted += 1
            if any(found):
                assert [k for k, f in enumerate(found) if f] == [i], (shape, names, slipped, i, column)
                assert len(found[i]) == 1 and found[i][0].cols == (column,), (shape, found[i])
                assert says_about(found[i][0], true, names, sheet) and holds(found[i][0]), (shape, true, found[i])
                named += 1
    assert named >= 95, (named, planted)  # measured 105 of 577 (tables with a write-down are not planted on, stacked and monthly ones are silent): a rate that never moves backwards
    print(f"named {named} of {planted} planted slips")


def test_a_cell_is_named_only_when_every_equation_it_sits_in_is_broken():
    rows = [list(r) for r in FIVE_YEARS]
    rows[3][3] += 2
    rows[4][3] += 1  # the next year's equation holds within rounding, so the total is not proven wrong
    assert flagged(FIVE, rows) == {}


def test_the_corrected_values_of_a_cell_must_agree_to_the_rounding_gap():
    rows = [list(r) for r in FIVE_YEARS]
    rows[3][3] += 11
    rows[4][3] += 1
    assert list(flagged(FIVE, rows)) == [3]
    rows[4][3] += 1
    assert flagged(FIVE, rows) == {}


def test_corrected_values_one_rounding_step_of_the_coarser_equation_apart_do_not_agree():
    rows = [[1, 10000, 10000, 30000], [2, 10000, 300000, 10000], [3, 7000, 37000, 3000], [4, 4000, 41000, -1000]]
    assert flagged(ONE_BOOK, rows) == {}  # a write-down made year 2's total 10000 more: a typo beside it is not proved by round amounts


def test_two_wrong_cells_that_share_an_equation_are_not_named_as_either():
    rows = [list(r) for r in FIVE_YEARS]
    rows[0][1] += 3000
    rows[1][1] += 3000
    assert flagged(FIVE, rows) == {}


def test_a_slip_that_breaks_only_one_equation_is_not_named():
    for column in (3, 4):
        last = [list(r) for r in FIVE_YEARS]
        last[4][column] += 3000
        assert flagged(FIVE, last) == {}
    first = [list(r) for r in FIVE_YEARS]
    first[0][3] += 3000
    assert flagged(FIVE, first) == {}


def test_an_asset_label_keeps_a_one_row_asset_from_proving_a_cell_across_its_neighbours():
    truck = [["Truck"] + r for r in schedule(27000, [9000] * 3)]
    desk = [["Desk", 1, 5000, 5000, 5000, 0]]  # 27000 + 5000 is the 32000 the next asset's year 4 leaves for it
    plant = [["Plant"] + r for r in lifetime(18000, [4000] * 3, 4, 32000)]
    assert flagged(["Asset"] + FIVE, truck + desk + plant) == {}


def test_a_blank_expense_before_a_write_off_row_is_not_chained_across_into_a_proof():
    rows = [[1, 68000, 34000, 34000, 34000], [2, 34000, 17000, 51000, 17000], [3, 17000, None, 59500, 8500], [4, 8500, 0, 59500, 0]]
    assert flagged(FIVE, rows) == {}


def test_a_carried_slip_in_the_one_book_layout_never_names_the_honest_row_beside_it():
    mid = lifetime(23000, [4000] * 4, 4, 27000)
    for k in range(1, 4):
        mid[k][3] -= 1000  # year 5's total is 1000 low and years 6 and 7 are built on it
    assert flagged(ONE_BOOK, without_beginning(mid)) == {}
    calendar = [[2020 + r[0]] + r[1:] for r in schedule(50000, [9000] * 5)]
    calendar[0][3] = 900  # a first-year total that is not its own expense, the book value built on the right one
    assert flagged(ONE_BOOK, without_beginning(calendar)) == {}


def test_a_slip_carried_down_every_later_year_is_named_as_a_cell_it_made_wrong_or_not_at_all():
    rng = random.Random(2991)
    planted = named = honest = 0
    for shape in range(SHAPES):
        names, sheet, blocks, wrote_down = honest_schedule(rng)
        if wrote_down:
            continue
        year = names.index("Year")
        for _ in range(3):
            block = rng.choice(blocks)
            column = rng.choice([c for c in ("Accumulated Depreciation", "Ending Book Value", "Book Value") if c in names])
            at = rng.randrange(len(block))
            money = [r[k] for r in sheet for k, c in enumerate(names) if c in FIELDS.values() and r[k]]
            step = _step(np.abs(money)) if money else 1
            d = rng.choice([-1, 1]) * max(1, round(rng.randint(3, 3000) / step)) * step  # later totals built on it keep the table's rounding
            hit = {(row, column): block[at:].index(row) for row in block[at:]}
            if column.endswith("Book Value") and "Beginning Book Value" in names:
                hit |= {(row, "Beginning Book Value"): 0 for row in block[at + 1:]}
            if any(sheet[row][names.index(c)] is None for row, c in hit) or sheet[block[at]][year] in (None, "Total"):
                continue
            carried = [list(r) for r in sheet]
            for row, c in hit:
                carried[row][names.index(c)] += d
            df, types = as_frame(names, carried)
            found = check(df, types, np.zeros(len(df), dtype=bool))
            planted += 1
            for row, why in enumerate(found):
                if why:
                    column_named = why[0].cols[0]
                    honest += (row, column_named) not in hit
                    assert (row, column_named) in hit, (shape, names, sheet, d, sorted(hit), row, why)
                    assert says_about(why[0], sheet[row][names.index(column_named)], names, sheet) and holds(why[0]), (shape, why)
                    named += 1
    assert honest == 0  # a carried slip breaks one equation (the first year it is wrong), which proves no cell: 0 of 1154 named
    print(f"carried slips: named {named} of {planted} planted")


def test_a_write_down_year_with_no_expense_before_the_next_asset_names_no_honest_total():
    idle = [[2021 + k, 0, 0, 490000] for k in range(3)] + [[2024, 0, 103532, 386468]]
    asset = [[2025 + k, 7585, 7585 * (k + 1), 59000 - 7585 * (k + 1)] for k in range(6)]  # a 59000 asset whose years go on from the idle one's
    assert flagged(ONE_BOOK, idle + asset) == {}
    two = [[f"FY{2021 + k}", 270000, 0, 0, 270000] for k in range(2)] + [["FY2023", 270000, 0, 43387, 226613]]
    two += [[f"FY{2024 + k}", 200000 - 50000 * k, 50000, 50000 * (k + 1), 150000 - 50000 * k] for k in range(4)]
    assert flagged(FIVE, two) == {} and flagged(FIVE, two[::-1]) == {}  # the same table, newest first


def test_a_beginning_value_that_rises_in_the_last_row_is_a_new_asset_not_the_one_cell_to_leave_out():
    rows = [list(r) for r in FIVE_YEARS]
    rows[4][1] = 60000  # 14000 is where year 4 ended: a rise in the very last row cannot be told from the next asset's first year
    assert flagged(FIVE, rows) == {}


def test_a_blank_beginning_value_does_not_chain_the_years_on_each_side_of_it():
    rows = [["FY2021", 3000, 500, 500, 2500], ["FY2022", 2500, 400, 900, 2100], ["FY2023", 2100, 400, 1300, 1700], ["FY2024", 1700, 400, 1700, 1300],
            ["FY2025", 1300, 400, 2100, 900], ["FY2026", None, 500, 2600, 400], ["FY2027", 400, 400, 3000, 400]]
    assert flagged(FIVE, rows) == {}  # FY2027 begins where FY2026 ended, not where FY2025 did: its beginning is not the wrong cell


def test_two_cells_to_leave_out_are_not_one_slip_so_a_part_way_asset_between_two_others_says_nothing():
    rows = [[2028, 800, 500, 3700, 300], [2027, 1600, 800, 3200, 800], [2026, 3200, 1600, 2400, 1600], [2025, 3200, 0, 800, 3200],
            [2024, 4000, 800, 800, 3200], [2023, 62642, 0, 33369, 62642], [2022, 6000, 0, 0, 6000], [2021, 6000, 0, 0, 6000], [2020, 6000, 0, 0, 6000]]
    assert flagged(FIVE, rows) == {}  # 2023 is an asset that starts part-way: its beginning rises and its accumulated falls back, in one row


def test_a_zero_has_no_sign_so_it_does_not_tip_a_contra_column_into_the_other_reading():
    rows = [["FY2021", 9000, -4500, -4500, 4500], ["FY2022", 4500, -2250, -6000, 2250], ["FY2023", 2250, -1125, -7875, 1125],
            ["FY2024", 1125, 0, -7875, 1125], ["FY2025", 1125, 0, -7875, 1125], ["FY2026", 1125, 0, -7875, 1125]]
    got = flagged(FIVE, rows)  # three zeros beside three negatives: the zeros are not a vote for the positive reading
    assert list(got) == [1] and "-6750" in plain(got[1])


def test_an_impairment_booked_into_the_accumulated_depreciation_names_no_honest_expense():
    rows = [[2021, 50000, 10000, 10000, 40000], [2022, 40000, 10000, 20000, 30000], [2023, 30000, 10000, 36000, 14000],
            [2024, 14000, 7000, 43000, 7000], [2025, 7000, 7000, 50000, 0]]  # a 6000 write-down moved the total and the book value together
    assert flagged(FIVE, rows) == {}


def test_amounts_rounded_to_the_nearest_thousand_are_honest_when_they_differ_by_one_step():
    rows = [[1, 63000, 6000, 6000, 57000], [2, 57000, 6000, 13000, 50000], [3, 50000, 6000, 19000, 44000],
            [4, 44000, 6000, 25000, 38000], [5, 38000, 6000, 31000, 31000]]
    assert flagged(FIVE, rows) == {}
    rows[3][3] = 27000  # two steps off is a slip
    assert list(flagged(FIVE, rows)) == [3]
    off = [list(r) for r in rows[:3]]
    off[1][3] = 20000  # the year's book value is a step off its beginning less its expense (57000 - 6000 = 51000, 50000 is typed) and still ties
    assert list(flagged(FIVE, off + [[4, 44000, 6000, 25000, 38000]])) == [1]
    odd = [list(r) for r in rows]
    odd[3][3] = 25500  # one amount that is no multiple of a thousand: the step is 1 again and a gap of 500 is a slip
    assert list(flagged(FIVE, odd)) == [3]


def test_one_huge_typo_does_not_lift_the_noise_allowance_over_every_other_slip():
    rows = [list(r) for r in FIVE_YEARS]
    rows[4][4] = 1e18
    rows[2][3] = 20000
    assert list(flagged(FIVE, rows)) == [2]


def test_a_total_one_rounding_step_off_is_honest_and_a_gap_under_a_step_with_odd_amounts_is_not():
    columns = ["Year", "Depreciation Expense", "Accumulated Depreciation", "Book Value"]
    rows = [[y, 6000, a, 36000 - a] for y, a in enumerate([6000, 13000, 18000, 24000, 30000], 1)]
    assert flagged(columns, rows) == {}  # every amount is a thousand: 13000 is the rounded 12500
    rows[1][2] = 12040  # amounts to the nearest 10: a gap of 40 is no rounding
    assert list(flagged(columns, rows)) == [1]
    rows[1][2] = 13001  # an odd amount: the step is 1
    assert list(flagged(columns, rows)) == [1]


def test_two_totals_wrong_in_one_year_are_a_write_down_or_two_slips_and_name_neither():
    rows = [list(r) for r in FIVE_YEARS]
    rows[2][3], rows[2][4] = 33000, 17000  # a write-down of 6000 booked into year 3's two totals alone, never carried on
    assert flagged(FIVE, rows) == {}


def test_a_blank_expense_in_year_three_does_not_chain_year_two_to_year_four_to_prove_a_forgotten_year_five():
    rows = [list(r) for r in FIVE_YEARS]
    rows[2][2] = None
    rows[4][3] = 36000
    assert flagged(FIVE, rows) == {}


def kinds_of(columns, rows, row):
    r = APP.post("/scan", json={"columns": columns, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"][row].get("kinds", [])


def test_one_slip_in_a_long_schedule_is_said_once_by_the_depreciation_check_alone():
    for years in (12, 20):
        long_five = schedule(200000, [9500] * years)
        for columns, base, column in ((FIVE, long_five, "Accumulated Depreciation"), (FIVE, long_five, "Beginning Book Value"),
                                      (FIVE, long_five, "Ending Book Value"),
                                      (ONE_BOOK, without_beginning(long_five), "Accumulated Depreciation")):
            rows = [list(r) for r in base]
            rows[6][columns.index(column)] += 900
            assert kinds_of(columns, rows, 6) == [["depreciation", column]], (years, column)


def test_a_slip_the_depreciation_check_does_not_name_keeps_the_other_checks_sentences():
    rows = [list(r) for r in schedule(200000, [9500] * 12)]
    rows[6][2] += 900  # an expense slip: the depreciation check names no expense, so the sum and balance checks still speak
    assert {k for k, _ in kinds_of(FIVE, rows, 6)} >= {"sum", "balance"}


def test_a_second_slip_on_the_same_row_in_other_columns_is_still_said():
    columns = FIVE + ["Units", "Rate", "Cost"]
    rows = [r + [u, 5.0, u * 5.0] for r, u in zip(schedule(200000, [9500] * 12), [10, 11, 12] * 4, strict=True)]
    rows[6][3] += 900
    rows[6][7] = 56  # Units x Rate is 50: a slip of its own, in columns the depreciation sentence never reads
    got = kinds_of(columns, rows, 6)
    assert ["depreciation", "Accumulated Depreciation"] in got and ["sum", "Cost"] in got
    assert not [k for k in got if k[0] in ("sum", "balance") and k[1] in FIVE]


def test_a_cash_balance_slip_on_the_row_a_depreciation_slip_is_on_is_still_said():
    columns = FIVE + ["Deposits", "Withdrawals", "Cash"]
    rows, cash = [], 1000.0
    for k, r in enumerate(schedule(200000, [9500] * 12)):
        deposit, withdrawal = 300.0 + 7 * k, 120.0 + 3 * k
        cash += deposit - withdrawal
        rows.append(r + [deposit, withdrawal, cash])
    rows[6][3] += 900
    for r in rows[6:]:
        r[7] += 50
    got = kinds_of(columns, rows, 6)
    assert ["depreciation", "Accumulated Depreciation"] in got and ["balance", "Cash"] in got, got
