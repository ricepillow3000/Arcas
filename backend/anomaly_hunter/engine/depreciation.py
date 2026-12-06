import re
from collections import defaultdict
from itertools import pairwise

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
NOISE = 1e-9  # of the usual amount
MIN_ROWS = 3


def _name(col):
    return re.sub(r"[^a-z]+", " ", str(col).lower()).strip()


def _find(df, column_types, pattern):
    cols = [c for c in df.columns if pattern.fullmatch(_name(c)) and column_types.get(c) == "number"]
    return cols[0] if len(cols) == 1 else None


def _add(text, flip=False):
    """"+ 5" or "- 5" for adding the typed amount (turned over when flip): the operator follows the sign, so "+ -5" is never written."""
    return f"{'-' if text.startswith('-') != flip else '+'} {text.lstrip('-')}"


PHRASES = {  # what a cell should be, said from the other cells of the equation that proves it
    ("A", "a"): lambda n, V, i, p, x, sign, w: f"{V('a', p)} {n['a']} the {w} before {_add(V('e', i), sign['a'] != sign['e'])} {n['e']} this {w} is {x}",
    ("B", "n"): lambda n, V, i, p, x, sign, w: f"{V('b', i)} {n['b']} {_add(V('e', i), sign['e'] == 1)} {n['e']} is {x}",
    ("B", "b"): lambda n, V, i, p, x, sign, w: f"{n['n']} {V('n', i)} {_add(V('e', i), sign['e'] == -1)} {n['e']} is {x}",
}


def _step(v):
    """The coarsest power of ten every amount is a multiple of (1 for cents or any odd amount): amounts rounded to
    that step honestly differ by up to one step (AH-299)."""
    step = 1
    while step < 1e15 and not np.any(np.mod(v, step * 10)):
        step *= 10
    return step


def _up(x, y, noise):
    """True when y is more than a rounding step above x."""
    return y - x > max(_step(np.array([abs(x), abs(y)])), noise)


def _steady(t, noise, rising):
    """The cells left out so that the series keeps its way (a rising one never dips, a falling one never climbs): none
    when it already does, one that is no end row when that mends it, None when nothing does."""
    def breaks(u):
        return [k for k, (x, y) in enumerate(pairwise(u)) if (_up(y, x, noise) if rising else _up(x, y, noise))]
    first = breaks(t)
    if not first:
        return set()
    out = {k for k in (first[0], first[0] + 1) if 0 < k < len(t) - 1 and not breaks(t[:k] + t[k + 1:])}
    return out or None


def _ties(x, y, z, noise):
    """x - y + z is zero within the rounding step (a blank is not a tie)."""
    return abs(x - y + z) <= max(_step(np.array([abs(x), abs(y), abs(z)])), noise)


