"""AH-382: a payment and its void, the same amount with the opposite sign in one column (Kansas City's vendor payments:
-282,903.83 beside 282,903.83), is a reversal twice over, not two weird sizes. A lone minus with no positive twin is
still the flipped sign it looks like. Synthetic sheets only."""
from anomaly_hunter.server import create_app

APP = create_app().test_client()


def sheet():
    rows = [[f"P{k:03}", 20 + k % 17 * 3.5] for k in range(150)]
    rows[40][1], rows[44][1] = 282903.83, -282903.83
    rows[70][1], rows[73][1] = 48400, -48400
    for k in range(6):
        rows[90 + k][1], rows[100 + k][1] = 700 + k * 13.5, -(700 + k * 13.5)
    return ["Payment", "Amount"], rows


def scan(columns, rows):
    r = APP.post("/scan", json={"columns": columns, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def sure(out, i):
    return out[i]["severity"] in ("Medium", "High") and "Amount" in out[i]["cells"]


def test_a_payment_and_its_void_are_no_slips():
    cols, rows = sheet()
    out = scan(cols, rows)
    for i in (40, 44, 70, 73):
        assert not sure(out, i), out[i]


def test_a_minus_with_no_positive_twin_is_still_a_slip():
    cols, rows = sheet()
    rows[44][1] = -282903.84
    rows[73][1] = -48400
    rows[70][1] = 48401
    out = scan(cols, rows)
    assert sure(out, 44) and sure(out, 73)


def test_a_twin_of_two_significant_digits_proves_nothing():
    cols, rows = sheet()
    rows[70][1], rows[73][1] = 4800, -4800
    rows[40][1], rows[44][1] = 48, -48
    out = scan(cols, rows)
    assert sure(out, 70) and sure(out, 73)


def test_a_flipped_value_whose_positive_is_a_habit_of_the_column_is_still_a_slip():
    cols, rows = sheet()
    for k in range(5, 60, 5):
        rows[k][1] = 48400
    rows[73][1] = -48400
    out = scan(cols, rows)
    assert sure(out, 73)


def test_a_column_with_no_minus_signs_of_its_own_has_no_voids():
    cols, rows = sheet()
    rows = [[a, abs(v)] for a, v in rows]
    rows[44][1] = -rows[40][1]
    out = scan(cols, rows)
    assert sure(out, 44)
