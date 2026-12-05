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


def shipped(n=12):
    q, p = [3, 5, 2, 7, 4, 6, 1, 8, 3, 5, 2, 9, 4, 6, 2, 7, 5, 3, 8, 1][:n], [2.5, 4.0, 12.0, 1.25, 3.0, 7.5, 20.0, 0.5, 6.0, 2.0, 9.0, 1.5, 8.0, 2.25, 11.0, 3.5, 4.5, 6.5, 1.75, 15.0][:n]
    s = [4.0, 0, 6.0, 0, 3.5, 0, 0, 2.0, 0, 0, 5.0, 0, 0, 0, 0, 0, 0, 0, 0, 0][:n]
    rows = [[f"L{i}", a, b, round(a * b, 2), c] for i, (a, b, c) in enumerate(zip(q, p, s))]
    rows[2][3] += 6.0
    return rows, ["Item", "Qty", "Unit price", "Line total", "Shipping"]


def test_a_line_total_off_by_its_own_rows_shipping_is_never_a_medium_on_12_rows():
    rows, cols = shipped()
    assert medium_up(asked(cols, rows)) == {}


def wild_under_formula(n):
    rows, cols = invoice(n=n)
    rows[6][1], rows[6][3] = 900, round(900 * rows[6][2], 2)
    formulas = [[None, None, None, "=RC[-2]*RC[-1]"] for _ in rows]
    return medium_up(scan(cols, rows, formulas=formulas, fair=False)[1]).get(6, "")


def test_a_big_line_under_a_formula_total_on_19_rows_is_still_a_vote():
    assert "Qty" in wild_under_formula(19)


def test_a_big_line_under_a_formula_total_on_20_rows_is_held_as_adding_up():
    assert "Qty" not in wild_under_formula(20)


def test_a_line_total_off_by_its_own_rows_shipping_is_never_a_medium_on_9_rows():
    rows, cols = shipped(9)
    assert medium_up(asked(cols, rows)) == {}


def wild_under_formula_on_8_live_rows(n):
    rows, cols = invoice(n=8)
    rows[6][1], rows[6][3] = 900, round(900 * rows[6][2], 2)
    rows += [[f"PAD-{k}", 0, 0.0, 0.0] for k in range(n - 8)]
    formulas = [[None, None, None, "=RC[-2]*RC[-1]"] for _ in rows]
    return medium_up(scan(cols, rows, formulas=formulas, fair=False)[1]).get(6, "")


def test_a_big_line_under_a_formula_total_on_19_rows_of_which_8_are_live_is_still_a_vote():
    assert "Qty" in wild_under_formula_on_8_live_rows(19)


def test_a_big_line_under_a_formula_total_on_20_rows_of_which_8_are_live_is_held_as_adding_up():
    assert "Qty" not in wild_under_formula_on_8_live_rows(20)


def test_a_typed_line_total_slip_on_exactly_20_rows_is_still_flagged():
    rows, cols = invoice(n=20, slip=4)
    assert "Line total" in medium_up(asked(cols, rows))[4]


def wide(total_at, slip):
    rows, cols = shipped()
    rows[2][3] -= 6.0
    rows[2][3] += slip
    r = np.random.default_rng(4)
    fill = [[round(float(r.uniform(1, 500)), 2) for _ in range(total_at - 3)] for _ in rows]
    return [f + row[1:4] for f, row in zip(fill, rows)], [f"F{k}" for k in range(total_at - 3)] + cols[1:4]


def test_a_line_total_slip_is_flagged_by_pairs_where_the_total_is_past_the_columns_the_loop_reads():
    rows, cols = wide(13, 7.0)
    assert "Line total" in medium_up(asked(cols, rows))[2]


def test_a_variance_that_is_not_budget_times_its_percent_is_flagged_on_12_rows_where_the_total_is_left_of_a_factor():
    budget = [800, 250, 120, 400, 90, 300, 600, 240, 180, 60, 500, 175]
    actual = [1000, 210, 150, 400, 76.5, 520, 575, 240, 205.2, 42, 610, 158.25]
    rows = [[f"R{i}", b, a, round(a - b, 2), f"{(a - b) / b * 100:.2f}%"] for i, (b, a) in enumerate(zip(budget, actual))]
    rows[5][4] = "42.31%"
    out = medium_up(asked(["Line", "Budget", "Actual", "Variance", "Variance %"], rows))
    assert "Variance" in out[5]


