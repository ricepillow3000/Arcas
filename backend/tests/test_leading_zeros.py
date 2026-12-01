"""AH-75 (chaos audit, 2026-10-30): a 55-row HR sheet whose EmployeeID ("000101"...) and PostalCode ("02134", "07102"...)
the pane sent as typed text. One EmployeeID was "123" and one PostalCode "2134", leading zeros lost: neither was flagged,
and the fairness report named PostalCode groups "2134" and "7102", values no cell holds. Synthetic sheets only."""
import numpy as np
import pytest

from anomaly_hunter.engine.load import load_from_records
from anomaly_hunter.server import create_app

APP = create_app().test_client()
ZIPS = ["02134", "07102", "78701", "98101", "60601"]


def scan(cols, rows, strength=5):
    r = APP.post("/scan", json={"columns": cols, "rows": rows, "strength": strength})
    assert r.status_code == 200
    return r.get_json()


def hr(n=55):
    rng = np.random.default_rng(3)
    cols = ["EmployeeID", "Name", "Gender", "Department", "PostalCode", "Salary", "HireDate"]
    rows = [[f"{101 + i:06d}", f"Person {i}", ["Female", "Male"][i % 2], ["Sales", "Ops", "IT"][i % 3], ZIPS[i % 5],
             int(50000 + rng.integers(0, 20000)), f"20{15 + i % 9}-{1 + i % 12:02d}-{1 + i % 27:02d}"] for i in range(n)]
    return cols, rows


@pytest.mark.parametrize("strength", [5, 10])
def test_a_code_that_lost_its_leading_zeros_is_flagged_and_quoted_as_typed(strength):
    cols, rows = hr()
    rows[10][0], rows[20][4] = "123", "2134"
    out = scan(cols, rows, strength)
    got = out["rows"]
    assert 'EmployeeID "123" is 3 digits where the column writes 6: did it lose its leading zeros?' in got[10]["reason"]
    assert 'PostalCode "2134" is 4 digits where the column writes 5: did it lose its leading zero?' in got[20]["reason"]
    for i, col in ((10, "EmployeeID"), (20, "PostalCode")):
        assert got[i]["severity"] == "Medium" and got[i]["bucket"] == "Irregularities" and col in got[i]["cells"]
        # flag only: padding is a guess about the source, and a card never writes into an ID column
        assert col not in got[i].get("likely", {}) and col not in got[i].get("maybe", {}) and col not in got[i].get("exact", {})
    # no other row is about either code column, and a code column has no limits: it is no quantity
    assert not [i for i, r in enumerate(got) if i not in (10, 20) and {"EmployeeID", "PostalCode"} & set(r.get("cells", []))]
    assert "EmployeeID" not in out["suggested_limits"] and "PostalCode" not in out["suggested_limits"]
    # every value a reason or the report quotes is one a cell holds: "07102", never "7102"
    said = " ".join(r["reason"] for r in got) + " ".join(t["text"] for t in out["fairness"]["tests"])
    assert "7102" not in said.replace("07102", "") and "000101" not in said.replace('"000101"', "")


def test_digit_codes_are_never_called_misspellings_of_each_other():
    # a branch code of digits: "02143" beside 40 "02134" is two digits swapped, a different branch, never a misspelling
    cols = ["Branch", "Region", "Amount"]
    rows = [["02134" if i % 4 else "01720", ["North", "South"][i % 2], 100 + i % 9] for i in range(60)]
    rows[7][0], rows[13][0], rows[29][0] = "02143", "02135", "021134"
    for strength in (5, 10):
        got = scan(cols, rows, strength)["rows"]
        assert not [r for r in got if "misspelling" in r["reason"] or "short form" in r["reason"] or r.get("maybe", {}).get("Branch")]
        assert not [r for r in got if r.get("likely", {}).get("Branch") or r.get("exact", {}).get("Branch")]
    df, types, _ = load_from_records(cols, rows)
    assert types["Branch"] == "text" and list(df["Branch"][:3]) == ["01720", "02134", "02134"]


