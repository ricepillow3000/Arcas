"""AH-408: a schedule's own arithmetic (a loan's Principal = Payment - Interest, a Balance that is the row above's less
this Principal, a bond's carrying value, a sinking fund, a depreciation schedule, a roll-forward's next Beginning) read
from the numbers, never the headers: an equation of 2-4 cells of a row and the row above that holds on 4+ rows, on half
the table's rows and on 80%+ of the rows it can be read on (a slip in a chain breaks the row below too: two broken rows
in a row count once), within the rounding of the cells it adds. A row where one breaks in one place only is flagged
(one that breaks in two places is a pattern of the table, not a slip: a Treasury statement's lines), unless a cell of
the row above could close it (that row's slip, which another check names) or each of its own
row's cells is held by another equation (a seam: the first year of the next asset); a value is offered only where exactly one cell, changed to one value, closes every broken equation near it. A row with two zeros in an
equation is no witness (a "-" read as 0, a Treasury part left at 0, held any equation), and no equation breaks on a
zero; a row that repeats the one above is a copy, not a step; a 2-cell equation (a steady Payment, a Beginning that is
the last Ending) only pins its cells and never flags; an equation that holds only where another column is blank or zero
and breaks where it is filled leaves that column out (a Treasury total read as two of its five parts), as does a gap
that is exactly another cell of its row; a column that stays within an equation's rounding on every row it holds on
is no term of it (a construction budget's % Complete, 0.28 beside whole dollars, made Variance = Budget - Actual a chain
through the row above's). An equation of one row's cells (Gross = Net
+ VAT) is read only in a table that also holds a chain, an equation of 3+ cells that reads the row above: a plain table
is the relation check's, with its 9-row floor. 8 number columns are read, in sheet order, on tables of up to 200 rows (a
schedule is short; a longer table is a list the other checks read)."""
import functools
import itertools

import numpy as np

from anomaly_hunter.engine.depreciation import _step
from anomaly_hunter.engine.detectors import Why, say

MAX_COLS = 8
MAX_ROWS = 200
SHARE, MIN_ROWS = 0.8, 4


def _unit(v, whole):
    """The rounding step of a column's typed amounts: 0.01 for cents; for whole ones 1, or on a table of whole amounts
    only the coarsest power of ten all of them are multiples of (a schedule rounded to thousands honestly differs by one
    step; a steady Deposit of 5000 beside cents is no rounding)."""
    v = v[~np.isnan(v)]
    if not len(v):
        return 1.0
    for d in range(5):
        if np.all(np.abs(v * 10 ** d - np.round(v * 10 ** d)) < 1e-6):
            return 10.0 ** -d if d else whole
    return 1e-4


