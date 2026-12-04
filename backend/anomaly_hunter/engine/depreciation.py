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
ASSET = re.compile(r"asset(?: name| id| no| number)?|item|equipment|description")  # HEADER WORDS: a new asset starts a new schedule
ROUNDED = 1  # a whole-dollar schedule rounds each year: a gap of 1 is honest
NOISE = 1e-9
MIN_ROWS = 3


def _name(col):
    return re.sub(r"[^a-z]+", " ", str(col).lower()).strip()


def _find(df, column_types, pattern):
    cols = [c for c in df.columns if pattern.fullmatch(_name(c)) and column_types.get(c) == "number"]
    return cols[0] if len(cols) == 1 else None


PHRASES = {  # what a cell should be, said from the other cells of the equation that proves it
    ("A", "a"): lambda n, V, i, p, x, sign: f"{V('a', p)} {n['a']} the year before {'+' if sign['a'] == sign['e'] else '-'} {V('e', i)} {n['e']} this year is {x}",
    ("A", "e"): lambda n, V, i, p, x, sign: f"{n['a']} went from {V('a', p)} to {V('a', i)}, which is {x} this year",
    ("B", "n"): lambda n, V, i, p, x, sign: f"{V('b', i)} {n['b']} {'-' if sign['e'] == 1 else '+'} {V('e', i)} {n['e']} is {x}",
    ("B", "b"): lambda n, V, i, p, x, sign: f"{n['n']} {V('n', i)} {'+' if sign['e'] == 1 else '-'} {n['e']} {V('e', i)} is {x}",
}


def _sign(v):
    """-1 for a column most of whose cells are negative (a contra account, an expense as a credit): read by its size."""
    v = v[~np.isnan(v) & (v != 0)]  # a zero has no sign
    return -1 if (v < 0).sum() * 2 > len(v) else 1


def _as_typed(v):
    return say(v) if isinstance(v, (int, float, np.number)) else str(v).strip()


def check(df, column_types, skip):
    """A cell is named only when the arithmetic proves it: it sits in 2+ equations, every one broken, each giving the
    same corrected value, and no other cell of those equations qualifies too. Anything less says nothing (AH-299)."""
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
    skipped = np.asarray(skip, dtype=bool)
    rows = [i for i in range(len(df)) if not skipped[i] and not np.isnan(num["e"][i]) and not np.isnan(num["a"][i])]
    year = next((c for c in df.columns if YEAR.fullmatch(_name(c))), None)
    years = pd.to_numeric(df[year], errors="coerce").to_numpy(dtype=float) if year is not None else None
    if years is not None and len(rows) > 1 and all(years[q] < years[p] for p, q in zip(rows, rows[1:])):
        rows.reverse()  # newest year first: read from the bottom
    asset = next((df[c].astype(str).str.strip().to_numpy() for c in texts if ASSET.fullmatch(_name(c))), None)
    if asset is not None and not any(asset[q] == asset[p] for p, q in zip(rows, rows[1:])):
        asset = None  # a value different on every row is a note, not an asset
    runs = []  # one asset's years that sit next to each other: a blank row or a new asset starts another
    for i in rows:
        joined = runs and abs(i - runs[-1][-1]) == 1 and (asset is None or asset[i] == asset[runs[-1][-1]])
        runs[-1].append(i) if joined else runs.append([i])
    vals = {(i, r): num[r][i] for r in num for run in runs for i in run if not np.isnan(num[r][i])}
    eqs = []
    for run in (r for r in runs if len(r) >= MIN_ROWS):
        mine = [("A", {(i, "a"): 1, (p, "a"): -1, (i, "e"): -1}, 0, i) for p, i in zip(run, run[1:])]
        if "b" in cols:
            both = [i for i in run if (i, "b") in vals and (i, "n") in vals]
            mine += [("B", {(i, "n"): 1, (i, "b"): -1, (i, "e"): 1}, 0, i) for i in both]
            mine += [("C", {(i, "b"): 1, (p, "n"): -1}, 0, i) for p, i in zip(both, both[1:])]
        eqs += [e for e in mine if all(c in vals for c in e[1])]
    res = [sum(k * vals[c] for c, k in terms.items()) + const for _, terms, const, _ in eqs]
    where = defaultdict(list)
    for j, (_, terms, _, _) in enumerate(eqs):
        for c in terms:
            where[c].append(j)

    def proved(c):  # in 2+ equations, all broken, all giving the same corrected value
        js = where[c]
        fixes = [vals[c] - res[j] / eqs[j][1][c] for j in js]
        return len(js) > 1 and all(abs(res[j]) > tol for j in js) and max(fixes) - min(fixes) <= tol

    named = [c for c in where if proved(c)]
    n = {r: str(cols[r]) for r in cols}

    def shown(r, k):
        return say(sign[r] * vals[k, r])

    for (i, role) in named:
        if any(d != (i, role) and set(where[d]) & set(where[i, role]) for d in named):
            continue  # another cell explains the same equations: the arithmetic cannot say which
        j = where[i, role][0]
        kind, terms, _, later = eqs[j]
        phrase = PHRASES.get((kind, role))
        if phrase:
            p = next((c[0] for c in terms if c[0] != later), None)
            typed = _as_typed(df[year].iat[i]) if year is not None and pd.notna(df[year].iat[i]) else ""
            when = f"in year {typed}" if typed else "in this row"
            x = say(sign[role] * (vals[i, role] - res[j] / terms[i, role]))
            out[i].append(Why(f"{n[role]} {shown(role, i)} {when}, but {phrase(n, shown, later, p, x, sign)}", cols[role]))
    return out
