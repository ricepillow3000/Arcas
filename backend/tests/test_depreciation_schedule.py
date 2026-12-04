import random
import re

import numpy as np
import pandas as pd

from anomaly_hunter.engine.depreciation import check
from anomaly_hunter.engine.detectors import say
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
    rows[2][4] = 22000
    got = flagged(FIVE, rows)
    assert list(got) == [2]
    assert "ending book value 22000 in year 3" in plain(got[2]) and "23000" in plain(got[2])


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
    opening[3][1] = 24000
    assert list(flagged(["Year", "Opening Book Value", "Depreciation", "Acc Dep", "Closing Book Value"], opening)) == [3]
    ending = [list(r) for r in FIVE_YEARS]
    ending[2][4] = 22000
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
    two[0][4] = 10000
    assert flagged(FIVE, two) == {}


def test_two_assets_of_the_same_cost_stacked_with_no_label_give_no_flag_at_the_seam_in_the_one_book_layout():
    cheap = schedule(60000, [24000, 14400, 8640, 5184, 7776])  # fully written down: the seam breaks the chain by the cost
    other = schedule(60000, [14285, 11428, 8571, 5714, 20002])
    stacked = without_beginning(cheap) + without_beginning(other)
    assert flagged(ONE_BOOK, stacked) == {}
    stacked[6][2] -= 1000
    assert list(flagged(ONE_BOOK, stacked)) == [6]


def test_an_expense_slip_beside_one_book_column_is_in_one_equation_and_so_not_named():
    one = without_beginning([list(r) for r in FIVE_YEARS])
    one[1][1] = 900
    assert flagged(ONE_BOOK, one) == {}
    two = [list(r) for r in FIVE_YEARS]
    two[1][2] = 900
    got = flagged(FIVE, two)
    assert list(got) == [1] and "depreciation expense 900 in year 2" in plain(got[1]) and "9000" in plain(got[1])


def test_a_schedule_with_only_expense_and_accumulated_names_a_total_that_two_years_disagree_with():
    rows = [[r[0], r[2], r[3]] for r in FIVE_YEARS]
    rows[3][2] = 27000
    got = flagged(["Year", "Depreciation Expense", "Accumulated Depreciation"], rows)
    assert list(got) == [3]
    assert "accumulated depreciation 27000 in year 4" in plain(got[3])
    rows[4][2] = 36000  # carried on: only one year disagrees
    assert flagged(["Year", "Depreciation Expense", "Accumulated Depreciation"], rows) == {}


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
    rows = [list(r) for r in FIVE_YEARS]
    rows[1][2], rows[2][4], rows[3][3] = 900, 22000, 27000
    assert list(flagged(FIVE, rows)) == [1, 2, 3]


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
    cases = [(FIVE, slip(FIVE_YEARS, 3, 3, 27000)), (FIVE, slip(FIVE_YEARS, 2, 4, 22000)), (FIVE, slip(FIVE_YEARS, 3, 1, 24000)),
             (FIVE, slip(FIVE_YEARS, 1, 2, 900)), (FIVE, slip(contra, 3, 3, -27000)), (FIVE, slip(negative, 3, 3, -27000)),
             (FIVE, slip(negative, 2, 4, 22000)), (FIVE, slip(negative, 3, 1, 24000)), (FIVE, slip(negative, 1, 2, -900)),
             (FIVE, slip(FIVE_YEARS, 3, 3, 27000)[::-1]), (FIVE, slip(contra, 3, 3, -27000)[::-1]),
             (FIVE, slip(FIVE_YEARS, 0, 3, 900)), (ONE_BOOK, without_beginning(slip(contra, 0, 3, -900))), (ONE_BOOK, without_beginning(slip(FIVE_YEARS, 0, 3, 900))), (ONE_BOOK, without_beginning(slip(FIVE_YEARS, 3, 3, 27000))), (ONE_BOOK, without_beginning(slip(FIVE_YEARS, 1, 2, 900)))]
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
    slipped[1][3] -= 1000
    got = flagged(FIVE, slipped)
    assert list(got) == [1] and "in year 5" in got[1] and "35000" in got[1]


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


