"""AH-292 batch 5: a row that breaks two rules is blamed on the one cell whose fix makes every rule hold (T1), and a Total row
whose share column does not add up is still a totals row (U). Made-up sheets, small."""
import csv
import io

from anomaly_hunter.agents.scan_agent import scan


def sheet(text):
    def cell(t):
        t = t.strip()
        return float(t) if t and t.replace(".", "", 1).replace("-", "", 1).isdigit() else (t or None)
    rows = list(csv.reader(io.StringIO(text.strip())))
    return rows[0], [[cell(v) for v in r] for r in rows[1:]]


def asked(text):
    cols, rows = sheet(text)
    return scan(cols, rows, limits=scan(cols, rows, fair=False)[2], fair=False)[1]


def medium_plus(out):
    return {i: o for i, o in enumerate(out) if o["severity"] in ("Medium", "High")}


JOBS = """Job,Service cost,Tax rate,Tax,Total
Job 01,412.50,9%,37.13,449.63
Job 02,88.00,9%,7.92,95.92
Job 03,150.75,9%,13.57,164.32
Job 04,230.00,9%,20.70,250.70
Job 05,61.20,9%,5.51,66.71
Job 06,305.40,9%,27.49,332.89
Job 07,120.10,9%,TAX7,TOTAL7
Job 08,47.65,9%,4.29,51.94
Job 09,199.99,9%,18.00,217.99
Job 10,76.30,9%,6.87,83.17
Job 11,540.00,9%,48.60,588.60
Job 12,33.45,9%,3.01,36.46"""

BUDGET = """Line,Budget,Actual,Variance,Variance %
Rent,800.00,1000.00,200.00,25.00%
Travel,250.00,210.00,-40.00,-16.00%
Printing,120.00,150.00,30.00,25.00%
Software,400.00,400.00,0.00,0.00%
Phone,90.00,76.50,-13.50,-15.00%
Repairs,300.00,520.00,220.00,PCT6
Training,600.00,576.00,-24.00,-4.00%
Insurance,240.00,240.00,0.00,0.00%
Fuel,180.00,205.20,25.20,14.00%
Postage,60.00,42.00,-18.00,-30.00%
Advertising,500.00,610.00,110.00,22.00%
Supplies,175.00,158.25,-16.75,-9.57%"""

SPEND = """Category,Amount,Share of total
Salaries,500.00,20.00%
Rent,300.00,12.00%
Utilities,100.00,4.00%
Insurance,175.00,INS
Marketing,250.00,10.00%
Travel,75.00,3.00%
Software,125.00,5.00%
Training,50.00,2.00%
Repairs,200.00,8.00%
Postage,25.00,1.00%
Bank fees,100.00,4.00%
Other,600.00,24.00%
TOTALROW"""


def jobs(tax, total):
    return JOBS.replace("TAX7", tax).replace("TOTAL7", total)


def budget(pct):
    return BUDGET.replace("PCT6", pct)


def spend(insurance, total):
    return SPEND.replace("INS", insurance).replace("TOTALROW", total)


def test_a_tax_that_is_not_the_rate_times_the_cost_is_blamed_not_the_total_that_adds_up_with_the_right_tax():
    row = medium_plus(asked(jobs("27.49", "130.91")))[6]
    assert row["reason"].startswith("Tax 27.49") and "10.81" in row["reason"]
    assert row["cells"] == ["Tax"]


def test_a_total_that_is_not_cost_plus_tax_is_still_blamed_where_the_tax_is_right():
    row = medium_plus(asked(jobs("10.81", "135.00")))[6]
    assert row["reason"].startswith("Total 135") and row["cells"] == ["Total"]


def test_a_row_where_no_one_cell_fixes_both_rules_keeps_the_sum_blame_on_the_total():
    row = medium_plus(asked(jobs("27.49", "140.00")))[6]
    assert row["reason"].startswith("Total 140")


def test_a_clean_job_sheet_flags_nothing():
    assert medium_plus(asked(jobs("10.81", "130.91"))) == {}


def test_a_variance_percent_that_is_not_variance_over_budget_is_blamed_not_the_variance_its_row_adds_up_with():
    row = medium_plus(asked(budget("42.31%")))[5]
    assert row["reason"].startswith("Variance % 42.31%") and row["reason"].endswith("need it to be 73.33%")
    assert row["cells"] == ["Variance %"]


def test_a_clean_budget_sheet_flags_nothing_past_a_note():
    assert medium_plus(asked(budget("73.33%"))) == {}


def test_a_total_row_whose_share_column_adds_up_to_103_is_still_a_totals_row_and_says_so():
    out = medium_plus(asked(spend("10.00%", "Total,2500.00,100.00%")))
    assert "(maybe" not in " ".join(o["reason"] for o in out.values())
    assert out[12]["reason"].startswith("Share of total")


def test_a_total_row_that_matches_every_column_is_quiet():
    assert medium_plus(asked(spend("7.00%", "Total,2500.00,100.00%"))) == {}


