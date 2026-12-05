"""AH-311: accounting class sheets have 8-15 rows. A column that is two others multiplied or added is a rule on 12 rows
too, and one slip in it is flagged; a fuel log's price that barely moves is no rate. Made-up sheets."""
import numpy as np

from anomaly_hunter.agents.scan_agent import scan


def asked(cols, rows):
    return scan(cols, rows, limits=scan(cols, rows, fair=False)[2], fair=False)[1]


def medium_up(out):
    return {i: f["reason"] for i, f in enumerate(out) if f["severity"] in ("Medium", "High")}


def profit(n=12, slip=None):
    r = np.random.default_rng(5)
    rows = []
    for i in range(n):
        sales = round(float(r.uniform(40000, 90000)), 2)
        cogs = round(sales * float(r.uniform(0.5, 0.7)), 2)
        rows.append([2010 + i, sales, cogs, round(sales - cogs, 2)])
    if slip is not None:
        rows[slip][3] = round(rows[slip][3] * 0.91, 2)
    return rows, ["Year", "Net sales", "Cost of goods sold", "Gross profit"]


def invoice(n=12, slip=None):
    r = np.random.default_rng(8)
    rows = []
    for i in range(n):
        qty, price = int(r.integers(2, 40)), round(float(r.uniform(3, 60)), 2)
        rows.append([f"INV-{i}", qty, price, round(qty * price, 2)])
    if slip is not None:
        rows[slip][3] = round(rows[slip][3] + 90, 2)
    return rows, ["Invoice", "Qty", "Unit price", "Line total"]


def fuel(n=12):
    r = np.random.default_rng(2)
    rows = []
    for i in range(n):
        km = round(float(r.uniform(180, 460)), 1)
        litres = round(km * 0.32 * float(r.normal(1, 0.04)), 1)
        rows.append([f"TRK-{i}", km, litres, round(litres * (1.698 if i == 0 else 1.6857), 2)])
    return rows, ["Vehicle", "Km Driven", "Fuel (L)", "Fuel Cost"]


def test_a_gross_profit_that_is_not_sales_less_cost_is_flagged_on_12_rows():
    rows, cols = profit(slip=7)
    assert "Gross profit" in medium_up(asked(cols, rows))[7]


def test_a_line_total_that_is_not_qty_times_price_is_flagged_on_12_rows():
    rows, cols = invoice(slip=4)
    assert "Line total" in medium_up(asked(cols, rows))[4]


def test_a_clean_12_row_gross_profit_sheet_flags_nothing():
    rows, cols = profit()
    assert medium_up(asked(cols, rows)) == {}


def test_a_clean_12_row_invoice_flags_nothing():
    rows, cols = invoice()
    assert medium_up(asked(cols, rows)) == {}


def test_a_fuel_price_that_barely_moves_is_no_rate_when_one_trip_paid_another_days_price():
    rows, cols = fuel()
    assert medium_up(asked(cols, rows)) == {}


def padded(live, slips, n=12):
    rows, cols = invoice(n=live, slip=None)
    for i in slips:
        rows[i][3] = round(rows[i][3] + 90, 2)
    rows += [[f"PAD-{k}", 0, 0.0, 0.0] for k in range(n - live)]
    return rows, cols


def test_a_slip_is_flagged_where_the_rule_holds_on_exactly_7_other_rows():
    rows, cols = padded(8, [3])
    assert "Line total" in medium_up(asked(cols, rows))[3]


def test_no_rule_is_believed_where_it_holds_on_only_6_other_rows():
    rows, cols = padded(7, [3])
    assert medium_up(asked(cols, rows)) == {}


def test_two_slips_in_12_rows_are_no_rule_to_judge_by():
    rows, cols = invoice()
    rows[2][3], rows[9][3] = round(rows[2][3] + 90, 2), round(rows[9][3] + 70, 2)
    assert medium_up(asked(cols, rows)) == {}


def taxed(n, slip):
    r = np.random.default_rng(3)
    rows = [[f"SO-{i}", net := round(float(r.uniform(20, 400)), 2), round(net * 0.0825, 2)] for i in range(n)]
    rows[5][2] = slip
    return rows, ["Order", "Net", "Tax"]


def test_a_fixed_rate_judges_a_slip_once_it_holds_on_20_other_rows():
    rows, cols = taxed(21, 29.9)
    assert "Tax 29.9 does not add up" in medium_up(asked(cols, rows))[5]


def test_a_fixed_rate_holding_on_only_19_other_rows_judges_nothing():
    rows, cols = taxed(20, 29.9)
    assert medium_up(asked(cols, rows)) == {}


def test_a_line_total_that_is_not_qty_times_price_is_flagged_on_24_rows():
    rows, cols = invoice(n=24, slip=4)
    assert "Line total" in medium_up(asked(cols, rows))[4]


def test_a_big_honest_line_on_24_rows_is_held_as_adding_up_and_never_a_medium():
    rows, cols = invoice(n=24)
    rows[6][1], rows[6][3] = 900, round(900 * rows[6][2], 2)
    assert 6 not in medium_up(asked(cols, rows))


def test_a_big_honest_line_under_a_formula_total_on_24_rows_is_still_held_as_adding_up():
    rows, cols = invoice(n=24)
    rows[6][1], rows[6][3] = 900, round(900 * rows[6][2], 2)
    formulas = [[None, None, None, "=RC[-2]*RC[-1]"] for _ in rows]
    assert "Qty" not in medium_up(scan(cols, rows, formulas=formulas, fair=False)[1]).get(6, "")
