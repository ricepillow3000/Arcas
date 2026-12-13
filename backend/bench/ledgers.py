"""AH-360: small synthetic accountants' ledgers (general ledger with a running Balance, accounts payable and receivable,
bank reconciliation, trial balance, expense report, cash book) with known planted mistakes and some clean ones. Same dict
shape as datasets.py: name, grid (row 0 = header), header, planted [{row, col, kind, true}], totals (grid rows), idcols;
plus formulas (R1C1, as the pane sends them), borders ({"money": [cols], "double": [[data row, col]]}), dup_sources
(a repeated row's original) and, on a planted record, `also` (the other cell a right fix blanks). `true` is None where
the right fix is no value (a repeated row, a missing double underline, a total that is a formula). Fake names only.
Every mistake leaves proof in the sheet itself, as a careful accountant would need without the receipts: a typed running
balance or Balance Due it breaks, a typed total, a row of the wrong kind or sign. A transposed amount under a =SUM total
or a formula balance only moves that formula with it, so none is planted there (the first draft did: 3 of 28)."""
import datetime as dt
import random

import provable

VENDORS = ["Northwind Supply", "Bluefin Freight", "Quarry Lane Office", "Harbor Print Co", "Cedar Utility",
           "Pinecrest Cleaning", "Redwood Tools", "Summit Telecom", "Lakeside Insurance", "Orchard Courier"]
CUSTOMERS = ["Alder Retail", "Birch Foods", "Cobalt Marine", "Dune Outfitters", "Elm Street Grocers", "Fjord Textiles",
             "Granite Works", "Heron Pharmacy"]
CASH_DESC = ["Counter sales", "Stationery", "Fuel", "Postage", "Cleaning supplies", "Customer receipt", "Petty cash top-up",
             "Courier fee", "Tea and coffee", "Repairs", "Card settlement", "Parking"]
GL_DESC = ["Rent accrual", "Office supplies", "Insurance premium", "Utilities", "Freight in", "Sales receipt", "Equipment lease",
           "Phone and internet", "Printing", "Maintenance", "Customer payment", "Bank charge"]
BANK_DESC = ["Card deposit", "Check Redwood Tools", "Check Cedar Utility", "Transfer in", "ACH Summit Telecom", "Counter deposit",
             "Check Harbor Print Co", "Monthly bank fee", "ACH Lakeside Insurance", "Check Northwind Supply"]
EXPENSES = [("Travel", "Train fare", 40, 260), ("Travel", "Hotel night", 90, 420), ("Meals", "Client lunch", 25, 140),
            ("Meals", "Team dinner", 60, 330), ("Supplies", "Printer paper", 15, 120), ("Supplies", "Toner", 45, 230),
            ("Software", "Annual license", 120, 780), ("Phone", "Mobile plan", 30, 95), ("Parking", "Garage", 8, 45)]
ACCOUNTS = [(1000, "Cash at Bank", "d"), (1100, "Accounts Receivable", "d"), (1200, "Inventory", "d"), (1300, "Prepaid Expenses", "d"),
            (1500, "Equipment", "d"), (1510, "Accumulated Depreciation", "c"), (2000, "Accounts Payable", "c"),
            (2100, "Accrued Wages", "c"), (2500, "Loan Payable", "c"), (3000, "Share Capital", "p"), (4000, "Sales Revenue", "c"),
            (4100, "Service Revenue", "c"), (4900, "Interest Income", "c"), (5000, "Cost of Goods Sold", "d"),
            (6100, "Rent Expense", "d"), (6200, "Wages Expense", "d"), (6300, "Utilities Expense", "d"),
            (6400, "Supplies Expense", "d"), (6500, "Insurance Expense", "d"), (6600, "Freight Expense", "d"),
            (6700, "Repairs Expense", "d"), (6800, "Telephone Expense", "d"), (6900, "Advertising Expense", "d"),
            (7000, "Bank Fees", "d"), (7100, "Depreciation Expense", "d")]


def day(k):
    return (dt.date(2026, 3, 2) + dt.timedelta(days=k)).isoformat()


def amt(R, lo, hi):
    return round(R.uniform(lo, hi), 2)


def num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x != 0


def transpose(v):
    s = f"{abs(v):.2f}"
    for i in range(len(s.split(".")[0]) - 2, -1, -1):
        if s[i] != s[i + 1]:
            t = s[:i] + s[i + 1] + s[i] + s[i + 2:]
            if t[0] != "0":
                return round(float(t) * (1 if v > 0 else -1), 2)
    raise ValueError(v)


