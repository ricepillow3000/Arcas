"""AH-292 batch 2: forum sheets Arcas got wrong (made-up, small): honest values flagged Medium (an aging bucket, a currency's
rate, a first month) and mistakes missed (a payment number used twice, a balance that does not carry, a mileage
claim). Every limit of a guard is tested both ways."""
import csv
import io

import numpy as np

from anomaly_hunter.agents.scan_agent import scan


def sheet(text):
    def cell(t):
        t = t.strip()
        try:
            return float(t) if t and t.replace(".", "", 1).replace("-", "", 1).isdigit() else (t or None)
        except ValueError:
            return t
    rows = list(csv.reader(io.StringIO(text.strip())))
    return rows[0], [[cell(v) for v in r] for r in rows[1:]]


def medium_plus(out):
    return {i: o["reason"] for i, o in enumerate(out) if o["severity"] in ("Medium", "High")}


AGING = """Invoice,Customer,Balance,Current,1-30,31-60,61-90,Over90
INV-101,Maple Tools,1200,1200,0,0,0,0
INV-102,Bluebird Supply,450,0,450,0,0,0
INV-103,Kestrel Ltd,800,0,0,800,0,0
INV-104,Harbor Foods,320,0,0,0,320,0
INV-105,Maple Tools,95,95,0,0,0,0
INV-106,Cedar Works,2100,0,0,0,0,2100
INV-107,Pine Street Print,500,0,0,300,0,0
INV-108,Bluebird Supply,670,670,0,0,0,0
INV-109,Kestrel Ltd,240,0,240,0,0,0
INV-110,Harbor Foods,410,0,0,0,410,0
INV-111,Cedar Works,130,130,0,0,0,0
INV-112,Maple Tools,760,0,760,0,0,0"""

RATES = """Invoice,Amount,From,To,Units per GBP (From),Units per GBP (To),Converted amount
INV-101,100,USD,JPY,1.25,190,0.66
INV-102,250,EUR,USD,1.15,1.25,271.74
INV-103,480,ZAR,NZD,23.5,2.05,41.87
INV-104,75,CAD,EUR,1.70,1.15,50.74
INV-105,1200,JPY,ZAR,190,23.5,148.42
INV-106,64,NZD,CAD,2.05,1.70,53.07
INV-107,900,USD,ZAR,1.25,23.5,16920.00
INV-108,310,EUR,JPY,1.15,190,51217.39
INV-109,52,CAD,USD,1.70,1.25,38.24
INV-110,2750,ZAR,EUR,23.5,1.15,134.57
INV-111,18,NZD,USD,2.05,1.25,10.98
INV-112,600,JPY,CAD,190,1.70,5.37
INV-113,433,EUR,NZD,1.15,2.05,771.87
INV-114,89,USD,CAD,1.25,1.70,121.04"""

def test_an_aging_bucket_with_two_honest_amounts_is_not_judged_by_its_zeros():
    out = scan(*sheet(AGING), fair=False)[1]
    assert 2 not in medium_plus(out), out[2]


def test_a_rate_that_always_comes_with_the_same_code_is_not_an_outlier():
    out = scan(*sheet(RATES), fair=False)[1]
    assert not [i for i, r in medium_plus(out).items() if "Units per GBP" in r and i in (0, 4, 7, 11)], medium_plus(out)


MILES = """Date,Trip,Miles,Rate,Amount
2026-01-05,Office run,12,0.5,6
2026-01-08,Client visit,46,0.5,23
2026-01-12,Bank,4,0.5,2
2026-01-15,Supplier,31,0.5,15.5
2026-01-19,Client visit,58,0.5,29
2026-01-23,Post office,3,0.5,1.5
2026-01-27,Site visit,64,0.5,36
2026-02-02,Client visit,22,0.5,11
2026-02-06,Office run,9,0.5,4.5
2026-02-10,Training,40,0.5,20
2026-02-14,Supplier,17,0.5,8.5
2026-02-18,Client visit,33,0.5,16.5
2026-02-21,Bank,5,0.5,2.5
2026-02-25,Site visit,27,0.5,13.5"""


def test_an_amount_that_is_miles_times_a_flat_rate_is_wrong_on_the_row_that_breaks_it():
    out = scan(*sheet(MILES), fair=False)[1]
    assert out[6]["severity"] == "Medium" and "Amount 36 does not add up: Miles × Rate = 32" in out[6]["reason"], out[6]


# -- J: a column of zeros with a few honest amounts ---------------------------------------------------------------------
def aging(changes):
    rows = [line.split(",") for line in AGING.split("\n")]
    for at, row in changes.items():
        rows[at] = row
    return "\n".join(",".join(r) for r in rows)


def test_three_amounts_in_a_bucket_of_zeros_still_name_the_one_typed_a_hundred_times_too_big():
    out = scan(*sheet(aging({3: ["INV-103", "Kestrel Ltd", "800", "0", "0", "800", "0", "0"],
                             11: ["INV-111", "Cedar Works", "80000", "0", "0", "80000", "0", "0"]})), fair=False)[1]
    assert "31-60 weird limit is" in medium_plus(out)[10] and "this is 80000" in medium_plus(out)[10]


