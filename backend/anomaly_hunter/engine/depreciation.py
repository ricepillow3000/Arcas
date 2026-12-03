import re
from collections import defaultdict

import numpy as np
import pandas as pd

from anomaly_hunter.engine.detectors import Why, say

BOOK = r"(?:net )?book value|nbv|carrying (?:amount|value)"
ROLES = {  # HEADER WORDS: a schedule is read only where the headers say depreciation
    "e": re.compile(r"(?:annual |yearly )?depreciation(?: expense)?"),
    "a": re.compile(r"(?:accumulated|accum|acc) (?:depreciation|depr|dep)"),
    "b": re.compile(rf"(?:beginning|opening) (?:{BOOK})"),
    "n": re.compile(rf"(?:(?:ending|closing) )?(?:{BOOK})"),
}
YEAR = re.compile(r"year|yr|period")
ROUNDED = 1  # a whole-dollar schedule rounds each year: a gap of 1 is honest
NOISE = 1e-9
MIN_ROWS = 3


def _name(col):
    return re.sub(r"[^a-z]+", " ", str(col).lower()).strip()


def _find(df, column_types, pattern):
    cols = [c for c in df.columns if pattern.fullmatch(_name(c)) and column_types.get(c) == "number"]
    return cols[0] if len(cols) == 1 else None


def _phrase(kind, role, n, V, i, p, x):
    """What the cell should be, said from the other cells of its equation."""
    if kind == "A" and role == "a":
        return f"{V('a', p)} {n['a']} the year before + {V('e', i)} {n['e']} this year is {x}"
    if kind == "A" and role == "e":
        return f"{n['a']} went from {V('a', p)} to {V('a', i)}, which is {x} this year"
    if kind == "B" and role == "n":
        return f"{V('b', i)} {n['b']} - {V('e', i)} {n['e']} is {x}"
    if kind == "B" and role == "b":
        return f"{n['n']} {V('n', i)} + {n['e']} {V('e', i)} is {x}"
    if kind == "B" and role == "e":
        return f"{n['b']} {V('b', i)} less {n['n']} {V('n', i)} is {x}"
    if kind == "C" and role == "b":
        return f"{n['n']} was {V('n', p)} the year before"
    if kind == "S":
        other = "a" if role == "n" else "n"
        return f"with {n[other]} {V(other, i)} it should add up to the same cost as every other year, which makes it {x}"
    return f"its row and the years around it make it {x}"


def check(df, column_types, skip):
    out = [[] for _ in range(len(df))]
    cols = {r: _find(df, column_types, p) for r, p in ROLES.items()}
    cols = {r: c for r, c in cols.items() if c}
    if not {"e", "a"} <= cols.keys() or ("b" in cols and "n" not in cols) or len(set(cols.values())) < len(cols):
        return out
    skip = np.asarray(skip, dtype=bool)
    num = {r: pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=float) for r, c in cols.items()}
    rows = [i for i in range(len(df)) if not skip[i] and not np.isnan(num["e"][i]) and not np.isnan(num["a"][i])]
    if len(rows) < MIN_ROWS:
        return out
    tol = max(ROUNDED, NOISE * max(np.abs(v[~np.isnan(v)]).max(initial=0) for v in num.values()))
    vals = {(i, r): num[r][i] for r in num for i in rows if not np.isnan(num[r][i])}
    eqs = [("A", {(i, "a"): 1, (p, "a"): -1, (i, "e"): -1}, 0) for p, i in zip(rows, rows[1:])]
    if "b" in cols:
        both = [i for i in rows if (i, "b") in vals and (i, "n") in vals]
        eqs += [("B", {(i, "n"): 1, (i, "b"): -1, (i, "e"): 1}, 0) for i in both]
        eqs += [("C", {(i, "b"): 1, (p, "n"): -1}, 0) for p, i in zip(both, both[1:])]
    elif "n" in cols:
        sums = {i: vals[i, "n"] + vals[i, "a"] for i in rows if (i, "n") in vals}
        cost = max(sums.values(), key=lambda s: sum(abs(t - s) <= tol for t in sums.values()), default=None)
        if cost is not None and 2 * sum(abs(t - cost) <= tol for t in sums.values()) > len(sums):
            eqs += [("S", {(i, "n"): 1, (i, "a"): 1}, -cost) for i in sums]
    eqs = [e for e in eqs if all(c in vals for c in e[1])]
    res = [sum(k * vals[c] for c, k in terms.items()) + const for _, terms, const in eqs]
    broken = {j for j, r in enumerate(res) if abs(r) > tol}
    where = defaultdict(list)
    for j, (_, terms, _) in enumerate(eqs):
        for c in terms:
            where[c].append(j)

    def should(c, j):
        return vals[c] - res[j] / eqs[j][1][c]

    culprits, covered = {}, set()
    for c in sorted(where):  # a cell that, put right, mends every equation it sits in, and at least two of them
        js = where[c]
        if len(js) > 1 and set(js) <= broken and not set(js) <= covered and max(should(c, j) for j in js) - min(should(c, j) for j in js) <= tol:
            culprits[c] = js[0]
            covered |= set(js)
    for j in sorted(broken - covered):  # else the cell the equation computes (a wrong value carried on, every later year agreeing with it)
        kind, terms, _ = eqs[j]
        i = max(c[0] for c in terms)
        c = {"A": (i, "a"), "B": (i, "n"), "C": (i, "b"), "S": (i, "n")}[kind]
        if all(h in broken or (eqs[h][0] in "AC" and eqs[h][1][c] < 0) or (c[1] == "b" and eqs[h][0] == "B") for h in where[c]) and c not in culprits:
            culprits[c] = j
    n = {r: str(cols[r]) for r in cols}
    year = next((c for c in df.columns if YEAR.fullmatch(_name(c))), None)
    for (i, role), j in culprits.items():
        kind, terms, _ = eqs[j]
        later = max(c[0] for c in terms)
        p = next((c[0] for c in terms if c[0] != later), None)
        when = f"in year {say(df[year].iat[i])}" if year is not None and pd.notna(df[year].iat[i]) else "in this row"
        out[i].append(Why(f"{n[role]} {say(vals[i, role])} {when}, but "
                          f"{_phrase(kind, role, n, lambda r, k: say(vals[k, r]), later, p, say(should((i, role), j)))}", cols[role]))
    return out
