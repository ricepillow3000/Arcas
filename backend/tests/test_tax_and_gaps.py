"""AH-288: what an accountant asks first. A tax column that is a fixed rate of another (Tax = 8.25% x Net, VAT 20%) is
checked row by row, and a run of check or invoice numbers with a few missing is one note. Made-up sheets."""
import numpy as np

from anomaly_hunter.agents.scan_agent import scan


def asked(cols, rows):  # as the pane does: the suggested limits first, then the scan under them
    return scan(cols, rows, limits=scan(cols, rows, fair=False)[2], fair=False)[1]


def sales(rate=0.0825, n=100, bad=None, gross=True, seed=3):
    r = np.random.default_rng(seed)
    rows = []
    for i in range(n):
        net = round(float(r.uniform(20, 400)), 2)
        tax = round(net * rate, 2)
        rows.append([f"SO-{i}", net, tax, round(net + tax, 2)] if gross else [f"SO-{i}", net, tax])
    for i, tax in (bad or {}).items():
        rows[i][2] = tax
    return rows, asked(["Order", "Net", "Tax", "Gross"] if gross else ["Order", "Net", "Tax"], rows)


def says(out, i):
    return out[i]["reason"]


def test_a_tax_that_is_not_the_rate_of_its_net_is_flagged_with_the_rate_as_the_fix():
    rows, out = sales(bad={30: 29.9})
    assert "Tax 29.9 does not add up: Net × 8.25% = " in says(out, 30)
    assert out[30]["likely"] == {"Tax": round(rows[30][1] * 0.0825, 2)}


def test_a_tax_that_is_not_the_rate_of_its_net_is_flagged_without_a_gross_column_too():
    rows, out = sales(bad={30: 29.9}, gross=False)
    assert "Tax 29.9 does not add up: Net × 8.25% = " in says(out, 30)
    assert out[30]["likely"] == {"Tax": round(rows[30][1] * 0.0825, 2)}


def test_a_vat_of_twenty_percent_is_found_the_same_way():
    rows, out = sales(rate=0.2, bad={12: 55.0})
    assert "Tax 55 does not add up: Net × 20% = " in says(out, 12)
    assert out[12]["likely"] == {"Tax": round(rows[12][1] * 0.2, 2)}


def test_a_net_ten_times_too_big_gets_the_net_back_from_its_tax():
    rows, _ = sales(gross=False)
    net = rows[40][1]
    rows[40][1] = round(net * 10, 2)
    out = asked(["Order", "Net", "Tax"], rows)
    assert out[40]["likely"] == {"Net": net}


def test_a_gross_that_is_not_net_plus_its_rate_based_tax_is_still_flagged_with_its_answer():
    rows, out = sales()
    rows[55][3] = round(rows[55][3] + 40, 2)
    out = asked(["Order", "Net", "Tax", "Gross"], rows)
    assert "Gross" in says(out, 55) and "does not add up: Net + Tax" in says(out, 55)
    assert out[55]["choices"]["Gross"] == round(rows[55][1] + rows[55][2], 2)


def test_a_row_whose_gross_agrees_with_its_odd_tax_is_flagged_but_never_given_a_fix():
    rows, out = sales()
    rows[30][2] = 29.9
    rows[30][3] = round(rows[30][1] + 29.9, 2)
    out = asked(["Order", "Net", "Tax", "Gross"], rows)
    assert "Tax 29.9 does not add up: Net × 8.25%" in says(out, 30)
    assert not out[30].get("likely")


def test_a_row_with_no_tax_at_all_is_flagged_but_never_given_a_fix():
    rows, out = sales(gross=False, bad={30: 0})
    assert "Tax 0 does not add up: Net × 8.25%" in says(out, 30)
    assert not out[30].get("likely")


def test_taxes_all_rounded_to_the_cent_flag_nothing():
    for seed in range(5):
        _, out = sales(seed=seed)
        assert not any("does not add up" in o["reason"] for o in out)


def test_the_rate_holds_with_5_of_100_rows_off_and_each_of_them_is_flagged():
    _, out = sales(bad={i: 25.0 for i in (3, 20, 41, 63, 90)})
    assert [i for i, o in enumerate(out) if "Tax 25 does not add up: Net × 8.25%" in o["reason"]] == [3, 20, 41, 63, 90]


