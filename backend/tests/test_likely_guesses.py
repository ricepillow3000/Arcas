"""AH-21: a "likely" fix is a card the user may accept, so it must be one the numbers prove. Blind round 22 and the
held-out tables found 8 "likely" guesses on real values: Seattle's sub-zero highs and a sea-level series' first years
given sign flips, California's fruit exports (3 cells, one step) given "/1000", DC's real 4% given "x10". A probe found
"Floors 20 among 1-5" given "likely 2". Synthetic sheets only, shaped like those tables."""
import numpy as np
import pytest

from anomaly_hunter import powerbi
from anomaly_hunter.agents.scan_agent import scan


def likely_on(out, col):
    return [(i, r["likely"][col]) for i, r in enumerate(out) if col in (r.get("likely") or {})]


def test_small_negatives_where_a_column_crosses_zero_are_not_sign_slips():
    # Seattle's daily highs: a few real days below 0 among thousands, right next to many highs of 0-3 degrees. The
    # sign-flip guess saw "negatives are rare" and offered 1.1 for -1.1. A slip stands alone: the only negative, or
    # as big as the column's usual values (a -44.5 latitude among 18-71)
    rng = np.random.default_rng(1)
    days = np.arange(1461)
    highs = np.round(15 + 9 * np.sin(2 * np.pi * (days - 100) / 365) + rng.normal(0, 3, len(days)), 1)
    highs = np.where(highs < 0.2, np.round(rng.uniform(0.2, 2.5, len(days)), 1), highs)
    highs[[18, 766, 767]] = [-1.1, -0.5, -1.6]
    out = scan(["date", "temp_max"], [[f"d{i}", float(h)] for i, h in enumerate(highs)], fair=False)[1]
    assert likely_on(out, "temp_max") == [], likely_on(out, "temp_max")


def test_a_series_that_starts_near_zero_keeps_its_early_negatives():
    # CSIRO's sea level: 0 in 1880, -0.44 and -0.23 the next years, rising to 9 inches; the first years were "likely" flipped
    rng = np.random.default_rng(2)
    level = np.round(np.linspace(0, 9, 134) + rng.normal(0, 0.25, 134), 3)
    level[0], level[1], level[2] = 0.0, -0.441, -0.232
    level[3:] = np.abs(level[3:])
    out = scan(["Year", "Sea level"], [[1880 + i, float(v)] for i, v in enumerate(level)], fair=False)[1]
    assert likely_on(out, "Sea level") == [], likely_on(out, "Sea level")


def test_cells_off_by_the_same_step_in_one_row_get_no_likely_guess():
    # California's fruit: fresh, processed and their total all ~1000x the other states', and adding up exactly. One slip
    # changes one cell; three cells off by the same step are a real row. The card held them back; the engine said
    # "(likely 2.7918)" in the reason anyway
    rng = np.random.default_rng(3)
    rows = []
    for i in range(50):
        fresh, proc = round(float(rng.uniform(0.5, 9)), 2), round(float(rng.uniform(0.5, 9)), 2)
        rows.append([f"S{i:02d}", fresh, proc, round(fresh + proc, 2)])
    rows[4][1:] = [2791.8, 5944.6, 8736.4]
    out = scan(["state", "fruits fresh", "fruits proc", "total fruits"], rows, fair=False)[1]
    # ...and the row adds up (fruits fresh + fruits proc = total fruits): its own arithmetic confirms the values, so they
    # are listed as worth a check (Low), no longer voted Medium as slips (AH-74)
    assert out[4]["severity"] == "Low" and "but the row adds up" in out[4]["reason"], out[4]
    assert not out[4].get("likely") and not out[4].get("maybe") and "(likely" not in out[4]["reason"], out[4]


