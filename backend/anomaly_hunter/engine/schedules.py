"""AH-408: a schedule's own arithmetic (a loan's Principal = Payment - Interest, a Balance that is the row above's less
this Principal, a bond's carrying value, a sinking fund, a depreciation schedule, a roll-forward's next Beginning) read
from the numbers, never the headers: an equation of 2-4 cells of a row and the row above that holds on 4+ rows, on half
the table's rows and on 80%+ of the rows it can be read on (a slip in a chain breaks the row below too: two broken rows
in a row count once), within the rounding of the cells it adds. A row where one breaks in one place only is flagged
(one that breaks in two places is a pattern of the table, not a slip: a Treasury statement's lines), unless a cell of
the row above could close it (that row's slip, which another check names) or each of its own
row's cells is held by another equation (a seam: the first year of the next asset); where exactly one cell, changed to
one value, closes every broken equation near it, the break is flagged once, on the first such equation's row. No value is
ever offered (AH-425): one cell that closes a break is no proof it is the slip (a loan's Balance mis-subtracted and carried
down closed with the row above's Balance, 7351.47 "should be" 7360.47; a last Payment's swapped digits with the Payment
every other row pays), so the flag names the equation's cells and leaves which one to the person. A row with two zeros in an
equation is no witness (a "-" read as 0, a Treasury part left at 0, held any equation), and no equation breaks on a
zero; a row that repeats the one above is a copy, not a step; a 2-cell equation (a steady Payment, a Beginning that is
the last Ending) only pins its cells and never flags; an equation that holds only where another column is blank or zero
and breaks where it is filled leaves that column out (a Treasury total read as two of its five parts), as does a gap
that is exactly another cell of its row; a column that stays within an equation's rounding on every row it holds on
is no term of it (a construction budget's % Complete, 0.28 beside whole dollars, made Variance = Budget - Actual a chain
through the row above's). An equation of one row's cells (Gross = Net
+ VAT) is read only in a table that also holds a chain, an equation of 3+ cells that reads the row above: a plain table
is the relation check's, with its 9-row floor. 8 number columns are read, in sheet order, on tables of up to 200 rows (a
schedule is short; a longer table is a list the other checks read). AH-437: a block of rows under a new account (a text
column that labels every row with one of 2 to BLOCKS labels, in runs of 2+ rows on average) starts its own chain: a
two-account balance list's first Bank row was flagged for not carrying on from the Petty cash row above it. AH-442: so
does a block whose account is named on its first row only (`named_once`), and a row that says it opens a balance
(`OPENING`: Balance b/d, brought forward)."""
import functools
import itertools
import re

import numpy as np

from anomaly_hunter.engine.depreciation import _step
from anomaly_hunter.engine.detectors import Why, say

MAX_COLS = 8
MAX_ROWS = 200
SHARE, MIN_ROWS = 0.8, 4
BLOCKS = 50  # labels a column holds at most to be read as the accounts of a list, as pipeline.GROUPS


OPENING = re.compile(r"(?i)\bb/d\b|\bb/f\b|brought forward|opening balance|balance forward")


def named_once(s):
    """AH-442: a label column a general ledger writes once per block (Cash on its first row, blanks below it, then
    Accounts receivable) read with each blank as the label above it; read from the bottom (`pipeline._from_below`) the
    name is on the block's last row, so a column filled on its last row and blank on its first takes the label below.
    Any other column as it is. -> str values."""
    t = s.where(s.notna(), "").astype(str).str.strip()
    blank = t == ""
    if not blank.any() or blank.all():
        return t
    if not blank.iloc[0]:
        return t.where(~blank).ffill()
    return t.where(~blank).bfill().fillna("") if not blank.iloc[-1] else t


def opening(df, column_types):
    """AH-442: rows whose text says they open a balance (Balance b/d, Opening balance, brought forward): a chain starts there."""
    texts = [c for c, t in column_types.items() if t in ("text", "id")][:64]
    return np.any([df[c].astype(str).str.contains(OPENING).to_numpy() for c in texts] or [np.zeros(len(df), bool)], axis=0)