def test_one_lone_amount_in_a_column_of_zeros_is_still_past_its_limit():
    rows = [[f"R{i}", 0.0] for i in range(12)]
    rows[5][1] = 90000.0
    out = scan(["Ref", "Bonus"], rows, fair=False)[1]
    assert "Bonus weird limit is" in medium_plus(out)[5]


def test_a_column_with_fewer_zeros_than_amounts_is_judged_on_all_its_values_not_on_the_amounts_alone():
    rows = [[f"R{i}", v] for i, v in enumerate([0.0] * 3 + [10.0, 12.0, 15.0, 20.0, 30.0, 60.0, 90.0])]
    assert scan(["Ref", "Fee"], rows, fair=False)[1][9]["severity"] == "Noted"


# -- L: a figure that always comes with the same code ---------------------------------------------------------------------
RATE = {"USD": 1.25, "EUR": 1.15, "CAD": 1.70, "NZD": 2.05, "AUD": 1.90, "CHF": 1.12}


def rates(at=(4, 17), slip=None):
    """30 invoices in six currencies at their own rates, JPY (190 per pound) on the rows `at`, and `slip` {row: (code, rate)}."""
    codes, rows = list(RATE), []
    for i in range(30):
        code, rate = ("JPY", 190.0) if i in at else (codes[i % 6], RATE[codes[i % 6]])
        rows.append([f"INV-{100 + i}", code, rate, float(100 + i * 7)])
    for i, (code, rate) in (slip or {}).items():
        rows[i][1:3] = [code, rate]
    return ["Invoice", "Code", "Units per GBP", "Amount"], rows


def test_a_rate_written_twice_for_one_currency_and_for_no_other_is_that_currencys_rate():
    assert medium_plus(scan(*rates(), fair=False)[1]) == {}


def test_a_rate_written_once_for_its_currency_is_still_past_its_limit():
    assert 4 in medium_plus(scan(*rates(at=(4,)), fair=False)[1])


def test_a_rate_typed_ten_times_too_big_on_one_of_a_currencys_two_rows_is_still_flagged():
    flagged = medium_plus(scan(*rates(slip={17: ("JPY", 1900.0)}), fair=False)[1])
    assert 17 in flagged and "this is 1900" in flagged[17]


def test_the_same_figure_under_a_second_currency_is_no_lookup():
    flagged = medium_plus(scan(*rates(slip={10: ("CAD", 190.0)}), fair=False)[1])
    assert {4, 10, 17} <= set(flagged)


def test_a_code_with_a_third_row_that_has_no_rate_is_not_every_row_of_that_code_carrying_it():
    rows = rates()[1]
    rows[9][1:3] = ["JPY", None]
    assert {4, 17} <= set(medium_plus(scan(rates()[0], rows, fair=False)[1]))


def test_two_labels_in_a_flag_column_are_no_codes_for_a_figure():
    rows = [[f"R{i}", "Yes" if i in (3, 9) else "No", 900.0 if i in (3, 9) else 4.0] for i in range(30)]
    assert {3, 9} <= set(medium_plus(scan(["Ref", "Paid", "Amount"], rows, fair=False)[1]))


# -- K: Amount = Miles x a rate that is the same on every row ----------------------------------------------------------
def miles(rows=14, off=(6,), rate=0.5):
    """The mileage sheet cut to `rows` rows, the Amount of each row in `off` 4 over, written at `rate`."""
    out = [line.split(",") for line in MILES.split("\n")]
    for r in out[1:]:
        r[3] = str(rate)
        r[4] = f"{float(r[2]) * rate:g}"
    for i in off:
        out[i + 1][4] = f"{float(out[i + 1][4]) + 4:g}"
    return "\n".join(",".join(r) for r in out[:rows + 1])


def test_a_mileage_sheet_that_adds_up_on_every_row_has_nothing_flagged():
    assert medium_plus(scan(*sheet(miles(off=())), fair=False)[1]) == {}


def test_ten_rows_that_hold_are_enough_to_read_a_flat_rate_and_nine_are_not():
    assert list(medium_plus(scan(*sheet(miles(rows=11)), fair=False)[1])) == [6]
    assert medium_plus(scan(*sheet(miles(rows=10)), fair=False)[1]) == {}


def test_two_amounts_that_break_a_flat_rate_are_no_rule_to_break():
    assert medium_plus(scan(*sheet(miles(off=(3, 8))), fair=False)[1]) == {}


def test_a_rate_of_one_is_no_rule():
    assert medium_plus(scan(*sheet(miles(rate=1)), fair=False)[1]) == {}