def test_a_value_too_small_is_offered_as_a_guess_never_as_likely():
    # DC's real 4% of votes among states at 30-70%: "likely 0.4". A value typed too small may be real, or have lost
    # digits nobody can put back (Sq Ft 19 for 1915): offered as a guess the user confirms, still flagged
    rng = np.random.default_rng(4)
    rows = [[f"S{i:02d}", round(float(np.clip(rng.normal(0.5, 0.09), 0.24, 0.72)), 2)] for i in range(51)]
    rows[8][1] = 0.04
    r = scan(["state", "share_voted"], rows, fair=False)[1][8]
    assert r["severity"] in ("Medium", "High"), r
    assert not (r.get("likely") or {}).get("share_voted") and "(likely" not in r["reason"], r
    assert r["maybe"] == {"share_voted": 0.4} and "(maybe 0.4)" in r["reason"], r
    assert powerbi.suggested_fix(["state", "share_voted"], rows[8], r) == "share_voted: 0.04 → 0.4 (a guess)"


def test_a_tenth_among_small_whole_numbers_is_flagged_but_never_offered():
    # a real 20-floor building among 1-5 floors looks exactly like a rating 20 typed for 2: the numbers cannot tell, and
    # real counts offered a tenth is why the 1-5 scale rule was dropped (John, AH-16). Flagged, no fix offered
    rng = np.random.default_rng(5)
    rows = [[f"B{i:02d}", int(rng.integers(1, 6))] for i in range(60)] + [["B99", 20]]
    r = scan(["Building", "Floors"], rows, fair=False)[1][-1]
    assert r["severity"] in ("Medium", "High") and "Floors weird limit is" in r["reason"], r
    assert not r.get("likely") and not r.get("maybe") and "(likely" not in r["reason"] and "(maybe" not in r["reason"], r
    assert powerbi.suggested_fix(["Building", "Floors"], rows[-1], r) == ""


def test_a_lone_minus_sign_is_still_a_likely_typo():
    rng = np.random.default_rng(6)
    rows = [[f"r{i}", int(rng.integers(24, 34))] for i in range(60)]
    rows[30][1] = -29
    r = scan(["Id", "Units"], rows, fair=False)[1][30]
    assert r["likely"] == {"Units": 29.0} and "(likely 29)" in r["reason"], r


def airports():
    """Latitudes 18-71, three real small negatives (American Samoa -14.3, ...) and a planted -44.5 (blind round 22)."""
    rng = np.random.default_rng(7)
    lat = list(np.round(rng.uniform(18, 71, 3000), 4)) + [-14.331, -7.31, -13.48]
    lat[1641] = -44.48507333
    # (AH-25 try 2: a latitude can be negative, so its flip is now a guess; the rule this guards is the header-free one,
    # a slip as big as the column's values beside real small negatives, so the column is named neutrally)
    return scan(["iata", "reading"], [[f"A{i:04d}", float(v)] for i, v in enumerate(lat)], fair=False)[1]


def test_a_flipped_sign_as_big_as_the_columns_values_is_still_likely_beside_real_negatives():
    out = airports()
    # the guess is said to the column's own 8 decimals, never :g's 44.4851 (AH-40)
    assert out[1641]["likely"] == {"reading": 44.48507333} and "(likely 44.48507333)" in out[1641]["reason"], out[1641]


def test_real_small_negatives_beside_a_slip_are_not_flipped():
    # the territories' -14.3, -7.3 and -13.5 sit below every positive latitude, beside other negatives: real places
    assert [i for i, _ in likely_on(airports(), "reading")] == [1641]


# AH-25: a lone negative where the quantity itself can go below zero - a loss month among profits, a sub-zero day among
# highs, an overdrawn balance - looks exactly like a minus typed by mistake. The numbers cannot tell, so it is offered as
# a guess the user confirms ("maybe"), never "likely"; the cell stays flagged. Where the quantity cannot go negative (On
# Hand, Units, Spend, Weight) a lone minus is still a likely slip
def lone_negative(col, lo, hi, v, seed=8, n=36):
    rng = np.random.default_rng(seed)
    rows = [[f"M{i:02d}", round(float(rng.uniform(lo, hi)), 1)] for i in range(n)]
    rows[20][1] = v
    return rows, scan(["Month", col], rows, fair=False)[1][20]


