"""AH-252: an Amount typed "830-" (an accounting export writes the minus after the number, and Excel keeps it as text) is
the number -830 written the accountant's way, so it is said as a number typed as text and its card can type -830. Only
that exact shape: a code like "A-830-" or a part "12-" is still just text."""
import random

from anomaly_hunter.server import create_app

C = create_app().test_client()
SAID = "is typed as text, so Excel's SUM and AVERAGE skip it"


def orders(plants, n=100, seed=4):
    r = random.Random(seed)
    rows = [[f"SO-{10001 + i}", r.choice(["North", "South", "East", "West"]), round(r.uniform(150, 2400), 2)] for i in range(n)]
    for i, v in plants.items():
        rows[i][2] = v
    return ["Order ID", "Region", "Amount"], rows


def reasons(plants):
    cols, rows = orders(plants)
    out = C.post("/scan", json={"columns": cols, "rows": rows}).get_json()["rows"]
    return {i: o["reason"] for i, o in enumerate(out) if o["severity"] not in (None, "Noted")}


def test_a_trailing_minus_is_said_as_a_number_typed_as_text_and_names_the_number_it_is():
    hit = reasons({14: "830-", 52: "1,234.50-", 88: "$99-"})
    assert sorted(hit) == [14, 52, 88]
    assert f'Amount "830-" {SAID}' in hit[14] and "-830" in hit[14]
    assert f'Amount "1,234.50-" {SAID}' in hit[52] and "-1234.5" in hit[52]
    assert f'Amount "$99-" {SAID}' in hit[88] and "-99" in hit[88]


def test_a_trailing_minus_that_is_no_exact_number_stays_the_old_text_in_a_number_column():
    for raw in ("A-830-", "8-30-", "12.-", "1,23-", "830--", "830 x-"):
        hit = reasons({14: raw})
        assert SAID not in hit.get(14, ""), raw
        assert f'Text "{raw}" in number column Amount' in hit[14], raw


def test_a_part_code_ending_in_a_minus_in_a_text_column_is_quiet():
    r = random.Random(2)
    rows = [[f"SO-{10001 + i}", r.choice(["12-", "7-", "B-4", "B-9"]), round(r.uniform(150, 2400), 2)] for i in range(60)]
    out = C.post("/scan", json={"columns": ["Order ID", "Part", "Amount"], "rows": rows}).get_json()["rows"]
    assert [o["reason"] for o in out if SAID in o["reason"]] == []


def test_a_trailing_minus_in_a_date_column_is_not_called_a_number():
    for raw in ("2020-", "830-"):
        rows = [[f"SO-{10001 + i}", f"2024-01-{1 + i % 28:02d}", 100 + i] for i in range(60)]
        rows[30][1] = raw
        out = C.post("/scan", json={"columns": ["Order ID", "Order date", "Amount"], "rows": rows}).get_json()["rows"]
        assert SAID not in out[30]["reason"] and "-830" not in out[30]["reason"] and "-2020" not in out[30]["reason"], raw