def test_a_totals_row_with_no_year_names_nothing_as_each_of_its_cells_is_in_one_equation():
    assert flagged(FIVE, [list(r) for r in FIVE_YEARS] + [[None, None, 45000, 45000, None]]) == {}
    one = without_beginning([list(r) for r in FIVE_YEARS]) + [[None, 45000, 45000, None]]
    assert flagged(ONE_BOOK, one) == {}
    assert flagged(FIVE, [list(r) for r in FIVE_YEARS] + [[None, None, 44000, 45000, None]]) == {}


def test_two_assets_stacked_with_no_year_and_no_label_are_split_where_the_total_falls_back_to_the_new_assets_expense():
    first, second = schedule(50000, [9000] * 5), schedule(20000, [4000] * 4)
    stacked = [r[1:] for r in first + second]
    assert flagged(FIVE[1:], stacked) == {}
    slip = [list(r) for r in stacked]
    slip[7][2] = 11000
    assert list(flagged(FIVE[1:], slip)) == [7]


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


def test_a_monthly_table_with_the_same_year_on_every_row_names_the_month_with_the_slip():
    rows = [[2024] + list(r[1:]) for r in schedule(36000, [1000] * 12)]
    rows[5][3] -= 1000
    got = flagged(FIVE, rows)
    assert list(got) == [5] and "5000" in plain(got[5])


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
    rows = []  # [asset, begin, expense, accumulated, ending]
    for k in range(assets):
        years = rng.randint(12, 24) if style == "monthly" else rng.randint(4, 9)
        cost = rng.randint(2, 90) * 1000 * rng.choice([1, 10])
        begin, total, made = cost, 0, []
        for e in lifetime_expenses(rng, cost, years):
            total += e
            made.append([f"Asset {k + 1}", begin, e, total, begin - e])
            begin -= e
        if rng.random() < 0.3 and len(made) > 5:
            made = made[rng.randint(1, 2):]  # starts part-way through the asset's life
        rows += [(r, i + 1) for i, r in enumerate(made)]
    if rng.random() < 0.25:
        r, _ = rows[-1]
        rows[-1] = ([r[0], r[1], 0, r[3] - r[2], 0], rows[-1][1])  # written off in the last row, nothing left
    first_year = rng.choice([1, 2021])
    labels = [{"plain": i, "calendar": first_year + i - 1, "fy": f"FY{2020 + i}", "monthly": 2024}[style] for _, i in rows]
    data = [list(r) for r, _ in rows]
    blocks = [[k for k, (r, _) in enumerate(rows) if r[0] == f"Asset {a + 1}"] for a in range(assets)]  # each asset's rows in time order
    newest_first = assets == 1 and style in ("plain", "calendar") and rng.random() < 0.25
    contra = rng.choice(["none", "none", "accumulated", "both"])
    for r in data:
        if contra != "none":
            r[3] = -r[3]
        if contra == "both":
            r[2] = -r[2]
    sheet = [[label] + r[1:] for label, r in zip(labels, data)]
    keep = {"two": [0, 1, 2, 3, 4], "one": [0, 2, 3, 4], "none": [0, 2, 3]}[layout]
    sheet = [[r[k] for k in keep] for r in sheet]
    names = [["Year", "Beginning Book Value", "Depreciation Expense", "Accumulated Depreciation", "Ending Book Value"][k] for k in keep]
    if layout == "one":
        names[-1] = "Book Value"
    if labelled:
        sheet = [[r0[0]] + r for r0, r in zip(data, sheet)]
        names = ["Asset"] + names
    if newest_first:
        sheet.reverse()
        blocks = [blocks[0][::-1]]
        blocks = [[len(sheet) - 1 - k for k in range(len(sheet))]]
    elif assets == 1 and rng.random() < 0.3:
        total = [None] * len(names)
        total[names.index("Year") + 0] = rng.choice([None, "Total"])
        total[names.index("Depreciation Expense")] = sum(abs(r[names.index("Depreciation Expense")]) for r in sheet) * (-1 if contra == "both" else 1)
        total[names.index("Accumulated Depreciation")] = sheet[-1][names.index("Accumulated Depreciation")]
        sheet.append(total)
    if rng.random() < 0.2:
        blank = rng.choice([k for k, n in enumerate(names) if n in FIELDS.values()])
        sheet[rng.randrange(len(sheet))][blank] = None  # one blank cell, which the check must not take for a slip
    return names, sheet, blocks


