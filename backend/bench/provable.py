"""AH-384: which planted slips the sheet's own arithmetic can prove. Judged from the clean grid (the plants put back to
their true values) alone, never by Arcas's detectors, so the split cannot be gamed. A plant is provable when its cell is in
a running balance (either direction, per group), a typed total of the rows above it, or a row identity that holds on
nearly every row, or an equal Debit/Credit total of an entry or the sheet that the slip breaks and one cell, changed by one
slip, mends (AH-386); a number or date typed as text is a re-typing, so always. A key's own "provable" wins."""
import itertools

TOL = 0.005
SHARE = 0.9


def num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def blank(v):
    return v is None or str(v).strip() == ""


def at(head, p, name=None):
    """The column a key names: its own index where a header repeats (Debit, Credit), else the first by name."""
    return p["ci"] if name is None and p.get("ci") is not None else head.index(p["col"] if name is None else name)


def clean(grid, planted):
    g = [list(r) for r in grid]
    head = list(g[0])
    for p in planted:
        if p["true"] is not None:
            g[p["row"]][at(head, p)] = p["true"]
        for c, v in p.get("also", {}).items():
            g[p["row"]][at(head, p, c)] = v
    return g


def balance_cols(g, nums, texts):
    n = len(g)
    for step in (1, -1):
        for grp in [None] + texts:
            pairs, last = [], {}
            for i in range(1, n)[::step]:
                key = None if grp is None else g[i][grp]
                if key in last:
                    pairs.append((i, last[key]))
                last[key] = i
            for b in nums:
                others = [x for x in nums if x != b]
                for terms in itertools.chain(([(x, s)] for x in others for s in (1, -1)),
                                             (list(zip(xy, ss)) for xy in itertools.combinations(others, 2)
                                              for ss in itertools.product((1, -1), repeat=2))):
                    ok = [(i, j) for i, j in pairs if all(num(g[k][c]) for k in (i, j) for c in [b]) and
                          all(num(g[i][c]) for c, _ in terms)]
                    hit = [(i, j) for i, j in ok if abs(g[i][b] - g[j][b] - sum(s * g[i][c] for c, s in terms)) <= TOL]
                    if len(ok) >= 3 and len(hit) >= SHARE * len(ok):
                        yield b, terms, hit


def in_balance(g, r, c, nums, texts):
    for b, terms, hit in balance_cols(g, nums, texts):
        if c == b and any(r in h for h in hit) or c in [t for t, _ in terms] and any(i == r for i, _ in hit):
            return True
    return False


def in_total(g, r, c):
    for t in range(3, len(g)):
        if not num(g[t][c]) or g[t][c] == 0:
            continue
        s = 0
        for k in range(t - 1, 0, -1):
            if not num(g[k][c]):
                break
            s += g[k][c]
            if t - k >= 2 and abs(s - g[t][c]) <= TOL and k <= r <= t:
                return True
    return False


def in_identity(g, r, c, nums):
    rows = range(1, len(g))
    for target in nums:
        others = [o for o in nums if o != target]
        for size in (2, 3):
            for cols in itertools.combinations(others, size):
                if target != c and c not in cols:
                    continue
                for signs in itertools.product((1, -1), repeat=size):
                    ok = [i for i in rows if all(num(g[i][k]) for k in (target, *cols))]
                    hit = [i for i in ok if abs(g[i][target] - sum(s * g[i][k] for k, s in zip(cols, signs))) <= TOL]
                    if len(ok) >= 3 and len(hit) >= SHARE * len(ok) and r in hit and all(len({g[i][k] for i in ok}) > 1 for k in cols):
                        return True
    return False


def slips(v):
    """Every value one slip of v could have been: two neighbouring digits swapped, the minus sign of a negative removed, a
    zero too many taken off."""
    t = str(int(v)) if v == int(v) else format(v, ".10g")
    out = {float(t[:k] + t[k + 1] + t[k] + t[k + 2:]) for k in range(len(t) - 1) if t[k].isdigit() and t[k + 1].isdigit() and t[k] != t[k + 1]}
    if v < 0:
        out.add(-v)
    if v == int(v) and v % 10 == 0 and v:
        out.add(v / 10)
    return out


def sides(head):
    """(the Debit column, the Credit column) when the header has exactly one of each (Dr and Cr count), else None."""
    dr = [k for k, h in enumerate(head) if str(h).strip().lower() in ("debit", "debits", "dr")]
    cr = [k for k, h in enumerate(head) if str(h).strip().lower() in ("credit", "credits", "cr")]
    return (dr[0], cr[0]) if len(dr) == 1 and len(cr) == 1 else None


def entry_of(g, pair, row):
    """The rows of the entry a row is in: a journal fills a date (or number) on the first line of an entry only, so the
    first column left of the pair, filled on 3+ rows and on at most 70% of them, starts each entry; no such column, the
    whole sheet."""
    n = len(g)
    for c in [c for c in range(len(g[0])) if c not in pair]:
        start = [i for i in range(1, n) if not blank(g[i][c]) and g[i][c] != 0]
        if 3 <= len(start) <= 0.7 * (n - 1) and start[0] == 1:
            first = max(i for i in start if i <= row)
            return range(first, min([i for i in start if i > row] + [n]))
    return range(1, n)


def total(g, rows, k):
    return sum(g[i][k] for i in rows if num(g[i][k]))


def in_double_entry(planted_grid, g, p, pair):
    """A slip that breaks an equal Debit/Credit total (its entry's, or the sheet's) which the clean sheet has, and exactly
    one cell of that total, changed by one slip (`slips`), makes equal again: the planted cell, to its true value."""
    r, c = p["row"], at(g[0], p)
    if c not in pair:
        return False
    rows = entry_of(g, pair, r)
    dr, cr = pair
    if abs(total(g, rows, dr) - total(g, rows, cr)) > TOL or not total(g, rows, dr):
        return False
    gap = total(planted_grid, rows, dr) - total(planted_grid, rows, cr)
    if abs(gap) <= TOL:
        return False
    fixes = [(i, k, w) for i in rows for k in pair if num(planted_grid[i][k]) for w in slips(planted_grid[i][k])
             if abs(gap - (planted_grid[i][k] - w) * (1 if k == dr else -1)) <= TOL]
    return len(fixes) == 1 and fixes[0][:2] == (r, c) and abs(fixes[0][2] - p["true"]) <= TOL


def mark(grid, planted):
    g = clean(grid, planted)
    head = g[0]
    body = g[1:]
    nums = [k for k in range(len(head)) if 0 < sum(num(r[k]) for r in body) and
            sum(num(r[k]) or blank(r[k]) for r in body) >= SHARE * len(body)]
    for r in body:
        for k in nums:
            r[k] = 0 if blank(r[k]) else r[k]
    pair = sides(head)
    texts = [k for k in range(len(head)) if k not in nums and 2 <= len({r[k] for r in body}) < len(body)]
    for p in planted:
        if p["true"] is None:
            p.setdefault("provable", False)
            continue
        c = at(head, p)
        p.setdefault("provable", p["kind"] in ("number_as_text", "date_as_text") or c in nums and (
            in_balance(g, p["row"], c, nums, texts) or in_total(g, p["row"], c) or in_identity(g, p["row"], c, nums)
            or bool(pair) and in_double_entry(grid, g, p, pair)))
    return planted
