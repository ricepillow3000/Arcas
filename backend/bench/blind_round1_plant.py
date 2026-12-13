"""AH-361 blind round 1: fetch public-domain US Treasury ledgers, build checked grids, plant mistakes, write grids.json and key.json."""
import calendar
import copy
import json
import random
import subprocess
import time
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

BASE = Path("C:/Users/john4/Documents/ArcasWork/blind/round1")
API = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service"
SOURCES = {
    "ocb": "/v1/accounting/dts/operating_cash_balance?filter=record_date:gte:2024-01-01,record_date:lte:2024-06-30&page[size]=1000",
    "ocb2": "/v1/accounting/dts/operating_cash_balance?filter=record_date:gte:2025-01-01,record_date:lte:2025-06-30&page[size]=1000",
    "dwoc": "/v1/accounting/dts/deposits_withdrawals_operating_cash?filter=record_date:eq:2024-06-04&page[size]=300",
    "mts1": "/v1/accounting/mts/mts_table_1?filter=record_date:eq:2023-09-30&page[size]=300",
    "mts1b": "/v1/accounting/mts/mts_table_1?filter=record_date:eq:2025-09-30&page[size]=300",
    "mts4": "/v1/accounting/mts/mts_table_4?filter=record_date:eq:2023-09-30&page[size]=300",
    "debt": "/v2/accounting/od/debt_to_penny?filter=record_date:gte:2024-01-01,record_date:lte:2024-03-31&sort=record_date&page[size]=300",
}
TOL = 0.005


def fetch(name):
    folder = BASE / "raw" / name
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / "r.json"
    subprocess.run(["curl", "-sS", "-g", "--fail", "-m", "120", "-o", str(out), API + SOURCES[name]], check=True)
    return json.loads(out.read_text(encoding="utf-8"))["data"]


def dec(x):
    return None if x in (None, "null", "") else Decimal(x)


def zero(x):
    return Decimal(0) if x is None else x


def cash_book(rows, n):
    days = {}
    for r in rows:
        t = r["account_type"]
        if "TGA" not in t:
            continue
        if "Opening" in t:
            k = "open"
        elif "Closing" in t:
            k = "close"
        elif "Deposits" in t:
            k = "dep"
        elif "Withdrawals" in t:
            k = "wd"
        else:
            continue
        days.setdefault(r["record_date"], {})[k] = int(r["open_today_bal"])
    runs, cur = [], []
    for d in sorted(x for x in days if len(days[x]) == 4):
        v = days[d]
        ok = abs(v["close"] - (v["open"] + v["dep"] - v["wd"])) <= 1
        if ok and cur and days[cur[-1]]["close"] == v["open"]:
            cur.append(d)
            continue
        if cur:
            runs.append(cur)
        cur = [d] if ok else []
    if cur:
        runs.append(cur)
    print("cash book consistent runs:", sorted(len(r) for r in runs)[-5:], "days seen:", len(days))
    best = max(runs, key=len)[:n]
    grid = [["Date", "Opening Balance", "Deposits", "Withdrawals", "Closing Balance"]]
    fixed = 0
    for d in best:
        v = days[d]
        grid.append([d, v["open"], v["dep"], v["open"] + v["dep"] - v["close"], v["close"]])
        fixed += v["open"] + v["dep"] - v["close"] != v["wd"]
    print("cash book days where withdrawals absorbed the published 1M rounding residue:", fixed, "of", len(best))
    return grid


def check_cash(grid):
    for i in range(1, len(grid)):
        _, o, d, w, c = grid[i]
        assert c == o + d - w, ("row rule", i)
        if i > 1:
            assert o == grid[i - 1][4], ("carry", i)
    return "closing=opening+deposits-withdrawals, opening=prior closing"


