"""AH-343: a trial balance's period is never read as debit times credit. On a one-sided row (debit 0.00, credit 59,177.61)
the rounding room of a product is half a cent times the other side, about 296, so any small total sat "within rounding" of
0 x 59,177.61: period 1-12 held as debit_total x credit_total on the 577 one-sided rows of 602 and the 25 two-sided ones
were each "period 4 does not add up" (AH-326 sweep, a real trial balance). Synthetic sheets only."""
import random

from anomaly_hunter.server import create_app

APP = create_app().test_client()
TRIAL = ["company_code", "fiscal_year", "period", "gl_account", "debit_total", "credit_total", "balance"]


def trial(seed=4):
    rnd, rows = random.Random(seed), []
    for period in range(1, 13):
        for k in range(50):
            v = round(rnd.uniform(1000, 200000), 2)
            d, c = (v, 0.0) if k % 2 else (0.0, v)
            if k in (7, 30):  # a few accounts move both ways in a month
                d, c = round(rnd.uniform(1000, 200000), 2), round(rnd.uniform(1000, 200000), 2)
            rows.append(["C001", 2025, period, str(100000 + k), d, c, round(d - c, 2)])
    return rows


def scan(columns, rows):
    r = APP.post("/scan", json={"columns": columns, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def test_a_trial_balances_period_is_never_read_as_debit_times_credit():
    out = scan(TRIAL, trial())
    said = [(i, r["reason"]) for i, r in enumerate(out) if " × " in (r["reason"] or "")]
    assert said == [], said[:3]


def test_a_product_with_many_rows_of_0_units_still_catches_its_slip():
    rnd, rows = random.Random(9), []
    for i in range(300):
        units = 0 if i % 3 == 0 else rnd.randrange(1, 40)
        price = round(rnd.uniform(5, 900), 2)
        rows.append([f"SKU-{i}", units, price, round(units * price, 2)])
    rows[100][3] = round(rows[100][3] + 50, 2)  # row 100 sells units, its revenue is 50 off
    out = scan(["SKU", "Units", "Price", "Revenue"], rows)
    assert "Revenue" in out[100]["reason"] and "Units × Price" in out[100]["reason"], out[100]


def test_penny_parts_whose_rounding_is_a_third_of_the_total_still_hold_their_rule_and_catch_a_slip():
    # screws at 1.0-1.49 cents written to the cent (0.01): 30 of them cost 0.30-0.45, said as 0.01 x 30 = 0.30. Rounding is
    # up to a third of the total there and still only part of it, so the rule holds and a real slip is found
    rnd, rows = random.Random(11), []
    for i in range(300):
        units, price = rnd.randrange(10, 40), rnd.uniform(0.010, 0.0149) if i % 2 else rnd.uniform(0.5, 9)
        rows.append([f"PART-{i}", units, round(price, 2), round(units * price, 2)])
    rows[101][3] = round(rows[101][3] + 5, 2)
    out = scan(["Part", "Units", "Price", "Cost"], rows)
    assert "Units × Price" in out[101]["reason"], out[101]
    assert [i for i, r in enumerate(out) if " × " in (r["reason"] or "")] == [101]


def test_a_period_that_is_a_plain_number_is_never_read_as_debit_times_credit_on_one_sided_rows():
    out = scan(["company_code", "fiscal_year", "batch", "gl_account", "debit_total", "credit_total", "balance"], trial())
    said = [(i, r["reason"]) for i, r in enumerate(out) if " × " in (r["reason"] or "")]
    assert said == [], said[:3]