def test_a_flat_rate_never_says_a_slip_the_sheets_other_rule_already_says():
    # VAT = Net x 20% and Gross = Net + VAT break on the same row: said once, on a small sheet and on a longer one
    for n in (12, 40):
        net = [round(9.99 + i * 1.37, 2) for i in range(n)]
        rows = [[f"Item {i}", round(x + round(x * 0.2, 2), 2), 0.2, x, round(x * 0.2, 2)] for i, x in enumerate(net)]
        rows[5][3] += 1.0
        out = scan(["Item", "Gross", "VAT rate", "Net", "VAT"], rows, fair=False)[1]
        assert out[5]["reason"].count("does not add up") == 1, (n, out[5]["reason"])


def test_a_flat_rate_never_says_a_gross_or_vat_slip_a_second_time_on_a_small_or_a_longer_sheet():
    for n in (12, 40):
        for col, slip in ((1, 3.0), (4, 1.0)):
            net = [round(9.99 + i * 1.37, 2) for i in range(n)]
            rows = [[f"Item {i}", round(x + round(x * 0.2, 2), 2), 0.2, x, round(x * 0.2, 2)] for i, x in enumerate(net)]
            rows[5][col] += slip
            out = scan(["Item", "Gross", "VAT rate", "Net", "VAT"], rows, fair=False)[1]
            assert out[5]["reason"].count("does not add up") == 1, (n, col, out[5]["reason"])


def test_on_a_small_sheet_a_sum_slip_is_said_once_by_the_small_sheet_rule_not_again_by_the_pair_rule():
    rows = [[f"Item {i}", 0, round(50 + i * 7.3, 2), round(3 + i * 1.1, 2)] for i in range(12)]
    for r in rows:
        r[1] = round(r[2] + r[3], 2)
    rows[3][3] += 1.0
    out = scan(["Item", "Gross", "Net", "VAT"], rows, fair=False)[1]
    assert out[3]["reason"].count("does not add up") == 1, out[3]["reason"]


# -- G: a payment number used twice -------------------------------------------------------------------------------------
PAYMENTS = ["Invoice", "Customer", "Invoice Total", "Payment Ref", "Amount Paid", "Balance After"]


def payments(n=10, twice=((7, 8),), differ=("Balance After",), copy_invoice=True):
    """n invoices each paid once; the payment on row `twice`[1] repeats `twice`[0]'s reference (and invoice) and differs in `differ`."""
    rows = [[f"INV-{200 + i}", f"Customer {i % 4}", 100.0 + 10 * i, f"PAY-{600 + i}", 50.0 + 5 * i, 50.0 + 5 * i] for i in range(n)]
    for a, b in twice:
        rows[b][3] = rows[a][3]
        if copy_invoice:
            rows[b][:3] = rows[a][:3]
            rows[b][4:] = rows[a][4:]
        for name in differ:
            rows[b][PAYMENTS.index(name)] += 1.0
        if not differ:
            rows[b] = list(rows[a])
    return PAYMENTS, rows


def test_a_payment_number_used_twice_on_rows_that_differ_in_one_cell_is_one_entry_typed_twice():
    out = scan(*payments(), fair=False)[1]
    assert "Invoice INV-207 and Payment Ref PAY-607 are on row 9 too, which differs from this row only in Balance After" in medium_plus(out)[8]


def test_eight_codes_are_enough_to_know_a_column_is_one_each_and_seven_are_not():
    assert 7 in medium_plus(scan(*payments(n=8, twice=((6, 7),)), fair=False)[1])
    assert medium_plus(scan(*payments(n=7, twice=((5, 6),)), fair=False)[1]) == {}


def test_a_payment_number_on_two_rows_that_differ_in_two_cells_is_no_double_entry():
    out = scan(*payments(differ=("Balance After", "Amount Paid"), copy_invoice=True), fair=False)[1]
    assert not any("typed twice" in o["reason"] for o in out)


def test_a_number_that_comes_back_on_an_invoice_that_is_not_the_same_row_is_left_alone():
    out = scan(*payments(copy_invoice=False, differ=("Balance After",)), fair=False)[1]
    assert not any("typed twice" in o["reason"] for o in out)


def test_a_whole_copy_is_a_duplicate_and_not_said_a_second_time():
    out = scan(*payments(differ=()), fair=False)[1]
    assert "Duplicate of row 9" in out[8]["reason"] and "typed twice" not in out[8]["reason"]


def test_codes_that_are_written_twice_or_three_times_are_a_column_of_repeats_not_one_slip():
    assert not any("typed twice" in o["reason"] for o in scan(*payments(twice=((2, 3), (7, 8))), fair=False)[1])
    assert not any("typed twice" in o["reason"] for o in scan(*payments(twice=((2, 8), (2, 3))), fair=False)[1])