def test_with_6_of_100_rows_off_there_is_no_single_rate_and_none_is_flagged():
    _, out = sales(bad={i: 25.0 for i in (3, 20, 41, 63, 90, 77)})
    assert not any("× 8.25%" in o["reason"] for o in out)


def test_taxes_at_different_rates_by_region_flag_nothing():
    r = np.random.default_rng(4)
    rows = []
    for i in range(120):
        net = round(float(r.uniform(20, 400)), 2)
        region, rate = [("TX", 0.0825), ("CA", 0.0725), ("OR", 0.0)][i % 3]
        rows.append([f"SO-{i}", region, net, round(net * rate, 2)])
    out = asked(["Order", "Region", "Net", "Tax"], rows)
    assert not any("does not add up" in o["reason"] for o in out)


def register(missing=(), n=60, first=1001, shuffle=False):
    nums = [first + k for k in range(n) if first + k not in missing]
    r = np.random.default_rng(8)
    if shuffle:
        r.shuffle(nums)
    rows = [[no, f"Payee {k % 7}", round(float(r.uniform(50, 900)), 2)] for k, no in enumerate(nums)]
    return rows, asked(["Check No", "Payee", "Amount"], rows)


def noted(out):
    return [o["reason"] for o in out if "Check No skips" in o["reason"]]


def test_a_check_register_with_two_numbers_missing_notes_them_once():
    _, out = register(missing={1043, 1044})
    assert len(noted(out)) == 1 and "Check No skips 1043-1044" in noted(out)[0]


def test_a_single_missing_check_is_named_alone_and_several_gaps_are_listed():
    _, out = register(missing={1010, 1020, 1021, 1050}, n=100)
    assert "Check No skips 1010, 1020-1021 and 1050" in noted(out)[0]


def test_the_gap_note_is_worth_a_check_and_sits_on_the_row_after_the_gap():
    rows, out = register(missing={1043, 1044})
    at = next(i for i, o in enumerate(out) if "Check No skips" in o["reason"])
    assert rows[at][0] == 1045 and out[at]["severity"] == "Low" and out[at]["cells"] == ["Check No"]


def test_a_register_not_in_order_still_notes_what_is_missing():
    _, out = register(missing={1043, 1044}, shuffle=True)
    assert "Check No skips 1043-1044" in noted(out)[0]


def test_a_consecutive_check_list_has_no_note():
    _, out = register()
    assert not noted(out)


def test_a_register_missing_5_of_100_numbers_is_noted_and_6_of_100_is_not():
    _, out = register(missing={1010, 1020, 1030, 1040, 1050}, n=100)
    assert noted(out)
    _, out = register(missing={1010, 1020, 1030, 1040, 1050, 1060}, n=100)
    assert not noted(out)


def test_a_register_of_20_numbers_is_judged_and_one_of_19_is_not():
    _, out = register(missing={1010}, n=21)
    assert noted(out)
    _, out = register(missing={1010}, n=20)
    assert not noted(out)


def test_ids_that_are_not_a_sequence_have_no_note():
    r = np.random.default_rng(2)
    ids = sorted(int(v) for v in r.choice(np.arange(1000, 9999), 80, replace=False))
    rows = [[no, round(float(r.uniform(50, 900)), 2)] for no in ids]
    out = asked(["Check No", "Amount"], rows)
    assert not any("skips" in o["reason"] for o in out)


def test_numbers_that_count_by_ten_have_no_note():
    r = np.random.default_rng(6)
    rows = [[1000 + 10 * k, round(float(r.uniform(5, 900)), 2)] for k in range(60) if k != 20]
    out = asked(["Invoice No", "Amount"], rows)
    assert not any("skips" in o["reason"] for o in out)


def test_a_tax_only_half_off_and_inside_the_columns_usual_range_still_gets_its_fix():
    rows, out = sales(gross=False)
    rows[30][2] = round(rows[30][2] * 1.5, 2)
    out = asked(["Order", "Net", "Tax"], rows)
    assert "Tax" in says(out, 30) and "does not add up: Net × 8.25%" in says(out, 30)
    assert out[30]["likely"] == {"Tax": round(rows[30][1] * 0.0825, 2)}


def test_a_rate_written_to_five_decimals_is_found():
    rows, out = sales(rate=0.07625, bad={30: 29.9}, n=200)
    assert "Tax 29.9 does not add up: Net × 7.625% = " in says(out, 30)