@pytest.mark.parametrize("col, lo, hi, v", [
    ("Profit", 800, 2400, -1200),
    ("Net Income", 800, 2400, -1500),
    ("P&L", 800, 2400, -1200),
    ("Change", 50, 400, -300),
    ("Balance", 1000, 9000, -3000),
    ("temp_max", 12, 34, -15),
    ("High (°F)", 40, 95, -60),
    # try 2 (Council A's review: each of these still said "likely")
    ("P/L", 800, 2400, -1200), ("PnL", 800, 2400, -1200), ("P L", 800, 2400, -1200), ("Cash flow", 800, 2400, -1200),
    ("TMAX", 12, 34, -15), ("TMIN", 12, 34, -15), ("Highs", 12, 34, -15), ("Lows", 12, 34, -15),
    ("Chg", 50, 400, -300), ("% chg", 50, 400, -300), ("YoY %", 50, 400, -300), ("Var", 50, 400, -300),
    ("Elevation", 800, 2400, -1200), ("Latitude", 20, 60, -45), ("Yield", 2, 6, -4), ("Interest rate", 2, 6, -4),
    ("Spread", 50, 400, -300), ("Anomaly", 50, 400, -300), ("Error", 50, 400, -300), ("Forecast error", 50, 400, -300),
    ("Residual", 50, 400, -300), ("Adjustment", 50, 400, -300), ("Score to par", 2, 9, -6), ("Over/Under", 2, 9, -6),
    # review 2: Visual Crossing's daily columns, a high with its unit in brackets, an operating loss (each said "likely")
    ("tempmax", 12, 34, -15), ("tempmin", 12, 34, -15), ("feelslike", 12, 34, -15), ("High (C)", 12, 34, -15),
    ("Low (F)", 40, 95, -60), ("Daily High", 12, 34, -15), ("Operating income", 800, 2400, -1200),
])
def test_a_lone_negative_where_the_quantity_can_be_negative_is_a_guess_never_likely(col, lo, hi, v):
    rows, r = lone_negative(col, lo, hi, v)
    assert r["severity"] in ("Medium", "High"), r
    assert not (r.get("likely") or {}).get(col) and "(likely" not in r["reason"], r
    assert r["maybe"] == {col: float(-v)} and f"(maybe {-v:g})" in r["reason"], r
    assert powerbi.suggested_fix(["Month", col], rows[20], r) == f"{col}: {v:g} → {-v:g} (a guess)"


@pytest.mark.parametrize("col, lo, hi, v", [("On Hand", 20, 300, -138), ("Units", 24, 34, -29), ("Spend", 200, 9000, -3314),
                                            ("Weight (kg)", 50, 110, -70.7),
                                            # try 2: words that named a signed quantity only in other headers (Council A)
                                            ("Low stock", 20, 300, -138), ("High price", 20, 300, -138), ("High score", 20, 300, -138),
                                            ("Net weight", 50, 110, -70.7), ("Net units", 20, 300, -138), ("Return qty", 20, 300, -138),
                                            ("Returns", 20, 300, -138), ("Change given", 20, 300, -138), ("Income", 800, 2400, -1200),
                                            ("Temp ID", 200, 900, -500), ("Error count", 20, 300, -138), ("Par", 3, 5, -4),
                                            ("High school GPA", 2.0, 4.0, -3.1),
                                            # review 2: an absolute value is never below zero
                                            ("Absolute error", 50, 400, -300), ("Abs diff", 50, 400, -300)])
def test_a_lone_negative_where_the_quantity_cannot_be_negative_is_still_likely(col, lo, hi, v):
    _, r = lone_negative(col, lo, hi, v)
    assert r["likely"] == {col: float(-v)} and f"(likely {-v:g})" in r["reason"], r


def test_a_high_or_low_column_beside_open_and_close_is_a_price_and_its_lone_minus_is_still_likely():
    # a stock's High and Low never go below zero; a weather sheet's do (Highs and Lows above, alone)
    rng = np.random.default_rng(9)
    rows = []
    for i in range(36):
        o = round(float(rng.uniform(80, 120)), 2)
        rows.append([f"D{i:02d}", o, round(o + 2, 2), round(o - 2, 2), round(o + 1, 2)])
    rows[20][2] = -rows[20][2]
    r = scan(["Date", "Open", "High", "Low", "Close"], rows, fair=False)[1][20]
    assert (r.get("likely") or {}).get("High") == -rows[20][2], r