# -- H and I: a balance that carries from the row above -------------------------------------------------------------------
STOCK = """Month,Opening Stock,Purchases,Cost of Sales,Closing Stock
Jan,1000,500,300,1200
Feb,1200,400,350,1250
Mar,1250,600,450,1400
Apr,1400,300,280,1420
May,1400,500,400,1500
Jun,1500,450,420,1530
Jul,1530,380,360,1550
Aug,1550,420,400,1570
Sep,1570,300,330,1540
Oct,1540,450,420,1570
Nov,1570,380,390,1560
Dec,1560,500,470,1590"""

ONHAND = """Date,Item,Received,Sold,On Hand
2026-04-01,Bolt A,50,0,50
2026-04-02,Bolt A,0,10,40
2026-04-04,Bolt A,0,15,-25
2026-04-06,Bolt A,20,0,45
2026-04-08,Bolt A,0,12,33
2026-04-09,Bolt A,0,5,28
2026-04-11,Bolt A,0,9,19
2026-04-13,Bolt A,30,0,49
2026-04-15,Bolt A,0,7,42
2026-04-16,Bolt A,0,22,20
2026-04-18,Bolt A,0,4,16
2026-04-20,Bolt A,0,16,0
2026-04-22,Bolt A,25,0,25
2026-04-24,Bolt A,0,6,19"""


def stock(n=12, break_at=()):
    """An honest stock sheet: each month opens where the last closed. A month in `break_at` opens 20 over."""
    buy, sell = [500, 400, 600, 300, 500, 450, 380, 420, 300, 450, 380, 500], [300, 350, 450, 280, 400, 420, 360, 400, 330, 420, 390, 470]
    rows, closed = [], 1000.0
    for i in range(n):
        opened = closed + (20 if i in break_at else 0)
        closed = opened + buy[i] - sell[i]
        rows.append([f"M{i + 1:02d}", opened, float(buy[i]), float(sell[i]), closed])
    return ["Month", "Opening Stock", "Purchases", "Cost of Sales", "Closing Stock"], rows


def on_hand(n=14, sold_off=()):
    """Bolts: received and sold by day, On Hand the running balance. A day in `sold_off` sold 7 more than the row says."""
    rec, sold = [50, 0, 0, 20, 0, 0, 0, 30, 0, 0, 0, 0, 25, 0], [0, 10, 15, 0, 12, 5, 9, 0, 7, 22, 4, 16, 0, 6]
    rows, held = [], 0.0
    for i in range(n):
        held += rec[i % 14] - sold[i % 14] - (7 if i in sold_off else 0)
        rows.append([f"2026-04-{i + 1:02d}", "Bolt A", float(rec[i % 14]), float(sold[i % 14]), held])
    return ["Date", "Item", "Received", "Sold", "On Hand"], rows


def reasons(out, word="does not follow the row above"):
    return {i: o["reason"] for i, o in enumerate(out) if word in o["reason"]}


def test_an_opening_that_is_not_the_closing_above_it_is_the_slip_and_the_first_month_is_not():
    out = scan(*sheet(STOCK), fair=False)[1]
    assert "Opening Stock 1400 does not follow the row above (the Closing Stock of the row above, 1420)" in medium_plus(out)[4]
    assert 0 not in medium_plus(out), out[0]


def test_a_stock_that_carries_every_month_has_nothing_flagged_and_its_first_month_is_not_medium():
    out = scan(*stock(), fair=False)[1]
    assert medium_plus(out) == {} and reasons(out) == {}, out[0]


def test_a_balance_with_a_wrong_sign_on_one_day_is_the_slip_and_says_what_the_rows_around_it_agree_on():
    out = scan(*sheet(ONHAND), fair=False)[1]
    assert list(medium_plus(out)) == [2]
    assert "On Hand -25 does not follow the row above: On Hand 40 + Received - Sold = 25, and the row below starts from 25 too" in out[2]["reason"]
    assert not out[2]["likely"] and not out[2]["maybe"] and not out[2]["choices"]


def test_a_running_balance_that_carries_on_every_day_has_nothing_flagged():
    assert reasons(scan(*on_hand(), fair=False)[1]) == {}


def test_a_sold_amount_that_is_off_breaks_one_step_and_names_the_row_not_a_cell_to_change():
    out = scan(*on_hand(sold_off=(2,)), fair=False)[1]
    hit = reasons(out)
    assert list(hit) == [2] and "On Hand 18 does not follow the row above (On Hand 40 + Received - Sold = 25)" in hit[2], hit
    assert out[2]["cells"] == ["Received", "Sold", "On Hand"]


def test_two_steps_that_break_and_a_third_that_does_not_are_a_rule_and_three_are_not():
    assert list(reasons(scan(*on_hand(sold_off=(2, 7)), fair=False)[1])) == [2, 7]
    assert reasons(scan(*on_hand(n=28, sold_off=(2, 7, 11)), fair=False)[1]) == {}
    assert list(reasons(scan(*on_hand(n=28, sold_off=(2, 7)), fair=False)[1])) == [2, 7]


def test_eight_steps_that_hold_are_enough_to_read_a_balance_and_seven_are_not():
    assert list(reasons(scan(*on_hand(n=10, sold_off=(2,)), fair=False)[1])) == [2]
    assert reasons(scan(*on_hand(n=9, sold_off=(2,)), fair=False)[1]) == {}


