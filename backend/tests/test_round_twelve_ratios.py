"""AH-292 round 12: a gross margin typed as a percent on 6 rows, a price from a margin its header states, and a net
change column over debits and credits that are blank on the other side. Made-up sheets."""
from anomaly_hunter.agents.scan_agent import scan


def asked(cols, rows):
    return scan(cols, rows, limits=scan(cols, rows, fair=False)[2], fair=False)[1]


def medium_up(out):
    return {i: f["reason"] for i, f in enumerate(out) if f["severity"] in ("Medium", "High")}


def margins(n=6, slip=True, sale=False, plain=False):
    revenue = [100000, 90000, 112000, 125500, 131800, 140250][:n]
    cogs = [80000, 64000, 79500, 86200, 92900, 97400][:n]
    rows = []
    for i, (r, c) in enumerate(zip(revenue, cogs)):
        share = (r - c) / r * 100
        rows.append([2020 + i, float(r), float(c), float(r - c), f"{share:.1f}%" if not plain else round(share / 100, 3)])
    if slip:
        rows[1][4] = "40.6%"
    if sale:
        rows[1][4], rows[3][4] = "25.0%", "35.0%"
    return rows, ["Year", "Revenue", "COGS", "Gross Profit", "GM %"]


def test_a_gross_margin_percent_that_is_not_profit_over_revenue_is_flagged_on_6_rows():
    rows, cols = margins()
    reason = medium_up(asked(cols, rows))[1]
    assert "Gross Profit" in reason and "Revenue" in reason and "28.9" in reason


def test_a_gross_margin_sheet_without_the_slip_has_nothing_flagged():
    rows, cols = margins(slip=False)
    assert medium_up(asked(cols, rows)) == {}


def test_two_margins_that_differ_from_the_rule_are_no_rule_to_break():
    rows, cols = margins(sale=True)
    assert medium_up(asked(cols, rows)) == {}


def test_a_margin_slip_on_a_4_row_sheet_is_not_read():
    rows, cols = margins(n=4)
    assert medium_up(asked(cols, rows)) == {}


def test_a_margin_typed_as_a_plain_number_keeps_the_small_sheet_floor():
    rows, cols = margins(plain=True)
    rows[1][4] = 0.406
    assert medium_up(asked(cols, rows)) == {}


def priced(n=10, slip=True, margin=True, nines=False, sale=False, head="List Price (25% margin)"):
    cost = [48.0, 36.0, 125.0, 27.0, 18.75, 66.0, 84.0, 57.0, 21.0, 93.0][:n]
    rows = [[f"Item {i}", c, round(c / 0.75, 2)] for i, c in enumerate(cost)]
    if nines:
        rows = [[r[0], r[1], float(int(r[2])) + 0.99] for r in rows]
    if slip:
        rows[2][2] = 156.25
    if sale:
        rows[2][2], rows[6][2] = 100.0, 90.0
    return rows, ["Product", "Cost", head]


def test_a_price_that_is_not_its_cost_over_one_minus_the_margin_its_header_states_is_flagged():
    rows, cols = priced()
    reason = medium_up(asked(cols, rows))[2]
    assert "Cost" in reason and "166.67" in reason


def test_a_margin_sheet_without_the_slip_has_nothing_flagged():
    rows, cols = priced(slip=False)
    assert medium_up(asked(cols, rows)) == {}


def test_prices_rounded_to_99_cents_under_a_margin_header_have_nothing_flagged():
    rows, cols = priced(slip=False, nines=True)
    rows[2][2] = 155.99
    assert medium_up(asked(cols, rows)) == {}


def test_two_sale_prices_under_a_margin_header_are_no_rule_to_break():
    rows, cols = priced(sale=True)
    assert medium_up(asked(cols, rows)) == {}


def test_a_percent_in_a_header_that_is_no_margin_is_not_read_as_one():
    rows, cols = priced(head="List Price (25% off)")
    assert medium_up(asked(cols, rows)) == {}


def test_a_margin_header_on_4_rows_is_not_read():
    rows, cols = priced(n=4)
    assert medium_up(asked(cols, rows)) == {}


def ledger(slip=True):
    debit = [250.0, None, None, 410.0, None, None, 95.75, None, 520.0, None, None, 330.6]
    credit = [None, 80.5, 120.25, None, 66.4, 310.0, None, 42.1, None, 188.3, 74.9, None]
    rows, balance = [], 1000.0
    for i, (d, c) in enumerate(zip(debit, credit)):
        net = round((d or 0) - (c or 0), 2)
        balance = round(balance + net, 2)
        rows.append([f"2026-03-{i + 1:02d}", d, c, net, balance])
    if slip:
        rows[4][3] = -46.4
    return rows, ["Date", "Debit", "Credit", "Net Change", "Running Balance"]


