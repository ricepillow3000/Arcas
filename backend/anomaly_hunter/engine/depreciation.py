import re
from collections import defaultdict

import numpy as np
import pandas as pd

from anomaly_hunter.engine.detectors import Why, say
from anomaly_hunter.engine.ledger import TOTAL

BOOK = r"(?:net )?book value|nbv|carrying (?:amount|value)"
ROLES = {  # HEADER WORDS: a schedule is read only where the headers say depreciation
    "e": re.compile(r"(?:annual |yearly )?depreciation(?: expense)?"),
    "a": re.compile(r"(?:accumulated|accum|acc) (?:depreciation|depr|dep)"),
    "b": re.compile(rf"(?:beginning|opening) (?:{BOOK})"),
    "n": re.compile(rf"(?:(?:ending|closing) )?(?:{BOOK})"),
}
YEAR = re.compile(r"year|yr|period")
ASSET = re.compile(r"asset(?: name| id| no| number)?|item|equipment|description")  # HEADER WORDS: a new asset starts a new schedule
ROUNDED = 1  # a whole-dollar schedule rounds each year: a gap of 1 is honest
NOISE = 1e-9
MIN_ROWS = 3


def _name(col):
    return re.sub(r"[^a-z]+", " ", str(col).lower()).strip()


def _find(df, column_types, pattern):
    cols = [c for c in df.columns if pattern.fullmatch(_name(c)) and column_types.get(c) == "number"]
    return cols[0] if len(cols) == 1 else None


def _phrase(kind, role, n, V, i, p, x, sign, mine=True):
    """What the cell should be, said from the other cells of its equation."""
    if kind == "A" and role == "a" and not mine:  # the first year's total, said from the year after it
        return f"{V('a', i)} {n['a']} the year after {'-' if sign['a'] == sign['e'] else '+'} {V('e', i)} {n['e']} that year is {x}"
    if kind == "A" and role == "a":
        return f"{V('a', p)} {n['a']} the year before {'+' if sign['a'] == sign['e'] else '-'} {V('e', i)} {n['e']} this year is {x}"
    if kind == "A" and role == "e":
        return f"{n['a']} went from {V('a', p)} to {V('a', i)}, which is {x} this year"
    if kind == "B" and role == "n":
        return f"{V('b', i)} {n['b']} {'-' if sign['e'] == 1 else '+'} {V('e', i)} {n['e']} is {x}"
    if kind == "B" and role == "b":
        return f"{n['n']} {V('n', i)} {'+' if sign['e'] == 1 else '-'} {n['e']} {V('e', i)} is {x}"
    if kind == "C" and role == "b":
        return f"{n['n']} was {V('n', p)} the year before"
    if kind == "S":
        other = "a" if role == "n" else "n"
        return f"with {n[other]} {V(other, i)} it should add up to the same cost as every other year, which makes it {x}"
    return f"its row and the years around it make it {x}"


def _sign(v):
    """-1 for a column most of whose cells are negative (a contra account, an expense as a credit): read by its size,
    and the odd cell of the other sign is the slip."""
    v = v[~np.isnan(v)]
    return -1 if (v < 0).sum() * 2 > len(v) else 1


def _as_typed(v):
    return say(v) if isinstance(v, (int, float, np.number)) else str(v).strip()