def test_two_adjacent_steps_that_break_with_no_cell_both_sides_agree_on_say_nothing():
    assert reasons(scan(*on_hand(sold_off=(2, 3)), fair=False)[1]) == {}


def test_a_first_row_of_a_new_item_that_does_not_open_where_the_last_closed_is_a_new_start():
    one, two = on_hand(n=14)[1], on_hand(n=14)[1]
    for r in two:
        r[1], r[4] = "Bolt B", r[4] + 100
    assert reasons(scan(on_hand()[0], one + two, fair=False)[1]) == {}


def test_a_total_that_starts_again_from_zero_each_year_is_a_new_total_not_a_break():
    sales = [120.0, 80.0, 95.0, 70.0, 130.0, 110.0, 90.0, 105.0, 85.0, 140.0, 100.0, 115.0]
    rows, ytd = [], 0.0
    for i in range(24):
        ytd = sales[i % 12] if i % 12 == 0 else ytd + sales[i % 12]
        rows.append([f"{2025 + i // 12}-{i % 12 + 1:02d}", sales[i % 12] + i % 3, ytd + (i % 12) * (i % 3)])
    rows = [[r[0], s, 0.0] for r, s in zip(rows, [x[1] for x in rows])]
    ytd = 0.0
    for i, r in enumerate(rows):
        ytd = r[1] if i % 12 == 0 else ytd + r[1]
        r[2] = ytd
    assert reasons(scan(["Month", "Sales", "YTD"], rows, fair=False)[1]) == {}


def test_two_columns_that_sit_still_for_most_rows_are_no_carry_rule():
    rows = [[f"M{i}", 100.0, 100.0] for i in range(13)]
    rows[4][1], rows[9][1] = 140.0, 160.0
    assert reasons(scan(["Month", "Opening", "Closing"], rows, fair=False)[1]) == {}


def test_a_match_that_holds_inside_each_pair_while_every_step_between_pairs_is_a_new_group_is_chance_not_a_rule():
    # 20 sprints of 2 rows: an Estimate equal to the Points above on 18 of the 20 pairs, and on none of the 19 steps between them
    rng = np.random.default_rng(7)
    rows = [[f"S{i // 2}", float(rng.integers(100, 900)), float(rng.integers(100, 900))] for i in range(40)]
    for i in range(1, 37, 2):
        rows[i][1] = rows[i - 1][2]
    assert reasons(scan(["Sprint", "Estimate", "Points"], rows, fair=False)[1]) == {}


def test_three_labels_are_enough_for_a_code_and_a_third_row_with_another_rate_takes_it_back():
    rate = {"USD": 1.25, "EUR": 1.15, "JPY": 190.0}
    rows = [[f"INV-{100 + i}", code, rate[code], float(100 + i * 7)] for i, code in enumerate(("JPY" if i in (4, 17) else ("USD", "EUR")[i % 2] for i in range(30)))]
    assert medium_plus(scan(["Invoice", "Code", "Units per GBP", "Amount"], rows, fair=False)[1]) == {}
    flagged = medium_plus(scan(*rates(at=(4, 17, 23), slip={23: ("JPY", 19.0)}), fair=False)[1])
    assert {4, 17} <= set(flagged)


def test_a_slip_inside_a_stocks_own_row_is_still_weird_and_the_first_month_is_the_only_one_let_off():
    cols, rows = stock()
    rows[4][1] = 14000.0
    out = scan(cols, rows, fair=False)[1]
    assert "Opening Stock weird limit is" in medium_plus(out)[4] and 0 not in medium_plus(out)


def test_a_month_that_breaks_the_stocks_opening_and_its_closing_is_said_once():
    out = scan(*stock(break_at=(4,)), fair=False)[1]
    assert list(medium_plus(out)) == [4] and out[4]["reason"].count("does not follow the row above") == 1


def test_a_name_or_a_code_with_a_space_that_comes_back_is_no_number_used_twice():
    names = ["Ann", "Bob", "Cy", "Di", "Ed", "Flo", "Gus", "Hal", "Ian", "Jo"]
    rows = [[n, "Sales", 30 + i, 100.0 + i] for i, n in enumerate(names)]
    rows[7] = ["Bob", "Sales", rows[1][2], rows[1][3] + 1]
    assert not any("typed twice" in o["reason"] for o in scan(["Name", "Dept", "Age", "Pay"], rows, fair=False)[1])
    cols, rows = payments()
    for r in rows:
        r[3] = r[3].replace("-", " ")
        r[0] = r[0].replace("-", " ")
    assert not any("typed twice" in o["reason"] for o in scan(cols, rows, fair=False)[1])