@functools.cache
def _equations(cells):
    """Every signed sum of 2-4 cells with a cell of this row in it and at most one column read only on the row above,
    its first cell +1, and their coefficients (cell x equation); never two columns that only change by each other (this
    Interest + Principal less the row above's), which restate a steady sum and broke on an honest last payment. -> (eqs,
    coefficients, pairs): pairs[p, e] where 2-cell equation p is two of 4-cell e's cells, so a row p holds on witnesses
    nothing more for e (a journal's Credit + raw delta = 0 on every credit line made signed delta = raw delta look read
    on the row above), or p is a column and its own row above in 3-cell e: a value that repeats the row above's beside a
    0 is a copy, not a step (a cast list's Show Start, the same on every row of a show beside #Shows 0, read as Show
    Start = the row above's + #Shows and called CSI's 2000 a slip for 2006)."""
    eqs = list(_signed(cells))
    coef = np.zeros((cells, len(eqs)))
    for e, (p, s) in enumerate(eqs):
        coef[list(p), e] = s
    at = {eq: e for e, eq in enumerate(eqs)}
    pairs = np.zeros((len(eqs), len(eqs)), bool)
    for e, (p, s) in enumerate(eqs):
        for i, j in itertools.combinations(range(len(p)), 2):
            if (len(p) == 4 or len(p) == 3 and p[j] == p[i] + 1 == p[i] // 2 * 2 + 1) and (q := ((p[i], p[j]), (1, s[i] * s[j]))) in at:
                pairs[at[q], e] = True
    return eqs, coef, pairs


def _signed(cells):
    for size in (2, 3, 4):
        for pick in itertools.combinations(range(cells), size):
            if all(s % 2 for s in pick) or sum(s % 2 and s - 1 not in pick for s in pick) > 1:
                continue
            for signs in itertools.product((1, -1), repeat=size - 1):
                k = dict(zip(pick, (1, *signs)))
                if size == 4 and all(k.get(s ^ 1) == -k[s] for s in pick):
                    continue
                yield pick, (1, *signs)


def _said(name, row, at, v):
    where = "" if row == at else "the row above's " if row < at else "the row below's "
    return f"{where}{name} {say(v)}"


def _phrase(cells, at_cell, value, names):
    """The other cells of the equation, solved for one: "the row above's Balance 10000 minus Principal 783.6"."""
    (col, row), k = at_cell, cells[at_cell]
    terms = sorted(((-c / k, cc) for cc, c in cells.items() if cc != at_cell), key=lambda t: (t[0] < 0, t[1][1], list(names).index(t[1][0])))
    out = ""
    for n, (sign, (c, r)) in enumerate(terms):
        out += ("" if sign > 0 else "minus ") if n == 0 else (" plus " if sign > 0 else " minus ")
        out += _said(names[c], r, row, value(c, r))
    return out


def _pinned(v, above, j, r, unit):
    """AH-423: column j's cell on row r follows the column's own rule as typed: a steady rate of another cell of its row or
    of the row above (Depreciation = Rate x Beginning book value, a declining balance's 40% of the last Book value), a
    product of two cells of its row, or a steady step from the row above (sum-of-the-years' digits), on 4+ rows and 80%
    of the rows it can be read on. Such a cell is not the slip: an Accumulated typed 1000 short and carried broke the two
    equations its row shares only with Depreciation, and 5760 = 0.4 x 14400 was "fixed" to 4760."""
    x, tol = v[:, j], unit[2 * j] + 1e-9 * np.nanmax(np.abs(v), initial=0)
    if np.isnan(x[r]) or x[r] == 0:
        return False

    def steady(near, ok):
        return near[r] and ok.sum() >= MIN_ROWS and near[ok].sum() >= SHARE * ok.sum()

    cols = range(v.shape[1])
    for y in [v[:, k] for k in cols if k != j] + [above[:, k] for k in cols]:
        ok = ~np.isnan(x) & ~np.isnan(y) & (x != 0) & (y != 0)
        if not ok[r] or ok.sum() < MIN_ROWS:
            continue
        q = np.where(ok, x / np.where(ok, y, 1), np.nan)
        med = np.median(q[ok])
        close = ok & (np.abs(q - med) <= 0.01 * abs(med))
        if close.sum() < MIN_ROWS:
            continue
        k = q[np.flatnonzero(close)[np.argmax(np.abs(y[close]))]]
        if steady(np.abs(x - k * y) <= tol, ok):
            return True
    for a, b in itertools.combinations([k for k in cols if k != j], 2):
        ok = ~np.isnan(x) & ~np.isnan(v[:, a]) & ~np.isnan(v[:, b]) & (v[:, a] * v[:, b] != 0)
        if steady(np.abs(x - v[:, a] * v[:, b]) <= tol, ok):
            return True
    d = x - above[:, j]
    ok = ~np.isnan(d)
    return bool(ok.sum()) and steady(np.abs(d - np.median(d[ok])) <= tol, ok)


def _doubted(v, above, cols, unit, sure):
    """AH-423: the one cell that closes a break is still no proof where its own column's rule holds on it as typed
    (`_pinned`), or where its value has the sign no other cell of its column has (a Depreciation of -4680), unless it is
    smaller than all of them: a loan's last Balance rounds to -0.05."""
    if len(sure) != 1:
        return False
    ((col, r), x), = sure.items()
    j = cols.index(col)
    rest = np.delete(v[:, j], r)
    rest = rest[~np.isnan(rest) & (rest != 0)]
    return _pinned(v, above, j, r, unit) or bool(len(rest) and np.all(np.sign(rest) == -np.sign(x)) and abs(x) >= np.abs(rest).min())


def _residuals(w, coef):
    above = np.vstack([np.full((1, w.shape[1]), np.nan), w[:-1]])
    return np.nan_to_num(np.column_stack([x for k in range(w.shape[1]) for x in (w[:, k], above[:, k])])) @ coef


def _carried(v, above, cols, unit, sure, coef, tol, present, near):
    """AH-423 (Orchestrator rule): the one cell that closes a break is proven only by its own column's rule (`_pinned`)
    holding with the new value, or where no other story closes the break as well. One mis-add carried down is such a
    story: the other columns of the break (`near`), all moved by one amount from this row to the last, close every
    equation and keep every other: units-of-production Depreciation 4800 "should be 4700" was an Accumulated typed 100
    short and carried into Book value and every later row."""
    ((col, r), x), = sure.items()
    j = cols.index(col)
    w = v.copy()
    w[r, j] = x
    if _pinned(w, np.vstack([np.full((1, len(cols)), np.nan), w[:-1]]), j, r, unit):
        return False
    base = _residuals(v, coef)
    ks = [cols.index(c) for c in near if c != col]
    for signs in itertools.product((1, -1, 0), repeat=len(ks)):
        if not any(signs):
            continue
        w = v.copy()
        w[r:, ks] += signs
        step = _residuals(w, coef) - base
        at = np.flatnonzero(present[r] & (step[r] != 0) & (np.abs(base[r]) > tol))
        reads = (coef[[2 * k for k in ks] + [2 * k + 1 for k in ks]] != 0).any(axis=0)
        if not len(at) or not present[r + 1:, reads].any():  # carried down: a later row reads the moved cells
            continue
        w = v.copy()
        w[r:, ks] -= base[r, at[0]] / step[r, at[0]] * np.array(signs)
        if np.all(np.abs(_residuals(w, coef))[present] <= np.broadcast_to(tol, present.shape)[present]):
            return True
    return False


def check(df, column_types, skip):
    """-> ([[Why] per row], [{column: value} per row])."""
    n = len(df)
    out, fixes = [[] for _ in range(n)], [{} for _ in range(n)]
    cols = [c for c in df.columns if column_types.get(c) == "number"][:MAX_COLS]
    if len(cols) < 2 or n > MAX_ROWS:
        return out, fixes
    skipped = np.asarray(skip, dtype=bool)
    v = np.column_stack([np.asarray(df[c], dtype=float) for c in cols])
    v[skipped | np.r_[False, np.all((v[1:] == v[:-1]) | np.isnan(v[1:]), axis=1)]] = np.nan
    above = np.vstack([np.full((1, len(cols)), np.nan), v[:-1]])
    m = np.column_stack([x for j in range(len(cols)) for x in (v[:, j], above[:, j])])
    held = v[~np.isnan(v)]
    whole = float(_step(held)) if len(held) and np.all(held == np.round(held)) else 1.0
    unit = np.repeat([_unit(v[:, j], whole) for j in range(len(cols))], 2)
    eqs, coef, pairs = _equations(m.shape[1])
    used = coef != 0
    tol = unit @ used / 2 + 1e-9 * np.nanmax(np.abs(m), initial=0)
    have, zero = ~np.isnan(m), np.nan_to_num(m)
    width = used.sum(axis=0)
    res = zero @ coef
    holds = (have.astype(float) @ used == width) & (np.abs(res) <= tol)
    witness = holds & ((zero != 0).astype(float) @ used >= 2)
    witness &= ~(witness.astype(float) @ pairs).astype(bool)
    breaks = ((have & (zero != 0)).astype(float) @ used == width) & ~holds
    starts = breaks & ~np.vstack([breaks[:1] & False, breaks[:-1]])
    seen = witness.sum(axis=0)
    keep = (seen >= max(MIN_ROWS, np.any(~np.isnan(v), axis=1).sum() / 2)) & (seen >= SHARE * (seen + starts.sum(axis=0)))
    filled = (np.nan_to_num(v) != 0).astype(float)
    alone = (witness.T.astype(float) @ filled == 0) & (breaks.T.astype(float) @ filled > 0) & ~used[::2].T
    keep &= ~alone.any(axis=1)
    for t in np.unique(tol):
        at = tol == t
        keep[at] &= ~((witness[:, at].T.astype(float) @ (np.abs(zero) > t) == 0) & used[:, at].T).any(axis=1)
    chained = used[1::2].any(axis=0) & (width >= 3)
    keep &= chained | (keep & chained).any()
    if not keep.any():
        return out, fixes
    idx = np.flatnonzero(keep)
    eqs, tol, res, holds, breaks = [eqs[e] for e in idx], tol[idx], res[:, idx], holds[:, idx], breaks[:, idx]
    present, once = holds | breaks, starts[:, idx].sum(axis=0) == 1

    def cell(i, s):
        return cols[s // 2], i - s % 2

    where = {}
    for i, e in zip(*np.nonzero(present)):
        for s in eqs[e][0]:
            where.setdefault(cell(i, s), []).append((i, e))

    def terms(i, e):
        return {cell(i, s): k for s, k in zip(*eqs[e])}

    def fix(c, i, e):
        return float(df[c[0]].iat[c[1]]) - res[i, e] / terms(i, e)[c]

    def proved(c):
        at = where[c]
        if any(holds[i, e] for i, e in at):
            return None
        xs = [fix(c, i, e) for i, e in at]
        return xs[0] if max(xs) - min(xs) <= min(tol[e] for _, e in at) else None

    value = lambda c, r: df[c].iat[r]
    names = {c: str(c) for c in cols}
    broken = [(i, e) for i, e in zip(*np.nonzero(breaks))
              if not np.any(np.abs(np.abs(m[i]) - abs(res[i, e])) <= tol[e] + unit / 2)]
    group = {b: {b} for b in broken}
    for b in broken:
        for c in terms(*b):
            for d in where[c]:
                if d in group and group[d] is not group[b]:
                    group[b] |= group[d]
                    for x in group[d]:
                        group[x] = group[b]
    done = set()
    for b in broken:
        cluster = group[b]
        if id(cluster) in done:
            continue
        done.add(id(cluster))
        cells = {c for d in cluster for c in terms(*d)}
        sure = {c: x for c in cells if set(where[c]) == cluster and (x := proved(c)) is not None}
        if _doubted(v, above, cols, unit, sure) or (len(sure) == 1 and _carried(
                v, above, cols, unit, sure, coef[:, idx], tol, present, {c[0] for c in cells if c[1] == next(iter(sure))[1]})):
            sure = {}
        if len(sure) == 1 and any(len(eqs[e][0]) >= 3 for _, e in cluster):
            (c, x), = sure.items()
            i, e = next(d for d in sorted(cluster, key=lambda d: (len(eqs[d[1]][0]) < 3, d)))
            x = round(x, max(0, -int(np.floor(np.log10(unit[2 * cols.index(c[0])])))))
            out[c[1]].append(Why(f"{c[0]} {say(value(*c))} should be {say(x)}: {_phrase(terms(i, e), c, value, names)} is {say(x)}", c[0]))
            fixes[c[1]][c[0]] = x
            continue
        for i, e in sorted(cluster):
            t = terms(i, e)
            c = max((cc for cc in t if cc[1] == i), key=lambda cc: cols.index(cc[0]))
            if (len(t) < 3 or not once[e] or any(c[0] in r.cols for r in out[i]) or any(r != i for _, r in sure)
                    or all(any(holds[j, f] for j, f in where[cc]) for cc in t if cc[1] == i)):
                continue
            out[i].append(Why(f"{c[0]} {say(value(*c))} does not match {_phrase(t, c, value, names)}, which is {say(fix(c, i, e))}",
                              *[cc[0] for cc in t if cc[1] == i]))
    return out, fixes
