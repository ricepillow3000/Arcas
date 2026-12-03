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


def test_an_expense_slip_that_the_book_value_agrees_with_is_not_blamed_on_the_accumulated_depreciation():
    one = without_beginning([list(r) for r in FIVE_YEARS])
    one[1][1] = 900
    assert flagged(ONE_BOOK, one) == {}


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
