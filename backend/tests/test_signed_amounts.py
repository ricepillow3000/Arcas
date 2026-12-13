"""AH-373: one Amount column that holds both directions. A ledger's refunds and withdrawals are negative Amounts the
running Balance carries, so each is part of the ledger, never "weird limit is 0". Synthetic sheets only."""
import random

from anomaly_hunter.server import create_app

APP = create_app().test_client()


def ledger(n=40, minus=(11, 27), units=None):
    rnd, rows, balance = random.Random(373), [], 500.0
    for k in range(n):
        amount = -round(rnd.uniform(900, 4000), 2) if k in minus else round(rnd.uniform(20, 900), 2)
        balance = round(balance + amount, 2)
        rows.append([f"2026-01-{k + 1:02d}" if k < 28 else f"2026-02-{k - 27:02d}", amount, balance] + ([units(k)] if units else []))
    return rows


def scan(rows, columns):
    r = APP.post("/scan", json={"columns": columns, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def loud(out):
    return {i: r["reason"] for i, r in enumerate(out) if r["severity"] in ("Medium", "High", "Critical")}


def test_a_negative_amount_the_running_balance_carries_is_no_weird_limit_alarm():
    assert loud(scan(ledger(), ["Date", "Amount", "Balance"])) == {}


def test_a_negative_amount_whose_row_does_not_carry_into_the_balance_is_still_flagged():
    rows = ledger()
    rows[11][2] = round(rows[11][2] + 777, 2)
    out = scan(rows, ["Date", "Amount", "Balance"])
    assert 11 in loud(out) and "Amount weird limit is" in out[11]["reason"]


def test_a_lone_negative_in_a_positive_units_column_beside_such_a_ledger_is_still_flagged():
    rows = ledger(units=lambda k: -6 if k == 19 else 5 + k % 9)
    assert 19 in loud(scan(rows, ["Date", "Amount", "Balance", "Units"]))


def amounts(n=160, minus=(7, 19, 33, 48, 61, 77, 95), odd=None):
    rnd = random.Random(374)
    return [[f"r{k}", odd[1] if odd and k == odd[0] else -round(rnd.uniform(900, 4000), 2) if k in minus else round(rnd.uniform(20, 900), 2)] for k in range(n)]


def test_five_or_more_negatives_in_a_money_column_are_its_own_steady_minority_with_no_balance_beside_it():
    assert loud(scan(amounts(), ["Ref", "Amount"])) == {}


def test_four_negatives_in_a_positive_column_with_nothing_carrying_them_are_still_flagged():
    out = loud(scan(amounts(minus=(7, 33, 61, 95)), ["Ref", "Amount"]))
    assert {7, 33, 61, 95} <= set(out)


def test_a_negative_far_beyond_the_steady_negatives_is_still_flagged():
    out = loud(scan(amounts(odd=(50, -400000)), ["Ref", "Amount"]))
    assert 50 in out and not {7, 19, 33, 48, 61, 77, 95} & set(out)


def test_steady_negatives_of_two_sizes_are_each_inside_the_limits():
    rows = amounts(minus=())
    for k, v in zip((7, 19, 33, 48, 61, 77, 95), (-980, -1000, -1200, -1100, -3390.12, -4863.48, -6635.55)):
        rows[k][1] = v
    assert loud(scan(rows, ["Ref", "Amount"])) == {}


def test_seven_negatives_under_a_count_header_are_still_flagged():
    out = loud(scan(amounts(), ["Ref", "Units sold"]))
    assert len({7, 19, 33, 48, 61, 77, 95} & set(out)) >= 2


def wide(n=300, odd=None):
    rnd = random.Random(375)
    rows = []
    for k in range(n):
        v = round(10 ** rnd.uniform(3, 9), 2)
        rows.append([f"r{k}", -v if k % 5 == 0 else v])
    if odd:
        rows[odd[0]][1] = odd[1]
    return rows


def test_a_value_far_past_every_other_in_a_wide_column_with_a_fifth_negative_is_still_flagged():
    base = wide()
    big = max(abs(r[1]) for r in base)
    out = loud(scan(wide(odd=(151, -50 * big)), ["Ref", "Amount"]))
    assert 151 in out


def test_five_stray_negatives_in_a_big_column_are_no_steady_minority_so_a_deep_one_still_votes():
    rows = [[f"M{k}", round(40 + 15 * ((k * 7919) % 101 - 50) / 50, 1)] for k in range(2000)]
    for k, v in zip((100, 400, 700, 1000, 1300, 1600, 1800), (-3.1, -2.4, -0.8, -62.6, -4.4, -6496, -1.2)):
        rows[k][1] = v
    out = loud(scan(rows, ["Ref", "Amount"]))
    assert 1600 in out


def test_a_balance_that_repeats_a_few_values_is_no_running_balance_to_confirm_a_neighbour():
    rows = [[f"r{k}", k % 2, 0 if k else None] for k in range(40)]
    rows[12][2] = -1
    out = scan(rows, ["Ref", "Flag", "Step"])
    assert "the row adds up" not in out[12]["reason"]
