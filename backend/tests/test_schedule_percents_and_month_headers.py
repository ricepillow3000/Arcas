"""AH-407: two wrong cards on real schedules (a depreciation table of percent points, a cash budget with blank cells between
its month names). A percent typed as text is written in the scale its column writes, and no card writes into a column whose
header is itself an amount. Synthetic sheets only."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "bench"))
import blind_ledgers

node = blind_ledgers.card.node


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