def _direction(run, years, num, noise):
    """(1 oldest year first or -1 newest first, the cells left out) when the rows are proved one schedule, else (None,
    set()): the years (when there are any) step by exactly one the same way down the run, and read oldest first the
    book value (the Beginning one, else the Ending) never rises (a rise is another asset) and the Accumulated never
    falls. A cell left out to make them so is the one slip: no other cell is named (AH-299)."""
    seen = [i for i in run if years is not None and not np.isnan(years[i])]
    way = 1
    if len(seen) > 1:
        steps = {(years[q] - years[p]) / (q - p) for p, q in pairwise(seen)}
        way = int(steps.pop()) if steps in ({1.0}, {-1.0}) else None
    order = run[::-1] if way == -1 else run
    role = "b" if "b" in num else "n"
    held = [i for i in order if not np.isnan(num[role][i])]
    book, acc = _steady([num[role][i] for i in held], noise, False), _steady([num["a"][i] for i in order], noise, True)
    if way is None or book is None or acc is None or (book and acc):  # one slip leaves out one cell, not one in each series
        return None, set()
    return way, {(held[k], role) for k in book} | {(order[k], "a") for k in acc}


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
    if not {"e", "a"} <= cols.keys() or "n" not in cols or len(set(cols.values())) < len(cols):
        return out
    num = {r: pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=float) for r, c in cols.items()}
    sign = {r: _sign(num[r]) if r in "ea" else 1 for r in num}
    num = {r: v * sign[r] for r, v in num.items()}
    amounts = np.abs(np.concatenate([v[~np.isnan(v)] for v in num.values()]))
    noise = NOISE * np.median(amounts[amounts > 0]) if (amounts > 0).any() else 0  # of the usual amount, not the largest
    texts = [c for c in df.columns if column_types.get(c) == "text"]
    skipped = np.asarray(skip, dtype=bool)
    rows = [i for i in range(len(df)) if not skipped[i] and not np.isnan(num["e"][i]) and not np.isnan(num["a"][i])]
    year = next((c for c in df.columns if YEAR.fullmatch(_name(c))), None)
    years = pd.to_numeric(df[year].astype(str).str.extract(r"(\d+)")[0], errors="coerce").to_numpy(dtype=float) if year is not None else None
    asset = next((df[c].astype(str).str.strip().to_numpy() for c in texts if ASSET.fullmatch(_name(c))), None)
    if asset is not None and not any(asset[q] == asset[p] for p, q in pairwise(rows)):
        asset = None  # a value different on every row is a note, not an asset
    runs = []  # one asset's years that sit next to each other: a blank row or a new asset starts another
    for i in rows:
        joined = runs and abs(i - runs[-1][-1]) == 1 and (asset is None or asset[i] == asset[runs[-1][-1]])
        runs[-1].append(i) if joined else runs.append([i])
    whole = _direction(rows, years, num, noise) if asset is None else None  # no label: the whole table is one schedule or nothing is said
    spare, kept = set(), []
    for r in runs:
        way, left = _direction(r, years, num, noise) if asset is not None else whole
        if way:
            kept.append(r[::-1] if way == -1 else r)
            spare |= left
    runs = kept
    vals = {(i, r): num[r][i] for r in num for run in runs for i in run if not np.isnan(num[r][i])}
    eqs = []
    for run in (r for r in runs if len(r) >= MIN_ROWS):
        mine = [("A", {(i, "a"): 1, (p, "a"): -1, (i, "e"): -1}, 0, i) for p, i in pairwise(run)]
        if "b" in cols:
            both = [i for i in run if (i, "b") in vals and (i, "n") in vals]
            mine += [("B", {(i, "n"): 1, (i, "b"): -1, (i, "e"): 1}, 0, i) for i in both]
            mine += [("C", {(i, "b"): 1, (p, "n"): -1}, 0, i) for p, i in pairwise(run)]  # next-door rows only: a blank year between has its own expense
        eqs += [e for e in mine if all(c in vals for c in e[1])]
    res = [sum(k * vals[c] for c, k in terms.items()) + const for _, terms, const, _ in eqs]
    tol = [max(_step(np.array([abs(vals[c]) for c in terms])), noise) for _, terms, _, _ in eqs]  # each equation's own rounding step
    where = defaultdict(list)
    for j, (_, terms, _, _) in enumerate(eqs):
        for c in terms:
            where[c].append(j)

    def proved(c):  # in 2+ equations, all broken, all giving the same corrected value
        js = where[c]
        fixes = [vals[c] - res[j] / eqs[j][1][c] for j in js]
        return len(js) > 1 and all(abs(res[j]) > tol[j] for j in js) and max(fixes) - min(fixes) <= min(tol[j] for j in js)

    before = {i: p for run in runs for p, i in pairwise(run)}

    def agrees(i, role):  # the other books move by this year's expense: a write-down moves one of them alone (an expense never does: it is in both)
        p = before.get(i)
        if p is None:
            return False
        start = num["b"][i] if "b" in cols else num["n"][p]
        return _ties(num["n"][i], start, num["e"][i], noise) if role == "a" else _ties(num["a"][i], num["a"][p], -num["e"][i], noise)

    named = [c for c in where if c[1] != "e" and proved(c)]  # an expense sits in A and B and ties itself to nothing: it would only hide the cell beside it
    n = {r: str(cols[r]) for r in cols}
    written = df.attrs.get("written", {})  # a date year is quoted the way it was typed, not as the loader reads it
    word = "period" if year is not None and _name(year) == "period" else "year"

    def shown(r, k):
        return say(sign[r] * vals[k, r])

    for (i, role) in named:
        if any(d != (i, role) and set(where[d]) & set(where[i, role]) for d in named):
            continue  # another cell explains the same equations: the arithmetic cannot say which
        if not agrees(i, role):
            continue  # the other books do not move by this year's expense: a write-down or another asset, not a slip
        if spare and (i, role) not in spare:
            continue  # the rows are one schedule only if the cell left out is the slip: no other is
        j = where[i, role][0]
        kind, terms, _, later = eqs[j]
        phrase = PHRASES.get((kind, role))
        if phrase:
            p = next((c[0] for c in terms if c[0] != later), None)
            typed = (written[year].iat[i] if year in written else _as_typed(df[year].iat[i])) if year is not None and pd.notna(df[year].iat[i]) else ""
            when = ("in " if typed[:1].isalpha() else f"in {word} ") + typed if typed else "in this row"
            x = say(sign[role] * (vals[i, role] - res[j] / terms[i, role]))
            out[i].append(Why(f"{n[role]} {shown(role, i)} {when}, but {phrase(n, shown, later, p, x, sign, word)}", cols[role]))
    return out
