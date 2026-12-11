"""AH-407: two wrong cards on real schedules (a depreciation table of percent points, a cash budget with blank cells between
its month names). A percent typed as text is written in the scale its column writes, and no card writes into a column whose
header is itself an amount. Synthetic sheets only."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bench"))
import blind_ledgers

node = blind_ledgers.card.node


def explained(grid):
    """-> every card's words, joined."""
    return " ".join(rec["explanation"] for rec in blind_ledgers.scan([{"name": "x", "grid": grid}])[0]["recs"]["recs"])


def cards(grid):
    """-> (the table the pane read, the scan's rows, {cell: new value} each card writes)."""
    done = blind_ledgers.scan([{"name": "x", "grid": grid}])[0]
    return done["table"], done["res"]["rows"], {c["cell"]: c["new"] for rec in done["recs"]["recs"] for c in rec["changes"]}


def schedule(rates, first="31.5%"):
    grid = [["Year", "", "Cost", "Rate", "", "Charge"]]
    for k, r in enumerate([first] + rates):
        grid.append([2031 + k, "", 8000, r, "", 640 + 37 * k])
    return grid


def test_a_percent_typed_as_text_among_percent_points_is_written_as_points():
    table, rows, written = cards(schedule([21.5, 15.25, 11.75, 9.5, 9.5, 6.25, 4.75]))
    assert "typed as text" in rows[0]["reason"], rows[0]
    assert written.get("D2") == "31.5", written


def test_a_percent_typed_as_text_among_fractions_is_written_as_a_fraction():
    table, rows, written = cards(schedule([0.215, 0.1525, 0.1175, 0.095, 0.095, 0.0625, 0.0475]))
    assert written.get("D2") == "0.315", written


def test_a_percent_typed_as_text_in_a_column_of_points_and_fractions_alike_gets_no_card():
    table, rows, written = cards(schedule([21.5, 0.1525, 11.75, 0.095, 9.5, 0.0625]))
    assert "typed as text" in rows[0]["reason"], rows[0]
    assert "D2" not in written, written


def budget(header=("", "Jan", "", "Feb", "", "Mar", "", "Apr", "")):
    paid = [[4100, 5300, 7700, 8900], [9020, 11660, 16940, 19580], [0, 2050, 2650, 3850], [0, 0, 820, 1060]]
    labels = ["Paid in cash", "Paid on account this month", "Paid on account last month", "Paid on account two months back"]
    grid = [list(header), ["Payments for purchases:"] + [""] * 8]
    for label, amounts in zip(labels, paid):
        row = [label]
        for a in amounts:
            row += [a, f"(${a * 3:,} x 1/3)" if a else "-"]
        grid.append(row)
    grid.append(["Total payments"] + [v for m in range(4) for v in (sum(p[m] for p in paid), "")])
    return grid



def test_a_clean_cash_budget_gets_no_card():
    table, rows, written = cards(budget())
    assert written == {}, (written, [r["reason"] for r in rows if r["reason"]])




def swap(header):
    return node([{"op": "rec", "columns": ["Item", header], "rows": [["a", 2050], ["b", 7140], ["c", 9450]], "i": 1, "limits": {},
                  "reason": f"{header} 7140 looks like 1740 with two digits swapped: it makes the rows add up to the total 11240",
                  "startRow": 0, "startCol": 0, "extra": {"likely": {header: 1740}}, "calc": None}])[0]["changes"]


def test_no_card_writes_into_a_column_whose_header_is_itself_an_amount():
    assert swap("13500") == [] and swap("2050.5") == []


def test_a_column_headed_by_a_word_or_a_year_keeps_its_card():
    assert [c["new"] for c in swap("Feb")] == ["1740"]
    assert [c["new"] for c in swap("2026")] == ["1740"]


# AH-423: numbers up to 100 are points only where the header or the row's own arithmetic says they are a rate
SALES = [["Date", "Customer", "Sale", "Discount", "Net"], ["2024-01-02", "A", 500, 25, 475], ["2024-01-03", "B", 800, 40, 760],
         ["2024-01-04", "C", 300, "10%", 270], ["2024-01-05", "D", 650, 30, 620], ["2024-01-06", "E", 420, 21, 399],
         ["2024-01-07", "F", 900, 45, 855], ["2024-01-08", "G", 350, 17.5, 332.5], ["2024-01-09", "H", 700, 35, 665]]


