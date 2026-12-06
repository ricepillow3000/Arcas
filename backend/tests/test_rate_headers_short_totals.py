"""AH-292 batch 6: a rate a header states (V), a Total column on a 4-8 row sheet (W) and a Grand total over subtotals (X).
Made-up sheets, small."""
import csv
import io

import pandas as pd
import pytest

from anomaly_hunter.agents.scan_agent import scan
from anomaly_hunter.engine.pipeline import summary_rows


def sheet(text):
    def cell(t):
        t = t.strip()
        return float(t) if t and t.replace(".", "", 1).replace("-", "", 1).isdigit() else (t or None)
    rows = list(csv.reader(io.StringIO(text.strip())))
    return rows[0], [[cell(v) for v in r] for r in rows[1:]]


def asked(text):
    cols, rows = sheet(text)
    return scan(cols, rows, limits=scan(cols, rows, fair=False)[2], fair=False)[1]


def said(out):
    return {i: o["reason"] for i, o in enumerate(out) if "does not add up" in (o["reason"] or "")}


def loan(slip=None, rows=12, head="Interest (6.00%)", rate=0.06, other="Principal"):
    lines, bal = [f"Year,Opening Balance,{head},{other},Closing Balance"], 100000.0
    for y in range(1, rows + 1):
        interest = f"{round(bal * rate, 2):.2f}" if slip is None or slip[0] != y else slip[1]
        lines.append(f"{y},{bal:.2f},{interest},4000.00,{bal - 4000:.2f}")
        bal -= 4000
    return "\n".join(lines)


def test_an_interest_typed_far_from_the_rate_its_header_states_is_said_with_the_base_and_the_right_value():
    out = asked(loan(slip=(7, "480.00")))
    assert "Interest (6.00%) 480 does not add up: Opening Balance × 6.00% = 4560" in said(out).get(6, ""), said(out)
    assert len(said(out)) == 1, said(out)


def test_a_loan_that_follows_its_stated_rate_says_nothing():
    assert said(asked(loan())) == {}


def test_a_header_percent_that_is_no_rate_of_any_column_says_nothing():
    text = "Year,Opening Balance,Growth (6.00%),Principal,Closing Balance\n" + "\n".join(
        f"{y},{100000 - 4000 * y:.2f},{g:.2f},4000.00,{96000 - 4000 * y:.2f}" for y, g in zip(range(1, 13), (3.1, 8.4, 2.2, 9.9, 4.5, 7.3, 1.8, 6.6, 5.0, 2.9, 8.8, 4.1), strict=True))
    assert said(asked(text)) == {}


def test_interest_rounded_to_the_cent_is_honest_and_a_slip_beside_it_is_still_said():
    assert said(asked(loan(rate=0.0675, head="Interest (6.75%)"))) == {}
    out = asked(loan(rate=0.0675, head="Interest (6.75%)", slip=(5, "4000.00")))
    assert "Interest (6.75%) 4000 does not add up: Opening Balance × 6.75%" in said(out).get(4, ""), said(out)


def test_a_whole_number_interest_rounded_to_the_dollar_is_honest():
    rows = ["Year,Opening,Interest (6%),Closing"] + [f"{y},{b},{round(b * 0.06)},{b - 400}" for y, b in zip(range(1, 11), (1234, 5871, 2301, 9987, 4410, 7752, 3098, 6643, 8125, 1567), strict=True)]
    assert said(asked("\n".join(rows))) == {}


def test_two_columns_that_both_fit_every_other_row_leave_the_slip_unsaid():
    text = loan(slip=(7, "480.00")).replace("Principal", "Prior Balance").splitlines()
    out = [text[0].replace("Prior Balance", "Principal")] + text[1:]
    rows = [r.split(",") for r in out]
    for r in rows[1:]:
        r[3] = r[1]
    assert said(asked("\n".join(",".join(r) for r in rows))) == {}


def test_a_column_that_fits_all_but_two_rows_is_no_rule():
    text = loan(slip=(7, "480.00")).splitlines()
    text[3] = text[3].replace("5520.00", "552.00")
    assert said(asked("\n".join(text))) == {}


def test_a_header_with_two_percents_names_no_one_rate():
    assert said(asked(loan(slip=(7, "480.00"), head="Interest (6.00% of 8%)"))) == {}


@pytest.mark.parametrize("rows, flagged", [(5, True), (4, False)])
def test_a_stated_rate_needs_4_rows_that_hold_beside_the_one_that_breaks(rows, flagged):
    out = asked(loan(slip=(3, "1.00"), rows=rows))
    assert bool(said(out)) is flagged, said(out)