def typo(v):
    s = f"{abs(v):.2f}"
    i = len(s.split(".")[0]) - 2
    return round(float(s[:i] + str((int(s[i]) + 2) % 10) + s[i + 1:]) * (1 if v > 0 else -1), 2)


FIX = {"number_as_text": lambda v: f"{v:.2f}", "transposed_digits": transpose, "wrong_sign": lambda v: -v,
       "wrong_running_balance": typo}


def hit(grid, plants, kind, r, col):
    j = grid[0].index(col)
    while True:
        if num(grid[r][j]) and all(p["row"] != r for p in plants):
            try:
                new = FIX[kind](grid[r][j])
            except ValueError:
                new = None
            if new is not None:
                break
        r += 1
    plants.append({"row": r, "col": col, "kind": kind, "true": grid[r][j]})
    grid[r][j] = new
    return r


def swap(grid, plants, r, frm, to):
    i, j = grid[0].index(frm), grid[0].index(to)
    while not (num(grid[r][i]) and all(p["row"] != r for p in plants)):
        r += 1
    plants.append({"row": r, "col": frm, "kind": "debit_credit_swap", "true": grid[r][i], "also": {to: ""}})
    grid[r][j], grid[r][i] = grid[r][i], ""
    return r


def running(R, n, descs, start, dup=None, tag="JE"):
    ent = []
    for k in range(n - 1):
        a = amt(R, 60, 1400)
        ent.append([day(k + 1), f"{tag}-{1001 + k}", R.choice(descs)] + ([a, ""] if R.random() < .5 else ["", a]))
    if dup is not None:
        ent.insert(dup + 1, list(ent[dup]))
    rows, bal = [[day(0), f"{tag}-OB", "Opening balance", "", "", start]], start
    for e in ent:
        bal = round(bal + (e[3] or 0) - (e[4] or 0), 2)
        rows.append(e + [bal])
    return rows


def reflow(grid, fm, jd, jc, jb):
    for r in range(2, len(grid)):
        grid[r][jb] = round(grid[r - 1][jb] + (grid[r][jd] or 0) - (grid[r][jc] or 0), 2)
        fm[r][jb] = "=R[-1]C+RC[-2]-RC[-1]"


def colsum(grid, j, lo, hi):
    return round(sum(float(x) for x in (row[j] for row in grid[lo:hi]) if x not in ("", None)), 2)


def add_total(grid, fm, cols, short=None):
    n, wid = len(grid) - 1, len(grid[0])
    row = ["Total"] + [""] * (wid - 1)
    fm.append([None] * wid)
    for j in cols:
        end = short if short and j == cols[-1] else 0
        row[j] = colsum(grid, j, 1, len(grid) - end)
        fm[-1][j] = f"=SUM(R[-{n}]C:R[-{1 + end}]C)"
    grid.append(row)
    return len(grid) - 1


def pack(name, grid, plants, idcols, totals=(), fm=None, money=(), double=(), dup=None):
    d = {"name": name, "grid": grid, "header": 0, "planted": sorted(plants, key=lambda p: p["row"]), "totals": list(totals),
         "idcols": list(idcols), "dup_sources": [dup] if dup is not None else []}
    if fm is not None and any(c for r in fm for c in r):
        d["formulas"] = fm
    if money:
        d["borders"] = {"money": list(money), "double": [[r - 1, j] for r, j in double]}
    return d


def dupmark(grid, plants, r, col):
    plants.append({"row": r, "col": col, "kind": "duplicate_entry", "true": None})


def gl(R, name, header, descs, n, start, mods, dup=None, tag="JE", balances="typed"):
    grid = [header] + running(R, n, descs, start, dup, tag)
    pl = []
    if dup is not None:
        dupmark(grid, pl, dup + 3, header[1])
    fm = [[None] * len(header) for _ in grid]
    for kind, r, col in mods:
        hit(grid, pl, kind, r, col) if kind != "debit_credit_swap" else swap(grid, pl, r, col, header[4] if col == header[3] else header[3])
    if balances == "formula":
        reflow(grid, fm, 3, 4, 5)
    return pack(name, grid, pl, [header[1]], fm=fm, dup=dup + 2 if dup is not None else None)


