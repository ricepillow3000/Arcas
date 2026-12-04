"""AH-307: a Total typed close to its column's sum but not equal is a slip, flagged naming the real sum. Synthetic sheets only."""
import re

from anomaly_hunter.server import create_app

APP = create_app().test_client()
SURE = ("High", "Medium")
COLS = ["Region", "Q1", "Q2"]


def sheet(q1_off, q2_off=0, n=12):
    rows = [[f"Region {i}", 1000 + 37 * i, 900 + 41 * i] for i in range(n)]
    sums = [sum(r[k] for r in rows) for k in (1, 2)]
    return rows + [["Total", sums[0] + q1_off, sums[1] + q2_off]], sums


def last(rows):
    r = APP.post("/scan", json={"columns": COLS, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"][-1]


def plain(text):
    return re.sub(r"(?<=\d),(?=\d)", "", text)


def test_a_total_typed_43_over_its_column_s_sum_is_flagged_naming_the_real_sum():
    rows, sums = sheet(43)
    out = last(rows)
    assert out["severity"] in SURE
    assert f"Q1 Total {sums[0] + 43} is not the sum of the rows above ({sums[0]})" in plain(out["reason"])


def test_only_the_column_that_is_off_is_named():
    rows, _ = sheet(43)
    assert "Q2" not in last(rows)["reason"]


def test_a_total_exactly_its_column_s_sum_stays_a_summary_row():
    rows, _ = sheet(0)
    assert last(rows)["reason"] == "Totals/summary row - not checked"


def test_a_total_a_tenth_off_is_not_called_a_slip_of_the_sum():
    rows, sums = sheet(0)
    rows[-1][1] = sums[0] * 1.1
    assert "is not the sum of the rows above" not in last(rows)["reason"]


def test_the_limit_is_five_percent_of_the_sum():
    rows, sums = sheet(0)
    rows[-1][1] = sums[0] + 722
    assert "is not the sum of the rows above" in last(rows)["reason"]
    rows[-1][1] = sums[0] + 723
    assert "is not the sum of the rows above" not in last(rows)["reason"]


def test_a_total_over_two_rows_is_not_judged_as_a_sum():
    rows, sums = sheet(0, n=2)
    rows[-1][1] = sums[0] + 5
    assert "is not the sum of the rows above" not in last(rows)["reason"]


SAID = "is not the sum of the rows above"


def last_of(columns, rows):
    r = APP.post("/scan", json={"columns": columns, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"][-1]


def test_shares_of_33_point_3_with_a_total_of_100_say_nothing():
    out = last_of(["Region", "Share"], [["North", 33.3], ["South", 33.3], ["East", 33.3], ["Total", 100]])
    assert SAID not in out["reason"] and out["severity"] not in SURE


def test_rows_in_thousands_with_a_total_one_over_their_sum_say_nothing():
    out = last_of(["Line", "USD 000"], [["A", 1235], ["B", 2346], ["C", 3457], ["D", 4568], ["Total", 11607]])
    assert SAID not in out["reason"] and out["severity"] not in SURE


def test_rows_in_cents_with_a_total_rounded_to_whole_dollars_say_nothing():
    rows = [[f"Item {i}", round(100 + i * 13.37, 2)] for i in range(8)]
    out = last_of(["Item", "Amount"], rows + [["Total", round(sum(r[1] for r in rows))]])
    assert SAID not in out["reason"] and out["severity"] not in SURE


def test_a_total_off_by_more_than_its_last_digit_over_each_row_is_still_flagged():
    rows = [["Region %d" % i, 1000 + i] for i in range(12)]
    rows.append(["Total", sum(r[1] for r in rows) + 13])
    assert SAID in plain(last_of(["Region", "Q1"], rows)["reason"])
    rows[-1][1] -= 1
    assert SAID not in last_of(["Region", "Q1"], rows)["reason"]


def test_two_sections_each_with_a_total_typed_40_over_are_both_flagged():
    cols = ["Region", "Q1"]
    rows = [[f"A{i}", 1000 + 7 * i] for i in range(6)]
    rows.append(["Total", sum(r[1] for r in rows) + 40])
    first = len(rows) - 1
    more = [[f"B{i}", 2000 + 11 * i] for i in range(6)]
    rows += more + [["Total", sum(r[1] for r in more) + 40]]
    out = APP.post("/scan", json={"columns": cols, "rows": rows, "strength": 5}).get_json()["rows"]
    assert SAID in out[first]["reason"] and SAID in out[-1]["reason"]


def test_a_sparse_total_row_with_a_blank_cell_is_a_summary_row_never_judged():
    rows = [["N", "Ann", 100], ["S", "Bob", 200], ["E", "Cy", 300], ["W", "Di", 400], ["Total", "", 1003]]
    assert last_of(["Region", "Rep", "Q1"], rows)["reason"] == "Totals/summary row - not checked"