QUARTERS = """Region,Q1,Q2,Q3,Q4,Total
North,1820.50,2115.25,1990.00,2344.75,8270.50
South,954.10,1103.60,1278.40,1046.90,4383.00
East,2601.00,2499.80,2733.15,2890.60,10724.55
West,1388.25,1462.00,1540.75,1609.30,6000.30
Central,720.00,845.50,790.25,912.40,3286.15
Online,3210.80,3044.60,3398.10,3627.95,13281.45"""


def test_a_total_typed_wrong_on_a_six_region_sheet_is_said():
    out = asked(QUARTERS)
    assert "Total 3286.15 does not add up: Q1 + Q2 + Q3 + Q4 = 3268.15" in said(out).get(4, ""), said(out)
    assert len(said(out)) == 1, said(out)


def test_the_honest_quarters_say_nothing():
    assert said(asked(QUARTERS.replace("3286.15", "3268.15"))) == {}


def test_a_total_that_adds_up_on_only_half_the_rows_is_no_rule():
    rows = QUARTERS.splitlines()
    rows[1], rows[3], rows[5] = (r.rsplit(",", 1)[0] + ",9999.99" for r in (rows[1], rows[3], rows[5]))
    assert said(asked("\n".join(rows))) == {}


def test_a_total_of_whole_numbers_next_to_cents_is_no_exact_sum():
    text = """Region,Q1,Q2,Q3,Q4,Total
North,100.25,50.75,200.50,49.50,401
South,300.10,99.90,100.00,0.00,500
East,10.40,20.60,30.00,40.00,101
West,500.50,499.50,0.00,100.00,1100
Central,700.20,800.30,100.00,200.00,1800
Online,50.00,60.00,70.00,80.00,260"""
    assert said(asked(text)) == {}


@pytest.mark.parametrize("head", ["Total", "Row total", "Sum"])
def test_a_total_column_by_any_of_its_names_is_judged(head):
    rows = QUARTERS.replace("Total", head).splitlines()
    assert 4 in said(asked("\n".join(rows))), head


def test_a_column_with_no_total_name_needs_the_longer_sheet():
    assert said(asked(QUARTERS.replace("Total", "Result"))) == {}


@pytest.mark.parametrize("rows, flagged", [(4, True), (3, False)])
def test_a_named_total_needs_4_rows_with_3_that_add_up(rows, flagged):
    lines = QUARTERS.splitlines()[:1 + rows]
    lines[-1] = lines[-1].rsplit(",", 1)[0] + ",9999.99"
    assert bool(said(asked("\n".join(lines)))) is flagged, lines


HONEST = """Item,Amount,Qty
A1,100.00,3
A2,200.00,4
A3,150.00,5
Subtotal,450.00,12
B1,120.00,2
B2,80.00,6
B3,300.00,1
Subtotal,500.00,9
Grand total,950.00,21"""


def flagged(out):
    return {i: o["reason"] for i, o in enumerate(out) if o["severity"]}


def test_a_grand_total_over_two_subtotals_is_a_totals_row_and_feeds_no_limit():
    assert flagged(asked(HONEST)) == {}


def test_a_wrong_subtotal_is_still_said_on_the_subtotal_and_the_grand_total_stays_a_totals_row():
    out = flagged(asked(HONEST.replace("450.00,12", "450.00,21", 1)))
    assert set(out) == {3} and "Qty 21 on the totals row" in out[3], out


def test_a_grand_total_that_is_neither_the_subtotals_nor_the_rows_is_not_let_off():
    assert 8 in flagged(asked(HONEST.replace("950.00,21", "960.00,21")))


def test_a_grand_total_that_matches_the_rows_when_a_subtotal_is_wrong_is_a_totals_row():
    out = flagged(asked(HONEST.replace("450.00,12", "460.00,12")))
    assert 8 not in out, out


def test_a_grand_total_that_matches_the_subtotals_when_a_row_is_wrong_is_a_totals_row():
    out = flagged(asked(HONEST.replace("A1,100.00,3", "A1,90.00,3")))
    assert 8 not in out, out


def test_a_grand_total_with_one_number_that_matches_nothing_is_not_let_off():
    assert 8 in flagged(asked(HONEST.replace("950.00,21", "950.00,22")))


def grand(rows, totals):
    df = pd.DataFrame(rows, columns=["Item", "Amount"])
    df.attrs["total_rows"] = totals
    return summary_rows(df).tolist()