def deposits_day(rows):
    items = sorted((r for r in rows if r["transaction_type"] == "Deposits"), key=lambda r: int(r["src_line_nbr"]))
    total = [r for r in items if r["transaction_catg"] == "null"]
    assert len(total) == 1
    body = [r for r in items if r["transaction_catg"] != "null" and int(r["transaction_today_amt"]) != 0]
    summed = sum(int(r["transaction_today_amt"]) for r in body)
    published = int(total[0]["transaction_today_amt"])
    assert abs(summed - published) <= len(items) // 2
    print("deposits: typed total is the sum of the lines", summed, "vs published", published, "(rounding to millions)")
    grid = [["Line", "Category", "Amount ($M)"]]
    for r in body:
        grid.append([int(r["src_line_nbr"]), r["transaction_catg"], int(r["transaction_today_amt"])])
    grid.append(["", "Total Deposits", summed])
    return grid, [len(grid) - 1]


def check_deposits(grid):
    assert sum(r[2] for r in grid[1:-1]) == grid[-1][2]
    return "total = sum of line items"


def mts_blocks(rows):
    rows = sorted(rows, key=lambda r: int(r["src_line_nbr"]))
    blocks, cur = [], None
    for r in rows:
        d = r["classification_desc"]
        if r["record_type_cd"] == "SL" and d.startswith("FY "):
            cur = {"fy": int(d[3:]), "m": []}
            blocks.append(cur)
        elif r["record_type_cd"] == "MTH":
            cur["m"].append(r)
    return blocks


def mts_monthly(rowsets):
    grid = [["Month", "Receipts", "Outlays", "Surplus/Deficit (-)"]]
    totals, groups = [], []
    for rows in rowsets:
        for b in mts_blocks(rows):
            assert len(b["m"]) == 12, b["fy"]
            first = len(grid)
            sr = so = ss = Decimal(0)
            for i, r in enumerate(b["m"]):
                month = (10 + i - 1) % 12 + 1
                year = b["fy"] - 1 if month >= 10 else b["fy"]
                iso = date(year, month, calendar.monthrange(year, month)[1]).isoformat()
                rc, ou = dec(r["current_month_gross_rcpt_amt"]), dec(r["current_month_gross_outly_amt"])
                su = -dec(r["current_month_dfct_sur_amt"])
                assert rc - ou == su, (iso, rc - ou, su)
                sr, so, ss = sr + rc, so + ou, ss + su
                grid.append([iso, float(rc), float(ou), float(su)])
            grid.append([f"FY{b['fy']} Total", float(sr), float(so), float(ss)])
            totals.append(len(grid) - 1)
            groups.append((len(grid) - 1, list(range(first, len(grid) - 1))))
    return grid, totals, groups


def check_mts(grid, totals):
    for i in range(1, len(grid)):
        assert abs(grid[i][1] - grid[i][2] - grid[i][3]) < TOL, i
    prev = 1
    for t in totals:
        for c in (1, 2, 3):
            assert abs(sum(grid[i][c] for i in range(prev, t)) - grid[t][c]) < 0.05, (t, c)
        prev = t + 1
    return "surplus=receipts-outlays per row, fiscal-year total = sum of months"


def mts_receipts(rows):
    rows = sorted(rows, key=lambda r: int(r["src_line_nbr"]))
    emit, stack, group = [], [], ""
    for r in rows:
        d = r["classification_desc"]
        g = dec(r["current_month_gross_rcpt_amt"])
        rf = dec(r["current_month_refund_amt"])
        n = dec(r["current_month_net_rcpt_amt"])
        if g is None and rf is None and n is None:
            if d.endswith(":") or not d.startswith("Total"):
                group = d.rstrip(":")
            continue
        if d in ("Total -- On-Budget", "Total -- Off-Budget"):
            continue
        if d.startswith("Total --"):
            tg, tr = zero(g), zero(rf)
            k = next((k for k in range(1, len(stack) + 1) if sum(e["g"] for e in stack[-k:]) == tg and sum(e["r"] for e in stack[-k:]) == tr), 0)
            demote = False
            if not k:
                k = next(k for k in range(1, len(stack) + 1) if sum(e["g"] for e in stack[-k:]) == tg)
                demote = True
            kids = stack[-k:]
            del stack[-k:]
            if demote:
                for e in kids:
                    emit.remove(e)
                kids = []
            e = {"line": int(r["src_line_nbr"]), "label": d.replace("Total -- ", "") if demote else d, "g": tg, "r": tr, "total": not demote, "kids": kids}
            if n is not None:
                assert n == tg - tr, d
            emit.append(e)
            stack.append(e)
        else:
            e = {"line": int(r["src_line_nbr"]), "label": f"{group}: {d}" if group else d, "g": zero(g), "r": zero(rf), "total": False, "kids": []}
            if n is not None:
                assert n == e["g"] - e["r"], d
            emit.append(e)
            stack.append(e)
    grid = [["Line", "Source", "Gross Receipts", "Refunds", "Net Receipts"]]
    index = {}
    for e in emit:
        grid.append([e["line"], e["label"], float(e["g"]), float(e["r"]), float(e["g"] - e["r"])])
        index[id(e)] = len(grid) - 1
    totals = [index[id(e)] for e in emit if e["total"]]
    groups = [(index[id(e)], [index[id(k)] for k in e["kids"]]) for e in emit if e["total"]]
    return grid, totals, groups


