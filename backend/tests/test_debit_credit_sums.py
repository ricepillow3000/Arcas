import random

from anomaly_hunter.server import create_app

APP = create_app().test_client()
LEDGER = ["Entry", "Account", "Debit", "Credit", "Amount"]
TRIAL = ["company", "gl_account", "debit_total", "credit_total", "balance"]


def ledger(n, seed=7):
    rnd, rows = random.Random(seed), []
    for i in range(n):
        v = rnd.randrange(100, 90000)
        d, c = (v, 0) if rnd.random() < 0.5 else (0, v)
        rows.append([f"JE-{1000 + i}", str(rnd.choice([1000, 1100, 2000, 4000, 5000])), d, c, d - c])
    return rows


def trial(n, seed=7):
    rnd, rows = random.Random(seed), []
    for i in range(n):
        d = round(rnd.uniform(0, 200000), 2) if rnd.random() < 0.6 else 0
        c = round(rnd.uniform(0, 200000), 2) if rnd.random() < 0.6 else 0
        rows.append(["1000", str(4000 + i), d, c, round(d - c, 2)])
    return rows


def said(columns, rows, row):
    r = APP.post("/scan", json={"columns": columns, "rows": rows, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"][row]


def test_a_slip_in_a_ledger_or_trial_balance_names_the_three_cells_and_blames_none_never_a_debit_of_0():
    for columns, base, debit, credit, signed in ((LEDGER, ledger(200), 2, 3, 4), (TRIAL, trial(200), 2, 3, 4)):
        for slipped in (debit, credit, signed):
            rows = [list(r) for r in base]
            rows[40][slipped] += 3600
            got = said(columns, rows, 40)
            d, c, s = (rows[40][k] for k in (debit, credit, signed))
            name = lambda k: columns[k]
            three = f"{name(debit)} {d:.15g}, {name(credit)} {c:.15g} and {name(signed)} {s:.15g} do not add up: "
            assert got["reason"].startswith(three) and got["reason"].count(" add up") == 1, (columns[slipped], got["reason"])
            assert " does not add up" not in got["reason"]
            assert set(got["cells"]) == {name(debit), name(credit), name(signed)}


def test_a_p_and_l_whose_adjustments_take_both_signs_blames_no_honest_cell_and_offers_the_slips_fix():
    rnd, rows = random.Random(11), []
    for i in range(40):
        revenue, adjust = rnd.randrange(1000, 9000), rnd.randrange(-500, 500)
        rows.append([f"P{i}", revenue, adjust, revenue + adjust])
    right = rows[9][3]
    rows[9][3] = 0
    got = said(["Period", "Revenue", "Adjustments", "Net"], rows, 9)
    assert got["reason"].startswith(f"Revenue {rows[9][1]}, Adjustments {rows[9][2]} and Net 0 do not add up: "), got["reason"]
    assert got["choices"]["Net"] == right  # one of the buttons the card offers, as before


def test_headers_with_a_dash_keep_their_sum_and_its_fix_in_the_pane_and_power_bi():
    from anomaly_hunter import powerbi
    rnd, rows = random.Random(13), []
    for _ in range(40):
        e, w = rnd.randrange(100, 900), rnd.randrange(100, 900)
        rows.append([e, w, e + w])
    rows[7][0] *= 10
    columns = ["Sales - East", "Sales - West", "Sales - Total"]
    got = said(columns, rows, 7)
    assert got["likely"] == {"Sales - East": rows[7][0] // 10}
    assert powerbi.suggested_fix(columns, rows[7], dict(got, reason=got["reason"].split("; Sales - East weird")[0])) == \
        f"Sales - East: {rows[7][0]} → {rows[7][0] // 10}"


def test_a_balance_ten_times_too_big_on_a_trial_balance_is_offered_its_fix_in_power_bi_as_in_the_pane():
    from anomaly_hunter import powerbi
    rows = [list(r) for r in trial(200)]
    rows[40][4] *= 10
    got = said(TRIAL, rows, 40)
    assert got["likely"] == {"balance": rows[40][4] / 10}
    assert powerbi.suggested_fix(TRIAL, rows[40], got) == f"balance: {rows[40][4]:.15g} → {rows[40][4] / 10:.15g}"


def test_a_sum_whose_two_parts_both_take_both_signs_is_still_said_as_a_sum():
    rnd, rows = random.Random(3), []
    for i in range(200):
        total, k = rnd.randrange(100, 9000), rnd.randrange(-5000, 5000)
        rows.append([f"R{i}", total + k, -k, total])
    rows[40][3] += 3600
    got = said(["Region", "Sales", "Returns", "Net"], rows, 40)
    assert got["reason"].startswith(f"Net {rows[40][3]} does not add up: Sales + Returns = "), got["reason"]


def test_one_negative_slip_in_a_column_of_positive_parts_does_not_make_the_sum_a_difference():
    rnd, rows = random.Random(5), []
    for i in range(200):
        a, b = rnd.randrange(100, 9000), rnd.randrange(100, 9000)
        rows.append([f"R{i}", a, b, a + b])
    rows[40][1] = -rows[40][1]  # a lost sign: one row in 200, a slip, not a column of both signs
    got = said(["Region", "Food", "Drinks", "Total"], rows, 40)
    assert f"Total {rows[40][3]} does not add up: Food + Drinks = " in got["reason"] and " - " not in got["reason"], got["reason"]


def test_an_amount_typed_over_its_formula_is_the_one_cell_named_on_a_ledger():
    rows = [list(r) for r in ledger(200)]
    formulas = [[None, None, None, None, "=RC[-2]-RC[-1]"] for _ in rows]
    formulas[40][4], rows[40][4] = None, rows[40][4] + 3600  # typed over, and wrong: the formula check pins Amount
    r = APP.post("/scan", json={"columns": LEDGER, "rows": rows, "strength": 5, "formulas": formulas})
    got = r.get_json()["rows"][40]
    assert " do not add up: " in got["reason"] and "typed number" in got["reason"], got["reason"]
    assert got["cells"] == ["Amount"], "Debit and Credit are fine: the formula check says Amount is the broken cell"