def test_a_total_after_one_data_row_is_still_no_summary_and_one_subtotal_is_enough_for_a_grand_total():
    assert grand([["A1", 100.0], ["Total", 100.0]], {1}) == [False, False]
    assert grand([["A1", 100.0], [None, None], ["Total", 100.0]], {2}) == [False, True, False]
    assert grand([["A1", 100.0], ["A2", 50.0], ["Subtotal", 150.0], ["Grand total", 150.0]], {2, 3}) == [False, False, True, True]


def test_a_grand_total_is_held_to_the_subtotals_within_a_float_not_a_percent():
    assert grand([["A1", 100.0], ["A2", 50.0], ["Subtotal", 150.0], ["B1", 80.0], ["B2", 20.0], ["Subtotal", 100.0], ["Grand total", 255.0]],
                 {2, 5, 6})[-1] is False


def test_a_slip_in_one_of_two_near_bases_does_not_hide_the_one_that_fits():
    rows = [r.split(",") for r in loan(slip=(7, "480.00")).splitlines()]
    for k, r in enumerate(rows[1:], 1):
        r[3] = r[1] if k != 2 else "1000.00"
    out = asked("\n".join(",".join(r) for r in rows))
    assert "Interest (6.00%) 480 does not add up: Opening Balance × 6.00% = 4560" in said(out).get(6, ""), said(out)


def test_a_column_that_fits_every_row_makes_the_other_base_the_slip_not_the_interest():
    rows = [r.split(",") for r in loan(slip=(7, "480.00")).splitlines()]
    rows[0][3] = "Opening Alt"
    for k, r in enumerate(rows[1:], 1):
        r[3] = r[1] if k != 7 else "8000.00"
    assert said(asked("\n".join(",".join(r) for r in rows))) == {}


def test_a_base_with_only_two_values_is_a_flag_not_a_rate():
    lines = ["Year,Mix,Fee (6.00%),Closing"] + [f"{y},{4000 if y % 2 else 5000},{240 if y % 2 else 300},{y * 10}" for y in range(1, 11)]
    lines[5] = lines[5].replace(",240,", ",1,")
    assert said(asked("\n".join(lines))) == {}


def test_a_base_with_three_values_is_enough():
    lines = ["Year,Mix,Fee (6.00%),Closing"] + [f"{y},{(4000, 5000, 6000)[y % 3]},{(240, 300, 360)[y % 3]},{y * 10}" for y in range(1, 11)]
    lines[5] = lines[5].replace(",300,", ",1,").replace(",240,", ",1,").replace(",360,", ",1,")
    assert said(asked("\n".join(lines))), lines


def test_a_whole_number_interest_that_is_far_off_is_still_said():
    rows = ["Year,Opening,Interest (6%),Closing"] + [f"{y},{b},{round(b * 0.06)},{b - 400}" for y, b in zip(range(1, 11), (1234, 5871, 2301, 9987, 4410, 7752, 3098, 6643, 8125, 1567), strict=True)]
    rows[4] = rows[4].replace(",599,", ",59,")
    assert "does not add up: Opening × 6% = 599" in said(asked("\n".join(rows))).get(3, ""), rows[4]


def test_a_grand_total_of_subtotals_that_add_up_only_within_a_float_is_still_a_totals_row():
    assert grand([["A1", 0.05], ["A2", 0.05], ["Subtotal", 0.1], ["B1", 0.1], ["B2", 0.1], ["Subtotal", 0.2], ["Grand total", 0.3]], {2, 5, 6})[-1] is True


def test_an_interest_off_by_fifty_cents_is_said_where_the_rest_hold_to_the_cent():
    out = asked(loan(slip=(7, "4560.50")))
    assert "Interest (6.00%) 4560.5 does not add up: Opening Balance × 6.00% = 4560" in said(out).get(6, ""), said(out)


def test_a_copied_subtotal_after_data_rows_is_not_a_grand_total_and_is_still_said():
    text = HONEST.rsplit("\n", 1)[0].replace("Subtotal,500.00,9", "Subtotal,450.00,12")
    out = flagged(asked(text))
    assert 7 in out, out


def test_a_copied_subtotal_in_three_blocks_leaves_the_grand_total_to_be_judged():
    text = """Item,Amount
A1,100.00
A2,200.00
A3,150.00
Subtotal,450.00
B1,120.00
B2,80.00
B3,300.00
Subtotal,450.00
C1,90.00
C2,60.00
C3,40.00
Subtotal,190.00
Grand total,1140.00"""
    assert 12 in flagged(asked(text)), flagged(asked(text))


VAT = """Item,Net,VAT 20%,Gross
I0,120.00,24.00,144.00
I1,85.50,17.10,102.60
I2,240.00,48.00,288.00
I3,39.99,8.00,47.99
I4,410.25,0.00,410.25
I5,66.60,13.32,79.92
I6,150.00,30.00,180.00
I7,72.40,14.48,86.88
I8,315.80,63.16,378.96
I9,98.00,19.60,117.60"""


