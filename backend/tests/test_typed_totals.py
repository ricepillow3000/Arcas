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
    assert f"Q1 {sums[0] + 43} on the totals row, but the rows above add up to {sums[0]}" in plain(out["reason"])


def test_only_the_column_that_is_off_is_named():
    rows, _ = sheet(43)
    assert "Q2" not in last(rows)["reason"]


def test_a_total_exactly_its_column_s_sum_stays_a_summary_row():
    rows, _ = sheet(0)
    assert last(rows)["reason"] == "Totals/summary row - not checked"


def after_a_first_section(q1_off, n=12):
    """A second Total, under a first section whose own Total is exact: the first Total a sheet types is judged by the
    typed-totals check (AH-292), so AH-307's own limits show on a later one."""
    first = [[f"North {i}", 500 + 3 * i, 400 + 5 * i] for i in range(6)]
    first.append(["Total", sum(r[1] for r in first), sum(r[2] for r in first)])
    rows, sums = sheet(q1_off, n=n)
    return first + rows, sums


def test_a_second_total_a_tenth_off_is_not_called_a_slip_of_the_sum():
    rows, sums = after_a_first_section(0)
    rows[-1][1] = sums[0] * 1.1
    assert "is not the sum of the rows above" not in last(rows)["reason"]


def test_the_limit_is_five_percent_of_the_sum():
    rows, sums = after_a_first_section(722)
    assert f"Q1 Total {sums[0] + 722} is not the sum of the rows above ({sums[0]})" in plain(last(rows)["reason"])
    rows, sums = after_a_first_section(723)
    assert "is not the sum of the rows above" not in last(rows)["reason"]


def test_a_second_total_over_two_rows_is_not_judged_as_a_sum():
    rows, _ = after_a_first_section(5, n=2)
    assert "is not the sum of the rows above" not in last(rows)["reason"]
    rows, _ = after_a_first_section(5, n=3)
    assert "is not the sum of the rows above" in last(rows)["reason"]


SAID = ("is not the sum of the rows above", "on the totals row, but the rows above add up to")


def said(reason):
    return any(w in reason for w in SAID)