def test_a_net_change_that_is_not_debit_less_credit_is_flagged_where_one_of_them_is_blank_on_every_row():
    rows, cols = ledger()
    reason = medium_up(asked(cols, rows))[4]
    assert "Net Change -46.4 does not add up" in reason and "-66.4" in reason


def test_a_ledger_without_the_slip_has_nothing_flagged():
    rows, cols = ledger(slip=False)
    assert medium_up(asked(cols, rows)) == {}


def test_a_lone_blank_part_is_missing_not_zero():
    rows = [[f"R{i}", 100.0 + i * 7, 20.0 + i, round(120.0 + i * 8, 2)] for i in range(12)]
    rows[5][2] = None
    cols = ["Row", "Net", "VAT", "Gross"]
    assert not any("does not add up" in r for r in medium_up(asked(cols, rows)).values())


def test_a_percent_column_beside_a_product_does_not_lower_the_products_floor():
    rows = [[f"Item {i}", q, p, q * p, f"{i + 3}.0%"] for i, (q, p) in enumerate([(3, 4.0), (5, 2.5), (2, 9.0), (7, 1.5), (4, 3.0), (6, 2.0)])]
    rows[2][3] = 20.0
    cols = ["Item", "Qty", "Unit price", "Line total", "Discount %"]
    assert not any("does not add up" in r for r in medium_up(asked(cols, rows)).values())


def test_a_net_change_blank_where_a_row_has_a_debit_is_no_miss_of_the_rule():
    rows, cols = ledger(slip=False)
    rows[1][3] = None
    for i in (2, 4):
        rows[i][1:4] = [None, None, None]
    assert not any("does not add up" in r for r in medium_up(asked(cols, rows)).values())


def test_an_opening_row_with_a_net_change_and_no_debit_or_credit_is_no_miss_of_the_rule():
    rows, cols = ledger(slip=False)
    rows[0][1], rows[0][3] = None, 1000.0
    assert not any("does not add up" in r for r in medium_up(asked(cols, rows)).values())


def test_a_margin_slip_leads_with_the_percent_when_the_profit_is_revenue_less_cogs_on_its_row():
    rows, cols = margins()
    reason = medium_up(asked(cols, rows))[1]
    assert reason.startswith("GM % 40.6%") and "28.9%" in reason and "Gross Profit 26000 does not add up" not in reason
    assert "either GM % or" in reason and set(asked(cols, rows)[1]["cells"]) == {"GM %", "Gross Profit", "Revenue", "COGS"}
    assert not asked(cols, rows)[1].get("likely") and not asked(cols, rows)[1].get("maybe")


def test_a_debit_typed_wrong_where_the_running_balance_follows_the_net_change_never_blames_the_net_change():
    rows, cols = ledger(slip=False)
    rows[3][1] = 510.0
    assert not any("Net Change 410 does not add up" in r for r in medium_up(asked(cols, rows)).values())


def flagged(cols, rows):
    return [f for f in asked(cols, rows) if f["severity"] in ("Medium", "High")]


def cells_of(cols, rows, i):
    out = asked(cols, rows)[i]
    return out.get("cells") or out.get("columns") or out.get("cols")


def test_a_profit_typed_wrong_beside_an_honest_margin_blames_the_profit_not_the_margin():
    rows, cols = margins(slip=False)
    rows[1][3] = 62000.0
    reason = medium_up(asked(cols, rows))[1]
    assert reason.startswith("Gross Profit 62000") and "GM % 28.9% does not add up" not in reason
    assert "Gross Profit" in asked(cols, rows)[1]["cells"]


def test_a_profit_slip_where_the_margin_is_rounded_gets_no_likely_card_with_or_without_cogs():
    for n in (6, 9):
        rows = [[2020 + i, float(r), round(r * s, 2) if i != 1 else 62000.0, f"{s * 100:.1f}%"] for i, (r, s) in enumerate(
            zip([100000, 90000, 112000, 125500, 131800, 140250, 150300, 99800, 120700][:n], [.2, .289, .29, .313, .295, .306, .307, .296, .288][:n]))]
        rows[1][2] = 62000.0
        out = asked(["Year", "Revenue", "Gross Profit", "GM %"], rows)
        assert out[1]["severity"] in ("Medium", "High") and not out[1].get("likely") and not out[1].get("maybe")


def test_a_vat_left_blank_on_3_rows_is_a_missing_value_not_a_zero():
    net = [100.0 + 7 * i for i in range(12)]
    rows = [[f"R{i}", n, round(n * 0.2, 2), round(n * 1.2, 2)] for i, n in enumerate(net)]
    for i in (3, 7, 9):
        rows[i][2] = None
    rows[3][3] = rows[7][3] = rows[10][3] = None
    rows[9][3] = 192.0
    assert not any("does not add up" in r for r in medium_up(asked(["Row", "Net", "VAT", "Gross"], rows)).values())


