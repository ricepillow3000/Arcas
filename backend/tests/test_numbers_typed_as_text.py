"""AH-250: a number typed as text among real numbers ("1234.50", "845.10 ", "$12.50"): Excel's SUM and AVERAGE skip it, and
the forum's commonest complaint is a SUM that comes out low. The pane sends each cell's typed value, so a JSON string
is text and a JSON number is a number. A column that is text all through (a CSV, an export, a code) is how it is written."""
import os
import random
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


def pane_cards(amounts, typed, at=3):
    """-> (the card's words, {cell: new value}) for a sales list whose row `at` holds the text `typed`."""
    grid = [["Date", "Description", "Amount"]] + [[f"2024-01-0{k + 1}", f"Sale {k + 1}", typed if k == at else v] for k, v in enumerate(amounts)]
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
    for typed, number in (("1,500", "1500"), ("$1,500.00", "1500"), ("(500)", "-500"), ("200.00", "200"), ("150.41", "150.41")):
        _, written = pane_cards(SALES, typed)
        assert written == {"C5": number}, (typed, written)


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


def test_a_decimal_rate_among_points_is_a_card_only_where_the_rows_own_rule_gives_the_points_and_not_the_decimal():
    # AH-444: "0.12" among 10, 12, 15 under Gross x Rate / 100 = Tax: the header and the rule agree on 12
    words, written = grid_cards(tax_sheet("0.12"))
    assert written == {"C6": "12"}, (written, words)


def rate_sheet(rates, typed, rule=lambda g, r: g * r / 100, at=4):
    """Gross, a Rate column and Tax = rule(Gross, Rate) (None: a Tax that follows no rule); row `at`'s Rate typed as text."""
    gross = [1200, 850, 640, 2300, 410, 975, 1500, 720, 1880, 560]
    grid = [["Item", "Gross", "Rate", "Tax"]] + [[f"I{k}", g, r, round(rule(g, r), 2) if rule else 50 + k] for k, (g, r) in enumerate(zip(gross, rates))]
    grid[at + 1][2] = typed
    return grid


FRACTIONS = [0.10, 0.12, 0.15, 0.10, 0.12, 0.08, 0.15, 0.10, 0.12, 0.08]
LOW = [0.5, 1.25, 2.5, 0.75, 1.5, 2.0, 1.0, 1.75, 2.25, 1.25]


def test_a_rate_typed_as_text_at_the_other_scale_is_the_reading_the_rows_rule_gives_either_way():
    # AH-444 fix round 2, one rule both ways: "12" among fractions where Tax = Gross x Rate is 0.12 (it was typed in as 12),
    # and "0.75" among rates of 0.5-2.5 where Tax = Gross x Rate / 100 is 0.75 (it was asked as "0.75 or 75?")
    assert grid_cards(rate_sheet(FRACTIONS, "12", lambda g, r: g * r))[1] == {"C6": "0.12"}
    assert grid_cards(rate_sheet(LOW, "0.75", at=3))[1] == {"C5": "0.75"}


def test_with_no_rule_a_rate_is_the_reading_in_the_columns_range_and_both_in_range_is_asked():
    assert grid_cards(rate_sheet(FRACTIONS, "12", None))[1] == {"C6": "0.12"}
    wide = [0.05, 40, 0.3, 25, 0.2, 18, 0.5, 30, 0.08, 12]  # 0.02-80: 12 and 0.12 both lie in it
    words, written = grid_cards(rate_sheet(wide, "12", None))
    assert "C6" not in written and ": 12 or 0.12?" in words, (written, words)


def test_a_rate_the_rows_rule_gives_neither_reading_of_is_asked_naming_what_it_gives():
    words, written = grid_cards(rate_sheet([10, 12, 15, 10, 12, 8, 15, 10, 12, 8], "21"))
    assert "C6" not in written and "(12)" in words, (written, words)


def test_a_row_a_rule_cannot_be_worked_on_is_left_out_of_it_and_never_puts_nan_in_a_question():
    grid = [["Item", "Gross", "Tax", "Rate"], ["a", 100, 12, 12], ["b", 200, 30, 15], ["c", 400, 40, 10], ["d", 50, 6, 12], ["e", 0, 0, "12"]]
    words, written = grid_cards(grid)
    assert "NaN" not in words and written == {"D6": "12"}, (written, words)


def test_text_that_breaks_its_own_rows_rule_is_asked_with_the_value_the_rule_gives_and_text_that_keeps_it_gets_its_card():
    def sheet(amount):
        grid = [["Item", "Qty", "Price", "Amount"]] + [[f"P{k}", q, p, q * p] for k, (q, p) in enumerate([(3, 12), (5, 8), (2, 40), (4, 9), (6, 11), (7, 5)])]
        grid[4][3] = amount  # Qty 4 x Price 9 = 36
        return grid
    words, written = grid_cards(sheet("63"))
    assert "D5" not in written and 'Amount "63" is text' in words and "(36)" in words, (written, words)
    words, written = grid_cards(sheet("36"))
    assert written.get("D5") == "36", (written, words)
