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


def simple_interest(n=12, slip=None):
    r = np.random.default_rng(11)
    rows = []
    for i in range(n):
        principal, rate, years = int(r.integers(10, 90)) * 100, round(float(r.uniform(0.03, 0.09)), 3), int(r.integers(1, 11))
        rows.append([f"LOAN-{i}", principal, rate, years, round(principal * rate * years, 2)])
    if slip is not None:
        rows[slip][4] = round(rows[slip][4] * 1.1, 2)
    return rows, ["Loan", "Principal", "Rate", "Time", "Interest"]


def sales_tax(n=12, slip=None, flat=False):
    r = np.random.default_rng(12)
    rows = []
    for i in range(n):
        price, rate = round(float(r.uniform(20, 400)), 2), 0.0825 if flat else round(float(r.uniform(0.04, 0.10)), 3)
        rows.append([f"SO-{i}", price, rate, round(price * (1 + rate), 2)])
    if slip is not None:
        rows[slip][3] = round(rows[slip][3] + 12, 2)
    return rows, ["Order", "Price", "Rate", "Total"]


def discounted(n=12, slip=None):
    r = np.random.default_rng(13)
    rows = []
    for i in range(n):
        amount, off = round(float(r.uniform(50, 900)), 2), round(float(r.uniform(0.05, 0.30)), 2)
        rows.append([f"PO-{i}", amount, off, round(amount * (1 - off), 2)])
    if slip is not None:
        rows[slip][3] = round(rows[slip][3] + 25, 2)
    return rows, ["Order", "Amount", "Discount", "Net"]


def markup(n=12, slip=None):
    r = np.random.default_rng(14)
    rows = []
    for i in range(n):
        cost, pct = round(float(r.uniform(5, 80)), 2), round(float(r.uniform(0.2, 0.6)), 2)
        rows.append([f"SKU-{i}", cost, pct, round(cost * (1 + pct), 2)])
    if slip is not None:
        rows[slip][3] = round(rows[slip][3] * 0.9, 2)
    return rows, ["Item", "Cost", "Markup", "Price"]


def test_an_interest_that_is_not_principal_times_rate_times_time_is_flagged_on_12_rows():
    rows, cols = simple_interest(slip=6)
    assert "Interest" in medium_up(asked(cols, rows))[6]


def test_a_total_that_is_not_the_price_with_its_rate_added_is_flagged_on_12_rows():
    rows, cols = sales_tax(slip=3)
    assert "Total" in medium_up(asked(cols, rows))[3]


def test_a_total_that_is_not_the_price_with_one_flat_rate_added_is_flagged_on_12_rows():
    rows, cols = sales_tax(slip=3, flat=True)
    assert "Total" in medium_up(asked(cols, rows))[3]


def test_a_net_that_is_not_the_amount_less_its_discount_is_flagged_on_12_rows():
    rows, cols = discounted(slip=8)
    assert "Net" in medium_up(asked(cols, rows))[8]


def test_a_price_that_is_not_the_cost_with_its_markup_added_is_flagged_on_12_rows():
    rows, cols = markup(slip=5)
    assert "Price" in medium_up(asked(cols, rows))[5]


def test_clean_12_row_rate_sheets_flag_nothing():
    for sheet in (simple_interest, sales_tax, discounted, markup):
        rows, cols = sheet()
        assert medium_up(asked(cols, rows)) == {}, sheet.__name__


def test_a_rate_slip_asks_a_question_and_never_offers_a_likely_fix():
    rows, cols = sales_tax(slip=3)
    assert "Total" in medium_up(asked(cols, rows))[3]
    assert "likely" not in asked(cols, rows)[3]["reason"]


def padded_interest(live, slip=3, n=12):
    rows, cols = simple_interest(n=live)
    rows[slip][4] = round(rows[slip][4] * 1.1, 2)
    rows += [[f"PAD-{k}", 0, 0.0, 0, 0.0] for k in range(n - live)]
    return rows, cols