def last_of(columns, rows):
    r = APP.post("/scan", json={"columns": columns, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"][-1]


def test_shares_of_33_point_3_with_a_total_of_100_are_flagged_for_the_person_to_dismiss():
    out = last_of(["Region", "Share"], [["North", 33.3], ["South", 33.3], ["East", 33.3], ["Total", 100]])
    assert said(out["reason"]) and out["severity"] in SURE


def test_whole_rows_with_a_total_one_over_their_sum_are_flagged_as_a_possible_slip():
    out = last_of(["Line", "USD 000"], [["A", 1235], ["B", 2346], ["C", 3457], ["D", 4568], ["Total", 11607]])
    assert out["severity"] in ("Noted",) + SURE and out["reason"] != "Totals/summary row - not checked"


def test_rows_in_cents_with_a_total_rounded_to_whole_dollars_are_flagged_for_the_person_to_dismiss():
    rows = [[f"Item {i}", round(100 + i * 13.37, 2)] for i in range(8)]
    out = last_of(["Item", "Amount"], rows + [["Total", round(sum(r[1] for r in rows))]])
    assert said(out["reason"]) and out["severity"] in SURE


def test_two_sections_each_with_a_total_typed_40_over_are_both_flagged():
    cols = ["Region", "Q1"]
    rows = [[f"A{i}", 1000 + 7 * i] for i in range(6)]
    rows.append(["Total", sum(r[1] for r in rows) + 40])
    first = len(rows) - 1
    more = [[f"B{i}", 2000 + 11 * i] for i in range(6)]
    rows += more + [["Total", sum(r[1] for r in more) + 40]]
    out = APP.post("/scan", json={"columns": cols, "rows": rows, "strength": 5}).get_json()["rows"]
    assert said(out[first]["reason"]) and said(out[-1]["reason"])


def test_a_sparse_total_row_with_a_blank_cell_is_judged_by_the_totals_row_check():
    rows = [["N", "Ann", 100], ["S", "Bob", 200], ["E", "Cy", 300], ["W", "Di", 400], ["Total", "", 1003]]
    assert "Q1 1003 on the totals row, but the rows above add up to 1000" in last_of(["Region", "Rep", "Q1"], rows)["reason"]


def test_a_total_typed_over_whole_number_rows_is_never_a_summary_row():
    four = [["N", 120], ["S", 340], ["E", 210], ["W", 450]]
    for off in (2, 4):
        out = last_of(["Region", "Units"], four + [["Total", sum(r[1] for r in four) + off]])
        assert out["severity"] in ("Noted",) + SURE and out["reason"] != "Totals/summary row - not checked"


def test_a_total_typed_9_over_twelve_whole_rows_is_flagged_sure():
    rows = [[f"R{i}", 1000 + 37 * i] for i in range(12)]
    rows.append(["Total", sum(r[1] for r in rows) + 9])
    assert last_of(["Region", "Q1"], rows)["severity"] in SURE


def test_a_total_typed_90_or_450_over_five_hundred_whole_rows_is_flagged_sure():
    import random
    random.seed(1)
    rows = [[f"I{i}", random.randint(50, 150)] for i in range(500)]
    total = sum(r[1] for r in rows)
    for off in (90, 450):
        out = last_of(["Item", "Qty"], rows + [["Total", total + off]])
        assert out["severity"] in SURE and said(plain(out["reason"]))


def test_forty_half_hour_rows_summing_to_305_under_a_total_of_307_are_flagged_sure():
    rows = [[f"D{i}", [6.5, 7.0, 7.5, 8.0, 8.5][i % 5] + (0.5 if i < 10 else 0)] for i in range(40)]
    assert sum(r[1] for r in rows) == 305
    out = last_of(["Day", "Hours"], rows + [["Total", 307]])
    assert said(out["reason"]) and out["severity"] in SURE
    assert "rows above add up to 305" in plain(out["reason"])


def test_five_hundred_one_decimal_rows_summing_to_5020_6_under_a_total_of_5041_are_flagged_sure():
    rows = [[f"I{i}", 10.1 if i < 206 else 10.0] for i in range(500)]
    assert round(sum(r[1] for r in rows), 6) == 5020.6
    out = last_of(["Item", "Kg"], rows + [["Total", 5041]])
    assert said(out["reason"]) and out["severity"] in SURE
    assert "rows above add up to 5020.6" in plain(out["reason"])


def scan_all(rows):
    r = APP.post("/scan", json={"columns": COLS, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def with_text_number(total):
    """Region 3's Q1 typed as text; the Total row's Q1 is `total(sum of every Q1, that cell's number)`."""
    rows, sums = sheet(0)
    value = rows[3][1]
    rows[3][1] = str(value)
    rows[-1][1] = total(sums[0], value, rows)
    return rows


def test_a_total_that_misses_three_rows_is_still_flagged_where_a_number_typed_as_text_sits_above_it():
    # AH-389: the flagged text row silenced every total below it in the column, so a total short by 3 rows was never said
    rows = with_text_number(lambda s, v, r: s - sum(x[1] for x in r[-4:-1]))
    out = scan_all(rows)
    assert 'typed as text' in out[3]["reason"]
    assert out[-1]["severity"] in SURE and "on the totals row, but the rows above add up to" in plain(out[-1]["reason"])


def test_a_total_that_is_the_sum_without_the_number_typed_as_text_is_left_to_the_text_row():
    out = scan_all(with_text_number(lambda s, v, r: s - v))
    assert out[3]["severity"] in SURE and out[-1]["severity"] in (None, "Noted")


def test_a_total_that_is_the_sum_with_the_number_typed_as_text_stays_a_summary_row():
    out = scan_all(with_text_number(lambda s, v, r: s))
    assert out[-1]["severity"] in (None, "Noted")

def test_a_total_that_overstates_the_sum_by_the_number_typed_as_text_is_still_said_as_a_total_that_is_too_big():
    out = scan_all(with_text_number(lambda s, v, r: s + v))
    assert out[-1]["severity"] in SURE and "on the totals row, but the rows above add up to" in plain(out[-1]["reason"])



# AH-415 fix round 2: a comparative P&L's Total operating expenses adds the expenses under Gross profit, never Sales and the
# subtotals above it: read against every row it was "the rows above add up to 1860450" on a statement that was right
PL = [("Sales", 1250000), ("Sales returns", -25000), ("Net sales", 1225000), ("Cost of goods sold", -735000),
      ("Gross profit", 490000), ("Salaries", -180000), ("Rent", -48000), ("Utilities", -12500), ("Advertising", -30000),
      ("Depreciation", -22000), ("Insurance", -9000), ("Repairs", -6400), ("Office supplies", -3100), ("Travel", -8800),
      ("Telephone", -2600), ("Bank charges", -950), ("Professional fees", -14000), ("Bad debts", -4200),
      ("Amortization", -3000), ("Total operating expenses", -344550), ("Operating income", 145450)]


def statement(off=0, spacers=False):
    rows = [[k, v + (off if k == "Total operating expenses" else 0), round(v * 0.93, 2)] for k, v in PL]
    if spacers:
        return ["Item", "", "FY2024", "", "FY2023"], [[k, None, a, None, b] for k, a, b in rows]
    return ["Item", "FY2024", "FY2023"], rows


def test_a_statements_total_that_adds_the_rows_after_its_last_subtotal_is_no_slip_with_or_without_spacer_columns():
    for spacers in (False, True):
        columns, rows = statement(spacers=spacers)
        out = APP.post("/scan", json={"columns": columns, "rows": rows, "strength": 5}).get_json()["rows"]
        assert not [r for r in out if r["severity"] in SURE], spacers


def test_a_statements_total_typed_1000_off_its_expenses_is_still_flagged():
    columns, rows = statement(off=-1000)
    out = APP.post("/scan", json={"columns": columns, "rows": rows, "strength": 5}).get_json()["rows"]
    assert out[19]["severity"] in SURE and "FY2024 -345550 on the totals row" in plain(out[19]["reason"])


# AH-417: a row that is the sum of the two above it is a subtotal only where its label says so: a plain list of invoices
INVOICES = [120, 80, 200, 350, 90, 410, 60, 275, 130, 45]


def test_a_total_that_skips_the_first_rows_of_a_plain_list_is_flagged_where_a_row_is_the_sum_of_two_above_by_chance():
    rows = [[f"2024-04-{k + 1:02d}", f"Invoice {k}", a] for k, a in enumerate(INVOICES)] + [["Total", None, sum(INVOICES[3:])]]
    out = APP.post("/scan", json={"columns": ["Date", "Item", "Amount"], "rows": rows, "strength": 5}).get_json()["rows"]
    assert out[-1]["severity"] in SURE and "Amount 1360 on the totals row, but the rows above add up to 1760" in plain(out[-1]["reason"])