def _likely_said(out):
    """Each "(likely X)" a limit sentence names, beside the value the row's card writes for that column."""
    import re
    for i, r in enumerate(out):
        for col, v in re.findall(r"(?:^|; |: )([^;:]+?) weird limit is [^;]*?; this is [^;(]+ \(likely ([-\d.e+]+)\)", r.get("reason") or ""):
            yield i, col, float(v), (r.get("likely") or {}).get(col)


def test_on_every_bench_sheet_the_likely_value_a_sentence_names_is_the_one_its_card_writes():
    # AH-128: 3 of 104 sentences named another value than the card: "Spend -3314.28 (likely 3314.28)" beside a card of
    # 3314.7, worked out from a CPC rounded to the cent
    import os
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bench"))
    import datasets
    import datasets2
    import datasets3
    sheets = datasets.make(7) + [d for s in (11, 12, 13) for d in datasets2.make(s)] + [d for s in (21, 22, 23) for d in datasets3.make(s)]
    said = wrong = 0
    for d in sheets:
        out = scan([str(c) for c in d["grid"][d["header"]]], d["grid"][d["header"] + 1:], fair=False)[1]
        for i, col, v, card in _likely_said(out):
            said += 1
            if card is None or abs(float(card) - v) > 1e-9 * max(1, abs(v)):
                wrong += 1
                print(d["name"], i, col, v, card)
    assert said >= 89 and wrong == 0, (said, wrong)


def test_a_sign_flip_the_rule_holds_within_its_rounding_is_the_card_never_a_value_from_the_rounded_rate():
    # ad_campaigns: Spend = Clicks x CPC, the CPC written to the cent; one Spend typed with a minus sign. The flip is
    # Clicks x CPC within half a cent per click; the value worked out from the rounded CPC (3314.7) is not what was typed
    rng = np.random.default_rng(21)
    rows = []
    for i in range(60):
        clicks = int(rng.integers(500, 9000))
        spend = round(float(clicks * rng.uniform(0.4, 2.5)), 2)
        rows.append([f"C{i}", clicks, spend, round(spend / clicks, 2)])
    rows[33] = ["C33", 3810, -3314.28, 0.87]
    out = scan(["Campaign", "Clicks", "Spend", "CPC"], rows, fair=False)[1]
    assert out[33]["likely"].get("Spend") == 3314.28 and "(likely 3314.28)" in out[33]["reason"], out[33]


def test_a_count_the_rows_arithmetic_solves_names_that_value_in_its_sentence_too():
    # inventory: StockValue = OnHand x UnitCost, OnHand 15 typed 1500. The card wrote 15 from the arithmetic while the
    # limit sentence said "(likely 150)"
    rng = np.random.default_rng(5)
    rows = []
    for i in range(280):
        q, cost = int(rng.integers(0, 300)), round(float(rng.uniform(2, 40)), 2)
        rows.append([f"SKU-{i:05d}", q, cost, round(q * cost, 2)])
    rows[100] = ["SKU-00100", 1500, 28.42, 426.3]
    out = scan(["SKU", "OnHand", "UnitCost", "StockValue"], rows, fair=False)[1]
    r = out[100]
    assert r["likely"].get("OnHand") == 15 and "(likely 150)" not in r["reason"], r
    assert all(card == v for _, _, v, card in _likely_said([r])), r["reason"]


def payments(extra):
    """A payment list: amounts from tens to hundreds of thousands (lognormal), one line replaced by `extra`."""
    rng = np.random.default_rng(31)
    amounts = np.round(np.exp(rng.normal(6.9, 2.0, 300)), 2)
    rows = [[f"L{i:03d}", f"V{i % 40:02d}", f"{100000 + i}", float(a)] for i, a in enumerate(amounts)]
    rows[12][3] = extra
    return rows, scan(["Line", "Payee", "Payment No", "Amount"], rows, fair=False)[1][12]