def bank_rec(R, name, mods, short=False):
    header = ["Date", "Reference", "Description", "Deposit", "Withdrawal", "Statement Balance"]
    d = gl(R, name, header, BANK_DESC, 26, 12500.0, [m for m in mods if m[0] != "total_misses_rows"], tag="BK")
    grid, pl = d["grid"], d["planted"]
    row = ["Total", "", "Deposits and withdrawals", colsum(grid, 3, 1, len(grid)), colsum(grid, 4, 1, len(grid)), ""]
    if short:
        row[4] = colsum(grid, 4, 1, len(grid) - 4)
        pl.append({"row": len(grid), "col": "Withdrawal", "kind": "total_misses_rows", "true": colsum(grid, 4, 1, len(grid)), "provable": False})  # AH-442: unprovable: a total short of its last rows reads the same as "Less:" rows or another section under it (rv12 h2/h3/h7: K2, L3, L4, F)
    grid.append(row)
    d["totals"] = [len(grid) - 1]
    return d


def invoices(R, name, header, parties, n, mods, dup=None, short=False, double_missing=False, tag="INV", pay=True, typed_due=False):
    rows = []
    for k in range(n):
        a = amt(R, 220, 4800)
        paid = R.choice([0, a, round(a / 2, 2)]) if pay else 0
        rows.append([f"{tag}-{4001 + k}", R.choice(parties), day(k * 2), day(k * 2 + 30), a, paid if paid else ""])
    if dup is not None:
        rows.insert(dup + 1, list(rows[dup]))
    if tag == "AR":
        rows = [[r[0], r[1], r[2], r[4], r[5]] for r in rows]
        header = [header[0], header[1], header[2], header[4], header[5], header[6]]
        ja, jp = 3, 4
    else:
        ja, jp = 4, 5
    grid, pl = [header] + rows, []
    if dup is not None:
        dupmark(grid, pl, dup + 2, header[0])
    fm = [[None] * len(header) for _ in grid]
    jo = len(header) - 1
    for r in range(1, len(grid)):
        grid[r].append(round(grid[r][ja] - (grid[r][jp] or 0), 2))
        fm[r][jo] = None if typed_due else "=RC[-2]-RC[-1]"
    for kind, r, col in mods:
        hit(grid, pl, kind, r, col)
    if not typed_due:
        for r in range(1, len(grid)):
            grid[r][jo] = round(grid[r][ja] - (grid[r][jp] or 0), 2)
    cols = [ja, jp, jo]
    t = add_total(grid, fm, cols, 3 if short else None)
    if short:
        pl.append({"row": t, "col": header[jo], "kind": "total_misses_rows", "true": None})
    double = [(t, j) for j in cols]
    if double_missing:
        double.pop()
        pl.append({"row": t, "col": header[jo], "kind": "missing_double_underline", "true": None})
    return pack(name, grid, pl, [header[0]], [t], fm, cols, double, dup + 1 if dup is not None else None)


def expense(R, name, n, mods, typed_short=False, formula=True, double_missing=False):
    grid = [["Date", "Category", "Description", "Amount"]]
    for k in range(n):
        c, d, lo, hi = EXPENSES[R.randrange(len(EXPENSES))]
        grid.append([day(k), c, d, amt(R, lo, hi)])
    pl = []
    for kind, r, col in mods:
        hit(grid, pl, kind, r, col)
    fm = [[None] * 4 for _ in grid]
    if formula:
        t = add_total(grid, fm, [3])
        double = [(t, 3)]
        if double_missing:
            double = []
            pl.append({"row": t, "col": "Amount", "kind": "missing_double_underline", "true": None})
        return pack(name, grid, pl, [], [t], fm, [3], double)
    full = colsum(grid, 3, 1, len(grid))
    grid.append(["Total", "", "", colsum(grid, 3, 1, len(grid) - 3) if typed_short else full])
    if typed_short:
        pl.append({"row": len(grid) - 1, "col": "Amount", "kind": "total_misses_rows", "true": full, "provable": False})  # AH-442: unprovable: a total short of its last rows reads the same as "Less:" rows or another section under it (rv12 h2/h3/h7: K2, L3, L4, F)
    return pack(name, grid, pl, [], [len(grid) - 1])


def payments(R, name, n, mods):
    grid = [["Payment Date", "Vendor", "Invoice No", "Method", "Amount"]]
    for k in range(n):
        grid.append([day(k * 2), R.choice(VENDORS), f"INV-{7001 + k}", R.choice(["Check", "ACH", "Card"]), amt(R, 150, 3900)])
    pl = []
    for kind, r, col in mods:
        hit(grid, pl, kind, r, col)
    grid.append(["Total", "", "", "", colsum(grid, 4, 1, len(grid))])
    return pack(name, grid, pl, ["Invoice No"], [len(grid) - 1])