def test_a_zero_in_a_rate_column_is_an_exempt_line_not_a_miss():
    assert said(asked(VAT)) == {}
    discount = VAT.replace("VAT 20%", "Discount 10%").replace("24.00", "12.00").replace("17.10", "8.55").replace("48.00", "24.00").replace("0.00,410.25", "0.00,150.00")
    assert said(asked(discount)) == {}


def test_a_nonzero_interest_beside_a_base_of_zero_is_still_a_miss():
    rows = [r.split(",") for r in loan().splitlines()]
    rows[6][1], rows[6][2] = "0.00", "500.00"
    assert "Interest (6.00%) 500 does not add up: Opening Balance × 6.00% = 0" in said(asked("\n".join(",".join(r) for r in rows))).get(5, "")


def test_a_gap_that_is_a_one_off_discount_or_other_cost_beside_the_total_is_no_slip():
    for text in ("""Order,Price,Tax,Shipping,Discount,Total
A,100.25,8.02,5.00,0,113.27
B,58.40,4.67,5.00,0,68.07
C,212.10,16.97,0,0,229.07
D,75.55,6.04,5.00,10.00,76.59
E,140.00,11.20,5.00,0,156.20
F,33.33,2.67,5.00,0,41.00""", """Dept,Salaries,Rent,Other,Total
A,1200.50,300.00,0,1500.50
B,980.25,250.00,0,1230.25
C,1500.75,400.00,0,1900.75
D,1100.10,350.00,75.25,1525.35
E,870.40,200.00,0,1070.40"""):
        out = asked(text)
        assert said(out) == {} and not medium_plus(out), (said(out), out)


def medium_plus(out):
    return {i: o for i, o in enumerate(out) if o["severity"] in ("Medium", "High")}


def test_a_nine_row_sum_also_excuses_a_gap_that_is_another_cell_of_the_row():
    rows = ["Order,Price,Tax,Shipping,Discount,Total"] + [f"O{k},{p},{p / 10:.2f},5.00,{'10.00' if k == 4 else '0'},{p + p / 10 + 5 - (10 if k == 4 else 0):.2f}"
                                                         for k, p in enumerate((100, 58.4, 212.1, 75.5, 140, 33.3, 90.1, 44.4, 120, 66.7))]
    assert said(asked("\n".join(rows))) == {}


FORECAST = """Region,Q1,Q2,Q3,Q4,Q4 forecast,Total
N,1820.50,2115.25,1990.00,2344.75,2344.75,8270.50
S,954.10,1103.60,1278.40,1046.90,1046.90,4383.00
E,2601.00,2499.80,2733.15,2890.60,2900.00,10724.55
W,1388.25,1462.00,1540.75,1609.30,1609.30,6000.30
C,720.00,845.50,790.25,912.40,912.40,3268.15"""


def test_a_total_that_adds_up_on_every_row_from_one_set_of_parts_is_not_blamed_on_a_forecast_that_matches_on_four():
    assert said(asked(FORECAST)) == {}


def test_a_blank_in_the_other_set_of_parts_does_not_hide_a_total_slip_on_its_own_row():
    rows = FORECAST.splitlines()
    rows[1:] = [r.replace("2900.00", "2890.60") for r in rows[1:]]
    rows[5] = "C,720.00,845.50,790.25,912.40,,3286.15"
    rows.append("M,500.00,600.00,700.00,800.00,800.00,2600.00")
    out = said(asked("\n".join(rows)))
    assert "Total 3286.15 does not add up: Q1 + Q2 + Q3 + Q4 = 3268.15" in out.get(4, ""), out


def test_a_discount_added_instead_of_subtracted_is_a_low_note_not_silence():
    text = """Order,Price,Tax,Shipping,Discount,Total
A,100.25,8.02,5.00,0,113.27
B,58.40,4.67,5.00,0,68.07
C,212.10,16.97,0,0,229.07
D,75.55,6.04,5.00,10.00,96.59
E,140.00,11.20,5.00,0,156.20
F,33.33,2.67,5.00,0,41.00
G,90.10,7.21,5.00,0,102.31
H,44.44,3.56,0,0,48.00
I,120.00,9.60,5.00,0,134.60
J,66.70,5.34,5.00,0,77.04"""
    out = asked(text)
    assert out[3]["severity"] == "Low" and "but the row adds up (Total = Price + Tax + Shipping + Discount): worth a check" in out[3]["reason"], out[3]
