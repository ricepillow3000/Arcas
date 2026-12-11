"""AH-250: a number typed as text among real numbers ("1234.50", "845.10 ", "$12.50"): Excel's SUM and AVERAGE skip it, and
the forum's commonest complaint is a SUM that comes out low. The pane sends each cell's typed value, so a JSON string
is text and a JSON number is a number. A column that is text all through (a CSV, an export, a code) is how it is written."""
import io
import json
import os
import random
import re
import subprocess
import sys

import pandas as pd
from anomaly_hunter.engine.load import load_inputs
from anomaly_hunter.engine.pipeline import score
from anomaly_hunter.server import create_app

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bench"))
import blind_ledgers

C = create_app().test_client()
SAID = "is typed as text, so Excel's SUM and AVERAGE skip it"


def orders(n=100, text=None, seed=4):
    r = random.Random(seed)
    rows = [[f"SO-{10001 + i}", f"2024-01-{1 + i % 28:02d}", r.choice(["North", "South", "East", "West"]), r.randint(1, 40),
             round(r.uniform(150, 2400), 2)] for i in range(n)]
    for i, v in (text or {}).items():
        rows[i][4] = v
    return ["Order ID", "Order date", "Region", "Units", "Amount"], rows


def scan(cols, rows):
    return C.post("/scan", json={"columns": cols, "rows": rows}).get_json()["rows"]


def said(out):
    return {i: o for i, o in enumerate(out) if SAID in o["reason"]}


def test_amounts_typed_as_text_among_numbers_are_flagged_with_their_column_and_value():
    cols, rows = orders(text={12: "2333.46", 47: "1724.71", 81: "2386.86"})
    hits = said(scan(cols, rows))
    assert sorted(hits) == [12, 47, 81]
    assert hits[12]["severity"] == "Medium" and hits[12]["cells"] == ["Amount"]
    assert 'Amount "2333.46" ' + SAID in hits[12]["reason"]


def test_a_hidden_space_or_non_breaking_space_makes_an_amount_text():
    cols, rows = orders(130, text={9: "251.25 ", 55: "2362.42 ", 100: "1429.54 "})
    assert sorted(said(scan(cols, rows))) == [9, 55, 100]


def test_money_and_signed_text_from_a_bank_statement_is_flagged():
    cols, rows = orders(text={30: "$18.10", 31: "-485.56", 60: "1,234.50", 61: "(500.00)"})
    assert sorted(said(scan(cols, rows))) == [30, 31, 60, 61]


def test_a_column_that_is_text_all_through_is_how_it_is_written():
    cols, rows = orders()
    assert said(scan(cols, [[*r[:4], str(r[4])] for r in rows])) == {}


def test_a_csv_read_as_all_text_gets_no_text_number_flags(tmp_path):
    cols, rows = orders()
    p = tmp_path / "orders.csv"
    pd.DataFrame(rows, columns=cols).to_csv(p, index=False)
    df, types, errors, _ = load_inputs([p])
    out, _ = score(df, types, errors, {}, None)
    assert not [r for r in out if SAID in r["reason"]]


def test_a_zip_code_column_is_not_a_number_typed_as_text():
    cols, rows = orders()
    cols = [*cols, "ZIP"]
    rows = [[*r, ["02134", "10001", "94105", "60601"][i % 4]] for i, r in enumerate(rows)]
    assert said(scan(cols, rows)) == {}


def test_honest_text_columns_and_blanks_are_not_flagged():
    cols, rows = orders()
    rows[3][4] = ""
    rows[7][4] = None
    assert said(scan(cols, rows)) == {}


def test_a_totals_row_typed_as_text_is_left_alone():
    cols, rows = orders()
    rows.append(["Total", "", "", 2000, "123,456.78"])
    assert said(scan(cols, rows)) == {}


def test_text_is_a_slip_while_under_half_of_the_numbers_and_the_columns_way_of_writing_from_half():
    cols, rows = orders()
    assert len(said(scan(cols, [[*r[:4], str(r[4]) if i < 49 else r[4]] for i, r in enumerate(rows)]))) == 49
    assert said(scan(cols, [[*r[:4], str(r[4]) if i < 50 else r[4]] for i, r in enumerate(rows)])) == {}


SALES = [1200, 1500, 980, 2100, 1750, 1320, 1100, 1640]
MORE_SALES = [1010, 1480, 1260, 1390, 1180, 1590, 1050, 1710, 1230, 1360, 1440, 1120]


def pane_cards(amounts, typed, at=3):
    """-> (the card's words, {cell: new value}) for a sales list whose row `at` holds the text `typed`."""
    grid = [["Date", "Description", "Amount"]] + [[f"2024-01-{k % 28 + 1:02d}", f"Sale {k + 1}", typed if k == at else v] for k, v in enumerate(amounts)]
    recs = blind_ledgers.scan([{"name": "x", "grid": grid}])[0]["recs"]["recs"]
    return " ".join(r["explanation"] for r in recs), {c["cell"]: c["new"] for r in recs for c in r["changes"]}


def test_a_dot_and_three_digits_among_amounts_in_the_thousands_gets_no_card_but_a_question_naming_both_readings():
    # AH-429: "1.500" is 1.5, or 1500 with a dot between thousands as much of Europe writes it
    for typed, one, other in (("1.500", "1.5", "1500"), ("2.100", "2.1", "2100")):
        words, written = pane_cards(SALES, typed)
        assert "C5" not in written, written
        assert f'Amount "{typed}" is text' in words and f": {one} or {other}?" in words, words


def test_a_dot_and_three_digits_whose_thousands_reading_lies_in_the_columns_range_gets_no_card_but_a_question():
    # AH-437: "1.500" among 850-1300 (3 of 8 past 1000) got a card for 1.5; "2.400" among hundreds is no 2.4 either
    for amounts, typed, one, other in (([850, 1200, 640, 930, 1300, 780, 990, 1050], "1.500", "1.5", "1500"),
                                       ([450, 380, 520, 610, 290, 700, 560, 430], "2.400", "2.4", "2400"),
                                       ([2, 300, 420, 610, 290, 750, 560, 430], "1.500", "1.5", "1500")):  # 1500 is twice the largest, 750
        words, written = pane_cards(amounts, typed)
        assert "C5" not in written, (typed, written)
        assert f": {one} or {other}?" in words, words


def test_a_dot_and_three_digits_whose_thousands_reading_is_past_twice_the_largest_keeps_its_card():
    _, written = pane_cards([2, 300, 420, 610, 290, 749, 560, 430], "1.500")
    assert written == {"C5": "1.5"}


def test_a_comma_and_three_digits_among_small_amounts_gets_no_card_but_a_question_naming_both_readings():
    # AH-442: "1,250" among 0.65-2.5 got a card for 1250; it is as likely 1.25 with a decimal comma
    for amounts, typed, big, small in (([1.25, 0.95, 2.5, 1.15, 0.75, 2.2, 1.8, 0.65], "1,250", "1250", "1.25"),
                                       ([300, 420, 610, 290, 749, 560, 430, 380], "1,500", "1500", "1.5")):  # 1500 is past twice the largest, 749
        words, written = pane_cards(amounts, typed)
        assert "C5" not in written, (typed, written)
        assert f": {big} or {small}?" in words, words


def test_a_comma_and_three_digits_whose_thousands_reading_lies_in_the_columns_range_keeps_its_card():
    _, written = pane_cards([300, 420, 610, 290, 750, 560, 430, 380], "1,500")
    assert written == {"C5": "1500"}


def test_a_dot_and_three_digits_among_small_amounts_keeps_its_card():
    _, written = pane_cards([1.2, 1.5, 0.98, 2.1, 1.75, 1.32, 1.1, 1.64], "1.500")
    assert written == {"C5": "1.5"}


def test_amounts_typed_as_text_the_usual_ways_among_thousands_keep_their_cards():
    # AH-444 round 4: where the rest of the column (980-1750) confirms them; "200.00" lies outside it
    # AH-444 round 7: asked where the ENGINE doubts the size (on 20 sales it says "Amount weird limit is 400"); where it is
    # silent (8 sales, or "150.41" at any length) the number as typed is written: the pane has no range check of its own
    for typed, number in (("1,500", "1500"), ("$1,500.00", "1500"), ("1200.00", "1200"), ("980.41", "980.41"), ("150.41", "150.41")):
        assert pane_cards(SALES, typed)[1] == {"C5": number}, typed
        assert pane_cards(SALES + MORE_SALES, typed)[1] == {"C5": number}, typed
    assert pane_cards(SALES, "200.00")[1] == {"C5": "200"}
    words, written = pane_cards(SALES + MORE_SALES, "200.00")
    assert "C5" not in written and "it reads 200, but the rest of the column is 980 to 1750" in words, (written, words)
    # AH-444 round 5: "(500)" is -500, a sign no other number of the column (980-1750) has: asked, no longer written
    words, written = pane_cards(SALES, "(500)")
    assert "C5" not in written and "every other number in this column is positive" in words, (written, words)


def grid_cards(grid):
    recs = blind_ledgers.scan([{"name": "x", "grid": grid}])[0]["recs"]["recs"]
    return " ".join(r["explanation"] for r in recs), {c["cell"]: c["new"] for r in recs for c in r["changes"]}


TAX = [(2400, 10), (3100, 12), (1800, 10), (4200, 15), (2900, 12), (3600, 12), (5100, 15), (2200, 10), (2750, 12), (3900, 15)]


def tax_sheet(rate, tax=None):
    grid = [["Employee", "Gross", "Tax rate", "Tax"]] + [[f"E{k}", g, r, g * r / 100] for k, (g, r) in enumerate(TAX)]
    grid[5][2] = rate
    if tax is not None:
        grid[5][3] = tax
    return grid