def _new_block(df, column_types, skip):
    """-> bool per row: the first row of a block whose label (Account: Cash, then Bank) differs from the row above's, or
    that opens a balance (`opening`)."""
    start = opening(df, column_types) & ~skip
    rows = np.flatnonzero(~skip)
    for g in [c for c, t in column_types.items() if t == "text"][:64]:
        lab = named_once(df[g]).to_numpy(object)[rows]
        change = np.r_[False, lab[1:] != lab[:-1]]
        if (lab == "").any() or not 2 <= len(set(lab)) <= BLOCKS or 2 * (change.sum() + 1) > len(rows):
            continue
        start[rows[change]] = True
    return start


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


def check(df, column_types, skip):
    """-> [[Why] per row]."""
    n = len(df)
    out = [[] for _ in range(n)]
    cols = [c for c in df.columns if column_types.get(c) == "number"][:MAX_COLS]
    if len(cols) < 2 or n > MAX_ROWS:
        return out
    skipped = np.asarray(skip, dtype=bool)
    v = np.column_stack([np.asarray(df[c], dtype=float) for c in cols])
    v[skipped | np.r_[False, np.all((v[1:] == v[:-1]) | np.isnan(v[1:]), axis=1)]] = np.nan
    above = np.vstack([np.full((1, len(cols)), np.nan), v[:-1]])
    above[_new_block(df, column_types, skipped)] = np.nan
    m = np.column_stack([x for j in range(len(cols)) for x in (v[:, j], above[:, j])])
    held = v[~np.isnan(v)]
    whole = float(_step(held)) if len(held) and np.all(held == np.round(held)) else 1.0
    unit = np.repeat([_unit(v[:, j], whole) for j in range(len(cols))], 2)
    eqs, coef, pairs = _equations(m.shape[1])
    used = coef != 0
    tol = unit @ used / 2
    have, zero = ~np.isnan(m), np.nan_to_num(m)
    slack = 1e-9 * (np.abs(zero) @ used)
    width = used.sum(axis=0)
    res = zero @ coef
    holds = (have.astype(float) @ used == width) & (np.abs(res) <= tol + slack)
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
        return out
    idx = np.flatnonzero(keep)
    eqs, tol, slack, res, holds, breaks = [eqs[e] for e in idx], tol[idx], slack[:, idx], res[:, idx], holds[:, idx], breaks[:, idx]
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

    def closes(c):
        at = where[c]
        if any(holds[i, e] for i, e in at):
            return False
        xs = [fix(c, i, e) for i, e in at]
        return max(xs) - min(xs) <= min(tol[e] + slack[i, e] for i, e in at)

    value = lambda c, r: df[c].iat[r]
    names = {c: str(c) for c in cols}

    def flag(i, e, c):
        t, x = terms(i, e), round(fix(c, i, e), max(0, -int(np.floor(np.log10(unit[2 * cols.index(c[0])])))))
        out[i].append(Why(f"{c[0]} {say(value(*c))} does not match {_phrase(t, c, value, names)}, which is {say(x)}",
                          *[cc[0] for cc in t if cc[1] == i]))

    def last(i, e):
        return max((cc for cc in terms(i, e) if cc[1] == i), key=lambda cc: cols.index(cc[0]))
    broken = [(i, e) for i, e in zip(*np.nonzero(breaks))
              if not np.any(np.abs(np.abs(m[i]) - abs(res[i, e])) <= tol[e] + slack[i, e] + unit / 2)]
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
        sure = [c for c in cells if set(where[c]) == cluster and closes(c)]
        # one cell closes it: the break is flagged once, naming the equation's cells, never that cell (AH-425)
        if len(sure) == 1 and any(len(eqs[e][0]) >= 3 for _, e in cluster):
            i, e = next(d for d in sorted(cluster, key=lambda d: (len(eqs[d[1]][0]) < 3, d)))
            flag(i, e, last(i, e))
            continue
        for i, e in sorted(cluster):
            t, c = terms(i, e), last(i, e)
            if (len(t) < 3 or not once[e] or any(c[0] in r.cols for r in out[i]) or any(r != i for _, r in sure)
                    or all(any(holds[j, f] for j, f in where[cc]) for cc in t if cc[1] == i)):
                continue
            flag(i, e, c)
    return out