def check_receipts(grid, groups):
    for i in range(1, len(grid)):
        assert abs(grid[i][2] - grid[i][3] - grid[i][4]) < TOL, i
    for t, kids in groups:
        for c in (2, 3, 4):
            assert abs(sum(grid[k][c] for k in kids) - grid[t][c]) < 0.05, (t, c)
    return "net=gross-refunds per row, each Total row = sum of its component rows"


def debt_penny(rows, n):
    grid = [["Date", "Debt Held by the Public", "Intragovernmental Holdings", "Total Public Debt Outstanding"]]
    for r in sorted(rows, key=lambda r: r["record_date"])[:n]:
        h, i, t = dec(r["debt_held_public_amt"]), dec(r["intragov_hold_amt"]), dec(r["tot_pub_debt_out_amt"])
        assert h + i == t, r["record_date"]
        grid.append([r["record_date"], float(h), float(i), float(t)])
    return grid


def check_debt(grid):
    for r in grid[1:]:
        assert abs(r[1] + r[2] - r[3]) < 0.02
    return "total = held by public + intragovernmental"


def vstr(v):
    return str(v) if isinstance(v, int) else f"{v:.2f}"


def swapped(v, rng):
    s = vstr(v)
    off = 1 if s.startswith("-") else 0
    if sum(c.isdigit() for c in s) < 3:
        return None
    spots = [p for p in range(off, len(s) - 1) if s[p].isdigit() and s[p + 1].isdigit() and s[p] != s[p + 1] and not (p == off and s[p + 1] == "0")]
    if not spots:
        return None
    p = rng.choice(spots)
    t = s[:p] + s[p + 1] + s[p] + s[p + 2:]
    return int(t) if isinstance(v, int) else float(t)


def as_text(v, rng):
    forms = ["plain", "trail"] + (["comma"] if abs(v) >= 1000 else [])
    f = rng.choice(forms)
    if f == "plain":
        return vstr(v)
    if f == "trail":
        return vstr(v) + " "
    return f"{v:,}" if isinstance(v, int) else f"{v:,.2f}"


def other_date(iso, rng):
    d = datetime.strptime(iso, "%Y-%m-%d")
    return d.strftime(rng.choice(["%m/%d/%Y", "%d-%b-%Y", "%b %d, %Y", "%d.%m.%Y"]))