def test_fairness_names_zip_groups_as_typed():
    out = scan(*hr())
    zips = next(t for t in out["fairness"]["tests"] if t["column"] == "PostalCode")
    assert "02134" in zips["text"] and "07102" in zips["text"]
    assert not [g for g in ("2134", "7102") if f"{g} (" in zips["text"].replace(f"0{g} (", "")]
    assert set(zips["groups"]) <= set(ZIPS)


@pytest.mark.parametrize("strength", [5, 10])
def test_honest_zero_padded_codes_flag_nothing_new(strength):
    got = scan(*hr(), strength)["rows"]
    assert not [r for r in got if {"EmployeeID", "PostalCode"} & set(r.get("cells", []))]
    if strength == 5:
        assert not [r for r in got if r["severity"]]


def test_codes_excel_already_stripped_load_as_numbers_as_before():
    # number-formatted cells reach the pane as numbers: their zeros were gone before we saw them, nothing to compare
    cols, rows = hr()
    for r in rows:
        r[0], r[4] = int(r[0]), int(r[4])
    _, types, _ = load_from_records(cols, rows)
    assert types["EmployeeID"] == "id" and types["PostalCode"] == "number"
    got = scan(cols, rows)["rows"]
    assert not [r for r in got if "leading zero" in r["reason"]]


def test_a_number_column_with_a_stray_padded_value_stays_a_number():
    # one "007" among quantities is not a code system, and a month typed "01"-"12" keeps what its name allows
    cols = ["Item", "Qty", "Month"]
    rows = [[f"item {i}", str(1 + i % 40), f"{1 + i % 12:02d}"] for i in range(60)]
    rows[5][1], rows[9][2] = "007", "13"
    _, types, _ = load_from_records(cols, rows)
    assert types["Qty"] == "number" and types["Month"] == "number"
    got = scan(cols, rows)["rows"]
    assert "Month 13 is outside what" in got[9]["reason"]


def grants(zero):
    # AH-173 (blind round 1): org_zip held 998 ZIP+4 codes ("021341234", at most 2 leading zeros: Puerto Rico's "00601...")
    # and 44 five-digit ZIPs, each flagged "did it lose its leading zeros?": 4 lost zeros where none writes more than 2
    cols = ["Grant", "org_zip", "Amount"]
    rows = [[f"G{i:04d}", f"{['02134', '00601', '78701', '98101'][i % 4]}{1000 + i:04d}", 1000 + 37 * i] for i in range(120)]
    rows[30][1], rows[60][1], rows[90][1] = "98101", "02134", "1234567"
    rows[7][1] = zero
    return cols, rows


def test_a_five_digit_zip_among_zip_plus_4_codes_is_no_lost_zero():
    got = scan(*grants("006011007"))["rows"]
    # ...but a code 2 digits short, as many as the column's codes write zeros, is still flagged
    assert [i for i, r in enumerate(got) if "leading zero" in r["reason"]] == [90], [r["reason"] for r in got if "leading zero" in r["reason"]]


@pytest.mark.parametrize("zero, flagged", [("000011007", [30, 60, 90]), ("000611007", [90])])
def test_a_shorter_code_is_a_lost_zero_only_when_the_column_writes_that_many_leading_zeros(zero, flagged):
    # one code written with 4 leading zeros makes a 5-digit one a code that may have lost them; at most 3 do not, and a
    # 7-digit one, 2 short, is still flagged
    got = scan(*grants(zero))["rows"]
    assert [i for i, r in enumerate(got) if "leading zero" in r["reason"]] == flagged