def test_a_labelled_row_where_no_column_matches_the_sums_is_still_judged_as_data():
    out = medium_plus(asked(spend("10.00%", "Total,2650.00,110.00%")))
    assert "Amount weird limit" in out[12]["reason"]


def invoices(total):
    rows = ["Invoice,Qty,Unit price,Line total"]
    for i, (q, p) in enumerate([(3, 4.5), (8, 2.25), (5, 12.0), (2, 31.5), (9, 6.5), (4, 7.75), (6, 3.2), (7, 9.0), (12, 1.5), (10, 2.4)]):
        rows.append(f"INV-{i},{q},{p},{total if i == 4 else round(q * p, 2)}")
    return "\n".join(rows)


def test_a_lone_broken_rule_with_no_rule_holding_beside_it_still_blames_its_total_and_names_every_cell_of_it():
    row = medium_plus(asked(invoices("70.00")))[4]
    assert row["reason"].startswith("Line total 70")
    assert set(row["cells"]) == {"Qty", "Unit price", "Line total"}


def test_shares_adding_to_a_hundredth_of_a_percent_more_than_a_total_typed_to_two_decimals_are_said():
    out = medium_plus(asked(spend("7.01%", "Total,2500.00,100.00%")))
    assert out[12]["reason"].startswith("Share of total")


def test_shares_adding_to_more_than_a_total_typed_as_a_whole_percent_are_left_as_rounded():
    assert medium_plus(asked(spend("7.04%", "Total,2500.00,100%"))) == {}


def test_an_unlabelled_row_where_only_one_column_adds_up_is_still_judged_as_data():
    sales = [120, 95, 140, 110, 130, 105, 125, 135, 115, 100]
    rows = ["Region,Sales,Units"] + [f"R{i},{s},{u}" for i, (s, u) in enumerate(zip(sales, [12, 9, 14, 11, 13, 10, 12, 13, 11, 10]))]
    rows.append(f",{sum(sales)},9000")
    assert "Units weird limit" in medium_plus(asked("\n".join(rows)))[10]["reason"]


def test_a_typed_tax_with_a_total_added_to_match_blames_the_tax_never_the_rate_column_that_is_the_same_on_every_row():
    row = medium_plus(asked(jobs("18.01", "138.11")))[6]
    assert row["reason"].startswith("Tax 18.01")


def test_a_service_cost_typed_for_a_tax_and_total_that_agree_never_blames_the_rate_column():
    row = medium_plus(asked(jobs("10.81", "220.91").replace("120.10", "210.10")))[6]
    assert not row["reason"].startswith("Tax rate")


TWO = """Item,Amount,Qty
A1,100.00,3
A2,200.00,4
A3,150.00,5
Subtotal,450.00,12
B1,120.00,2
B2,80.00,6
B3,300.00,1
Subtotal,500.00,90
Grand total,950.00,21"""


def test_a_second_subtotal_whose_quantity_does_not_add_up_still_has_its_slip_flagged():
    assert "Qty" in medium_plus(asked(TWO))[7]["reason"]


def test_shares_are_said_as_they_were_typed_percents():
    out = medium_plus(asked(spend("10.00%", "Total,2500.00,100.00%")))
    assert out[12]["reason"].startswith("Share of total 100.00% on the totals row, but the rows above add up to 103.00% (a difference of 3.00%)")


NEG = """Account,Debit,Credit
Cash,5000,
Accounts Receivable,2000,
Equipment,8000,
Accounts Payable,,-3000
Notes Payable,,-4000
Common Stock,,-6000
Service Revenue,,-4500
Rent Expense,1500,
Salaries Expense,1000,
Totals,17500,-16500"""


def test_a_negative_credit_total_is_quoted_as_typed_beside_the_sum_in_the_same_sign():
    out = medium_plus(asked(NEG))
    assert any("Credit -16500 on the Totals row, but the accounts above add up to -17500" in o["reason"] for o in out.values())


def test_a_total_sent_as_numbers_by_excel_whose_share_column_adds_up_to_103_is_still_said():
    from anomaly_hunter.agents.scan_agent import scan
    amt = [500, 300, 100, 175, 250, 75, 125, 50, 200, 25, 100, 600]
    share = [0.20, 0.12, 0.04, 0.10, 0.10, 0.03, 0.05, 0.02, 0.08, 0.01, 0.04, 0.24]
    cols = ["Category", "Amount", "Share of total"]
    rows = [[f"C{i}", a, s] for i, (a, s) in enumerate(zip(amt, share))] + [["Total", 2500.0, 1.0]]
    out = scan(cols, rows, limits=scan(cols, rows, fair=False)[2], fair=False)[1]
    assert "Share of total" in medium_plus(out)[12]["reason"]


def test_a_credit_total_typed_zero_on_negative_credits_is_said_against_the_sum_in_their_sign():
    out = medium_plus(asked(NEG.replace("Totals,17500,-16500", "Totals,17500,0")))
    assert any("Credit 0 on the Totals row, but the accounts above add up to -17500" in o["reason"] for o in out.values())