def plant(name, grid, totals, spec, rng):
    g = copy.deepcopy(grid)
    head = g[0]
    totals = list(totals)
    key, used, dups = [], set(), []
    chain = spec.get("chain", False)
    cands = [i for i in range(1, len(g)) if i not in totals]
    numcols = spec["numcols"]

    def pick(need_next=False, need_prev=0, pred=None):
        for _ in range(500):
            i = rng.choice(cands)
            if i in used or (chain and (i - 1 in used or i + 1 in used)):
                continue
            if need_next and i + 1 >= len(g):
                continue
            if need_prev and i - need_prev < 1:
                continue
            if pred and not pred(i):
                continue
            used.update({i - 1, i, i + 1} if chain else {i})
            return i
        raise RuntimeError("no row for " + name)

    for kind in rng.sample(spec["kinds"], spec["n"]):
        if kind == "transposed_digits":
            for _ in range(500):
                i = pick()
                c = rng.choice(numcols)
                nv = swapped(g[i][c], rng) if isinstance(g[i][c], (int, float)) else None
                if nv is not None:
                    key.append({"row": i, "col": head[c], "kind": kind, "true": g[i][c]})
                    g[i][c] = nv
                    break
                used.discard(i)
        elif kind == "number_as_text":
            i = pick(pred=lambda i: any(abs(g[i][c]) >= 100 for c in numcols))
            c = rng.choice([c for c in numcols if abs(g[i][c]) >= 100])
            key.append({"row": i, "col": head[c], "kind": kind, "true": g[i][c]})
            g[i][c] = as_text(g[i][c], rng)
        elif kind == "wrong_sign":
            i = pick(pred=lambda i: any(g[i][c] != 0 for c in numcols))
            c = rng.choice([c for c in numcols if g[i][c] != 0])
            key.append({"row": i, "col": head[c], "kind": kind, "true": g[i][c]})
            g[i][c] = -g[i][c]
        elif kind == "running_balance_typo":
            i = pick(need_next=True)
            true = g[i][4]
            g[i][4] = true + rng.choice([-1, 1]) * rng.randint(50, 3000)
            key.append({"row": i, "col": head[4], "kind": kind, "true": true})
        elif kind == "carried_balance":
            i = pick(need_prev=2)
            true = g[i][1]
            stale = g[i - 2][4]
            g[i][1] = stale if stale != true else true + rng.randint(50, 3000)
            key.append({"row": i, "col": head[1], "kind": kind, "true": true})
        elif kind == "wrong_column":
            a, b = spec["swap"]
            i = pick(pred=lambda i: g[i][a] != g[i][b] and g[i][b] != 0 and g[i][a] != 0)
            key.append({"row": i, "col": head[a], "kind": kind, "true": g[i][a], "also": {head[b]: g[i][b]}})
            g[i][a], g[i][b] = g[i][b], g[i][a]
        elif kind == "date_as_text":
            i = pick()
            key.append({"row": i, "col": head[0], "kind": kind, "true": g[i][0]})
            g[i][0] = other_date(g[i][0], rng)
        elif kind == "total_misses_rows":
            order = list(spec["groups"])
            rng.shuffle(order)
            for t, kids in order:
                if t in used:
                    continue
                c = rng.choice(numcols)
                k = rng.choice([1, 2]) if len(kids) > 3 else 1
                rest = kids[:-k]
                total = sum(g[x][c] for x in rest)
                if isinstance(g[t][c], float):
                    total = round(total, 2)
                if total != g[t][c] and all(isinstance(g[x][c], (int, float)) for x in kids):
                    key.append({"row": t, "col": head[c], "kind": kind, "true": g[t][c]})
                    g[t][c] = total
                    used.add(t)
                    break
            else:
                raise RuntimeError("no total for " + name)
        elif kind == "duplicated_row":
            i = pick(pred=lambda i: any(g[i][c] != 0 for c in numcols))
            dups.append(i)
    for i in sorted(dups, reverse=True):
        g.insert(i + 1, copy.deepcopy(g[i]))
        for k in key:
            if k["row"] > i:
                k["row"] += 1
        totals = [t + 1 if t > i else t for t in totals]
        key.append({"row": i + 1, "col": head[0], "kind": "duplicated_row", "true": None})
    for k in key:
        if k["kind"] != "duplicated_row":
            assert g[k["row"]][head.index(k["col"])] != k["true"], k
    key.sort(key=lambda k: k["row"])
    return g, totals, key