def codes(header, n, width, short, as_text=False, seed=7):
    # AH-251 (forum cases 9 and 10): ZIPs and part numbers where Excel stripped every zero, so no cell kept one to compare
    rng = np.random.default_rng(seed)
    lo = 10 ** (width - 1)
    vals = [int(v) for v in rng.integers(lo, 10 ** width, n)]
    for row, digits in short.items():
        vals[row] = int(rng.integers(10 ** (digits - 1), 10 ** digits))
    cell = (lambda v: str(v)) if as_text else (lambda v: v)
    rows = [[f"Row {i}", cell(v), 100 + i % 17] for i, v in enumerate(vals)]
    return ["Name", header, "Amount"], rows, vals


def lost(out, col):
    return [i for i, r in enumerate(out["rows"]) if f'{col} "' in r["reason"] and "leading zero" in r["reason"]]


@pytest.mark.parametrize("header, width, as_text", [("ZIP", 5, False), ("Part code", 6, True)])
def test_a_code_column_where_no_cell_kept_its_zero_still_flags_the_short_ones(header, width, as_text):
    cols, rows, vals = codes(header, 150, width, {22: width - 1, 77: width - 1, 120: width - 2}, as_text)
    out = scan(cols, rows)
    assert lost(out, header) == [22, 77, 120]
    r = out["rows"][22]
    assert f'{header} "{vals[22]}" is {width - 1} digits where the column writes {width}: did it lose its leading zero?' in r["reason"]
    assert r["severity"] == "Medium" and header in r["cells"] and header not in r.get("likely", {}) and header not in r.get("maybe", {})


def sequence_across_a_digit():
    return ["Name", "ID", "Amount"], [[f"Row {i}", 9990 + i, 100 + i % 17] for i in range(211)]


def honest_widths():
    rng = np.random.default_rng(5)
    return ["Name", "Product code", "Amount"], [[f"Row {i}", int(v), 100 + i % 17] for i, v in enumerate(rng.integers(1000, 1000000, 150))]


def price_column():
    rng = np.random.default_rng(6)
    vals = [int(v) for v in rng.integers(10000, 100000, 150)]
    vals[10], vals[50], vals[90] = 9500, 8800, 9100
    return ["Name", "Price", "Amount"], [[f"Row {i}", v, 100 + i % 17] for i, v in enumerate(vals)]


@pytest.mark.parametrize("make, col", [(sequence_across_a_digit, "ID"), (honest_widths, "Product code"), (price_column, "Price")])
def test_honest_columns_with_mixed_widths_are_no_lost_zero(make, col):
    out = scan(*make())
    assert not [r for r in out["rows"] if "leading zero" in r["reason"]]


@pytest.mark.parametrize("short, flagged", [({22: 4, 77: 3}, [22, 77]), ({22: 4, 77: 2}, []), ({22: 4, 77: 4, 80: 4, 90: 4, 100: 4, 110: 4, 120: 4}, [22, 77, 80, 90, 100, 110, 120]), ({22: 4, 77: 4, 80: 4, 90: 4, 100: 4, 110: 4, 120: 4, 130: 4}, [])])
def test_a_zipless_code_column_flags_only_codes_one_or_two_digits_short_and_only_when_few(short, flagged):
    # a code 3 digits short is a different code, and when 8 of 150 are short the column is no fixed width
    assert lost(scan(*codes("ZIP", 150, 5, short)[:2]), "ZIP") == flagged


@pytest.mark.parametrize("width, n, short, flagged", [(4, 150, {22: 3}, [22]), (3, 150, {22: 2, 77: 2, 120: 2}, []),
                                                       (5, 20, {7: 4}, [7]), (5, 19, {7: 4}, [])])
def test_a_zipless_code_column_needs_width_4_and_enough_cells_for_one_short_to_be_under_5_percent(width, n, short, flagged):
    # 19 cells with one short is 94.7% one width: the 95% share already needs 20 cells, so no separate count guard
    assert lost(scan(*codes("ZIP", n, width, short)[:2]), "ZIP") == flagged