def test_a_line_total_listed_left_of_its_qty_and_price_has_its_slip_flagged_on_12_rows():
    rows, cols = invoice(slip=4)
    rows, cols = [[row[0], row[3], row[1], row[2]] for row in rows], ["Invoice", "Line total", "Qty", "Unit price"]
    assert "Line total" in medium_up(asked(cols, rows))[4]


def test_a_line_total_off_by_its_own_rows_shipping_is_never_a_medium_on_19_rows():
    rows, cols = shipped(19)
    assert medium_up(asked(cols, rows)) == {}


def test_a_line_total_off_by_its_own_rows_shipping_is_never_a_medium_on_the_last_column_the_loop_reads():
    rows, cols = shipped()
    r = np.random.default_rng(4)
    rows = [[round(float(r.uniform(1, 500)), 2) for _ in range(8)] + [row[4], row[1], row[2], row[3]] for row in rows]
    cols = [f"F{k}" for k in range(8)] + ["Shipping", "Qty", "Unit price", "Line total"]
    assert medium_up(asked(cols, rows)) == {}


def priced_from_unrounded(n, big=None):
    qty = [3, 7, 12, 5, 9, 4, 11, 6, 8, 2, 10, 13, 6, 9][:n]
    true = [3.3333, 1.6667, 2.4449, 7.1234, 0.8876, 5.5556, 4.1215, 9.9987, 2.2222, 6.6667, 3.1416, 1.2347, 4.4444, 2.7183][:n]
    if big:
        qty[4] = big
    return [[f"Item {i}", q, round(p, 2), round(q * p, 2)] for i, (q, p) in enumerate(zip(qty, true))], ["Item", "Qty", "Price", "Total"]


def test_a_total_worked_out_from_an_unrounded_price_still_has_its_x10_slip_flagged_on_12_rows():
    rows, cols = priced_from_unrounded(12)
    rows[5][3] = round(rows[5][3] * 10, 2)
    assert "Total" in medium_up(asked(cols, rows))[5]


def test_an_honest_big_quantity_under_totals_from_an_unrounded_price_adds_up_on_14_rows():
    rows, cols = priced_from_unrounded(14, big=400)
    out = asked(cols, rows)
    assert out[4]["severity"] == "Low" and "adds up" in out[4]["reason"]
    assert medium_up(out) == {}


def test_a_slip_beside_an_honest_big_quantity_is_flagged_on_14_rows_of_totals_from_an_unrounded_price():
    rows, cols = priced_from_unrounded(14, big=400)
    rows[9][3] = 133.0
    assert "Total" in medium_up(asked(cols, rows))[9]


def test_a_total_that_is_quantity_times_price_times_one_minus_a_discount_has_its_slip_flagged_on_12_rows():
    qty = [3, 7, 12, 5, 9, 4, 11, 6, 8, 2, 10, 13]
    price = [4.0, 2.5, 3.0, 8.0, 1.5, 6.0, 5.0, 10.0, 2.0, 7.0, 3.5, 1.0]
    disc = [0.1, 0.0, 0.2, 0.05, 0.1, 0.0, 0.15, 0.25, 0.1, 0.0, 0.2, 0.05]
    rows = [[f"Item {i}", q, p, d, round(q * p * (1 - d), 2)] for i, (q, p, d) in enumerate(zip(qty, price, disc))]
    rows[6][4] = 64.75
    assert "Qty × Price × (1 - Discount) = 46.75" in medium_up(asked(["Item", "Qty", "Price", "Discount", "Total"], rows))[6]


def test_a_total_that_misses_the_cent_on_two_rows_is_judged_by_pairs_so_an_x10_slip_beside_one_is_flagged_on_12_rows():
    rows, cols = priced_from_unrounded(12)
    for r in rows:
        r[3] = round(r[1] * r[2], 2)
    rows[2][3] = round(rows[2][3] + 0.06, 2)
    rows[5][3] = round(rows[5][3] * 10, 2)
    assert "Total" in medium_up(asked(cols, rows))[5]