def trial_balance(R, name, mods):
    header = ["Account No", "Account", "Debit", "Credit"]
    grid, debit, credit = [header], 0.0, 0.0
    for no, acct, side in ACCOUNTS:
        a = amt(R, 300, 5200)
        if side == "d":
            grid.append([no, acct, a, ""])
            debit += a
        elif side == "c":
            grid.append([no, acct, "", a])
            credit += a
        else:
            grid.append([no, acct, "", None])
    for row in grid:
        if row[3] is None:
            row[3] = round(debit - credit, 2)
    pl = []
    for kind, r, col in mods:
        swap(grid, pl, r, col, "Credit") if kind == "debit_credit_swap" else hit(grid, pl, kind, r, col)
    fm = [[None] * 4 for _ in grid]
    t = add_total(grid, fm, [2, 3])
    return pack(name, grid, pl, ["Account No"], [t], fm, [2, 3], [(t, 2), (t, 3)])


def make(seed=360):
    R = random.Random(seed)
    gh = ["Date", "Journal", "Description", "Debit", "Credit", "Balance"]
    ch = ["Date", "Voucher", "Details", "Receipts", "Payments", "Balance"]
    ih = ["Invoice No", "Vendor", "Invoice Date", "Due Date", "Amount", "Paid", "Balance Due"]
    rh = ["Invoice No", "Customer", "Invoice Date", "Due Date", "Amount", "Received", "Outstanding"]
    books = [
        gl(R, "gl_cash_running", gh, GL_DESC, 28, 6000.0, [("wrong_running_balance", 13, "Balance"), ("number_as_text", 5, "Debit"),
                                                           ("wrong_sign", 21, "Credit"), ("transposed_digits", 24, "Debit")]),
        gl(R, "gl_supplies_dup", gh, GL_DESC, 26, 5200.0, [("wrong_running_balance", 20, "Balance"), ("transposed_digits", 7, "Credit")],
           dup=10),
        invoices(R, "ap_open_invoices", ih, VENDORS, 24, [("transposed_digits", 6, "Amount")], dup=14, short=True,
                 typed_due=True),
        payments(R, "ap_vendor_payments", 22, [("number_as_text", 5, "Amount"), ("wrong_sign", 15, "Amount")]),
        invoices(R, "ar_receivables", rh, CUSTOMERS, 26, [("transposed_digits", 4, "Amount"), ("wrong_sign", 14, "Received")],
                 double_missing=True, tag="AR", typed_due=True),
        bank_rec(R, "bank_rec_march", [("debit_credit_swap", 9, "Withdrawal")], short=True),
        trial_balance(R, "trial_balance_dec", [("debit_credit_swap", 15, "Debit")]),
        expense(R, "expense_report_q3", 20, [("number_as_text", 4, "Amount")], typed_short=True,
                formula=False),
        gl(R, "cash_book_week", ch, CASH_DESC, 30, 800.0, [("wrong_running_balance", 17, "Balance"), ("wrong_sign", 8, "Payments")],
           dup=22, tag="CB"),
        gl(R, "gl_prepaid_formulas", gh, GL_DESC, 24, 7000.0, [("wrong_sign", 16, "Credit")], balances="formula"),
        expense(R, "expense_report_travel", 18, [("transposed_digits", 6, "Amount")], formula=False),
        trial_balance(R, "trial_balance_clean", []),
        gl(R, "gl_clean_typed", gh, GL_DESC, 26, 6400.0, []),
        invoices(R, "ap_clean", ih, VENDORS, 22, []),
        gl(R, "cash_book_clean", ch, CASH_DESC, 28, 900.0, [], tag="CB"),
        expense(R, "expense_clean", 18, []),
    ]
    # AH-442: no second proof on the sheet picks the cell, so these are not provable (the SUM totals over them are formulas):
    # the invoices' one row identity reads two ways (AH-365: Paid 4380.09 or Amount 4308.09 swapped; Outstanding 3831.08 or
    # Amount 3813.08), and a bank fee typed as a Deposit the Statement Balance took off reads as a withdrawal in the wrong
    # column or a deposit the poster took off and carried down (AH-375), its typed Deposit total counting it as a deposit
    unproven = {("ap_open_invoices", "transposed_digits"), ("ar_receivables", "transposed_digits"), ("bank_rec_march", "debit_credit_swap")}
    for d in books:
        for p in d["planted"]:
            if (d["name"], p["kind"]) in unproven:
                p["provable"] = False
        provable.mark(d["grid"], d["planted"])
    return books