def test_a_lone_negative_payment_line_is_flagged_but_never_offered_a_sign_flip():
    rows, r = payments(-96.2)
    assert "Amount weird limit is" in r["reason"], r
    assert not r.get("likely") and not r.get("maybe") and "(likely" not in r["reason"] and "(maybe" not in r["reason"], r
    assert powerbi.suggested_fix(["Line", "Payee", "Payment No", "Amount"], rows[12], r) == ""


def test_a_wire_a_thousand_times_the_usual_in_a_column_spanning_three_orders_is_no_x1000_slip():
    rows, r = payments(1850000.0)
    assert "Amount weird limit is" in r["reason"], r
    assert not r.get("likely") and not r.get("maybe") and "(likely" not in r["reason"] and "(maybe" not in r["reason"], r


def test_a_capitals_only_variant_of_a_label_is_flagged_but_never_rewritten():
    rng = np.random.default_rng(32)
    names = ["ENERGY PROJECTS-ST BUILDINGS"] * 60 + ["Energy Projects-St Buildings"] * 2 + ["PUBLIC SAFETY"] * 40
    rows = [[f"R{i}", names[i], round(float(rng.uniform(10, 900)), 2)] for i in range(len(names))]
    rows[60][1] = "Energy Projects-St Buildings"
    out = scan(["Line", "Department", "Amount"], rows, fair=False)[1]
    r = out[60]
    assert 'looks like "ENERGY PROJECTS-ST BUILDINGS"' in r["reason"], r
    assert not r.get("likely") and not r.get("maybe"), r


def test_a_label_typed_in_capitals_beside_the_usual_title_case_is_still_rewritten():
    rng = np.random.default_rng(36)
    names = ["East"] * 60 + ["West"] * 40
    rows = [[f"R{i}", names[i], round(float(rng.uniform(10, 900)), 2)] for i in range(len(names))]
    rows[70][1] = "WEST"
    out = scan(["Line", "Region", "Amount"], rows, fair=False)[1]
    assert out[70]["likely"] == {"Region": "West"}, out[70]


def test_a_lowercase_or_spacing_variant_is_still_rewritten():
    rng = np.random.default_rng(33)
    names = ["East"] * 60 + ["West"] * 40
    rows = [[f"R{i}", names[i], round(float(rng.uniform(10, 900)), 2)] for i in range(len(names))]
    rows[10][1], rows[70][1] = "east", "West "
    out = scan(["Line", "Region", "Amount"], rows, fair=False)[1]
    assert out[10]["likely"] == {"Region": "East"} and out[70]["likely"] == {"Region": "West"}, (out[10], out[70])


def thousandfold(lo):
    """70 usual amounts of 800-3000 and one tiny line of `lo`, a line of 1,500,000 among them: 1500 is the usual size."""
    rng = np.random.default_rng(3)
    vals = [float(lo)] + [round(float(x), 2) for x in rng.uniform(800, 3000, 70)]
    rows = [[f"L{i}", v] for i, v in enumerate(vals)]
    rows[40][1] = 1500000.0
    return scan(["Line", "Amount"], rows, fair=False)[1][40]


def test_a_x1000_slip_stays_likely_while_the_columns_usual_sizes_span_under_a_thousandfold():
    r = thousandfold(2.95)
    assert r["likely"] == {"Amount": 1500.0} and "(likely 1500)" in r["reason"], r


def test_a_x1000_step_is_no_slip_once_the_columns_usual_sizes_span_a_thousandfold():
    r = thousandfold(2.93)
    assert "Amount weird limit is" in r["reason"] and not r.get("likely") and not r.get("maybe") and "(likely" not in r["reason"], r


@pytest.mark.parametrize("col", ["Amount", "Payment", "Invoice total", "Expenditure", "Fee"])
def test_a_lone_minus_in_a_column_of_money_paid_out_is_flagged_never_offered_a_value(col):
    rng = np.random.default_rng(34)
    rows = [[f"P{i}", round(float(rng.uniform(200, 900)), 2)] for i in range(60)]
    rows[20][1] = -300.5
    r = scan(["Id", col], rows, fair=False)[1][20]
    assert f"{col} weird limit is" in r["reason"], r
    assert not r.get("likely") and not r.get("maybe") and "(likely" not in r["reason"] and "(maybe" not in r["reason"], r


