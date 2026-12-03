"""AH-294: an accountant's short schedule (6 expense lines, a 7-line budget) has too few values to prove its usual size.
Its biggest honest line (Wages 4,100 beside 1,200 rent, Salaries 8,500) sat 14-30x past a spread worked out from 6 values
and was "weird limit is 2500; this is 4100", Medium. A slip in such a list still stands alone: 4x past every other
line with an exact x10/x100 behind it. Synthetic lists only."""
import pytest
from anomaly_hunter.server import create_app

APP = create_app().test_client()

EXPENSES = [["Rent", 1200], ["Utilities", 310.5], ["Supplies", 88.2], ["Insurance", 240], ["Wages", 4100], ["Phone", 75]]
BUDGET = [["Salaries", 8500], ["Rent", 2200], ["Utilities", 340], ["Software", 129], ["Marketing", 600], ["Insurance", 410],
          ["Travel", 275]]
PETTY_CASH = [["Stamps", 24.5], ["Coffee", 18.75], ["Taxi", 32], ["Paper", 46.2], ["Cleaning", 15], ["Courier", 60],
              ["Lunch", 112.4], ["Flowers", 38]]
REVENUE = [["Hardware", 48500], ["Services", 9200], ["Licences", 3100], ["Training", 1450], ["Support", 7800], ["Other", 620]]
LISTS = {"expenses": EXPENSES, "budget": BUDGET, "petty cash": PETTY_CASH, "revenue": REVENUE}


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


@pytest.mark.parametrize("name", LISTS)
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