# -- fix round 1: what a reviewer's honest sheets showed ----------------------------------------------------------------
def ledger(account, slip=None, kind=False):
    """Two accounts' running balances, each starting from its own opening (an account number, text or not)."""
    rows = []
    for acct, start in ((1010, 500.0), (1020, 9000.0)):
        bal = start
        for k in range(10):
            dr, cr = (100.0 + k * 13, 0.0) if k % 2 else (0.0, 40.0 + k * 7)
            bal = bal + dr - cr
            rows.append([f"2026-01-{k + 1:02d}", account(acct), dr, cr, bal + (30 if slip == (acct, k) else 0)])
    return ["Date", "Account", "Debit", "Credit", "Balance"], rows


def test_a_ledger_whose_accounts_are_numbers_starts_each_account_from_its_own_balance():
    for account in (lambda a: a, lambda a: f"ACC-{a}", lambda a: {1010: "Cash", 1020: "Bank"}[a]):
        assert reasons(scan(*ledger(account), fair=False)[1]) == {}


def test_a_slip_in_a_numbered_ledgers_running_balance_is_still_the_row_that_breaks():
    assert list(reasons(scan(*ledger(lambda a: a, slip=(1020, 4)), fair=False)[1])) == [14]


def test_a_type_column_that_comes_back_to_a_label_is_no_group_and_hides_no_slip():
    cols, rows = on_hand(sold_off=(4,))
    cols = cols[:2] + ["Type"] + cols[2:]
    rows = [r[:2] + ["Receipt" if (i // 2) % 2 == 0 else "Sale"] + r[2:] for i, r in enumerate(rows)]
    assert list(reasons(scan(cols, rows, fair=False)[1])) == [4]


def test_a_customer_with_two_rows_of_one_big_amount_among_other_amounts_is_no_lookup():
    cust = ["Maple", "Birch", "Cedar", "Oak", "Pine", "Elm", "Ash", "Fir"]
    rows = [[f"INV-{100 + i}", "Willow" if i in (5, 21) else cust[i % 8], 25000.0 if i in (5, 21) else float(100 + (i * 37) % 400)] for i in range(30)]
    assert {5, 21} <= set(medium_plus(scan(["Invoice", "Customer", "Amount"], rows, fair=False)[1]))


def test_two_amounts_ten_times_apart_in_a_column_of_zeros_are_not_one_size_and_the_big_one_is_flagged():
    rows = [[f"INV-{100 + i}", 0.0] for i in range(12)]
    rows[3][1], rows[9][1] = 300.0, 80000.0
    assert 9 in medium_plus(scan(["Invoice", "31-60"], rows, fair=False)[1])
    rows[9][1] = 3000.0
    assert medium_plus(scan(["Invoice", "31-60"], rows, fair=False)[1]) == {}


def test_an_employee_on_two_dates_with_the_same_hours_is_no_entry_typed_twice():
    rows = [[f"E-{10 + i}", f"2026-03-{(i % 5) + 1:02d}", 8.0] for i in range(10)]
    rows[7] = ["E-12", "2026-03-09", 8.0]
    assert not any("typed twice" in o["reason"] for o in scan(["Employee ID", "Date", "Hours"], rows, fair=False)[1])


def test_a_label_of_two_rows_that_carries_two_figures_makes_the_column_no_lookup():
    rows = rates()[1]
    rows[1][1:3], rows[7][1:3] = ["ODD", 3.0], ["ODD", 3.1]
    assert {4, 17} <= set(medium_plus(scan(rates()[0], rows, fair=False)[1]))


def test_a_group_of_two_rows_is_a_group():
    cols, rows = ledger(lambda a: a)
    mid = [[f"2026-02-{k + 1:02d}", 1015, 0.0, 10.0, 7000.0 - 10 * k] for k in range(2)]
    assert reasons(scan(cols, rows[:10] + mid + rows[10:], fair=False)[1]) == {}


def test_eleven_wide_amounts_in_a_column_of_zeros_are_judged_on_the_amounts_not_the_zeros():
    rows = [[f"R{i}", v] for i, v in enumerate([0.0] * 11 + [25.0, 38.0, 40.0, 42.0, 42.0, 44.0, 45.0, 121.0, 187.0, 317.0, 1097.0])]
    assert scan(["Ref", "Fee"], rows, fair=False)[2]["Fee"] == (0.0, 90.0, 0.0, 170.0)


def test_a_slip_on_the_first_move_of_a_new_date_is_a_slip_when_two_moves_share_each_date():
    for slip in (3, 4):
        cols, rows = on_hand(n=14, sold_off=(slip,))
        for i, r in enumerate(rows):
            r[0] = f"2026-04-{i // 2 + 1:02d}"
        assert list(reasons(scan(cols, rows, fair=False)[1])) == [slip], slip


def test_a_slip_on_the_first_row_of_a_new_price_block_is_a_slip_when_the_next_block_carries_on():
    cols, rows = on_hand(n=14, sold_off=(5,))
    rows = [r + [5.0 if i < 5 else 6.0 if i < 10 else 7.0] for i, r in enumerate(rows)]
    assert list(reasons(scan(cols + ["Unit Cost"], rows, fair=False)[1])) == [5]


PAID = [487.5, 988.0, 520.0, 497.25, 1040.0, 468.0, 539.5, 507.0, 994.5, 520.0, 490.75, 1043.25]


def year_to_date(fake=None, restart=None, n=12):
    rows, ytd = [], 0.0
    for i in range(n):
        ytd = PAID[i] if i == restart else ytd + PAID[i]
        shown = PAID[i] if i == fake else ytd
        rows.append([f"2026-{i // 2 + 1:02d}-{15 + 14 * (i % 2)}", PAID[i], shown])
    return ["Pay date", "Current", "Year to date"], rows


def test_a_year_to_date_that_equals_its_own_pay_while_the_next_row_carries_on_from_the_real_total_is_the_slip():
    out = scan(*year_to_date(fake=5), fair=False)[1]
    hit = reasons(out)
    assert list(hit) == [5], hit
    assert "Year to date 468 does not follow the row above" in hit[5] and "carries on from 4000.75" in hit[5], hit[5]
    assert not out[5]["likely"] and not out[5]["maybe"] and not out[5]["choices"]


def test_a_year_to_date_that_starts_again_and_the_next_row_builds_on_it_is_a_new_total_not_a_slip():
    assert reasons(scan(*year_to_date(restart=5), fair=False)[1]) == {}


def test_a_fake_restart_needs_a_row_below_to_show_where_the_total_goes_on():
    assert list(reasons(scan(*year_to_date(fake=10), fair=False)[1])) == [10]
    assert reasons(scan(*year_to_date(fake=11), fair=False)[1]) == {}


def bank(opening=1000.0, dead=None):
    rows = [["2026-06-01", "Opening balance", None, None, 1000.0]]
    steps = [(450.0, None), (None, 600.0), (None, 64.2), (310.0, None), (None, 250.0), (None, 99.0), (58.0, None)]
    bal = 1000.0
    for i, (dr, cr) in enumerate(steps):
        bal += (dr or 0) - (cr or 0)
        rows.append([f"2026-06-{i + 2:02d}", f"Entry {i}", dr, cr, round(bal, 2)])
    rows.append(["2026-07-01", "Opening balance (carried from June)", None, None, opening])
    bal = 804.8
    for i, (dr, cr) in enumerate([(275.0, None), (None, 38.9), (180.0, None), (None, 22.5), (None, 14.35)]):
        bal += (dr or 0) - (cr or 0)
        rows.append([f"2026-07-{i + 2:02d}", f"Item {i}", dr, cr, round(bal, 2)])
    if dead is not None:
        rows[dead][2:] = [None, None, None]
    return ["Date", "Description", "Debit", "Credit", "Balance"], rows


def test_a_balance_whose_debit_or_credit_is_blank_on_each_row_is_read_and_a_wrong_opening_is_the_slip():
    out = scan(*bank(opening=1000.0), fair=False)[1]
    hit = reasons(out)
    assert list(hit) == [8], hit
    assert "Balance 1000 does not follow the row above: this row has no Debit or Credit, so Balance should be 804.8" in hit[8], hit[8]
    assert "row below starts from 804.8" in hit[8]


def test_a_blank_debit_and_credit_balance_that_carries_on_every_row_has_nothing_flagged():
    assert reasons(scan(*bank(opening=804.8), fair=False)[1]) == {}


def test_a_row_with_debit_credit_and_balance_all_blank_is_no_step_and_no_flag():
    assert reasons(scan(*bank(opening=804.8, dead=4), fair=False)[1]) == {}


def test_a_blank_in_a_one_column_rule_is_no_zero_and_the_row_stays_unjudged():
    rows, held = [], 100.0
    for i in range(12):
        add = None if i in (4, 9) else 10.0 + i
        held += add or 0
        rows.append([f"2026-05-{i + 1:02d}", add, held + (50.0 if i > 4 else 0) + (50.0 if i > 9 else 0)])
    assert reasons(scan(["Date", "Added", "Total"], rows, fair=False)[1]) == {}


def stacked(unknown=None, below_blank=False, wrong=False):
    cols, rows = bank(opening=804.8)
    rows = rows[:8]
    second = [["2026-07-08", "Opening balance savings", None, None, 1000.0]]
    bal = 804.8 if wrong else 1000.0
    for i, (dr, cr) in enumerate([(275.0, None), (None, 38.9), (180.0, None), (None, 22.5), (None, 14.35), (60.0, None)]):
        bal += (dr or 0) - (cr or 0)
        second.append([f"2026-07-{i + 9:02d}", f"Item {i}", dr, cr, round(bal, 2)])
    rows = rows + second
    if unknown is not None:
        rows[unknown][2] = None
    if below_blank:
        rows[unknown + 1][4] = None
    return cols, rows


def test_a_second_ledger_that_opens_with_no_debit_or_credit_and_builds_on_its_opening_is_a_new_start():
    assert reasons(scan(*stacked(), fair=False)[1]) == {}


def test_an_opening_line_the_row_below_does_not_build_on_is_still_the_slip():
    assert list(reasons(scan(*stacked(wrong=True), fair=False)[1])) == [8]


def test_a_row_with_an_amount_left_out_is_not_blamed_on_its_balance_when_the_row_below_builds_on_it():
    assert reasons(scan(*stacked(unknown=4), fair=False)[1]) == {}


def test_a_row_with_no_move_typed_and_no_row_below_to_prove_it_is_not_blamed_on_its_balance():
    assert reasons(scan(*stacked(unknown=4, below_blank=True), fair=False)[1]) == {}


def test_an_added_amount_left_out_is_not_blamed_on_the_total_when_the_row_below_builds_on_it():
    added = [10.0, 11.0, 12.0, 13.0, None, 15.0, 16.0, 17.0, 18.0, 19.0, 20.0, 21.0, 22.0, 23.0]
    taken = {2: 5.0, 7: 5.0, 12: 5.0}
    rows, total = [], 100.0
    for i, a in enumerate(added):
        total += (a if a is not None else 50.0) - taken.get(i, 0.0)
        rows.append([f"2026-05-{i + 1:02d}", a, taken.get(i), total])
    assert reasons(scan(["Date", "Added", "Taken", "Total"], rows, fair=False)[1]) == {}


def test_an_honest_opening_does_not_use_up_one_of_the_breaks_a_real_slip_in_the_same_ledger_needs():
    rows = []
    for opening, entries in ((1000.0, [(450.0, None), (None, 600.0), (None, 64.2), (310.0, None), (None, 250.0), (None, 99.0), (58.0, None)]),
                             (1000.0, [(275.0, None), (None, 38.9), (180.0, None), (None, 22.5), (40.0, None), (None, 14.35), (60.0, None)])):
        bal = opening
        rows.append([f"2026-{len(rows) // 8 + 6:02d}-01", "Opening balance", None, None, bal])
        for k, (dr, cr) in enumerate(entries):
            bal = round(bal + (dr or 0) - (cr or 0), 2)
            rows.append([f"2026-{len(rows) // 8 + 6:02d}-{k + 2:02d}", f"Entry {len(rows)}", dr, cr, bal + (10.0 if len(rows) == 12 else 0)])
    assert list(reasons(scan(["Date", "Description", "Debit", "Credit", "Balance"], rows, fair=False)[1])) == [12]


LONG = [(None, 64.2), (450.0, None), (None, 99.0), (None, 250.0), (None, 38.9), (310.0, None), (None, 22.5), (None, 14.35), (60.0, None),
        (None, 120.0), (None, 75.5), (275.0, None)]


def long_ledger(at=13, wrong=True, memo=None, below=None):
    rows, bal, entries = [["2026-01-01", "Opening balance", None, None, 1000.0]], 1000.0, []
    for k in range(24):
        entries.append(LONG[k % len(LONG)] if k != at else (None, None))
    if below is not None:
        entries[at + 1] = below
    for k, (dr, cr) in enumerate(entries):
        shown = None
        if (dr, cr) == (None, None):
            shown = 1000.0
            bal = bal if wrong else 1000.0
        else:
            bal = round(bal + (dr or 0) - (cr or 0), 2)
        rows.append([f"2026-01-{k + 2:02d}", f"Entry {k}", dr, cr, bal if shown is None else shown])
    return ["Date", "Description", "Debit", "Credit", "Balance"], rows


def test_a_long_ledger_with_many_credits_still_reads_debit_and_credit_together_and_blames_the_wrong_opening():
    for below in ((None, 40.0), (40.0, None)):
        cols, rows = long_ledger(below=below)
        hit = reasons(scan(cols, rows, fair=False)[1])
        assert list(hit) == [14], (below, hit)
        assert "this row has no Debit or Credit" in hit[14] and "Balance should be" in hit[14]


def test_a_long_ledger_whose_second_account_opens_with_no_debit_or_credit_and_builds_on_it_is_quiet():
    assert reasons(scan(*long_ledger(wrong=False, below=(None, 40.0)), fair=False)[1]) == {}


def test_a_memo_row_with_a_zero_balance_the_next_row_does_not_build_on_is_said_once():
    cols, rows = long_ledger(at=99)
    before = rows[9][4]
    rows.insert(10, ["2026-01-10", "Memo: phoned bank", None, None, 0.0])
    hit = reasons(scan(cols, rows, fair=False)[1])
    assert list(hit) == [10] and "Balance 0 does not follow the row above" in hit[10] and f"carries on from {before:g}" in hit[10], hit


def test_a_typo_in_the_last_balance_of_a_long_ledger_is_blamed_though_its_credit_is_blank():
    cols, rows = long_ledger(at=99)
    rows[-1][4] += 10.0
    assert list(reasons(scan(cols, rows, fair=False)[1])) == [24]