def test_a_rate_slip_is_flagged_where_the_rule_holds_on_exactly_8_other_rows():
    rows, cols = padded_interest(9)
    assert "Interest" in medium_up(asked(cols, rows))[3]


def test_no_rate_rule_is_believed_where_it_holds_on_only_7_other_rows():
    rows, cols = padded_interest(8)
    assert medium_up(asked(cols, rows)) == {}


def taxed_with(rates, slip_row, extra=0.0, prices=None):
    r = np.random.default_rng(21)
    rows = []
    for i, rate in enumerate(rates):
        price = round(float(r.uniform(20, 400)), 2)
        rows.append([f"SO-{i}", price, rate, round(price * (1 + rate), 2)])
    rows[slip_row][3] = round(rows[slip_row][3] + extra, 2)
    return rows, ["Order", "Price", "Rate", "Total"]


def test_a_rate_that_is_paid_on_3_rows_makes_a_rule_and_on_2_rows_it_does_not():
    three = [0.0] * 9 + [0.05, 0.08, 0.1]
    rows, cols = taxed_with(three, 9, 12)
    assert "Total" in medium_up(asked(cols, rows))[9]
    two = [0.0] * 10 + [0.05, 0.08]
    rows, cols = taxed_with(two, 10, 12)
    assert medium_up(asked(cols, rows)) == {}


def test_two_wrong_results_on_12_rows_are_no_rate_rule_to_judge_by():
    rows, cols = sales_tax()
    rows[2][3], rows[9][3] = round(rows[2][3] + 12, 2), round(rows[9][3] + 15, 2)
    assert medium_up(asked(cols, rows)) == {}


def test_a_total_that_is_5_cents_off_the_rate_rule_is_a_slip():
    rows, cols = sales_tax()
    rows[4][3] = round(rows[4][3] + 0.05, 2)
    assert "Total" in medium_up(asked(cols, rows))[4]


def test_a_rate_over_1_is_no_rate_and_a_negative_one_is_none_either():
    for lo, hi in ((2.0, 5.0), (-0.3, 0.3)):
        r = np.random.default_rng(31)
        rows = []
        for i in range(12):
            price, change = round(float(r.uniform(20, 400)), 2), round(float(r.uniform(lo, hi)), 2)
            rows.append([f"SO-{i}", price, change, round(price * (1 + change), 2)])
        rows[5][3] = round(rows[5][3] + 12, 2)
        assert medium_up(asked(["Order", "Price", "Change", "Total"], rows)) == {}


def test_a_rate_of_three_different_values_is_a_rate_and_one_of_two_is_not():
    for levels, flagged in (((0.05, 0.08, 0.1), True), ((0.05, 0.08), False)):
        rates = [levels[i % len(levels)] for i in range(12)]
        rows, cols = taxed_with(rates, 5, 12)
        assert ("Total" in medium_up(asked(cols, rows)).get(5, "")) == flagged


def test_a_rate_that_is_0_on_every_row_is_no_rule():
    rows, cols = taxed_with([0.0] * 12, 5, 12)
    assert medium_up(asked(cols, rows)) == {}


def interest_with_flat(flat_cols, slip=5):
    r = np.random.default_rng(41)
    rows = []
    for i in range(12):
        principal = int(r.integers(10, 90)) * 100
        rate = 0.06 if "rate" in flat_cols else round(float(r.uniform(0.03, 0.09)), 3)
        years = 2 if "time" in flat_cols else int(r.integers(1, 11))
        rows.append([f"LOAN-{i}", principal, rate, years, round(principal * rate * years, 2)])
    rows[slip][4] = round(rows[slip][4] * 1.1, 2)
    return rows, ["Loan", "Principal", "Rate", "Time", "Interest"]


def test_an_interest_with_one_flat_factor_is_a_rule_and_with_two_it_is_not():
    rows, cols = interest_with_flat({"time"})
    assert "Interest" in medium_up(asked(cols, rows))[5]
    rows, cols = interest_with_flat({"rate", "time"})
    assert "Principal × Rate × Time" not in " ".join(medium_up(asked(cols, rows)).values())