def check(df, column_types, skip):
    out = [[] for _ in range(len(df))]
    cols = {r: _find(df, column_types, p) for r, p in ROLES.items()}
    cols = {r: c for r, c in cols.items() if c}
    if not {"e", "a"} <= cols.keys() or ("b" in cols and "n" not in cols) or len(set(cols.values())) < len(cols):
        return out
    num = {r: pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=float) for r, c in cols.items()}
    sign = {r: _sign(num[r]) if r in "ea" else 1 for r in num}
    num = {r: v * sign[r] for r, v in num.items()}
    tol = max(ROUNDED, NOISE * max(np.abs(v[~np.isnan(v)]).max(initial=0) for v in num.values()))
    texts = [c for c in df.columns if column_types.get(c) == "text"]
    skipped = np.asarray(skip, dtype=bool).copy()
    for c in texts:
        skipped |= df[c].astype(str).str.match(TOTAL).to_numpy()
    year = next((c for c in df.columns if YEAR.fullmatch(_name(c))), None)
    years = pd.to_numeric(df[year], errors="coerce").to_numpy(dtype=float) if year is not None else None
    if year is not None:  # a row with no year whose expense is the sum of the expenses above it is a totals row
        unnamed = (df[year].isna() | (df[year].astype(str).str.strip() == "")).to_numpy()
        above = np.concatenate([[0], np.nancumsum(num["e"])[:-1]])
        skipped |= unnamed & (np.abs(num["e"] - above) <= tol)
    rows = [i for i in range(len(df)) if not skipped[i] and not np.isnan(num["e"][i]) and not np.isnan(num["a"][i])]
    if years is not None and len(rows) > 1 and all(years[q] < years[p] for p, q in zip(rows, rows[1:])):
        rows.reverse()  # newest year first: read from the bottom
    asset = next((df[c].astype(str).str.strip().to_numpy() for c in texts if ASSET.fullmatch(_name(c))), None)
    if asset is not None and not any(asset[q] == asset[p] for p, q in zip(rows, rows[1:])):
        asset = None  # a value different on every row is a note, not an asset
    runs = []  # a run is one asset's years that sit next to each other; a blank, a new asset or a total falling back to its own first expense starts another
    for i in rows:
        p = runs[-1][-1] if runs else None
        starts = num["a"][i] < num["a"][p] - tol and abs(num["a"][i] - num["e"][i]) <= tol if runs else False
        starts = starts or (years is not None and years[i] <= years[p] if runs else False)  # the year starts over: another asset
        joined = p is not None and abs(i - p) == 1 and (asset is None or asset[i] == asset[p]) and not starts
        runs[-1].append(i) if joined else runs.append([i])
    vals = {(i, r): num[r][i] for r in num for run in runs for i in run if not np.isnan(num[r][i])}
    first = {run[0] for run in runs}
    eqs = []
    for run in (r for r in runs if len(r) >= MIN_ROWS):
        mine = [("A", {(i, "a"): 1, (p, "a"): -1, (i, "e"): -1}, 0, i) for p, i in zip(run, run[1:])]
        if "b" in cols:
            both = [i for i in run if (i, "b") in vals and (i, "n") in vals]
            mine += [("B", {(i, "n"): 1, (i, "b"): -1, (i, "e"): 1}, 0, i) for i in both]
            mine += [("C", {(i, "b"): 1, (p, "n"): -1}, 0, i) for p, i in zip(both, both[1:]) if abs(i - p) == 1]
        elif "n" in cols:
            sums = {i: vals[i, "n"] + vals[i, "a"] for i in run if (i, "n") in vals}
            cost = max(sums.values(), key=lambda s: sum(abs(t - s) <= tol for t in sums.values()), default=None)
            if cost is not None and 2 * sum(abs(t - cost) <= tol for t in sums.values()) > len(sums):
                mine += [("S", {(i, "n"): 1, (i, "a"): 1}, -cost, i) for i in sums]
        mine = [e for e in mine if all(c in vals for c in e[1]) and not (e[0] in "BS" and e[3] == run[-1] and vals[e[3], "n"] == 0)]  # a write-off is not judged
        eqs += mine
    res = [sum(k * vals[c] for c, k in terms.items()) + const for _, terms, const, _ in eqs]
    broken = {j for j, r in enumerate(res) if abs(r) > tol}
    where = defaultdict(list)
    for j, (_, terms, _, _) in enumerate(eqs):
        for c in terms:
            where[c].append(j)

    def should(c, j):
        return vals[c] - res[j] / eqs[j][1][c]

    def backed(c):  # a holding equation of its own, not the one that carries a wrong value on to the next year
        return not all(h in broken or (eqs[h][0] in "AC" and eqs[h][1][c] < 0) or (c[1] == "b" and eqs[h][0] == "B") for h in where[c])

    culprits, covered = {}, set()
    for c in sorted(where):  # a cell that, put right, mends every equation it sits in, and at least two of them
        js = where[c]
        if len(js) > 1 and set(js) <= broken and not set(js) <= covered and max(should(c, j) for j in js) - min(should(c, j) for j in js) <= tol:
            culprits[c] = js[0]
            covered |= set(js)
    for j in sorted(broken - covered):  # else the cell the equation computes (a wrong value carried on, every later year agreeing with it), or the expense when both totals are backed
        kind, _, _, i = eqs[j]
        p = next((q for q in (c[0] for c in eqs[j][1]) if q != i), None)
        mid_life = years is not None and years[p] > 1  # a table that starts part-way through the asset's life has no first year to blame
        year_one = [(p, "a")] if kind == "A" and p in first and abs(vals[p, "a"] - vals[p, "e"]) > tol and not mid_life else []
        c = next((c for c in year_one + {"A": [(i, "a"), (i, "e")], "B": [(i, "n")], "C": [(i, "b")], "S": [(i, "n")]}[kind] if c not in culprits and not backed(c)), None)
        if c:
            culprits[c] = j
    n = {r: str(cols[r]) for r in cols}

    def shown(r, k):
        return say(sign[r] * vals[k, r])

    for (i, role), j in culprits.items():
        kind, terms, _, later = eqs[j]
        p = next((c[0] for c in terms if c[0] != later), None)
        typed = _as_typed(df[year].iat[i]) if year is not None and pd.notna(df[year].iat[i]) else ""
        when = f"in year {typed}" if typed else "in this row"
        out[i].append(Why(f"{n[role]} {shown(role, i)} {when}, but "
                          f"{_phrase(kind, role, n, shown, later, p, say(sign[role] * should((i, role), j)), sign, i == later)}", cols[role]))
    return out