def test_a_commission_of_sixty_percent_is_a_rate_but_a_column_copied_whole_is_not():
    rows, out = sales(rate=0.6, bad={30: 100.0})
    assert "× 60%" in says(out, 30)
    copy = [[o, n, n, g] for o, n, _, g in rows]
    copy[30][2] = 100.0
    out = asked(["Order", "Net", "Same", "Gross"], copy)
    assert not any("× 100%" in o["reason"] for o in out)


def test_a_column_that_only_roughly_follows_another_does_not_use_up_the_rates_tried(monkeypatch):
    from anomaly_hunter.engine import pipeline
    monkeypatch.setattr(pipeline, "RATES", 1)
    r = np.random.default_rng(5)
    rows = []
    for i in range(100):
        a = round(float(r.uniform(20, 400)), 2)
        net = round(float(r.uniform(20, 400)), 2)
        rows.append([f"SO-{i}", a, round(a * float(r.uniform(0.3, 0.9)), 2), net, round(net * 0.0825, 2)])
    rows[30][4] = 29.9
    out = asked(["Order", "A", "B", "Net", "Tax"], rows)
    assert "Tax 29.9 does not add up: Net × 8.25%" in says(out, 30)


def test_only_the_first_rates_in_sheet_order_are_tried(monkeypatch):
    from anomaly_hunter.engine import pipeline
    monkeypatch.setattr(pipeline, "RATES", 1)
    r = np.random.default_rng(6)
    rows = []
    for i in range(100):
        net = round(float(r.uniform(20, 400)), 2)
        rows.append([f"SO-{i}", net, round(net * 0.0825, 2), round(net * 0.1, 2)])
    rows[30][2], rows[31][3] = 29.9, 39.9
    out = asked(["Order", "Net", "Tax", "Commission"], rows)
    assert "Tax 29.9 does not add up: Net × 8.25%" in says(out, 30)
    assert "Commission" not in says(out, 31)


def test_six_gaps_are_listed_as_five_and_a_count():
    _, out = register(missing={1010, 1020, 1030, 1040, 1050, 1060}, n=200)
    assert "Check No skips 1010, 1020, 1030, 1040, 1050 and 1 more" in noted(out)[0]


def test_a_column_of_decimals_counting_up_has_no_gap_note():
    rows = [[f"{10 + k}.5", float(k) * 3.7] for k in range(40) if k != 15]
    out = asked(["Version No", "Amount"], rows)
    assert not any("skips" in o["reason"] for o in out)


def barely_moving(wide):
    r = np.random.default_rng(9)
    rows = []
    for i in range(100):
        net = round(float(r.uniform(20, 400)), 2) if i < wide else 100.0 + 0.02 * (i % 3)
        rows.append([f"SO-{i}", round(net, 2), round(net * 0.0825, 2)])
    rows[2][2] = 12.5
    return asked(["Order", "Net", "Tax"], rows)


def test_a_column_that_is_its_usual_value_on_95_of_100_rows_is_no_rate_and_94_is():
    assert "does not add up: Net ×" not in says(barely_moving(5), 2)
    assert "does not add up: Net ×" in says(barely_moving(6), 2)


def test_ids_written_as_text_with_leading_zeros_have_no_gap_note():
    rows = [[f"{101 + k:06d}", float(k) * 3.7 + (k % 5)] for k in range(40) if k != 15]
    out = asked(["Employee ID", "Amount"], rows)
    assert not any("skips" in o["reason"] for o in out)


def with_flat(value, name):
    rows, _ = sales(gross=False)
    rows = [r + [value] for r in rows]
    rows[30][2] = 29.9
    return rows, asked(["Order", "Net", "Tax", name], rows)


def test_a_flat_shipping_charge_beside_net_and_tax_leaves_the_tax_rate_check_on():
    rows, out = with_flat(5.0, "Shipping")
    assert "Tax 29.9 does not add up: Net × 8.25% = " in says(out, 30)
    assert out[30]["likely"] == {"Tax": round(rows[30][1] * 0.0825, 2)}


def test_a_tax_rate_column_of_8_25_on_every_row_still_flags_a_tax_off_that_rate():
    rows, out = with_flat(8.25, "Tax Rate %")
    assert "Tax 29.9 does not add up" in says(out, 30)


def vat_sheet(n=40):
    net = [round(9.99 + i * 1.37, 2) for i in range(n)]
    rows = [[f"Item {i}", round(x + round(x * 0.2, 2), 2), x, round(x * 0.2, 2)] for i, x in enumerate(net)]
    return rows, [list(r) for r in rows]


