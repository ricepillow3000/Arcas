"""AH-250: a number typed as text among real numbers ("1234.50", "845.10 ", "$12.50"): Excel's SUM and AVERAGE skip it, and
the forum's commonest complaint is a SUM that comes out low. The pane sends each cell's typed value, so a JSON string
is text and a JSON number is a number. A column that is text all through (a CSV, an export, a code) is how it is written."""
import random

import pandas as pd
from anomaly_hunter.engine.load import load_inputs
from anomaly_hunter.engine.pipeline import score
from anomaly_hunter.server import create_app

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