def test_a_percent_typed_as_text_in_a_column_of_dollar_amounts_gets_no_card_but_a_question_naming_both_readings():
    # AH-425: Excel's own reading (0.1) is no proof either: nothing on the sheet says which number "10%" means
    for grid in ([r[:4] for r in SALES], [r[:4] + [u] for r, u in zip(SALES, ["Units", 3, 7, 2, 5, 4, 9, 6, 8])]):
        table, rows, written = cards(grid)
        assert "typed as text" in rows[2]["reason"], rows[2]
        assert "D4" not in written, written
        assert 'Discount "10%" is text' in explained(grid) and ": 10 or 0.1?" in explained(grid)


def test_a_percent_typed_as_text_where_the_rows_own_rule_gives_another_value_is_flagged_with_no_card():
    # AH-423: Net = Sale - Discount on every other row, and Sale 300 - Net 270 is 30, not 0.1
    table, rows, written = cards(SALES)
    assert "typed as text" in rows[2]["reason"] and rows[2]["severity"] in ("High", "Medium"), rows[2]
    assert "D4" not in written, written


def test_a_rule_kept_on_only_two_other_rows_proves_no_scale_so_there_is_no_card():
    grid = [list(r) for r in SALES]
    for k in range(4, 9):
        grid[k][4] = ""
    assert "D4" not in cards(grid)[2]


def test_a_rule_kept_on_only_two_other_rows_proves_nothing_so_a_proven_scale_keeps_its_card():
    grid = [list(r) for r in SALES]
    grid[0][3] = "Discount %"
    assert "D4" not in cards(grid)[2]  # Net = Sale - Discount on 3+ other rows gives 30, not 10
    for k in range(4, 9):
        grid[k][4] = ""
    assert cards(grid)[2].get("D4") == "10"


def test_a_percent_typed_as_text_in_a_column_the_rows_use_as_a_rate_is_written_as_points_whatever_its_header():
    grid = [["Year", "", "Basis", "Factor", "", "Deduction"], [2024, "", 10000, "24.49%", "", 2449], [2025, "", 10000, 17.49, "", 1749],
            [2026, "", 10000, 12.49, "", 1249], [2027, "", 10000, 8.93, "", 893], [2028, "", 10000, 8.92, "", 892]]
    table, rows, written = cards(grid)
    assert written.get("D2") == "24.49", written
    grid[2][5] = grid[3][5] = grid[4][5] = 700
    assert "D2" not in cards(grid)[2]  # AH-425: no rule and a header that is no rate: which scale is unknown


# AH-425: a percent typed as text gets a card only where its column's scale is proven
def test_exam_scores_with_one_typed_as_a_percent_are_never_written_as_a_fraction():
    grid = [["Student", "Exam 1", "Exam 2", "Final"], ["Ann", 88, 92, 90], ["Bob", 75, "81%", 78], ["Cy", 93, 89, 91],
            ["Di", 67, 72, 70], ["Ed", 85, 80, 83], ["Fay", 79, 84, 81]]
    table, rows, written = cards(grid)
    assert "typed as text" in rows[1]["reason"] and "C3" not in written, written
    assert ": 81 or 0.81?" in explained(grid)


def test_a_growth_column_of_points_with_no_rate_header_gets_no_card_and_a_rate_header_proves_points():
    grid = [["Year", "Revenue", "Growth"], [2015, 1000, ""], [2016, 1051, 5.1], [2017, 1181, 12.4], [2018, 1143, -3.2],
            [2019, 1195, "4.5%"], [2020, 1290, 8.0], [2021, 1316, 2.0], [2022, 1408, 7.0], [2023, 1450, 3.0]]
    assert "C6" not in cards(grid)[2] and ": 4.5 or 0.045?" in explained(grid)
    grid[0][2] = "Growth %"
    assert cards(grid)[2].get("C6") == "4.5"
