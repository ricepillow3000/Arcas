"""AH-294: an accountant's short schedule (6 expense lines, a 7-line budget) has too few values to prove its usual size.
Its biggest honest line (Wages 4,100 beside 1,200 rent, Salaries 8,500) sat 14-30x past a spread worked out from 6 values
and was "weird limit is 2500; this is 4100", Medium. A slip in such a list still stands alone: 4x past every other
line with an exact x10/x100 behind it. AH-405: a lone big line with no other evidence is a Low question on a list of
accounts (AH-396). Synthetic lists only."""
import random

import pytest
from anomaly_hunter.server import create_app

APP = create_app().test_client()

EXPENSES = [["Rent", 1200], ["Utilities", 310.5], ["Supplies", 88.2], ["Insurance", 240], ["Wages", 4100], ["Phone", 75]]
BUDGET = [["Salaries", 8500], ["Rent", 2200], ["Utilities", 340], ["Software", 129], ["Marketing", 600], ["Insurance", 410],
          ["Travel", 275]]
FEES = [["Fees", 120], ["Bank", 35], ["Postage", 48], ["Subs", 90], ["Repairs", 150], ["Misc", 60], ["Parking", 40], ["Web", 75],
        ["Cleaning", 110], ["Tea", 25]]
PETTY_CASH = [["Stamps", 24.5], ["Coffee", 18.75], ["Taxi", 32], ["Paper", 46.2], ["Cleaning", 15], ["Courier", 60],
              ["Lunch", 112.4], ["Flowers", 38]]
REVENUE = [["Hardware", 48500], ["Services", 9200], ["Licences", 3100], ["Training", 1450], ["Support", 7800], ["Other", 620]]
LISTS = {"fees": FEES, "expenses": EXPENSES, "budget": BUDGET, "petty cash": PETTY_CASH, "revenue": REVENUE}


def scan(lines, total=True):
    """The list as typed in Excel, with its Total row =SUM of the lines above when total."""
    n = len(lines)
    rows = [list(r) for r in lines]
    body = {"columns": ["Account", "Amount"], "rows": rows, "strength": 5}
    if total:
        body["rows"] = rows + [["Total", round(sum(r[1] for r in rows), 2)]]
        body["formulas"] = [[None, None]] * n + [[None, f"=SUM(R[-{n}]C:R[-1]C)"]]
    r = APP.post("/scan", json=body)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def sure(out):
    return [i for i, r in enumerate(out) if r["severity"] in ("Medium", "High")]


def slipped(lines, i, value):
    lines = [list(r) for r in lines]
    lines[i][1] = value
    return lines


@pytest.mark.parametrize("name", ["expenses", "budget", "petty cash", "fees"])
@pytest.mark.parametrize("total", [True, False])
def test_an_honest_short_list_has_no_line_called_probably_wrong(name, total):
    out = scan(LISTS[name], total)
    assert sure(out) == [], [out[i]["reason"] for i in sure(out)]


@pytest.mark.parametrize("name,i,typo", [("expenses", 0, 120000), ("expenses", 1, 31050), ("budget", 3, 129000),
                                         ("budget", 1, 220000), ("revenue", 3, 1450000), ("petty cash", 0, 2450)])
@pytest.mark.parametrize("total", [False])
def test_a_slip_standing_alone_in_a_short_list_is_still_probably_wrong(name, i, typo, total):
    out = scan(slipped(LISTS[name], i, typo), total)
    assert i in sure(out), out[i]


def test_a_slip_in_a_short_list_with_its_total_row_is_still_probably_wrong():
    out = scan(slipped(EXPENSES, 0, 120000))
    assert 0 in sure(out), out[0]


@pytest.mark.parametrize("total", [True, False])
@pytest.mark.parametrize("name,i,typo", [("expenses", 0, 12000), ("budget", 0, 85000),
                                         ("petty cash", 5, 600),
                                         ("fees", 4, 1500), ("fees", 0, 1200)])
def test_a_short_list_line_ten_times_what_it_should_be_is_still_probably_wrong(name, i, typo, total):
    lines = [r for k, r in enumerate(LISTS[name]) if name != "expenses" or k != 4]
    out = scan(slipped(lines, i, typo), total)
    assert i in sure(out), out[i]


@pytest.mark.parametrize("total", [True, False])
def test_a_short_list_line_ten_times_the_rest_is_called_probably_wrong_even_when_honest_by_johns_choice(total):
    out = scan(REVENUE, total)
    assert sure(out) == [0], [r["reason"] for r in out]


def test_a_column_of_30_lines_is_no_short_list_because_12_of_them_are_formulas():
    r = random.Random(3)
    vals = [round(r.uniform(80, 400), 2) for _ in range(30)]
    vals[5] = round(vals[5] * 10, 2)
    formulas = [[None, "=R[-1]C*1"] if k % 5 in (1, 3) else [None, None] for k in range(30)]
    rows = [[f"L{k}", v] for k, v in enumerate(vals)]
    out = APP.post("/scan", json={"columns": ["Line", "Amount"], "rows": rows, "formulas": formulas, "strength": 5}).get_json()["rows"]
    assert 5 in sure(out), out[5]


@pytest.mark.parametrize("total", [True, False])
@pytest.mark.parametrize("name,i,typo", [("expenses", 0, 12000), ("petty cash", 0, 245)])
def test_a_short_list_slip_under_four_times_the_biggest_honest_line_is_only_noted_by_the_owners_choice(name, i, typo, total):
    out = scan(slipped(LISTS[name], i, typo), total)
    assert i not in sure(out), out[i]
    assert out[i]["severity"] == "Noted", out[i]


HONEST_20 = [1200, 1100, 1300, 900, 1000, 1250, 950, 1050, 1150, 1000, 980, 1020, 1180, 1220, 1080, 1120, 960, 1010, 1090, 1140]


def test_a_19_line_list_with_one_big_honest_line_is_quiet_but_20_lines_judge_it_as_before():
    short = [[f"L{k}", v] for k, v in enumerate(HONEST_20[:19])]
    short[0][1] = 4100
    assert sure(scan(short, False)) == []
    full = [[f"L{k}", v] for k, v in enumerate(HONEST_20)]
    full[0][1] = 4100
    full_out = scan(full, False)
    assert sure(full_out) == [] and full_out[0]["severity"] == "Low" and "Amount weird limit" in full_out[0]["reason"], full_out[0]


WEEKS = [[297, 94, 103, 101], [172, 293, 123, 268], [287, 251, 298, 158]]


def test_a_ten_times_slip_in_a_short_list_is_still_probably_wrong_beside_weekly_sums_that_are_formulas():
    rows, formulas = [], []
    for w, lines in enumerate(WEEKS):
        lines = [lines[0] * 10 if w == 0 else lines[0], *lines[1:]]
        rows += [[f"W{w + 1} line {k + 1}", v] for k, v in enumerate(lines)] + [[f"Week {w + 1} cost", sum(lines)]]
        formulas += [[None, None]] * 4 + [[None, "=SUM(R[-4]C:R[-1]C)"]]
    r = APP.post("/scan", json={"columns": ["Account", "Amount"], "rows": rows, "formulas": formulas, "strength": 5})
    assert 0 in sure(r.get_json()["rows"]), r.get_json()["rows"][0]
