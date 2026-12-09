"""AH-374: many bank exports list the newest row first, so a balance is the balance of the row BELOW plus this row's amounts.
The carry checks read each balance both ways and use the way that holds; a sheet that fits neither says nothing.
Synthetic sheets only (shapes of Microsoft Q&A 5254021)."""
import random

import pandas as pd
from anomaly_hunter.engine.pipeline import running_drift

from test_balance_fix_card import card, ledger, scanned


def newest(grid):
    return [grid[0]] + grid[:0:-1]


def flagged(rows):
    return {i: r for i, r in enumerate(rows) if r["severity"] in ("Medium", "High")}


def test_a_balance_typed_wrong_in_a_newest_first_ledger_is_flagged_with_the_value_the_row_below_carries():
    grid = ledger()
    true = grid[22][5] - 100
    t, rows = scanned(newest(grid))
    (i, row), = flagged(rows).items()
    assert row["reason"].startswith("Balance ") and "does not follow the row below" in row["reason"]
    assert "and the row above starts from" in row["reason"]
    assert row["likely"] == {"Balance": true}
    assert [c["new"] for c in card(t, rows, i)["changes"]] == [str(true)]


def test_a_newest_first_balance_the_row_above_does_not_agree_with_is_flagged_but_gets_no_fix():
    t, rows = scanned(newest(ledger(carry_on=False)))
    (i, row), = flagged(rows).items()
    assert not row["likely"] and card(t, rows, i)["changes"] == []


def test_a_debit_with_two_digits_swapped_in_a_newest_first_ledger_is_named_with_its_card():
    grid = ledger(off=0)
    assert grid[8][3] == 440
    grid[8][3] = 404
    t, rows = scanned(newest(grid))
    (i, row), = flagged(rows).items()
    assert "Debit 404 looks like 440 with two digits swapped" in row["reason"]
    assert row["likely"] == {"Debit": 440}
    assert [c["new"] for c in card(t, rows, i)["changes"]] == ["440"]


def test_a_clean_newest_first_ledger_and_a_clean_oldest_first_one_flag_nothing():
    assert not flagged(scanned(newest(ledger(off=0)))[1]) and not flagged(scanned(ledger(off=0))[1])


def test_an_oldest_first_slip_still_says_the_row_above():
    _, rows = scanned(ledger())
    assert "does not follow the row above" in rows[21]["reason"] and ", and the row below starts from" in rows[21]["reason"]


def test_a_ledger_whose_rows_follow_neither_order_flags_no_balance_slip():
    body = ledger()[1:]
    random.Random(7).shuffle(body)
    rows = scanned([ledger()[0]] + body)[1]
    assert not [r for r in rows if "does not follow" in r["reason"]]


def drift(grid):
    df = pd.DataFrame(grid[1:], columns=grid[0])
    kinds = {"Debit": "number", "Credit": "number", "Balance": "number"}
    pins, fixes = {}, [{} for _ in range(len(df))]
    return running_drift(df, kinds, pins, {}, fixes), pins, fixes


def test_the_running_drift_check_reads_a_newest_first_ledger_from_the_bottom_and_pins_what_holds():
    out, pins, _ = drift(newest(ledger()))
    (row,) = [r for r in out if r]
    assert "does not follow" not in row[0] and row[0].startswith("Balance 10200 is not 10460")
    assert {"Balance", "Debit", "Credit"} <= set(pins) and len(pins["Balance"][0][0]) == len(out)


def test_the_running_drift_check_still_reads_an_oldest_first_ledger_from_the_top():
    out, _, _ = drift(ledger())
    (row,) = [r for r in out if r]
    assert row[0].startswith("Balance 10200 is not 10460")


def test_the_pane_writes_nothing_for_a_likely_value_when_the_row_above_does_not_agree():
    t, rows = scanned(newest(ledger(carry_on=False)))
    (i, row), = flagged(rows).items()
    rows[i] = {**row, "likely": {"Balance": 1}}
    said = "Balance 10200 does not follow the row below: Balance 9900 + Debit - Credit = 10000, where it does on 27 of 29 rows"
    assert card(t, rows, i, said)["changes"] == []