def test_a_lone_minus_in_a_money_column_the_header_says_counts_something_is_still_likely():
    rng = np.random.default_rng(35)
    rows = [[f"P{i}", int(rng.integers(24, 34))] for i in range(60)]
    rows[20][1] = -29
    r = scan(["Id", "Amount count"], rows, fair=False)[1][20]
    assert r["likely"] == {"Amount count": 29.0}, r


def test_a_x100_slip_stays_likely_in_a_column_spanning_a_thousandfold():
    rng = np.random.default_rng(3)
    vals = [2.0] + [round(float(x), 2) for x in rng.uniform(800, 3000, 70)]
    rows = [[f"L{i}", v] for i, v in enumerate(vals)]
    rows[40][1] = 150000.0
    r = scan(["Line", "Amount"], rows, fair=False)[1][40]
    assert r["likely"] == {"Amount": 1500.0}, r


def ledger_with_balance(flip_at):
    rng = np.random.default_rng(41)
    rows, bal = [], 0.0
    for i in range(60):
        a = round(float(rng.uniform(50, 900)), 2)
        bal = round(bal + a, 2)
        rows.append([f"P{i}", a, bal])
    rows[flip_at][1] = -rows[flip_at][1]
    return rows


def test_a_lone_minus_the_running_balance_proves_is_still_a_likely_flip_in_a_money_column():
    rows = ledger_with_balance(30)
    r = scan(["Id", "Amount", "Balance"], rows, fair=False)[1][30]
    assert r["likely"] == {"Amount": -rows[30][1]} and "(likely" in r["reason"], r


def test_a_lone_minus_the_running_balance_does_not_repair_gets_no_value():
    rows = ledger_with_balance(30)
    rows[30][2] = round(rows[30][2] + 7.0, 2)
    r = scan(["Id", "Amount", "Balance"], rows, fair=False)[1][30]
    assert not r.get("likely") and not r.get("maybe") and "(likely" not in r["reason"], r


def test_a_column_that_is_no_running_balance_proves_nothing():
    rng = np.random.default_rng(42)
    rows = [[f"P{i}", round(float(rng.uniform(50, 900)), 2), round(float(rng.uniform(50, 900)), 2)] for i in range(60)]
    rows[30][1] = -rows[30][1]
    rows[30][2] = round(rows[29][2] - rows[30][1], 2)
    r = scan(["Id", "Amount", "Other"], rows, fair=False)[1][30]
    assert not r.get("likely") and not r.get("maybe"), r


def test_a_row_rule_never_solves_a_second_cell_from_a_slip_the_balance_already_proves():
    # Debit 3180 typed 1380 on a Debit, Credit, Net = Debit - Credit, Balance sheet: the balance proves Debit 3180, and
    # Net 2724, above its usual limit, was solved from the typo'd Debit as 924. Accepting both left the row off by 2256
    from anomaly_hunter.server import create_app
    rows = [["2026-01-%02d" % (i + 1), d, c, d - c] for i, (d, c) in enumerate(
        [(456, 345), (678, 567), (230, 0), (567, 150), (120, 370), (370, 678), (150, 120), (120, 0), (678, 345), (1240, 0),
         (230, 0), (1240, 0), (3180, 260), (789, 3180), (456, 0), (789, 0), (260, 3180), (370, 120), (3180, 456),
         (370, 150), (260, 0), (567, 345), (1240, 0), (260, 0), (789, 0), (1240, 567), (150, 345), (345, 0), (150, 0),
         (150, 3180)])]
    balance = 1000
    for r in rows:
        balance += r[3]
        r.append(balance)
    rows[18][1] = 1380
    out = create_app().test_client().post("/scan", json={"columns": ["Date", "Debit", "Credit", "Net", "Balance"],
                                                         "rows": rows, "strength": 5}).get_json()["rows"]
    assert out[18]["likely"] == {"Debit": 3180}, out[18]