def main():
    seed = int(time.time())
    rng = random.Random(seed)
    print("seed", seed)
    fetched = time.strftime("%Y-%m-%d")
    data = {n: fetch(n) for n in SOURCES}

    cash_a = cash_book(data["ocb"], 46)
    cash_b = cash_book(data["ocb2"], 40)
    dep, dep_tot = deposits_day(data["dwoc"])
    mts, mts_tot, mts_groups = mts_monthly([data["mts1"], data["mts1b"]])
    rec, rec_tot, rec_groups = mts_receipts(data["mts4"])
    debt = debt_penny(data["debt"], 55)

    rules = [
        ("cash_book_h1_2024", cash_a, check_cash(cash_a)),
        ("cash_book_h1_2025", cash_b, check_cash(cash_b)),
        ("dts_deposits_2024_06_04", dep, check_deposits(dep)),
        ("mts_monthly_fy2022_fy2025", mts, check_mts(mts, mts_tot)),
        ("mts_receipts_2023_09", rec, check_receipts(rec, rec_groups)),
        ("debt_to_the_penny_q1_2024", debt, check_debt(debt)),
    ]
    for name, grid, rule in rules:
        print(f"{name}: {len(grid) - 1} data rows, consistent: {rule}")

    cash_kinds = ["transposed_digits", "number_as_text", "wrong_sign", "running_balance_typo", "duplicated_row", "wrong_column", "carried_balance", "date_as_text"]
    plans = {
        "cash_book_h1_2024": (cash_a, [], {"kinds": cash_kinds, "n": 5, "numcols": [1, 2, 3, 4], "chain": True, "swap": (2, 3)}, ["Date"]),
        "dts_deposits_2024_06_04": (dep, dep_tot, {"kinds": ["transposed_digits", "number_as_text", "wrong_sign", "total_misses_rows", "duplicated_row"], "n": 4, "numcols": [2], "groups": [(dep_tot[0], list(range(1, dep_tot[0])))]}, ["Line", "Category"]),
        "mts_monthly_fy2022_fy2025": (mts, mts_tot, {"kinds": ["transposed_digits", "number_as_text", "wrong_sign", "wrong_column", "total_misses_rows", "duplicated_row", "date_as_text"], "n": 5, "numcols": [1, 2, 3], "groups": mts_groups, "swap": (1, 2)}, ["Month"]),
        "mts_receipts_2023_09": (rec, rec_tot, {"kinds": ["transposed_digits", "number_as_text", "wrong_sign", "wrong_column", "total_misses_rows", "duplicated_row"], "n": 5, "numcols": [2, 3, 4], "groups": rec_groups, "swap": (2, 3)}, ["Line", "Source"]),
    }
    ids = {"cash_book_h1_2025": ["Date"], "debt_to_the_penny_q1_2024": ["Date"]}
    clean = {"cash_book_h1_2025": (cash_b, []), "debt_to_the_penny_q1_2024": (debt, [])}

    out, keys = [], {}
    for name, grid, _ in rules:
        if name in plans:
            src, tot, spec, idc = plans[name]
            g, t, k = plant(name, src, tot, spec, rng)
            out.append({"name": name, "grid": g, "totals": t, "idcols": idc})
            keys[name] = k
        else:
            src, tot = clean[name]
            out.append({"name": name, "grid": src, "totals": tot, "idcols": ids[name]})
            keys[name] = []
    (BASE / "grids.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    (BASE / "key.json").write_text(json.dumps(keys, indent=1), encoding="utf-8")

    kinds = {}
    for k in keys.values():
        for e in k:
            kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    print("planted per grid:", {n: len(k) for n, k in keys.items()})
    print("planted per kind:", kinds, "total", sum(kinds.values()))

    lines = [
        "# Sources, AH-361 blind round 1",
        "",
        "All data is from the U.S. Department of the Treasury, Bureau of the Fiscal Service, FiscalData API (https://fiscaldata.treasury.gov/api-documentation/).",
        "License: works of the US government, public domain (17 U.S.C. 105).",
        f"Date fetched: {fetched}",
        "",
    ]
    for n, q in SOURCES.items():
        lines.append(f"- raw/{n}/r.json: {API}{q}")
    (BASE / "SOURCES.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
