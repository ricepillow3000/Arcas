"""AH-253: a US date read the other way round (March 4 typed as April 3) is still a real date, so nothing looks wrong.
Two places show it: a column the sheet is sorted by, where one date sits out of order but would fit between its
neighbours with day and month swapped, and a start/end pair where the end comes before the start but swapped would
not. The fix is a question (a "maybe" card), never a "likely" and never the Apply all bar's. Synthetic sheets only."""
import datetime

from anomaly_hunter.server import create_app

APP = create_app().test_client()
DAY = datetime.date(2024, 3, 1)


def scan(columns, rows):
    r = APP.post("/scan", json={"columns": columns, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def log(n=40, wrong=((3, "2024-04-03"),), form=lambda d: d.isoformat()):
    """A daily log, one row a day, sorted; wrong = (row, what is typed there instead)."""
    rows = [[form(DAY + datetime.timedelta(days=k)), 10 + k % 7] for k in range(n)]
    for k, typed in wrong:
        rows[k][0] = typed
    return rows


def swaps(out):
    return {i: r for i, r in enumerate(out) if "swapped" in r["reason"]}


def test_a_sorted_daily_log_names_the_date_that_fits_with_day_and_month_swapped():
    out = scan(["Date", "Visits"], log())
    assert list(swaps(out)) == [3]
    assert out[3]["reason"] == ("Date 2024-04-03 is out of order in a column that is otherwise sorted, but read with day and "
                                "month swapped, Date is 2024-03-04, which fits between 2024-03-03 and 2024-03-05")
    assert out[3]["cells"] == ["Date"]


def test_the_swapped_date_is_a_question_never_a_likely_fix_and_never_an_exact_one():
    row = scan(["Date", "Visits"], log())[3]
    assert row["maybe"] == {"Date": "2024-03-04"}
    assert not row["likely"] and not row["exact"]


def test_eight_dates_are_enough_and_seven_are_not():
    assert list(swaps(scan(["Date", "Visits"], log(8)))) == [3]
    assert swaps(scan(["Date", "Visits"], log(7))) == {}


def test_a_column_with_two_dates_out_of_order_is_not_sorted_so_nothing_is_said():
    assert swaps(scan(["Date", "Visits"], log(wrong=((3, "2024-04-03"), (9, "2024-05-03"))))) == {}


def test_a_day_over_12_never_swaps_and_neither_does_a_day_equal_to_its_month():
    assert swaps(scan(["Date", "Visits"], log(wrong=((12, "2024-04-13"),)))) == {}
    assert swaps(scan(["Date", "Visits"], log(wrong=((3, "2024-04-04"),)))) == {}


def test_a_swap_that_would_not_fit_between_the_neighbours_is_not_said():
    assert swaps(scan(["Date", "Visits"], log(wrong=((3, "2024-06-02"),)))) == {}  # 2 June swaps to 6 Feb: before them
    assert swaps(scan(["Date", "Visits"], log(wrong=((3, "2024-09-03"),)))) == {}  # 3 Sept swaps to 9 Mar: after them


def test_a_swap_that_lands_on_a_neighbours_own_day_still_fits():
    for twin in (2, 4):  # the log holds two lines for 4 March, one on each side
        rows = log(wrong=((3, "2024-04-03"), (twin, "2024-03-04")))
        assert list(swaps(scan(["Date", "Visits"], rows))) == [3]


def test_a_day_of_12_is_a_month_to_swap_and_a_second_slip_means_no_order():
    rows = [[(datetime.date(2024, 12, 1) + datetime.timedelta(days=k)).isoformat(), 5] for k in range(30)]
    rows[4][0] = "2024-05-12"  # 5 December typed the other way round: 4 and 6 December either side
    assert list(swaps(scan(["Date", "Visits"], rows))) == [4]
    rows[11][0] = "2024-05-12"
    assert swaps(scan(["Date", "Visits"], rows)) == {}


def test_the_first_and_last_dates_are_never_judged_with_one_neighbour():
    constant = [["2024-03-04", 1] for _ in range(30)]
    constant[0][0] = "2024-04-03"
    assert swaps(scan(["Date", "Visits"], constant)) == {}
    constant = [["2024-03-04", 1] for _ in range(30)]
    constant[-1][0] = "2024-04-03"
    assert swaps(scan(["Date", "Visits"], constant)) == {}
    assert list(swaps(scan(["Date", "Visits"], log(wrong=((1, "2024-02-03"),))))) == [1]  # second row: two neighbours
    assert list(swaps(scan(["Date", "Visits"], log(wrong=((38, "2024-08-04"),))))) == [38]  # one before the last


def test_a_day_first_column_is_read_the_way_the_column_reads_its_own_dates():
    rows = log(form=lambda d: d.strftime("%d/%m/%Y"), wrong=((3, "03/04/2024"),))  # 4 March typed 3 April; 13/03 and up tell the order
    out = scan(["Date", "Visits"], rows)
    assert list(swaps(out)) == [3]
    assert "read with day and month swapped, Date is 2024-03-04," in out[3]["reason"]
    assert out[3]["maybe"] == {"Date": "04/03/2024"}  # written back the way the column writes its dates


def test_a_month_first_text_column_gets_the_swap_in_its_own_form_and_a_real_date_cell_keeps_iso():
    rows = log(form=lambda d: d.strftime("%m/%d/%Y"), wrong=((3, "04/03/2024"),))  # 4 March typed 3 April; 03/13 and up tell the order
    assert scan(["Date", "Visits"], rows)[3]["maybe"] == {"Date": "03/04/2024"}
    assert scan(["Date", "Visits"], log())[3]["maybe"] == {"Date": "2024-03-04"}


PAIR = ["Task", "Start", "End"]


def tasks(n=50, wrong=((3, "2024-02-04"),), gap=10):
    rows = [[f"T{k:02}", (DAY + datetime.timedelta(days=k)).isoformat(), (DAY + datetime.timedelta(days=k + gap)).isoformat()]
            for k in range(n)]
    for k, typed in wrong:
        rows[k][2] = typed
    return rows


def test_an_end_before_its_start_says_the_swapped_reading_when_that_puts_the_pair_in_order():
    out = scan(PAIR, tasks())
    assert out[3]["reason"] == ("End 2024-02-04 is before Start 2024-03-04, where End is on or after Start on 49 of 50 rows, "
                                "but read with day and month swapped, End is 2024-04-02, which is on or after Start")
    assert out[3]["maybe"] == {"End": "2024-04-02"}
    assert not out[3]["likely"] and not out[3]["exact"]


def test_an_end_before_its_start_whose_swap_does_not_help_is_flagged_as_before_with_no_question():
    out = scan(PAIR, tasks(wrong=((3, "2024-02-13"),)))
    assert out[3]["reason"].startswith("End 2024-02-13 is before Start 2024-03-04")
    assert "swapped" not in out[3]["reason"] and not out[3]["maybe"]
    out = scan(PAIR, tasks(wrong=((3, "2024-03-03"),)))  # a day before its start, and 3 March swaps to itself
    assert out[3]["reason"].startswith("End 2024-03-03 is before Start 2024-03-04") and "swapped" not in out[3]["reason"]



def test_an_end_that_swaps_to_exactly_its_start_is_in_order_and_so_is_a_start_that_swaps_to_exactly_its_end():
    same = tasks(wrong=(), gap=0)  # ended the day it started
    same[33][2] = "2024-03-04"  # 3 April typed 4 March
    assert same[33][1] == "2024-04-03"
    assert "swapped, End is 2024-04-03, which is on or after Start" in scan(PAIR, same)[33]["reason"]
    same = tasks(wrong=(), gap=0)
    same[3][1] = "2024-04-03"  # 4 March typed 3 April: after its end
    assert "swapped, Start is 2024-03-04, which is on or before End" in scan(PAIR, same)[3]["reason"]


def test_when_both_dates_of_the_pair_could_be_the_swapped_one_nothing_is_offered():
    rows = tasks(wrong=(), gap=0)[::-1]  # newest first: neither column is the sheet's order
    rows[len(rows) - 1 - 33][2] = "2024-03-04"  # End 4 March beside Start 3 April: swap either and the pair is in order
    out = scan(PAIR, rows)
    row = out[len(rows) - 1 - 33]
    assert "is before Start" in row["reason"] and "swapped" not in row["reason"] and not row["maybe"]


def test_a_slip_both_rules_see_is_said_once_naming_the_date_it_swaps():
    rows = [[f"T{k:02}", (DAY + datetime.timedelta(days=k)).isoformat(), (DAY + datetime.timedelta(days=k + 3)).isoformat()]
            for k in range(60)]
    rows[3][1] = "2024-04-03"  # Start 4 March typed 3 April: after its End, and out of the sorted Start column
    row = scan(PAIR, rows)[3]
    assert row["reason"] == ("End 2024-03-07 is before Start 2024-04-03, where End is on or after Start on 59 of 60 rows, but read "
                             "with day and month swapped, Start is 2024-03-04, which is on or before End")
    assert row["maybe"] == {"Start": "2024-03-04"}


def test_a_step_down_where_the_sheets_group_changes_is_the_next_group_starting_never_a_slip():
    a = [DAY.replace(month=1, day=2) + datetime.timedelta(days=4 * k) for k in range(5)] + [DAY.replace(day=2)]
    b = [DAY.replace(month=2, day=10) + datetime.timedelta(days=5 * k) for k in range(12)]
    c = [DAY.replace(month=6) + datetime.timedelta(days=k) for k in range(6)]
    rows = [[store, d.isoformat(), 100 + k] for store, ds in (("A", a), ("B", b), ("C", c)) for k, d in enumerate(ds)]
    assert swaps(scan(["Store", "Date", "Amount"], rows)) == {}  # Store A's last day, 2 March, then Store B from 10 February


def test_a_text_column_that_changes_on_every_row_is_no_group_and_the_slip_is_still_said():
    rows = [[w, *r] for w, r in zip(["sun", "rain", "fog", "wind"] * 10, log())]
    assert list(swaps(scan(["Weather", "Date", "Visits"], rows))) == [3]
    rows = [["Shop", *r] for r in log()]  # one group all through
    assert list(swaps(scan(["Store", "Date", "Visits"], rows))) == [3]
    rows = [[f"Visit {k}", *r] for k, r in enumerate(log())]  # a label on every row: each one run, but no group
    assert list(swaps(scan(["Ref", "Date", "Visits"], rows))) == [3]


def test_when_both_dates_beside_the_one_step_down_could_be_swapped_nothing_is_said():
    days = ["2024-03-01", "2024-03-02", "2024-04-03", "2024-03-05"]  # 4 March as 3 April, or 3 May as 5 March: either fits
    days += [(datetime.date(2024, 5, 4) + datetime.timedelta(days=k)).isoformat() for k in range(20)]
    assert swaps(scan(["Date", "Visits"], [[d, 5] for d in days])) == {}


def test_when_the_pair_check_takes_one_side_of_the_step_down_the_honest_other_side_is_never_asked():
    starts = [DAY.replace(month=1) + datetime.timedelta(days=k) for k in range(60)]  # 1 Jan to 29 Feb
    starts += [DAY, DAY.replace(day=4), DAY.replace(day=5), DAY.replace(month=5, day=10)]
    starts += [DAY.replace(month=5, day=11) + datetime.timedelta(days=k) for k in range(10)]
    rows = [[f"T{k:02}", s.isoformat(), (s + datetime.timedelta(days=2)).isoformat()] for k, s in enumerate(starts)]
    rows[61][1] = "2024-04-03"  # 4 March typed 3 April; the honest 5 March after it swaps to 3 May, before 10 May
    out = scan(PAIR, rows)
    assert out[61]["maybe"] == {"Start": "2024-03-04"} and out[61]["reason"].count("swapped") == 1
    assert "swapped" not in out[62]["reason"] and not out[62].get("maybe")


def test_an_order_of_two_lines_is_a_record_not_a_group_so_a_slip_on_its_second_line_is_still_asked():
    rows = [[f"SO-{1000 + k // 2}", (DAY + datetime.timedelta(days=k // 2)).isoformat(), 5 + k % 3] for k in range(60)]
    rows[7][1] = "2024-04-03"  # order SO-1003's second line, 4 March typed 3 April; SO-1004 starts on the next row
    assert list(swaps(scan(["Order", "Date", "Qty"], rows))) == [7]


def test_a_store_group_stays_a_group_beside_an_order_column_of_two_lines():
    a = [DAY.replace(month=1) + datetime.timedelta(days=k) for k in range(19)] + [DAY.replace(day=2)]
    b = [DAY.replace(month=2, day=10) + datetime.timedelta(days=k) for k in range(20)]
    rows = [[store, f"SO-{1000 + k // 2}", d.isoformat()] for k, (store, d) in enumerate([("A", d) for d in a] + [("B", d) for d in b])]
    assert swaps(scan(["Store", "Order", "Date"], rows)) == {}  # Store A's last day, 2 March, then Store B from 10 February