def as_frame(names, sheet):
    df = pd.DataFrame(sheet, columns=names)
    types = {c: "number" if pd.api.types.is_numeric_dtype(df[c]) and df[c].notna().any() else "text" for c in names}
    return df, types


def test_honest_schedules_of_every_shape_give_no_flag_and_one_planted_slip_is_named_as_itself_or_not_at_all():
    rng = random.Random(299)
    planted = named = 0
    for shape in range(SHAPES):
        names, sheet, _ = honest_schedule(rng)
        df, types = as_frame(names, sheet)
        assert not any(check(df, types, np.zeros(len(df), dtype=bool))), (shape, names, sheet)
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
                assert say(true) in found[i][0] and holds(found[i][0]), (shape, true, found[i])
                named += 1
    assert named >= 570, (named, planted)  # measured 578 of 1188: a rate that never moves backwards
    print(f"named {named} of {planted} planted slips")


def test_a_cell_is_named_only_when_every_equation_it_sits_in_is_broken():
    rows = [list(r) for r in FIVE_YEARS]
    rows[3][3] += 2
    rows[4][3] += 1  # the next year's equation holds within rounding, so the total is not proven wrong
    assert flagged(FIVE, rows) == {}


def test_the_corrected_values_of_a_cell_must_agree_to_the_rounding_gap():
    rows = [list(r) for r in FIVE_YEARS]
    rows[3][3] += 10
    rows[4][3] += 1
    assert list(flagged(FIVE, rows)) == [3]
    rows[4][3] += 1
    assert flagged(FIVE, rows) == {}


def test_two_wrong_cells_that_share_an_equation_are_not_named_as_either():
    rows = [list(r) for r in FIVE_YEARS]
    rows[0][1] += 1000
    rows[1][1] += 1000
    assert flagged(FIVE, rows) == {}


def test_a_slip_that_breaks_only_one_equation_is_not_named():
    for column in (3, 4):
        last = [list(r) for r in FIVE_YEARS]
        last[4][column] += 1000
        assert flagged(FIVE, last) == {}
    first = [list(r) for r in FIVE_YEARS]
    first[0][3] += 1000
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
        names, sheet, blocks = honest_schedule(rng)
        year = names.index("Year")
        for _ in range(3):
            block = rng.choice(blocks)
            column = rng.choice([c for c in ("Accumulated Depreciation", "Ending Book Value", "Book Value") if c in names])
            at = rng.randrange(len(block))
            d = rng.choice([-1, 1]) * rng.randint(3, 3000)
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
                    assert say(sheet[row][names.index(column_named)]) in why[0] and holds(why[0]), (shape, why)
                    named += 1
    assert honest == 0  # a carried slip breaks one equation (the first year it is wrong), which proves no cell: 0 of 1154 named
    print(f"carried slips: named {named} of {planted} planted")


def test_a_zero_has_no_sign_so_it_does_not_tip_a_contra_column_into_the_other_reading():
    rows = [["FY2021", 9000, -4500, -4500, 4500], ["FY2022", 4500, 98, -6750, 2250], ["FY2023", 2250, -1125, -7875, 1125], ["FY2024", 1125, 0, -7875, 0]]
    got = flagged(FIVE, rows)
    assert list(got) == [1] and "-2250" in plain(got[1])  # the slip alone: two of the three signed expenses are negative