def cashbook(slip_balance=True):
    receipts = [250, 0, 0, 410, 0, 0, 95.75, 0, 520, 0, 0, 330.6]
    payments = [0, 80.5, 120.25, 0, 66.4, 310, 0, 42.1, 0, 188.3, 74.9, 0]
    rows, balance = [], 1000.0
    for i, (r, p) in enumerate(zip(receipts, payments)):
        net = round(r - p, 2)
        if i == 4:
            net = -46.4
        balance = round(balance + net, 2)
        rows.append([f"2026-03-{i + 1:02d}", float(r), float(p), net, balance])
    return rows, ["Date", "Receipts", "Payments", "Net Change", "Balance"]


def test_a_net_change_typo_that_the_balance_follows_is_said_undecided_with_no_card():
    rows, cols = cashbook()
    out = asked(cols, rows)[4]
    assert out["severity"] in ("Medium", "High") and "Net Change -46.4 is not Receipts - Payments (-66.4)" in out["reason"]
    assert "either Net Change or" in out["reason"] and not out.get("likely") and not out.get("maybe")
    assert "the slip is in" not in out["reason"]


def test_a_net_change_blank_where_a_memo_stands_in_for_it_is_no_row_of_the_rule():
    rows, cols = ledger(slip=False)
    cols = cols + ["Memo"]
    for r in rows:
        r.append(None)
    rows[1][3] = None
    for i in (2, 4):
        rows[i][1:4] = [None, None, None]
    for i in (1, 2, 4):
        rows[i][5] = 5.0 + i
    assert not any("does not add up" in r for r in medium_up(asked(cols, rows)).values())


def test_a_revenue_or_cogs_slip_that_profit_followed_leaves_the_margin_undecided_not_blamed():
    for col, wrong in ((1, 9000.0), (2, 46000.0)):
        rows, cols = margins(slip=False)
        rows[1][col] = wrong
        rows[1][3] = rows[1][1] - rows[1][2]
        out = asked(cols, rows)[1]
        assert "GM % 28.9% does not fit Gross Profit ÷ Revenue" in out["reason"] and "either GM % or" in out["reason"]
        assert "GM %" not in (out.get("likely") or {}) and "GM %" not in (out.get("maybe") or {})


def test_a_profit_that_is_revenue_less_cogs_on_one_row_only_is_no_backing_and_the_percent_is_no_proven_card():
    rows, cols = margins()
    for r, c in zip(rows, [61000.0, 64000.0, 70500.0, 5300.0, 99100.0, 20400.0]):
        r[2] = c
    out = asked(cols, rows)[1]
    assert "either" not in out["reason"] and out["reason"].startswith("Gross Profit 26000") and not out.get("likely") and not out.get("maybe")


def commissions():
    sale = [1800.0, 2600.0, 950.0, 4200.0, 1400.0, 3100.0, 700.0, 2200.0]
    cost = [900.0, 700.0, 300.0, 1500.0, 600.0, 1200.0, 250.0, 850.0]
    rate = [3, 4, 3, 5, 3, 4, 3, 4]
    rows = [[f"P{i}", s, c, s - c, f"{r:.2f}%", round((s - c) * r / 100, 2)] for i, (s, c, r) in enumerate(zip(sale, cost, rate))]
    rows[4][5] = 32.0
    return rows, ["Salesperson", "Sale Value", "Expenses", "Profit", "Rate", "Commission"]


def test_a_commission_at_the_next_tiers_rate_keeps_its_choices_and_is_never_a_likely_rate():
    rows, cols = commissions()
    out = asked(cols, rows)[4]
    assert out["severity"] in ("Medium", "High") and out["reason"].startswith("Commission 32 does not add up")
    assert out["choices"] == {"Commission": 24.0, "Rate": 0.04} and not out.get("likely")


def test_the_sentence_names_the_cell_the_card_writes():
    rev = [100000, 90000, 112000, 125500, 131800, 140250, 150300, 99800, 120700, 133000]
    share = [.2, .289, .29, .313, .295, .306, .307, .296, .288, .301]
    rows = [[2020 + i, float(r), round(r * s, 2), f"{s * 100:.1f}%"] for i, (r, s) in enumerate(zip(rev, share))]
    rows[1][3] = "68.9%"
    out = asked(["Year", "Revenue", "Gross Profit", "GM %"], rows)[1]
    assert "GM % 68.9% does not add up" in out["reason"] and "Gross Profit 1" not in out["reason"] and out["likely"] == {"GM %": 0.289}