def vat_asked(rows):
    return asked(["Item", "Gross", "Net", "VAT"], rows)


def test_a_gross_one_too_high_gives_no_fix_that_changes_net_or_vat():
    rows, truth = vat_sheet()
    rows[5][1] = round(rows[5][1] + 1, 2)
    likely = vat_asked(rows)[5].get("likely") or {}
    assert "Net" not in likely and "VAT" not in likely


def test_a_net_one_too_high_never_gets_a_fix_other_than_the_true_net():
    rows, truth = vat_sheet()
    rows[5][2] = round(rows[5][2] + 1, 2)
    likely = vat_asked(rows)[5].get("likely") or {}
    assert likely.get("Net", truth[5][2]) == truth[5][2]


def test_a_net_ten_times_too_big_never_gets_a_wrong_fix_or_changes_a_correct_tax():
    for bad in (20, 60):
        rows, _ = sales(gross=False)
        truth = [list(r) for r in rows]
        rows[bad][1] = round(rows[bad][1] * 10, 2)
        out = asked(["Order", "Net", "Tax"], rows)
        for i, o in enumerate(out):
            for col, v in (o.get("likely") or {}).items():
                assert v == truth[i][{"Net": 1, "Tax": 2}[col]] and (col == "Net" or i != bad), (bad, i, col, v)


def test_a_net_far_too_big_is_never_solved_back_from_a_rounded_tax():
    rows, _ = sales(gross=False)
    truth = rows[20][1]
    rows[20][1] = round(truth * 37, 2)
    likely = asked(["Order", "Net", "Tax"], rows)[20].get("likely") or {}
    assert likely.get("Net", truth) == truth and "Tax" not in likely


def test_a_flat_rate_break_shows_the_arithmetic_rounded_like_the_column():
    rows, _ = sales(gross=False)
    rows = [r + [0.0825] for r in rows]
    rows[30][1], rows[30][2] = 126.45, 99.0
    out = asked(["Order", "Net", "Tax", "Rate"], rows)
    assert "= 10.43" in says(out, 30) and "10.432125" not in says(out, 30)


def invoices(total=False, n=100, seed=7):
    r = np.random.default_rng(seed)
    rows = []
    for i in range(n):
        labour, parts = round(float(r.uniform(20, 300)), 2), round(float(r.uniform(10, 200)), 2)
        sub = round(labour + parts, 2)
        tax = round(sub * 0.0825, 2)
        rows.append([f"INV-{i}", labour, parts, sub, tax] + ([round(sub + tax, 2)] if total else []))
    return rows, ["Invoice", "Labour", "Parts", "Subtotal", "Tax"] + (["Total"] if total else [])


def test_a_tax_off_its_subtotal_is_flagged_when_the_subtotal_is_labour_plus_parts():
    rows, cols = invoices()
    rows[30][4] = 29.9
    out = asked(cols, rows)
    assert "Tax 29.9 does not add up: Subtotal × 8.25% = " in says(out, 30)
    assert out[30]["likely"] == {"Tax": round(rows[30][3] * 0.0825, 2)}


def test_an_odd_tax_that_its_total_agrees_with_is_still_flagged_beside_a_subtotal():
    rows, cols = invoices(total=True)
    rows[30][4] = 29.9
    rows[30][5] = round(rows[30][3] + 29.9, 2)
    assert "Tax 29.9 does not add up: Subtotal × 8.25% = " in says(asked(cols, rows), 30)


def test_a_tax_typed_a_tenth_too_small_is_given_the_true_tax_not_a_guess_at_its_net():
    rows, _ = sales(gross=False)
    typed = {20: (20.6, 0.17), 60: (88.5, 0.73)}
    for i, (net, tax) in typed.items():
        rows[i][1], rows[i][2] = net, tax
    out = asked(["Order", "Net", "Tax"], rows)
    assert [out[i].get("likely") for i in typed] == [{"Tax": 1.7}, {"Tax": 7.3}]


def test_the_rates_of_64_proportional_columns_are_found_fast():
    import time
    from anomaly_hunter.engine.pipeline import _rates
    base = np.random.default_rng(1).uniform(100, 1000, 200)
    a = np.round(np.outer(base, 0.5 + np.arange(64) / 64 * 0.49), 2)
    started = time.perf_counter()
    _rates(a, list(range(64)))
    assert time.perf_counter() - started < 1.0