def test_a_decimal_rate_among_points_is_never_written_at_the_scale_the_rows_rule_gives_but_asked():
    # AH-444 round 3: "0.12" among 10, 12, 15 under Gross x Rate / 100 = Tax: the rule gives 12, but a card never rescales
    # what was typed: it asks, naming 12. "12", which the rule gives as typed, gets its card
    words, written = grid_cards(tax_sheet("0.12"))
    assert "C6" not in written and 'Tax rate "0.12" is text' in words and "(12)" in words, (written, words)
    assert grid_cards(tax_sheet("12"))[1] == {"C6": "12"}


def rate_sheet(rates, typed, rule=lambda g, r: g * r / 100, at=4, head="Rate", times=1):
    """Gross, a Rate column and Tax = rule(Gross, Rate) (None: a Tax that follows no rule); row `at`'s Rate typed as text."""
    gross = [1200, 850, 640, 2300, 410, 975, 1500, 720, 1880, 560] * times
    rates = list(rates) * times
    grid = [["Item", "Gross", head, "Tax"]] + [[f"I{k}", g, r, round(rule(g, r), 2) if rule else 50 + k] for k, (g, r) in enumerate(zip(gross, rates))]
    grid[at + 1][2] = typed
    return grid


FRACTIONS = [0.10, 0.12, 0.15, 0.10, 0.12, 0.08, 0.15, 0.10, 0.12, 0.08]
LOW = [0.5, 1.25, 2.5, 0.75, 1.5, 2.0, 1.0, 1.75, 2.25, 1.25]


def test_a_rate_typed_at_the_other_scale_is_asked_and_one_the_rows_rule_gives_as_typed_gets_its_card():
    # AH-444 round 3: "12" among fractions where Tax = Gross x Rate gives 0.12 was written 0.12: now asked, naming 0.12
    words, written = grid_cards(rate_sheet(FRACTIONS, "12", lambda g, r: g * r))
    assert "C6" not in written and "(0.12)" in words, (written, words)
    assert grid_cards(rate_sheet(FRACTIONS, "0.12", lambda g, r: g * r))[1] == {"C6": "0.12"}
    # "0.75" among rates of 0.5-2.5 where Tax = Gross x Rate / 100 gives 0.75 as typed
    assert grid_cards(rate_sheet(LOW, "0.75", at=3))[1] == {"C5": "0.75"}


def test_a_rate_header_alone_reads_no_scale_and_a_percent_header_with_no_rule_asks_which_scale():
    # AH-444 round 3: "Rate", "Hourly Rate", an exchange rate: a number like any other, typed as it is where it lies in its column
    for head, rates, typed in (("Rate", FRACTIONS, "0.12"), ("Hourly Rate", [15, 18, 22, 30, 40, 25, 20, 35, 16, 28], "25"),
                               ("Exchange rate", [1.08, 1.15, 1.22, 1.35, 1.1, 1.2, 1.3, 1.12, 1.18, 1.25], "0.95"),
                               ("Interest Rate", [3.5, 4, 4.25, 5, 6, 4.5, 3.75, 5.5, 4, 4.75], "4.5")):
        words, written = grid_cards(rate_sheet(rates, typed, None, head=head))
        assert written == {"C6": typed}, (head, written, words)
    # "Tax %" says it is a percent: "12" among fractions is asked "12 or 0.12?" and "0.12" among them, which the column
    # confirms (AH-444 round 4), keeps its card, as "12" does among points
    words, written = grid_cards(rate_sheet(FRACTIONS, "12", None, head="Tax %"))
    assert "C6" not in written and ": 12 or 0.12?" in words, (written, words)
    assert grid_cards(rate_sheet(FRACTIONS, "0.12", None, head="Tax %"))[1] == {"C6": "0.12"}
    assert grid_cards(rate_sheet(POINTS, "12", None, head="Tax %"))[1] == {"C6": "12"}
    words, written = grid_cards(rate_sheet(POINTS, "0.12", None, head="Tax %"))
    assert "C6" not in written and ": 0.12 or 12?" in words, (written, words)


def test_a_text_number_far_outside_its_column_is_asked_with_no_value_and_one_inside_it_gets_its_card():
    # AH-444 round 4 (the r11 blocker): Rate "12" among 0.08-0.15 with no rule got a card for 12; an hourly "0.5" among 15-40
    # the same. The number as typed must lie in the column's range (half its smallest to twice its largest, 3+ numbers)
    for head, rates, typed, said in (("Rate", FRACTIONS, "12", "reads 12, but the rest of the column is 0.08 to 0.15"),
                                     ("Hourly Rate", [15, 18, 22, 30, 40, 25, 20, 35, 16, 28], "0.5", "reads 0.5, but the rest of the column is 15 to 40")):
        words, written = grid_cards(rate_sheet(rates, typed, None, head=head, times=2))
        assert "C6" not in written and said in words, (head, written, words)
    # AH-444 round 7: asked where the engine says the size is odd (20 rows); on 10 rows it says nothing and "0.5" is typed as it is
    assert grid_cards(rate_sheet([15, 18, 22, 30, 40, 25, 20, 35, 16, 28], "0.5", None, head="Hourly Rate"))[1] == {"C6": "0.5"}
    # one inside it keeps its card, and a 0 is no scale
    assert grid_cards(rate_sheet(FRACTIONS, "0.3", None))[1] == {"C6": "0.3"}
    assert grid_cards(rate_sheet(FRACTIONS, "0", None))[1] == {"C6": "0"}
    # a value the row's own rule gives is proven wherever it lies: Pay 2 / Hours 4 = 0.5 among rates of 15-30
    grid = [["Name", "Hours", "Rate", "Pay"], ["a", 8, 15, 120], ["b", 7, 20, 140], ["c", 6, 25, 150], ["d", 8, 30, 240], ["e", 4, "0.5", 2]]
    # AH-444 round 5: but the engine says this row's Pay 2 is "(maybe 200)": another part of the reason, so it is asked (it was written 0.5)
    assert "C6" not in grid_cards(grid)[1]
    out = js("""
const rows = [["a", 8, 15, 120], ["b", 7, 20, 140], ["c", 6, 25, 150], ["d", 8, 30, 240], ["e", 4, "0.5", 2]];
console.log(JSON.stringify(F.recommendFix(["Name", "Hours", "Rate", "Pay"], rows, 4, {}, 'Rate "0.5" is typed as text, so Excel\\'s SUM and AVERAGE skip it', 0, 0, {}, null, {}).changes.map((c) => c.new)));
""")
    assert out == ["0.5"], out
    # a money column is a column like any other: 200 among sales of 980-1750 is asked, 1200 keeps its card
    words, written = pane_cards(SALES + MORE_SALES, "200.00")
    assert "C5" not in written and "it reads 200, but the rest of the column is 980 to 1750" in words, (written, words)
    assert pane_cards(SALES, "1200.00")[1] == {"C5": "1200"}
    # with under 3 other numbers there is no range to go by: typed as it is (and "0.045" is never 45)
    out = js("""
const why = (c, v) => `${c} "${v}" is typed as text, so Excel's SUM and AVERAGE skip it`;
const card = (rows, v) => F.recommendFix(["Item", "Rate"], rows, rows.length - 1, {}, why("Rate", v), 0, 0, {}, null, {}).changes.map((c) => c.new);
console.log(JSON.stringify([card([["a", 0.12], ["b", 0.15], ["x", "12"]], "12"), card([["a", null], ["x", "0.045"]], "0.045")]));
""")
    assert out == [["12"], ["0.045"]], out


def test_a_rate_the_rows_rule_gives_neither_reading_of_is_asked_naming_what_it_gives():
    words, written = grid_cards(rate_sheet([10, 12, 15, 10, 12, 8, 15, 10, 12, 8], "21"))
    assert "C6" not in written and "(12)" in words, (written, words)


def test_a_row_a_rule_cannot_be_worked_on_is_left_out_of_it_and_never_puts_nan_in_a_question():
    # Gross 0: Tax / Gross is no value. Gross x Rate / 100 = Tax on 4 other rows makes Rate a percent, so "0.12" is asked
    grid = [["Item", "Gross", "Tax", "Rate"], ["a", 100, 12, 12], ["b", 200, 30, 15], ["c", 400, 40, 10], ["d", 50, 6, 12], ["e", 0, 0, "0.12"]]
    words, written = grid_cards(grid)
    assert "NaN" not in words and "D6" not in written and ": 0.12 or 12?" in words, (written, words)
    # with Gross 0 on every row nothing says Rate is a percent: "12" is typed as it is
    grid = [["Item", "Gross", "Tax", "Rate"], ["a", 0, 0, 12], ["b", 0, 0, 15], ["c", 0, 0, 10], ["d", 0, 0, 12], ["e", 0, 0, "12"]]
    words, written = grid_cards(grid)
    assert "NaN" not in words and written == {"D6": "12"}, (written, words)


def test_two_rules_on_the_row_that_give_two_values_are_asked_and_two_that_agree_with_the_text_give_its_card():
    # AH-444 round 3: Qty x Std rate = Rate gives 15 and Gross x Rate / 100 = Tax gives 12: no card for either reading
    cols = ["Item", "Qty", "Gross", "Std rate", "Rate", "Tax"]
    base = [["a", 1, 100, 10, 10, 10], ["b", 1, 200, 15, 15, 30], ["c", 1, 400, 12, 12, 48], ["d", 1, 50, 10, 10, 5], ["f", 1, 250, 12, 12, 30]]
    for typed in ("12", "0.12", "15"):
        words, written = grid_cards([cols] + base + [["e", 1, 300, 15, typed, 36]])
        assert "E7" not in written and "which is it?" in words, (typed, written, words)
    assert grid_cards([cols] + base + [["e", 1, 300, 12, "12", 36]])[1] == {"E7": "12"}