def test_a_row_rule_never_solves_the_cell_past_its_limit_where_a_swap_in_another_cell_closes_the_row_too():
    # the sheet above with no Balance to prove which cell slipped: Net 2724 sits past its usual limit, but Debit 1380
    # read as 3180 closes the row as well. The rule wrote Net 924 worked out from the typo'd Debit (Reviewer #21)
    from anomaly_hunter.server import create_app
    rows = [["2026-01-%02d" % (i + 1), d, c, d - c] for i, (d, c) in enumerate(
        [(456, 345), (678, 567), (230, 0), (567, 150), (120, 370), (370, 678), (150, 120), (120, 0), (678, 345), (1240, 0),
         (230, 0), (1240, 0), (3180, 260), (789, 3180), (456, 0), (789, 0), (260, 3180), (370, 120), (3180, 456),
         (370, 150), (260, 0), (567, 345), (1240, 0), (260, 0), (789, 0), (1240, 567), (150, 345), (345, 0), (150, 0),
         (150, 3180)])]
    rows[18][1] = 1380
    out = create_app().test_client().post("/scan", json={"columns": ["Date", "Debit", "Credit", "Net"], "rows": rows,
                                                         "strength": 5}).get_json()["rows"]
    assert "Net" not in (out[18].get("likely") or {}), out[18]
    assert "do not add up" in out[18]["reason"], out[18]


def test_a_row_rule_never_solves_a_cell_the_balance_carries_where_it_breaks_on_the_rows_other_cells():
    # Debit 3180 typed 318 (no swap, no typo pattern): Net 2724 sits past its limit and was solved as 318 - 456 = -138,
    # but the balance says Debit and Credit are off (6332 is not 3608 + 318 - 456) while Net 2724 carries it
    from anomaly_hunter.server import create_app
    rows = [["2026-01-%02d" % (i + 1), d, c, d - c] for i, (d, c) in enumerate(
        [(456, 345), (678, 567), (230, 0), (567, 150), (120, 370), (370, 678), (150, 120), (120, 0), (678, 345), (1240, 0),
         (230, 0), (1240, 0), (3180, 260), (789, 3180), (456, 0), (789, 0), (260, 3180), (370, 120), (3180, 456),
         (370, 150), (260, 0), (567, 345), (1240, 0), (260, 0), (789, 0), (1240, 567), (150, 345), (345, 0), (150, 0),
         (150, 3180)])]
    balance = 1000
    for r in rows:
        balance += r[3]
        r.append(balance)
    rows[18][1] = 318
    out = create_app().test_client().post("/scan", json={"columns": ["Date", "Debit", "Credit", "Net", "Balance"],
                                                         "rows": rows, "strength": 5}).get_json()["rows"]
    assert "Net" not in (out[18].get("likely") or {}), out[18]
    assert "Balance 6332 is not 3608" in out[18]["reason"], out[18]


def test_a_row_rule_still_solves_the_cell_the_balance_itself_says_is_off():
    # Debit 3180 typed 31800: the balance breaks on Debit too, so the row rule's 3180 is the cell the balance blames
    from anomaly_hunter.server import create_app
    rows = [["2026-01-%02d" % (i + 1), d, c, d - c] for i, (d, c) in enumerate(
        [(456, 345), (678, 567), (230, 0), (567, 150), (120, 370), (370, 678), (150, 120), (120, 0), (678, 345), (1240, 0),
         (230, 0), (1240, 0), (3180, 260), (789, 3180), (456, 0), (789, 0), (260, 3180), (370, 120), (3180, 456),
         (370, 150), (260, 0), (567, 345), (1240, 0), (260, 0), (789, 0), (1240, 567), (150, 345), (345, 0), (150, 0),
         (150, 3180)])]
    balance = 1000
    for r in rows:
        balance += r[3]
        r.append(balance)
    rows[18][1] = 31800
    out = create_app().test_client().post("/scan", json={"columns": ["Date", "Debit", "Credit", "Net", "Balance"],
                                                         "rows": rows, "strength": 5}).get_json()["rows"]
    assert out[18]["likely"] == {"Debit": 3180}, out[18]