def js(code):
    """-> what a module run against the pane's features/fix.js prints"""
    url = "file:///" + os.path.join(os.path.dirname(__file__), "..", "..", "frontend", "features", "fix.js").replace("\\", "/")
    layout = url.replace("features/fix.js", "utils/layout.js")
    out = subprocess.run(["node", "--input-type=module", "-e", f"import * as F from {json.dumps(url)};\nimport * as L from {json.dumps(layout)};\n{code}"],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def test_a_row_the_pane_replaces_drops_what_it_worked_out_from_the_old_row():
    # AH-444 round 3: a rule worked out while row 1's Amount was a typo was read again after Accept fixed it: "63" kept a
    # card the fixed sheet's own rule (Qty x Price = 36) breaks. setRow (Accept, I fixed it, Undo) drops it
    out = js("""
const cols = ["Item", "Qty", "Price", "Amount"], why = 'Amount "63" is typed as text, so Excel\\'s SUM and AVERAGE skip it';
const rows = [["a", 3, 12, 36], ["b", 5, 8, 99], ["c", 2, 40, 30], ["d", 4, 9, "63"], ["e", 6, 11, 66], ["f", 7, 5, 35]];
const card = (rs) => F.recommendFix(cols, rs, 3, {}, why, 0, 0, {}, null, {}).changes.map((c) => c.new);
const before = card(rows);
F.setRow(rows, 1, ["b", 5, 8, 40]);
console.log(JSON.stringify([before, card(rows), card(rows.map((r) => [...r]))]));
""")
    # AH-444 round 5: two rows broken (b, c) leave the rule on 3 rows against 2: no question yet; once b is fixed it holds on 4 against 1
    assert out[0] == ["63"] and out[1] == [] and out[2] == [], out


def test_every_row_the_pane_replaces_goes_through_set_row():
    root = os.path.join(os.path.dirname(__file__), "..", "..", "frontend")
    for d, _, files in os.walk(root):
        if "node_modules" in d:
            continue
        for f in files:
            if f.endswith(".js"):
                text = io.open(os.path.join(d, f), encoding="utf-8").read()
                assert not re.search(r"lastScan\.rows\[[^\]]+\]\s*=[^=]", text), f
    fix = io.open(os.path.join(root, "features", "fix.js"), encoding="utf-8").read()
    assert fix.count("setRow(state.lastScan.rows, f.i,") == 3


def test_text_that_breaks_its_own_rows_rule_is_asked_with_the_value_the_rule_gives_and_text_that_keeps_it_gets_its_card():
    def sheet(amount):
        grid = [["Item", "Qty", "Price", "Amount"]] + [[f"P{k}", q, p, q * p] for k, (q, p) in enumerate([(3, 12), (5, 8), (2, 40), (4, 9), (6, 11), (7, 5)])]
        grid[4][3] = amount  # Qty 4 x Price 9 = 36
        return grid
    words, written = grid_cards(sheet("63"))
    assert "D5" not in written and 'Amount "63" is text' in words and "(36)" in words, (written, words)
    words, written = grid_cards(sheet("36"))
    assert written.get("D5") == "36", (written, words)


GROSS = [1200, 850, 640, 2300, 410, 975, 1500, 720, 1880, 560]
POINTS = [10, 12, 15, 10, 12, 8, 15, 10, 12, 8]


def typed_sheet(head, vals, typed, at=4, times=1):
    """Item, Gross, `head` (vals, row `at` typed as text) and a Note: no rule on any row. `times` over: the engine
    (AH-444 round 7) is the judge of size, and it says nothing on 10 rows of some columns, while 20 rows give it a limit."""
    grid = [["Item", "Gross", head, "Note"]] + [[f"I{k}", g, v, f"n{k}"] for k, (g, v) in enumerate(zip(GROSS * times, vals * times))]
    grid[at + 1][2] = typed
    return grid


def test_a_text_number_outside_its_column_is_asked_with_no_value_whatever_its_header():
    # AH-444 round 4 (reviewer 16): Commission, Margin, Discount, VAT, Ratio, Weight, Markup, Yield were not on the header list
    # and "12" among 0.08-0.15 was written 12. Every column is confirmed by the rest of it, not by its header
    for head in ("Rate", "Commission", "Margin", "Discount", "VAT", "Ratio", "Weight", "Markup", "Yield", "Corporate Sales"):
        words, written = grid_cards(typed_sheet(head, FRACTIONS, "12"))
        assert "C6" not in written and "reads 12, but the rest of the column is 0.08 to 0.15" in words, (head, written, words)
    for head in ("Rate", "Commission", "Margin", "Discount", "Markup"):
        words, written = grid_cards(typed_sheet(head, POINTS, "0.12"))
        assert "C6" not in written and "reads 0.12, but the rest of the column is 8 to 15" in words, (head, written, words)
    for head, vals, typed, said in (("Hrs", [7.5, 8, 8, 7, 8.5, 8, 7.5, 8, 9, 8], "80", "reads 80, but the rest of the column is 7 to 9"),
                                    ("Units", [2, 3, 1, 4, 2, 5, 3, 2, 1, 4], "300", "reads 300, but the rest of the column is 1 to 5"),
                                    ("FX", [1.08, 1.15, 1.2, 1.1, 1.12, 1.3, 1.18, 1.25, 1.22, 1.09], "108", "reads 108, but the rest of the column is 1.08 to 1.3"),
                                    ("Amount", [980, 1250, 1430, 1100, 1750, 1320, 1010, 1600, 1200, 1500], "200", "reads 200, but the rest of the column is 980 to 1750"),
                                    ("Separate charges", [980, 1250, 1430, 1100, 1750, 1320, 1010, 1600, 1200, 1500], "200", "reads 200, but the rest of the column is 980 to 1750")):
        words, written = grid_cards(typed_sheet(head, vals, typed, times=2))  # AH-444 round 7: the engine's size doubt, on 20 rows
        assert "C6" not in written and said in words, (head, typed, written, words)
    # inside it, the card keeps its value
    for head, vals, typed in (("Commission", FRACTIONS, "0.12"), ("Margin", POINTS, "12"), ("Corporate Sales", [980, 1250, 1430, 1100, 1750, 1320, 1010, 1600, 1200, 1500], "1200")):
        assert grid_cards(typed_sheet(head, vals, typed))[1] == {"C6": typed}, head


def test_a_percent_text_is_confirmed_at_the_value_it_would_be_written_as_not_taken_as_it_reads():
    # AH-444 round 4: "0.12%" among points of 8-15 would be written 0.12; "1200%" 1200; "120%" among fractions 1.2
    for head, vals, typed, said in (("Rate", POINTS, "0.12%", "reads 0.12, but the rest of the column is 8 to 15"),
                                    ("Rate", POINTS, "1200%", "reads 1200, but the rest of the column is 8 to 15"),
                                    ("Tax %", POINTS, "0.12%", "reads 0.12, but the rest of the column is 8 to 15"),
                                    ("Rate", FRACTIONS, "120%", "reads 1.2, but the rest of the column is 0.08 to 0.15"),
                                    ("Rate", FRACTIONS, "0.12%", "reads 0.0012, but the rest of the column is 0.08 to 0.15")):
        words, written = grid_cards(typed_sheet(head, vals, typed))
        assert "C6" not in written and said in words, (head, typed, written, words)
    # inside the column's range the same text keeps its card
    assert grid_cards(typed_sheet("Rate", POINTS, "12%"))[1] == {"C6": "12"}
    assert grid_cards(typed_sheet("Rate", FRACTIONS, "12%"))[1] == {"C6": "0.12"}


def test_a_rule_is_found_whatever_pattern_the_sheet_repeats():
    # AH-444 round 4: the sample of 500 rows was every floor(s*n/500)th: on a sheet whose detail lines sit on every 2nd row it
    # met only the memo lines and found no rule, so "63" where Qty x Price = 36 was written. Only rows holding the numbers count
    out = js("""
const why = 'Amount "63" is typed as text, so Excel\\'s SUM and AVERAGE skip it', cols = ["Item", "Qty", "Price", "Amount"];
const run = (n) => {
  const rows = [];
  for (let k = 0; k < n / 2; k++) {
    rows.push([`memo for line ${k}`, null, null, null]);
    const q = 1 + (k % 9), p = 3 + (k % 13);
    rows.push([`P${k}`, q, p, q * p]);
  }
  const i = 2 * 101 + 1; rows[i] = ["P101", 4, 9, "63"];
  const r = F.recommendFix(cols, rows, i, {}, why, 0, 0, {}, null, {});
  return { n, writes: r.changes.map((c) => c.new), words: r.explanation };
};
console.log(JSON.stringify([run(400), run(1000), run(1002), run(2000), run(4000)]));
""")
    for r in out:
        assert r["writes"] == [] and "(36)" in r["words"], r


def test_many_cards_on_a_big_sheet_stay_fast():
    # AH-444 round 4: 20,000 rows x 60 columns, 30 cards: the old full read took 11 s; the sample of rows holding the numbers is well under 3 s
    out = js("""
const w = 60, n = 20000, cols = Array.from({ length: w }, (_, c) => `C${c}`);
const rows = Array.from({ length: n }, (_, k) => cols.map((_, c) => (c % 7 === 6 ? `t${k}` : 1 + ((k * 7 + c * 13) % 97))));
const cards = [];
for (let s = 0; s < 30; s++) { const i = 100 + s * 600, j = 2 + s; rows[i][j] = "50"; cards.push([i, j]); }
const t0 = Date.now();
for (const [i, j] of cards) F.recommendFix(cols, rows, i, {}, `C${j} "50" is typed as text, so Excel's SUM and AVERAGE skip it`, 0, 0, {}, null, {});
console.log(JSON.stringify(Date.now() - t0));
""")
    assert out < 3000, out


def test_a_table_is_read_by_its_own_rows_and_never_those_of_the_tables_beside_it():
    # AH-444 round 4: asSheet joins the tables into one rows array: Table A's Rate (0.08-0.15) with "12" was pooled with Table B's
    # Amount (5-480) and written 12. Each card reads its own table: the table's offset and length ride on the call
    out = js("""
// AH-444 round 7: the size doubt is the engine's, so the reason carries it; the table's own rows say what the column is
const why = (c, v, size) => `${c} "${v}" is typed as text, so Excel's SUM and AVERAGE skip it` + (size ? `; ${c} weird limit is ${size}; this is ${v}` : "");
const FR = [0.10, 0.12, 0.15, 0.10, 0.12, 0.08, 0.15, 0.10];
const mk = (typedB) => {
  const A = { columns: ["Item", "Rate"], rows: FR.map((r, k) => [`I${k}`, r]), startRow: 0, startCol: 0 };
  A.rows[4][1] = "12";
  const B = { columns: ["Vendor", "Amount"], rows: [5, 40, 120, 300, 480, 75, 260, 90].map((x, k) => [`V${k}`, x]), startRow: 12, startCol: 0 };
  if (typedB) B.rows[4][1] = typedB;
  return [A, B];
};
const card = (t, i, c, v, size) => F.recommendFix(t.columns, t.rows, i, {}, why(c, v, size), t.startRow, t.startCol, {}, null, {}, undefined, t.o ?? 0, null, t.n);
const [A] = mk(), s = L.asSheet(mk(), { sheet: "S" });
const a = card(L.place(s, 4), 4, "Rate", "12", 0.3);
const [, B2] = mk("100"), s2 = L.asSheet([mk()[0], B2], { sheet: "S" });
const b = card(L.place(s2, 12), 12, "Amount", "100");
const [, B3] = mk("9000"), s3 = L.asSheet([mk()[0], B3], { sheet: "S" });
const c = card(L.place(s3, 12), 12, "Amount", "9000", 900);
console.log(JSON.stringify({ a: [a.changes, a.explanation], b: b.changes.map((x) => x.new), c: [c.changes, c.explanation] }));
""")
    assert out["a"][0] == [] and "reads 12, but the rest of the column is 0.08 to 0.15" in out["a"][1], out
    assert out["b"] == ["100"] and out["c"][0] == [] and "reads 9000, but the rest of the column is 5 to 300" in out["c"][1], out


def test_the_pane_hands_each_table_its_length_with_its_offset():
    root = os.path.join(os.path.dirname(__file__), "..", "..", "frontend")
    for f in (("features", "ask.js"), ("features", "ready.js"), ("pages", "fix.js")):
        text = io.open(os.path.join(root, *f), encoding="utf-8").read()
        assert "t.o, r.choices, t.n)" in text, f


def test_a_maybe_in_the_engines_reason_that_names_another_value_forces_a_question():
    # AH-444 round 4: where the engine says this is 12 (maybe 0.12) the number as typed is no sure card, in range or not, with
    # or without 3 other numbers; a maybe that names the value written, or none, leaves the card
    out = js("""
const why = (m) => `Rate "12" is typed as text, so Excel's SUM and AVERAGE skip it` + (m ? `; Rate weird limit is 20; this is 12 (maybe ${m})` : "");
const card = (rows, m) => { const r = F.recommendFix(["Item", "Rate"], rows, rows.length - 1, {}, why(m), 0, 0, {}, null, {}); return [r.changes.map((c) => c.new), r.explanation]; };
const many = [["a", 10], ["b", 12], ["c", 15], ["d", 9], ["x", "12"]], few = [["a", 10], ["x", "12"]];
console.log(JSON.stringify([card(many, "0.12"), card(many, ""), card(many, "12"), card(few, "0.12"), card(few, "")]));
""")
    for k in (0, 3):
        assert out[k][0] == [] and "reads two ways: 12 or 0.12?" in out[k][1], out[k]
    # AH-444 round 7: no size part, no doubt; a size part for this column asks even where its maybe names the value written
    assert out[1][0] == ["12"] and out[4][0] == ["12"] and out[2][0] == [], out
    assert "12 or 12" not in out[2][1] and "it reads 12, but" in out[2][1], out[2]


def test_a_rule_is_found_where_the_columns_numbers_overlap_on_a_few_rows_a_sample_would_miss():
    # AH-444 round 4: Qty on rows 0-3 of every 8, Price on 0, 1 and 3, Amount on 2 and 3: all three only on row 3. The even stride
    # through the shortest list lands only where Price is blank. A sample that finds under 20 rows holding all the numbers reads them all
    out = js("""
const why = 'Amount "63" is typed as text, so Excel\\'s SUM and AVERAGE skip it', cols = ["Item", "Qty", "Price", "Amount"];
const rows = Array.from({ length: 8000 }, (_, r) => {
  const q = 1 + (r % 9), p = 3 + (r % 13), m = r % 8;
  return [`R${r}`, m < 4 ? q : null, [0, 1, 3].includes(m) ? p : null, m === 3 ? q * p : m === 2 ? 7 : null];
});
rows.push(["R8000", null, null, 7]); // Amount holds 2,000 numbers besides the text, so the stride is exactly 4 along its list, up to the text's row
const i = 8 * 999 + 3; rows[i] = ["P101", 4, 9, "63"];
const r = F.recommendFix(cols, rows, i, {}, why, 0, 0, {}, null, {});
console.log(JSON.stringify({ writes: r.changes.map((c) => c.new), words: r.explanation }));
""")
    assert out["writes"] == [] and "(36)" in out["words"], out


def test_a_header_is_matched_by_its_words_never_inside_one():
    # AH-444 round 4: "Overpercent" is no percent header: "12" among fractions is asked what the column says, not "12 or 0.12?"
    words, written = grid_cards(typed_sheet("Overpercent", FRACTIONS, "12"))
    assert "C6" not in written and "reads 12, but the rest of the column is 0.08 to 0.15" in words, (written, words)
    words, written = grid_cards(typed_sheet("Tax percent", FRACTIONS, "12"))
    assert "C6" not in written and ": 12 or 0.12?" in words, (written, words)


# AH-444 round 5: a number typed as text is written only where NOTHING else on the row disagrees with it
def rb_ledger():
    bal, grid = 1000, [["Date", "Description", "Debit", "Credit", "Balance"]]
    for k, (d, c) in enumerate([(0, 90), (250, 0), (0, 130), (300, 0), (0, 75), (410, 0), (0, 50), (120, 0), (0, 90), (80, 0), (0, 130), (250, 0)]):
        bal += d - c
        grid.append([f"2024-02-{k + 1:02d}", f"e{k}", d, c, bal])
    return grid


def amount_ledger():
    bal, grid = 500, [["Date", "Memo", "Amount", "Balance"]]
    for k, a in enumerate([200, -50, 300, -120, 75, -60, 410, -30, 90, -200, 60, -45]):
        bal += a
        grid.append([f"d{k}", f"m{k}", a, bal])
    return grid


def test_a_running_balance_typed_as_text_that_does_not_follow_the_row_above_is_asked_never_written():
    # the row above says 1255: "1610" and "1511" were written as typed
    for typed in ("1610", "1511"):
        grid = rb_ledger()
        grid[5][4] = typed  # the true balance is 1255
        words, written = grid_cards(grid)
        assert "E6" not in written and f'Balance "{typed}" is text' in words and "1255" in words, (typed, written, words)
    grid = rb_ledger()
    grid[5][4] = "1255"
    assert grid_cards(grid)[1].get("E6") in (None, "1255")


def test_an_amount_typed_as_text_that_the_engine_says_is_two_digits_swapped_is_asked_never_written():
    grid = amount_ledger()
    grid[4][2] = "-210"  # -120 is what the Balance carries on from
    words, written = grid_cards(grid)
    assert "C5" not in written and 'Amount "-210" is text' in words and "-120" in words, (written, words)


def test_a_debit_typed_as_text_that_breaks_the_running_balance_is_asked_never_written():
    for typed in ("250", "350"):
        grid = rb_ledger()
        grid[5][2] = typed  # the row's Balance carries on from 300
        words, written = grid_cards(grid)
        assert "C6" not in written and f'Debit "{typed}" is text' in words, (typed, written, words)


def test_an_amount_typed_as_text_that_a_totals_row_says_may_be_the_slip_is_asked_never_written():
    grid = [["Item", "Amount"]] + [[f"I{k}", v] for k, v in enumerate([120, 340, 75, 210, 98, 160])] + [["Total", 1003]]
    grid[3][1] = "57"  # 75 is what the total says
    words, written = grid_cards(grid)
    assert "B4" not in written and 'Amount "57" is text' in words, (written, words)


def test_text_that_breaks_a_rule_holding_on_most_rows_is_asked_even_where_two_other_rows_break_it_too():
    # the strict rule set drops a rule at its 2nd failure: two broken rows beside "61" (Qty 2 x Price 8 = 16 it is not) let it be written
    lines = [(3, 12), (5, 8), (2, 40), (4, 9), (6, 11), (7, 5), (2, 8), (9, 6), (3, 7), (5, 5), (4, 12), (8, 3)]
    grid = [["Item", "Qty", "Price", "Amount"]] + [[f"P{k}", q, p, q * p] for k, (q, p) in enumerate(lines)]
    grid[2][3] += 10
    grid[9][3] *= 10
    for typed, right in (("61", 16), ("39", 30), ("17", 16)):
        g = [r[:] for r in grid]
        g[7][3] = typed  # Qty 2 x Price 8
        if typed == "39":
            g[7][1], g[7][2] = 5, 6
        words, written = grid_cards(g)
        assert "D8" not in written and f'Amount "{typed}" is text' in words, (typed, written, words)
    # the same rule, clean beside the text that keeps it: still its card
    g = [r[:] for r in grid]
    g[2][3] -= 10
    g[9][3] //= 10
    g[7][3] = "16"
    assert grid_cards(g)[1].get("D8") == "16"


def test_a_rule_holding_on_most_sampled_rows_of_a_big_sheet_asks_where_two_rows_break_it():
    out = js("""
const C = ["Item", "Qty", "Price", "Amount"], rows = Array.from({ length: 3000 }, (_, k) => { const q = 1 + (k * 7) % 9, p = 3 + (k * 5) % 11; return [`I${k}`, q, p, q * p]; });
rows[17][3] += 1; rows[2900][3] += 2; rows[1501][3] = String(rows[1501][3] + 9);
const r = F.recommendFix(C, rows, 1501, {}, `Amount "${rows[1501][3]}" is typed as text, so Excel's SUM and AVERAGE skip it`, 0, 0, {}, null, {});
console.log(JSON.stringify([r.changes.map((c) => c.new), r.explanation]));
""")
    assert out[0] == [] and "another value" in out[1], out


def test_a_likely_in_the_engines_reason_that_names_another_value_forces_a_question_as_a_maybe_does():
    out = js("""
const why = (m) => `Tax "11" is typed as text, so Excel's SUM and AVERAGE skip it` + (m ? `; Tax weird limit is 20; this is 11${m}` : "");
const rows = [[1, 10], [2, 12], [3, 9], [4, "11"], [5, 14]];
const card = (m) => { const r = F.recommendFix(["Item", "Tax"], rows, 3, {}, why(m), 0, 0, {}, null, {}); return [r.changes.map((c) => c.new), r.explanation]; };
console.log(JSON.stringify([card(" (likely 1.1)"), card(" (likely 11)"), card("")]));
""")
    assert out[0][0] == [] and "11 or 1.1?" in out[0][1], out
    assert out[1][0] == [] and out[2][0] == ["11"], out


def test_a_text_number_whose_sign_differs_from_every_other_number_of_its_column_is_asked():
    out = js("""
const why = (v) => `Amount "${v}" is typed as text, so Excel's SUM and AVERAGE skip it`;
const mk = (v, others) => [...others.map((x, k) => [k, x]), [9, v]];
const card = (v, others) => { const rows = mk(v, others), r = F.recommendFix(["Item", "Amount"], rows, rows.length - 1, {}, why(v), 0, 0, {}, null, {}); return [r.changes.map((c) => c.new), r.explanation]; };
console.log(JSON.stringify([card("(132)", [120, 140, 125, 130]), card("(132)", [120, -140, 125, 130]), card("(132)", [120]), card("(132)", []), card("-132", [-120, -140, -125, -130]), card("132", [-120, -140, -125, -130]), card("132", [-120, -140, -125, 120])]));
""")
    assert out[0][0] == [] and "(-132)" not in out[0][1] and "Amount \"(132)\" is text" in out[0][1], out
    assert out[1][0] == ["-132"] and out[4][0] == ["-132"], out
    assert out[2][0] == [] and "every other number in this column is positive" in out[2][1], out
    assert out[3][0] == ["-132"], out
    assert out[5][0] == [], out
    assert out[6][0] == ["132"], out  # one other number of the sign keeps it no odd one


def test_a_part_about_a_longer_column_that_starts_with_this_columns_name_names_no_value_of_this_column():
    # "Tax Rate ... (maybe 0.07)" is Tax Rate's, never Tax's: the question for Tax never offers 0.07 as a reading of it
    out = js("""
const C = ["Item", "Tax", "Tax Rate"], rows = [[1, 10, 0.07], [2, 12, 0.08], [3, 9, 0.07], [4, "11", 0.07], [5, 14, 0.09]];
const why = `Tax "11" is typed as text, so Excel's SUM and AVERAGE skip it; Tax Rate weird limit is 0.2; this is 7 (maybe 0.07)`;
const r = F.recommendFix(C, rows, 3, {}, why, 0, 0, {}, null, {});
console.log(JSON.stringify([r.changes.map((c) => c.new), r.explanation]));
""")
    assert out[0] == [] and "0.07?" not in out[1] and "11 or 0.07" not in out[1] and 'Tax "11" is text' in out[1], out


def test_any_other_part_of_the_reason_but_the_cells_own_typed_part_and_size_limit_part_forces_a_question():
    out = js("""
const rows = [[1, 10], [2, 12], [3, 9], [4, "11"], [5, 14]], own = `Amount "11" is typed as text, so Excel's SUM and AVERAGE skip it`;
const card = (extra) => { const r = F.recommendFix(["Item", "Amount"], rows, 3, {}, own + extra, 0, 0, {}, null, {}); return [r.changes.map((c) => c.new), r.explanation]; };
console.log(JSON.stringify([card(""), card("; Amount weird limit is 20; this is 11"), card("; Amount 11 has a minus sign: Total = 5"), card("; Item 7 is odd"), card("; Amount 11 leaves 3 (likely 8)")]));
""")
    # AH-444 round 7: this column's own size part is the engine's size doubt: asked (it was written 11)
    assert out[0][0] == ["11"] and out[1][0] == [] and "past what is usual" in out[1][1], out
    for k in (2, 3, 4):
        assert out[k][0] == [] and 'Amount "11" is text' in out[k][1], (k, out[k])


def test_a_rule_holding_on_only_two_other_rows_is_no_rule_to_ask_by():
    # AH-444 round 5: the looser set still wants 3+ other rows: Qty x Price = Amount on 2 rows beside "63" (range-confirmed by 3 numbers) is no proof
    out = js("""
const rows = [["a", 3, 12, 36], ["b", 5, 8, 40], ["c", null, null, 60], ["d", 4, 9, "63"]];
const r = F.recommendFix(["Item", "Qty", "Price", "Amount"], rows, 3, {}, 'Amount "63" is typed as text, so Excel\\'s SUM and AVERAGE skip it', 0, 0, {}, null, {});
console.log(JSON.stringify(r.changes.map((c) => c.new)));
""")
    assert out == ["63"], out
    # AH-444 round 9: and with a third row that holds all its numbers but gives the rule no value (Tax / Base with Base 0): the
    # rule holds on 2 of 3 rows, a share of 67% with none broken, and is still no rule to ask by
    out = js("""
const rows = [["a", 2, 10, 5], ["b", 4, 20, 5], ["c", 0, 7, 60], ["d", 5, 30, "63"]];
const r = F.recommendFix(["Item", "Base", "Tax", "Amount"], rows, 3, {}, `Amount "63" is typed as text, so Excel's SUM and AVERAGE skip it`, 0, 0, {}, null, {});
console.log(JSON.stringify(r.changes.map((c) => c.new)));
""")
    assert out == ["63"], out


THREE = [(2, 10, 5), (3, 8, 4), (1, 50, 6), (4, 12, 5), (5, 9, 3), (2, 30, 7), (6, 4, 2)]


def three_sheet(rule, typed, at=3, head="Total"):
    """Item, Qty, Price, Ship and a Total = rule(q, p, s) on every row; row `at`'s Total typed as text."""
    grid = [["Item", "Qty", "Price", "Ship", head]] + [[f"I{k}", q, p, s, rule(q, p, s)] for k, (q, p, s) in enumerate(THREE)]
    grid[at + 1][4] = typed
    return grid


def test_text_that_breaks_a_three_column_rule_the_rows_keep_is_asked_naming_the_value_and_text_that_keeps_it_gets_its_card():
    # AH-444 round 6: Total = Qty x Price + Ship on every row; "35" sits in the column's range with no two-column rule to
    # say otherwise, and was written where the row's own numbers give 53. Three-column rules only ever ask, never confirm
    for rule, typed, right in ((lambda q, p, s: q * p + s, "35", 53), (lambda q, p, s: q + p + s, "31", 21), (lambda q, p, s: (q + p) * s, "88", 80)):
        words, written = grid_cards(three_sheet(rule, typed))
        assert "E5" not in written and f'Total "{typed}" is text' in words and f"({right})" in words, (typed, written, words)
        assert grid_cards(three_sheet(rule, str(right)))[1] == {"E5": str(right)}


def test_a_three_column_rule_holding_on_only_two_other_rows_or_not_on_twice_as_many_as_break_it_is_no_rule_to_ask_by():
    # AH-444 round 6: the three-column set keeps the two-column set's terms: 3+ other rows, and more than twice as many as break it
    def ask(held, broken):
        others = [["b", 2, 10, 5, 25], ["c", 3, 8, 4, 28], ["d", 1, 50, 6, 56], ["e", 5, 9, 3, 48], ["f", 2, 30, 7, 67], ["g", 6, 4, 2, 26]][: held + broken]
        for r in others[held:]:
            r[4] += 9
        rows = [["a", 4, 12, 5, "35"]] + others
        return js("""
const r = F.recommendFix(["Item", "Qty", "Price", "Ship", "Total"], %s, 0, {}, `Total "35" is typed as text, so Excel's SUM and AVERAGE skip it`, 0, 0, {}, null, {});
console.log(JSON.stringify(r.changes.map((c) => c.new)));
""" % json.dumps(rows))
    assert ask(6, 0) == [] and ask(3, 1) == [], "3+ other rows, more than twice as many as break it: asked"
    assert ask(2, 0) == ["35"], "only 2 other rows"
    # every one of the three columns holds numbers on 4 rows, but only 2 rows hold all three: the rule has 2 other rows
    rows = [["a", 4, 12, 5, "35"], ["b", 2, 10, 5, 25], ["c", 3, 8, 4, 28], ["d", 1, 50, "n", 40], ["e", 5, 9, "n", 45], ["f", 2, "n", 7, 50], ["g", 6, "n", 2, 30]]
    out = js("""
const r = F.recommendFix(["Item", "Qty", "Price", "Ship", "Total"], %s, 0, {}, `Total "35" is typed as text, so Excel's SUM and AVERAGE skip it`, 0, 0, {}, null, {});
console.log(JSON.stringify(r.changes.map((c) => c.new)));
""" % json.dumps(rows))
    assert out == ["35"], out
    assert ask(3, 2) == ["35"], "3 held against 2 broken is not more than twice"


# AH-444 round 7: the engine's judgment, not the pane's own, says whether a text number is odd; shapes from the real student ledgers
def journal(typed_debit, credit=None, at=9):
    """Eight two-line entries (Entry, Date, Account, Debit, Credit); line `at` (the 5th entry's debit) typed as text, and
    its credit line changed to `credit` where given."""
    grid = [["Entry", "Date", "Account", "Debit", "Credit"]]
    for n, (a, d, c) in enumerate([(100, "Cash", "Rent"), (250, "Cash", "Sales"), (75, "Supplies", "Cash"), (310, "Bank", "Sales"),
                                   (200, "Equip", "Cash"), (90, "Cash", "Fees"), (500, "Bank", "Loan"), (120, "Rent", "Cash")], 1):
        grid += [[n, f"2024-12-{n:02d}", d, a, ""], [n, f"2024-12-{n:02d}", c, "", a]]
    grid[at][3] = typed_debit
    if credit is not None:
        grid[at + 1][4] = credit
    return grid


def test_an_entry_gap_that_another_cells_sign_makes_does_not_stop_the_text_debit_in_it_and_one_this_cell_could_close_alone_does():
    # real ledger: Debit "200.00" in an entry that adds to Debit 200 and Credit -200, off by 400: the credit's sign is the
    # slip, and no positive debit closes the gap, so the card types 200. Against a Credit of 3400 the debit could be 3400: asked
    words, written = grid_cards(journal("200.00", -200))
    assert written == {"D10": "200"} and "Accept types the number 200" in words, (written, words)
    words, written = grid_cards(journal("200.00", 3400))
    assert "D10" not in written and 'Debit "200.00" is text' in words and "does not agree" in words, (written, words)


def test_a_money_text_number_the_engine_raises_no_size_doubt_about_is_typed_as_it_is_with_no_range_check_of_the_panes_own():
    # real ledgers: bank amount "4500.00" among 42.9-1850, journal debit "167000.00" among 10000-42000, dr "2000.00" among
    # 17500-84300 were all asked "outside the column range" where the engine said nothing about their size
    bank = [["Date", "Description", "Amount"]] + [[f"2024-03-{k + 1:02d}", f"pay {k}", v] for k, v in enumerate(
        [42.9, 310.5, 1850, 220, 95.25, 640, 1200, 75, 430.8, 980, 150, 560])]
    bank[6][2] = "4500.00"
    assert grid_cards(bank)[1] == {"C7": "4500"}
    ledger = [["Entry", "Account", "Debit", "Credit"]]
    for k, v in enumerate([10000, 12500, 42000, 33000, 21000, 15000, 26000, 38000]):
        ledger += [[k + 1, "Cash", v, ""], [k + 1, "Revenue", "", v]]
    ledger[5][2] = "167000.00"
    ledger[6][3] = 167000
    assert grid_cards(ledger)[1] == {"C6": "167000"}


def test_a_size_part_of_the_engine_for_this_column_asks_and_one_for_another_column_or_an_entry_gap_it_cannot_close_does_not():
    out = js("""
const rows = [["Q1", 1, 900], ["Q2", 2, 950], ["Q3", 3, 880], ["Q4", "4.00", 910]], own = `record_fiscal_quarter "4.00" is typed as text, so Excel's SUM and AVERAGE skip it`;
const cols = ["Line", "record_fiscal_quarter", "Revenue"];
const card = (extra) => { const r = F.recommendFix(cols, rows, 3, {}, own + extra, 0, 0, {}, null, {}); return [r.changes.map((c) => c.new), r.explanation]; };
console.log(JSON.stringify([card(""), card("; Revenue weird limit is 100; this is 910"), card("; Revenue 910 is above its usual limit of 100, and no other value is too"),
  card("; record_fiscal_quarter weird limit is 3; this is 4"), card("; record_fiscal_quarter 4 is above its usual limit of 3, and no other value is too"),
  card("; Revenue weird limit is 100; this is 910 (maybe 91)")]));
""")
    assert out[0][0] == ["4"] and out[1][0] == ["4"] and out[2][0] == ["4"], out  # another column's size limit blocks nothing
    for k in (3, 4):  # this column's own: asked
        assert out[k][0] == [] and 'record_fiscal_quarter "4.00" is text' in out[k][1], (k, out[k])
    assert out[5][0] == [], out  # but another cell's own maybe is another value of this row


def test_a_running_balance_break_on_this_row_or_a_part_naming_this_column_still_asks_where_other_parts_do_not():
    out = js("""
const rows = [[1, 100, 100], [2, 150, 250], [3, 120, 370], [4, "200.00", 600]], own = `Debit "200.00" is typed as text, so Excel's SUM and AVERAGE skip it`;
const card = (extra) => { const r = F.recommendFix(["Entry", "Debit", "Balance"], rows, 3, {}, own + extra, 0, 0, {}, null, {}); return [r.changes.map((c) => c.new), r.explanation]; };
console.log(JSON.stringify([card("; Balance 600 does not follow the row above (370), so it starts from 570"), card("; Debit 200 looks like 20 with a zero added"),
  card("; The lines of Entry 4 add to Debit 200 and Credit -200, off by 400"), card("; The lines of Entry 4 add to Debit 200 and Credit 3400, off by 3200"),
  card("; The lines of Entry 4 add to Debit 200 and Credit 100, off by 100"), card("; The lines of Entry 4 add to Credit 600 and Debit 200, off by 400"),
  card("; Qty 3, Price 4 and Total 99 do not add up: Qty = Price + Total, off by 5"), card("; Debit 0, Credit 5 and Balance 1 do not add up: Debit = Credit + Balance, off by 4")]));
""")
    assert out[0][0] == [] and out[1][0] == [], out
    assert out[2][0] == ["200"], out  # -200 is no reading of a debit
    assert out[3][0] == [] and out[4][0] == [], out  # 3400, and 100: readings that balance it
    assert out[5][0] == [], out  # Credit named first: the debit that balances against 600 is 600
    assert out[6][0] == ["200"] and out[7][0] == [], out  # a "do not add up" gap blocks only where this column is one of its three


def test_a_looser_rule_that_leans_on_a_year_or_an_id_column_is_no_reason_to_ask_and_one_on_real_columns_is():
    # real ledgers: record_calendar_year "2026.00" asked "(31334.25 or -27282.25)", a Credit "6100.00" asked "(-11900)": rules over
    # a year or an entry-number column that held by chance. Two other rows break Amount = Base + Other, so the strict rule is
    # gone and only the looser set is left. Other: real numbers, a header that says no/period, a constant whole number, years
    out = js("""
const why = `Amount "6100" is typed as text, so Excel's SUM and AVERAGE skip it`;
const mk = (other) => [[10, 5], [20, 8], [30, 3], [12, 7], [40, 1], [8, 2], [5, 5], [6, 6]].map(([b, t], k) => [`r${k}`, b, other(t, k), k >= 6 ? 99 : b + other(t, k)])
  .concat([["x", 7, other(4, 8), "6100"]]);
const card = (head, other) => { const rows = mk(other); return F.recommendFix(["Item", "Base", head, "Amount"], rows, rows.length - 1, {}, why, 0, 0, {}, null, {}).changes.map((c) => c.new); };
console.log(JSON.stringify([card("Tax", (t) => t), card("Entry no", (t) => t), card("Period", (t) => t), card("Fee", () => 7), card("Fee", (t, k) => 2000 + k * 3), card("Fee", (t, k) => 2026)]));
""")
    assert out[0] == [], out  # real columns: the rule most rows keep gives another value
    assert out[1] == ["6100"] and out[2] == ["6100"], out  # a header that says no / period
    assert out[3] == ["6100"] and out[4] == ["6100"] and out[5] == ["6100"], out  # a constant whole number; every value 1900-2100


def test_a_looser_rule_holds_on_60_percent_of_the_rows_that_hold_all_its_numbers():
    def ask(zero_rows):
        rows = [["a", 2, 10, 5], ["b", 4, 20, 5], ["c", 5, 30, 6], ["d", 8, 16, 2], ["e", 10, 50, 5], ["f", 1, 3, 99], ["g", 2, 9, 98]]
        rows += [["z", 0, 4, 7]] * zero_rows + [["x", 3, 12, "6100"]]
        return js("""
const r = F.recommendFix(["Item", "Base", "Tax", "Amount"], %s, %d, {}, `Amount "6100" is typed as text, so Excel's SUM and AVERAGE skip it`, 0, 0, {}, null, {});
console.log(JSON.stringify(r.changes.map((c) => c.new)));
""" % (json.dumps(rows), len(rows) - 1))
    assert ask(1) == [], "Amount = Tax / Base holds on 5 of 8 rows that hold all the numbers (62%): it asks (4)"
    assert ask(4) == ["6100"], "5 of 11 rows (45%): no rule to ask by"


def test_a_value_the_rows_own_rule_gives_and_a_zero_stay_cards_beside_a_size_part_and_a_percent_column_under_3_numbers_asks_which_scale():
    # AH-444 round 7: the engine's size part asks only where nothing proves the value (a rule the row keeps gives exactly it;
    # a 0 is no size), and a percent column with under 3 other numbers has no scale to go by: "12 or 0.12?"
    out = js("""
const size = (c, v) => `${c} "${v}" is typed as text, so Excel's SUM and AVERAGE skip it; ${c} weird limit is 1; this is ${v}`;
const pay = [["a", 8, 15, 120], ["b", 7, 20, 140], ["c", 6, 25, 150], ["d", 8, 30, 240], ["e", 4, "0.5", 2]];
const rate = [["a", 0.1], ["b", 0.12], ["c", 0.15], ["x", "0"]];
const pct = (others) => { const rows = [...others.map((x, k) => [k, x]), [9, "12"]]; const r = F.recommendFix(["Item", "Tax %"], rows, rows.length - 1, {}, `Tax % "12" is typed as text, so Excel's SUM and AVERAGE skip it`, 0, 0, {}, null, {}); return [r.changes.map((c) => c.new), r.explanation]; };
console.log(JSON.stringify([
  F.recommendFix(["Name", "Hours", "Rate", "Pay"], pay, 4, {}, size("Rate", "0.5"), 0, 0, {}, null, {}).changes.map((c) => c.new),
  F.recommendFix(["Item", "Rate"], rate, 3, {}, size("Rate", "0"), 0, 0, {}, null, {}).changes.map((c) => c.new),
  pct([8, 10]), pct([8, 10, 12])]));
""")
    assert out[0] == ["0.5"] and out[1] == ["0"], out
    assert out[2][0] == [] and "12 or 0.12?" in out[2][1] and out[3][0] == ["12"], out


def test_a_plain_text_fraction_in_a_percent_column_that_holds_points_is_asked_which_scale():
    # AH-444 round 8 (the r15 blocker): "0.04" among 5, 6, 5, 3 under "Rate %" was written 0.04 (a percent column with 3+ other
    # numbers and no engine size part was never asked). A plain number outside the column's own range (half its smallest to
    # twice its largest) whose other-scale reading lies inside it asks "0.04 or 4?"
    grid = [["Item", "Amount", "Rate %", "Note"], ["I0", 1000, 5, "n0"], ["I1", 2000, "0.04", "n1"], ["I2", 1500, 6, "n2"],
            ["I3", 800, 5, "n3"], ["I4", 1200, 3, "n4"]]
    words, written = grid_cards(grid)
    assert "C3" not in written and "0.04 or 4?" in words, (written, words)
    grid = [["Product", "Price", "Discount %", "Sale price"], ["A", 50, 10, 45], ["B", 80, "0.1", 72], ["C", 120, 25, 90],
            ["D", 40, 10, 36], ["E", 60, 20, 48]]
    words, written = grid_cards(grid)
    assert "C3" not in written and "0.1 or 10?" in words, (written, words)
    for head, typed, others in (("Rate %", "0.4", [5, 4, 6, 5, 3]), ("VAT %", "0.4", [20, 19, 21, 20, 22, 18, 20, 21]), ("Rate %", "0.4", [5, 4, 6])):
        grid = [["Item", "Amount", head, "Note"]] + [[f"I{k}", 1000 + k, r, f"n{k}"] for k, r in enumerate(others)]
        grid[2][2] = typed
        words, written = grid_cards(grid)
        assert "C3" not in written and f"{typed} or " in words, (head, others, written, words)
    # the same inside a small second table of a multi-table sheet
    first = [["Vendor", "Spend"]] + [[f"V{k}", 100 + k * 7] for k in range(6)]
    second = [["Item", "Amount", "Rate %", "Note"], ["I0", 1000, 5, "n0"], ["I1", 2000, "0.04", "n1"], ["I2", 1500, 6, "n2"],
              ["I3", 800, 5, "n3"], ["I4", 1200, 3, "n4"]]
    words, written = grid_cards(first + [[None] * 4] * 2 + second)
    assert not any(v == "0.04" for v in written.values()) and "0.04 or 4?" in words, (written, words)


def test_a_number_inside_its_own_percent_column_still_gets_its_card():
    # AH-444 round 8: only a percent column asks the two-scale question; a number inside its own column keeps its card (a plain "Rate" header is a number like any other, as above)
    assert grid_cards(rate_sheet(FRACTIONS, "0.12", None, head="Tax %"))[1] == {"C6": "0.12"}
    assert grid_cards(rate_sheet(POINTS, "12", None, head="Tax %"))[1] == {"C6": "12"}


def test_30_cards_on_a_half_blank_20000_by_60_sheet_stay_fast():
    # AH-444 round 8: the three-column looser rules tried every column triple: 4-5 s on a sheet whose cells are blank half the
    # time (62-112 ms before). Measured in the pane's own call; the bound absorbs a busy machine
    out = js("""
const w = 60, n = 20000, cols = Array.from({ length: w }, (_, c) => (c === 5 ? "Rate %" : c === 0 ? "Entry no" : `C${c}`));
let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
const rows = Array.from({ length: n }, (_, k) => cols.map((_, c) => (c === 0 ? k + 1 : c === 5 ? [5, 4, 6][k % 3] : rnd() < 0.5 ? "" : Math.round(rnd() * 1000))));
const cards = Array.from({ length: 30 }, (_, q) => [(q * 661 + 3) % 20000 & ~1, 1 + (q * 7) % 59]);
for (const [i, j] of cards) rows[i][j] = String(typeof rows[i][j] === "number" ? rows[i][j] : 42);
const t0 = performance.now();
for (const [i, j] of cards) F.recommendFix(cols, rows, i, {}, `${cols[j]} "${rows[i][j]}" is typed as text, so Excel's SUM and AVERAGE skip it`, 0, 0, {}, null, {}, undefined, 0, null, n);
console.log(JSON.stringify(Math.round(performance.now() - t0)));
""")
    print("half-blank 30 cards ms:", out)
    assert out < 2000, out


def far_rule_asks(cols, rows, i, j, right):
    """-> (what the pane writes, whether its words name the value the row's own numbers give) for a text number at row i, column j"""
    r = js("""
const cols = %s, rows = %s, i = %d, j = %d;
const r = F.recommendFix(cols, rows, i, {}, `${cols[j]} "${rows[i][j]}" is typed as text, so Excel's SUM and AVERAGE skip it`, 0, 0, {}, null, {}, undefined, 0, null, rows.length);
console.log(JSON.stringify([r.changes.map((c) => c.new), r.explanation]));
""" % (json.dumps(cols), json.dumps(rows), i, j))
    return r[0], f"({right})" in r[1] or f" {right}" in r[1]


def payroll(extra):
    """a payroll register: Net Pay = Gross Pay - Total Taxes - Total Deductions on every row, `extra` filler number columns after Rate"""
    rnd = random.Random(5)
    cols = ["Employee", "Hours", "Rate"] + [f"Memo {k}" for k in range(extra)] + ["Gross Pay", "Federal Tax", "State Tax", "Social Security", "Medicare",
            "Total Taxes", "Ded 1", "Ded 2", "Ded 3", "Ded 4", "Ded 5", "Total Deductions", "Net Pay"]
    rows = []
    for k in range(20):
        hours, rate = rnd.randint(60, 90), rnd.randint(1500, 4000) / 100
        gross = round(hours * rate, 2)
        taxes = [round(gross * p, 2) for p in (0.12, 0.04, 0.062, 0.0145)]
        deds = [round(rnd.randint(500, 9000) / 100, 2) for _ in range(5)]
        tt, td = round(sum(taxes), 2), round(sum(deds), 2)
        rows.append([f"E{k}", hours, rate] + [rnd.randint(1, 999) for _ in range(extra)] + [gross] + taxes + [tt] + deds + [td, round(gross - tt - td, 2)])
    return cols, rows


def test_a_payroll_register_net_pay_typed_as_text_is_asked_by_gross_pay_less_total_taxes_and_total_deductions_16_and_20_columns():
    # AH-444 round 9 (Reviewer #16): the three-column looser rules tried only the 10 nearest numeric columns, so a Net Pay whose
    # Gross Pay sits 12 columns away was written 720.56 where the row's own numbers give 620.56. Rules are found by whether
    # the row arithmetic closes over every numeric column, however far apart
    for extra in (0, 4):
        cols, rows = payroll(extra)
        j, i = len(cols) - 1, 7
        right = rows[i][j]
        rows[i][j] = f"{right + 100:.2f}"
        written, named = far_rule_asks(cols, rows, i, j, f"{right:.2f}".rstrip("0").rstrip("."))
        assert written == [] and named, (len(cols), written)


def far_sheet(n, result, ins, rule, rnd_seed=3, rows_n=15, broken=()):
    rnd = random.Random(rnd_seed)
    cols = ["Name"] + [f"H{c}" for c in range(1, n)]
    rows = [[f"r{k}"] + [rnd.randint(1, 9999) for _ in range(n - 1)] for k in range(rows_n)]
    for r in rows:
        for c in ins:
            r[c] = rnd.randint(10, 900)
        r[result] = rule(*[r[c] for c in ins])
    for k in broken:  # rows that break the rule: the strict set drops it at the 2nd, the looser set keeps it
        rows[k][result] += 5
    return cols, rows


def test_a_total_of_net_tax_and_ship_with_inputs_12_or_more_columns_away_is_asked_not_written_on_30_and_60_column_sheets():
    for n, result, ins in ((30, 29, [2, 14, 27]), (60, 59, [3, 30, 55]), (60, 5, [20, 40, 58])):
        cols, rows = far_sheet(n, result, ins, lambda a, b, c: a + b + c)
        i, right = 6, rows[6][result]
        rows[i][result] = str(right + 37)
        written, named = far_rule_asks(cols, rows, i, result, right)
        assert written == [] and named, (n, result, written)


def test_a_two_column_rule_whose_inputs_sit_20_to_30_columns_apart_is_asked_not_written():
    for n, result, ins, rule in ((60, 58, [1, 30], lambda a, b: a - b), (60, 30, [1, 59], lambda a, b: a + b), (45, 22, [2, 40], lambda a, b: a * b)):
        cols, rows = far_sheet(n, result, ins, rule, broken=(0, 3, 9))
        i, right = 6, rows[6][result]
        rows[i][result] = str(right + 37)
        written, named = far_rule_asks(cols, rows, i, result, right)
        assert written == [] and named, (n, result, ins, written)


def test_a_value_no_cell_can_hold_never_hangs_the_lookup_of_a_rules_other_column():
    # AH-444 round 9: Total / (A + B) with A + B near 0 needs a column of 1e22 (past 2^53 cents the next whole number is the same one,
    # and the lookup's loop over the neighbouring cents never ended): the real "debt roll-forward" ledger hung the scan 10+ minutes
    rows = [[f"r{k}", 5e-21, 5e-21, 3 + k, 10 + k, 100 + k] for k in range(12)] + [["x", 5e-21, 5e-21, 4, 7, "114"]]
    written, _ = far_rule_asks(["Item", "A", "B", "C", "D", "Total"], rows, 12, 5, 0)
    assert written in ([], ["114"]), written


def r2(x):
    return round(x * 100) / 100


def asked_not_written(cols, rows, i, j, right):
    written, named = far_rule_asks(cols, rows, i, j, right)
    assert written == [], (cols[j], written, right)
    return named


def test_a_total_of_two_amounts_past_a_hundred_billion_is_asked_not_written():
    # AH-444 round 10 (Reviewer #17): "Public + Intragov = Total" on the Treasury's debt (3.5e13) was written 35642707493659.18 where
    # the row gives 35642703493659.18: the lookup skipped any leftover past 1e13. The exhaustive search has no size cutoff
    for scale in (1e13, 1e12, 1e11, 1e10):
        rnd = random.Random(29)
        cols = ["Record Date", "Debt Held by the Public", "Intragovernmental Holdings", "Total Public Debt Outstanding"]
        rows = []
        for k in range(20):
            p, h = r2((2.8 + rnd.random() * 0.1) * scale) + rnd.randint(0, 99) / 100, r2((0.7 + rnd.random() * 0.05) * scale) + rnd.randint(0, 99) / 100
            rows.append([f"2024-0{1 + k % 9}-01", p, h, r2(p + h)])
        rows[2][3] += 5e6
        rows[5][3] -= 3e6
        right = rows[10][3]
        rows[10][3] = str(r2(right + 4e6))
        asked_not_written(cols, rows, 10, 3, right)


def test_a_rounded_division_rule_is_asked_not_written_unit_price_and_margin_percent():
    # AH-444 round 10: Unit Price = round(Amount / Qty, 2) and Margin % = round(100 x Profit / Sales, 2) lose their rounding slack when
    # the rule is looked up by an exact leftover: "30.25" and "14.26" were written where the rows give 29.62 and 13.86
    rnd = random.Random(23)
    for n in (12, 30):
        cols = ["Item", "Qty", "Amount", "Unit Price"]
        rows = []
        for k in range(n):
            q, am = rnd.randint(37, 99), rnd.randint(1000, 9000) + rnd.randint(0, 99) / 100
            rows.append([f"I{k}", q, am, r2(am / q)])
        rows[1][3] += 1.5
        rows[3][3] += 2.25
        right = rows[8][3]
        rows[8][3] = str(r2(right + 0.63))
        asked_not_written(cols, rows, 8, 3, right)
        cols = ["Region", "Sales", "Profit", "Margin %"]
        rows = []
        for k in range(n):
            s = rnd.randint(20000, 90000) + rnd.randint(0, 99) / 100
            p = r2(s * (0.05 + rnd.random() * 0.2))
            rows.append([f"R{k}", s, p, r2(100 * p / s)])
        rows[1][3] += 1
        rows[3][3] += 2
        right = rows[8][3]
        rows[8][3] = str(r2(right + 0.4))
        asked_not_written(cols, rows, 8, 3, right)


def test_a_rule_whose_other_column_is_blank_on_most_rows_is_asked_not_written():
    # AH-444 round 10: Net = Gross - Discount with Discount blank on the first rows (and Rate = Tax / Gross with Tax sparse, and
    # Net = Gross - Tax - Ded with Ded blank early) was written 613 where the row gives 573: the probes took the first rows that
    # held every number, so a blank early on hid the rule
    rnd = random.Random(7)
    for n in (30, 60):
        cols = ["Desc", "Gross", "Discount", "Net"]
        rows = []
        for k in range(n):
            a, b = rnd.randint(100, 900), (rnd.randint(10, 90) if k >= n - 12 else None)
            rows.append([f"D{k}", a, b, a if b is None else a - b])
        rows[n - 10][3] += 7
        rows[n - 8][3] += 9
        right = rows[n - 4][3]
        rows[n - 4][3] = str(right + 40)
        asked_not_written(cols, rows, n - 4, 3, right)
        cols = ["Emp", "Gross", "Tax", "Ded", "Net"]
        rows = []
        for k in range(n):
            g, t, d = rnd.randint(1000, 3000), rnd.randint(100, 300), (rnd.randint(10, 90) if k >= n - 12 else None)
            rows.append([f"E{k}", g, t, d, g - t - (d or 0) + (rnd.randint(1, 50) if d is None else 0)])
        rows[n - 10][4] += 7
        rows[n - 8][4] += 9
        right = rows[n - 4][4]
        rows[n - 4][4] = str(right + 40)
        asked_not_written(cols, rows, n - 4, 4, right)
    cols = ["Desc", "Gross", "Tax", "Rate"]
    rows = []
    for k in range(30):
        g, t = rnd.randint(100, 900), (rnd.randint(5, 90) if k >= 18 else None)
        rows.append([f"D{k}", g, t, 0.05 if t is None else round(t / g * 1e4) / 1e4])
    rows[20][3] += 0.01
    rows[22][3] += 0.02
    right = rows[26][3]
    rows[26][3] = str(round((right + 0.03) * 1e4) / 1e4)
    asked_not_written(cols, rows, 26, 3, right)


def test_a_rule_that_breaks_on_the_first_seven_rows_is_still_found_and_asked_by():
    # AH-444 round 10: Balance = Debit + Credit holding from row 8 down was never found (the probes were the first 7 rows): "514"
    # was written where the row gives 474
    rnd = random.Random(11)
    for n in (30, 50):
        cols = ["Desc", "Debit", "Credit", "Balance"]
        rows = []
        for k in range(n):
            a, b = rnd.randint(100, 900), rnd.randint(10, 90)
            rows.append([f"D{k}", a, b, a + b + rnd.randint(5, 60) if k < 7 else a + b])
        right = rows[n - 4][3]
        rows[n - 4][3] = str(right + 40)
        asked_not_written(cols, rows, n - 4, 3, right)


def wide(count, typed="500", n=120):
    """`count` numeric columns of unrelated numbers (no rule among them) with a text number among the values of the last"""
    rnd = random.Random(31)
    cols = ["Name"] + [f"M{c}" for c in range(count)]
    rows = [[f"r{k}"] + [rnd.randint(400, 600) for _ in range(count)] for k in range(n)]
    rows[6][count] = typed
    return cols, rows


def test_a_table_with_more_than_24_number_columns_and_a_lot_of_work_asks_instead_of_writing_a_text_number():
    # AH-444 round 10: a table too wide to search for row rules (more than 24 number columns and columns cubed x rows past 4 million)
    # is not searched, so no value is written on a table that was not fully checked: the card asks. 24 columns are always checked
    # in full, and so is a 30-column table of 15 rows (the far-rule tests above)
    cols, rows = wide(40)
    written, _ = far_rule_asks(cols, rows, 6, 40, 500)
    assert written == [], written
    r = js("""
const cols = %s, rows = %s;
console.log(JSON.stringify(F.recommendFix(cols, rows, 6, {}, `${cols[40]} "500" is typed as text, so Excel's SUM and AVERAGE skip it`, 0, 0, {}, null, {}, undefined, 0, null, rows.length).explanation));
""" % (json.dumps(cols), json.dumps(rows)))
    assert "too wide to check every row rule" in r and "retype it as your source says" in r, r
    cols, rows = wide(24)
    written, _ = far_rule_asks(cols, rows, 6, 24, 500)
    assert written == ["500"], written


def test_cards_on_a_200_column_sheet_of_zeros_and_halves_each_take_under_a_second():
    # AH-444 round 10 (Reviewer #17): 200 columns of 0 and 0.5 took over 100 s a card in the exhaustive search, 120 columns of values
    # under a cent 12 s, 60 columns of 90% zeros 4 s: past the width where the search is run, the card asks at once
    out = js("""
let seed = 3; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
const shapes = [[200, 300, () => (rnd() < 0.5 ? 0 : 0.5)], [200, 300, () => Math.floor(rnd() * 3)], [60, 2000, () => (rnd() < 0.9 ? 0 : 1)], [200, 600, () => (rnd() < 0.99 ? 0 : 1)], [120, 300, () => rnd() * 0.01]];
const out = [];
for (const [w, n, g] of shapes) {
  const cols = Array.from({ length: w }, (_, c) => `C${c}`), rows = Array.from({ length: n }, () => cols.map(g));
  let worst = 0, written = 0;
  for (let q = 0; q < 10; q++) {
    const i = (q * 97 + 5) % n, j = (q * 13 + 1) % w;
    rows[i][j] = String(rows[i][j]);
    const t = performance.now();
    written += F.recommendFix(cols, rows, i, {}, `${cols[j]} "${rows[i][j]}" is typed as text, so Excel's SUM and AVERAGE skip it`, 0, 0, {}, null, {}, undefined, 0, null, n).changes.length;
    worst = Math.max(worst, performance.now() - t);
  }
  out.push([Math.round(worst), written]);
}
console.log(JSON.stringify(out));
""")
    print("worst card ms and cards written per shape:", out)
    assert all(ms < 1000 and written == 0 for ms, written in out), out


def test_a_small_rate_its_own_rows_tax_proves_keeps_its_card_in_a_percent_column_of_larger_rates():
    # AH-444 round 10: "0.5" in a Rate % column of 3-35 lies outside the column's range, but Tax = Gross x Rate / 100 holds on
    # every row and its own row's Tax (5 on 1000) gives 0.5 exactly: the row proves it, so it is no two-scale question
    out = js("""
const cols = ["Item", "Gross", "Rate %", "Tax"], rates = [3, 8, 12, 20, 35, 5, 15];
const rows = rates.map((r, k) => [`I${k}`, 1000 + 100 * k, r, +((1000 + 100 * k) * r / 100).toFixed(2)]);
rows.push(["I7", 1000, "0.5", 5]);
const r = F.recommendFix(cols, rows, rows.length - 1, {}, `Rate % "0.5" is typed as text, so Excel's SUM and AVERAGE skip it`, 0, 0, {}, null, {});
console.log(JSON.stringify([r.changes.map((c) => c.new), r.explanation]));
""")
    assert out[0] == ["0.5"], out
