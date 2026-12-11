"""Robust cutoff + three detectors. Each returns {ran, sit_out_reason, votes, magnitude, reasons}."""
import re
import warnings

import numpy as np
import pandas as pd
from scipy.stats import skew

from anomaly_hunter.engine.fairness import _words
from anomaly_hunter.engine.load import numbers

K = 6  # vote when |score - median| > K * spread


class Why(str):
    """A reason: one plain sentence, and the columns whose cells in its row it is about, which the pane colours and no
    other (AH-40: it coloured the whole row, so a reason about one cell lit up every cell beside it). A str, so every
    list, join and comparison of reasons works as before; a string operation on it gives a plain str, without them."""
    cols = ()

    def __new__(cls, text, *cols):
        s = super().__new__(cls, text)
        s.cols = cols
        return s


def say(v):
    """A number as the cell holds it, to Excel's 15 digits: 1234567.89, never :g's 1.23457e+06 (a reason quotes the
    cell, AH-40), and never in e-notation it was not typed in: 20892375800000000, never 2.08923758e+16 (AH-174)."""
    return np.format_float_positional(float(v), precision=15, unique=False, fractional=False, trim="-")


BIG = 1e12  # spreads from the median: far past any limit, and finite (x / a subnormal spread overflows to infinity)


def spread(v):
    """Robust spread: 1.4826*MAD, else 1.2533*mean abs dev, else 0."""
    v = np.asarray(v, dtype=float)
    v = v[~np.isnan(v)]
    if not len(v):
        return 0.0
    d = np.abs(v - np.median(v))
    if np.median(d) > 1e-9 * np.median(np.abs(v)):  # 2.99 - 1.99 != 1 exactly: float noise is not spread
        return 1.4826 * np.median(d)
    return 1.2533 * d.mean() if d.mean() > 0 else 0.0


def robust_vote(scores, k=K):
    """(votes, magnitude). NaN never votes. Constant series never votes."""
    s = np.asarray(scores, dtype=float)
    ok = ~np.isnan(s)
    sd = spread(s)
    if not ok.any() or sd == 0:
        return np.zeros(len(s), bool), np.zeros(len(s))
    with np.errstate(over="ignore"):  # a subnormal spread (5e-324) makes infinity: capped, it still votes (fuzz, 2026-10-16)
        dist = np.minimum(np.where(ok, np.abs(s - np.median(s[ok])) / sd, 0.0), BIG)
    return ok & (dist > k), dist


def _result(n, why=None):
    return {"ran": why is None, "sit_out_reason": why, "votes": np.zeros(n, bool),
            "magnitude": np.zeros(n), "reasons": [[] for _ in range(n)]}


def _crossed(v, lo, hi):
    """Limit v crosses, else None. None bound = no limit that side."""
    if lo is not None and v < lo:
        return lo
    if hi is not None and v > hi:
        return hi
    return None


# AH-198 fix round 2: the slips a breach can be read back through: a decimal point or zeros, a minus sign, and the units
# typed for one another (Celsius for Fahrenheit, pounds for kilos, inches for centimetres, feet for metres, miles for
# kilometres, a glucose in mmol/L for mg/dL)
UNDO = (lambda v: v * 10, lambda v: v / 10, lambda v: v * 100, lambda v: v / 100, lambda v: v * 1000, lambda v: v / 1000,
        lambda v: -v, lambda v: v * 1.8 + 32, lambda v: (v - 32) / 1.8, lambda v: v * 2.20462, lambda v: v / 2.20462,
        lambda v: v * 2.54, lambda v: v / 2.54, lambda v: v * 0.3048, lambda v: v / 0.3048, lambda v: v * 1.60934,
        lambda v: v / 1.60934, lambda v: v * 18, lambda v: v / 18)


REACH = 2  # a breach within this many widths of the weird limits from their middle is the column's own extreme, at most


UNITS = 7  # UNDO from here on are units: a factor of any size, unlike a decimal point's whole powers of ten or a sign


def unexplained(v, lo, hi, w_lo, w_hi, middle=None):
    """No slip of UNDO reads v back inside its column's usual limits [lo, hi] (a fever of 39.2 C among usual 36.2-37.2 is
    no 3.92, 392, -39.2 nor 102.6 F), and v lies within REACH widths of its weird limits [w_lo, w_hi] from their middle:
    an extreme of the column's own kind, its breach weak evidence of a mistake (AH-198 fix round 2). Street trees at 47.27
    among latitudes of 37.70-37.80 are 17 widths out: no tree of that street. A minus sign where the column never goes
    below 0 is a slip on its own (a rainfall of -291 among 310-740, whose 291 no slip reads back either).
    middle = (10th, 90th percentile): a unit read back must land there, among the column's ordinary values. A unit's
    factor is any size, so some unit reads nearly any value back somewhere inside a narrow usual band: a new hire's 40
    hours among 64-80 read as 88.2 "pounds for kilos", and stayed Medium in each of 3 payrolls (AH-208, episodes 6-8)."""
    reads = lambda k, f: _crossed(f(v), lo, hi) is None and (k < UNITS or middle is None or middle[0] <= f(v) <= middle[1])
    return (w_lo is not None and w_hi is not None and abs(v - (w_lo + w_hi) / 2) <= REACH * (w_hi - w_lo)
            and not (v < 0 and lo is not None and lo >= 0) and not any(reads(k, f) for k, f in enumerate(UNDO)))


BEYOND = 4  # a typo sits this many times past every other value in the column


ALONE_CLIMB = 4.5


def _alone_top(sv):
    """(top, next) when a column's top value stands alone above its top run, with an exact x10/x100/x1000 behind it that
    lands in the column's middle (10th-90th percentile); else None. A two-kind column (tuitions 2k-14k and 15k-60k) gets
    log-scale limits of 500,000 and 23 million, so a public 10,563 typed as 105,630 - 1.8x the max - passed every limit
    (blind round 23). An honest tail climbs to its top in steps: the top's gap over the next value (log) is at least 1.5x
    and 8 times the climb of the next 10 values. Simulated on 11 shapes (log-normal 0.3-1.5, Pareto 1.2-3, gamma, uniform,
    two kinds) at 60-20,000 rows: 0 honest columns said alone; 57-67% of x10 slips past a two-kind column's max caught."""
    # a measured column (50+ different values): on a scale or a small count (a 10 among 1-5) the top's company is ties, and
    # its x10 is the rule John dropped (AH-16); the column's name already says it (named_bounds), as worth a check
    if len(sv) < 100 or sv[0] < 0 or sv[-12] <= 0 or sv[-1] <= sv[-2] or len(np.unique(sv)) < 50:
        return None
    gap, climb = np.log(sv[-1] / sv[-2]), np.log(sv[-2] / sv[-12])
    p10, p90 = np.quantile(sv, [0.1, 0.9])
    # 4.5, not 8 (AH-47): a restaurant's 172.9 for 17.29 among bills up to 50.81 stood 3.4x above the next, 4.8 times the
    # climb of the next 10, and level 5 said nothing. 13 honest shapes at 100-20,000 rows: 0 of 4,000 columns said alone
    # at 8, 2-3 at 4 (it is Low, worth a check, and true of the top value); x10 slips caught 16-20% -> 23-26%
    if gap >= np.log(1.5) and gap >= ALONE_CLIMB * climb and any(p10 <= sv[-1] / 10 ** k <= p90 for k in (1, 2, 3)):
        return float(sv[-1]), float(sv[-2])
    return None


def column_stats(x):
    """What likely_value needs about a column, computed once: sorted |non-zero values|, their log median, signs."""
    x = x[~np.isnan(x)]
    mags = np.sort(np.abs(x[x != 0]))
    return {"n": len(x), "nonneg": int((x >= 0).sum()), "mags": mags, "logmed": np.median(np.log10(mags)) if len(mags) else 0.0,
            "whole": bool((x == np.round(x)).mean() >= 0.95), "pos": np.sort(x[x > 0]), "negs": np.sort(-x[x < 0]),
            "places": _places(x)}


def _places(x):
    """How many decimals x is written with: the fewest that hold 95% of its values (0 = whole numbers), as
    pipeline._decimals."""
    x = np.atleast_1d(np.asarray(x, dtype=float))
    return next((d for d in range(7) if (np.abs(x - np.round(x, d)) < 1e-9 * np.maximum(1, np.abs(x))).mean() >= 0.95), 7)


PROVE = 20  # values a column needs before a slip in it is "likely" (the 20 rows every other rule asks): fewer is a guess the user confirms (AH-54)


RIVAL_CROWD = 0.1  # share of a column's values within a factor 2 of a rival slip's answer, before it is a rival (AH-236)


def rival_step(v, fix, st):
    """Another power of ten than the one chosen that would also give a value written like the column, in a part of it where
    the column's own values live. A 102445 that /10 (10244.5) and /100 (1024.45) both make usual may
    be either slip, and the nearer to the median is a pick, not a proof: the x100 one got "likely" /10 on the blind
    bench (AH-236). A rival no value is near (430 -> 43 in a column of 0.3-50 with a median of 5) is no rival."""
    mags = st["mags"]
    near = lambda c: np.searchsorted(mags, 2 * abs(c), "right") - np.searchsorted(mags, abs(c) / 2, "left")
    return any(abs(c - fix) > 1e-9 * abs(c) and (c == round(c) or not st["whole"]) and st["places"] >= _places(c)
               and near(c) >= RIVAL_CROWD * len(mags) for c in (v / 10 ** k for k in (-3, -2, -1, 1, 2, 3)))


THOUSAND = 1000
PAID = {"amount", "amounts", "payment", "payments", "paid", "invoice", "invoiced", "charge", "charges", "expense", "expenses",
        "expenditure", "expenditures", "disbursement", "disbursements", "fee", "fees"}


def _paid(col):
    """A column of money paid out or charged (Amount, Payment, Invoice, Expenditure): a refund, a credit or a reversal is a
    negative line in it, so a lone minus there says nothing of a typo."""
    return bool(set(_words(col)) & PAID) and not set(_words(col)) & NOT_SIGNED


BALANCE_FOLLOWS = 0.8
BALANCE_COLS = 12


def repairs_balance(df, i, col, fix):
    """Another column of the sheet is a running balance of `col` (it moves by col's value on 80%+ of the rows that have both
    neighbours), and row i's balance moved by exactly `fix`, the flipped value: the sheet proves the sign (AH-379)."""
    if i == 0:
        return False
    x = pd.to_numeric(df[col], errors="coerce").to_numpy(dtype=float)
    for other in df.columns[:BALANCE_COLS]:
        if other == col:
            continue
        b = pd.to_numeric(df[other], errors="coerce").to_numpy(dtype=float)
        step = np.diff(b) - x[1:]
        seen = ~np.isnan(step)
        if seen.sum() >= 10 and (np.abs(step[seen]) < 0.005).mean() >= BALANCE_FOLLOWS and abs(b[i] - b[i - 1] - fix) < 0.005:
            return True
    return False


def unproven_slip(v, fix, st, col, df, i):
    """A typo pattern the numbers alone cannot prove, so the cell is flagged and offered no value, not even a "maybe" (AH-379:
    the card is graded as a change): a lone minus in a column of money paid out (an honest -96.2 line of a payment whose other
    lines are positive, an Office Depot refund), and a x1000 step in a column whose usual sizes (1st to 99th percentile)
    already span THOUSAND (an honest 1,850,000 wire among payments of 32 to 270,000). A sign the sheet proves (a running
    balance, a total, the row's own arithmetic) reaches the card by another way."""
    mags = st["mags"]
    if fix == -v:
        return _paid(col) and not repairs_balance(df, i, col, fix)
    return abs(v / fix) >= THOUSAND * 0.999 and len(mags) >= 2 and mags[int(0.99 * (len(mags) - 1))] >= THOUSAND * mags[int(0.01 * (len(mags) - 1))]


def likely_value(v, st, lo, hi):
    """The typo behind v, if one is obvious: extra/missing 0s (x10^k, |k|<=3: % typed as 85 for 0.85, g for kg)
    or a flipped sign - one slip, not both - landing inside the baseline [lo, hi]. None when unsure. Never "corrects"
    a value that is merely the biggest of a wide column: v must be >= BEYOND times past every other value."""
    mags = st["mags"]
    if lo is None or hi is None or v == 0 or len(mags) < 2:
        return None
    m = abs(v)
    k = int(round(np.log10(m) - st["logmed"]))
    if k > 0:  # the biggest / smallest of the OTHER values
        far = m >= BEYOND * (mags[-2] if mags[-1] == m else mags[-1])
    else:
        far = m * BEYOND <= (mags[1] if mags[0] == m else mags[0])
    # sign flip only where negatives are rare (v itself is one): 2% returns (Online Retail) are refunds, not slips. And a
    # slip stands alone: the only negative, or as big as the column's usual positives (10th percentile up). Seattle's
    # real -1.1 highs and a sea level's -0.44 sat beside other small negatives, under every positive (AH-21: 5 of 5 flips
    # on real values had this shape, 0 of 41 right ones; an airport's -44.5 beside 3 real territories still flips)
    # ...and as big as a usual value even when it is the only negative (AH-47): a firm's -1 (a code for none) among role
    # ids of 1,500-50,000 and a hotel's only rate below zero, -6.38 among 30-500, each read "likely" the positive. And
    # never in a column of years: the years before 1 are written negative (Babylonian numerals appeared in -2000)
    pos = st["pos"]
    years = st["whole"] and len(pos) > 0 and 1000 <= pos[int(0.05 * (len(pos) - 1))] and pos[-1] <= 2200
    usual = lambda q: len(pos) > 0 and m >= pos[int(q * (len(pos) - 1))]  # the only negative: 5th percentile up (On Hand -26 of 0-230)
    # ...and beside other negatives only one that stands alone among them, twice the next deepest: BEA's real
    # disinvestments, 6 in one column (-194, -175.9 twice, -134, -59.7 twice), each read "likely" positive (round 38,
    # AH-62), while the airport's -44.5 beside its territories' -14.3 still flips. A code the column writes is no value at
    # all (load._code)
    negs = st["negs"]
    alone = v < 0 and len(negs) > 0 and (len(negs) == 1 or m >= 2 * (negs[-2] if negs[-1] == m else negs[-1]))
    flip = v < 0 and st["nonneg"] >= 0.99 * (st["n"] - 1) and not years and alone and (usual(0.05) if len(negs) == 1 else usual(0.1))
    for c in ([v / 10 ** k] if 1 <= abs(k) <= 3 and far else []) + ([-v] if flip else []):
        # ...and the value a slip of zeros hid was typed like the column's own: an honest epidemic year's rubella rate of
        # 1008.51 per million was "likely 1.00851", 5 decimals in a column written to 2 (blind round 1, AH-174)
        if lo <= c <= hi and (c == round(c) or not st["whole"]) and (c == -v or _places(c) <= st["places"]):  # 999 in a 1-5 count column is not "likely 0.999"
            return float(c) if c == -v else float(f"{c:.10g}")  # a flipped sign is exact: rounding made it "missing zeros"
    return None


# a quantity that can itself go below zero: a loss month among profits, a sub-zero high, an overdrawn balance. There a lone
# negative looks exactly like a minus typed by mistake, so its flip is a guess the user confirms, never "likely" (AH-25,
# from Council A's AH-21 review). On Hand, Units, Spend and Weight cannot go negative: a lone minus there is a slip.
# Try 2 (Council A's review): P/L, TMAX, Chg, YoY, Var, an elevation, a latitude, a yield, a spread, an error or a score to
# par still said "likely"; Low stock, High price, Net weight, Return qty, Change given, Income and Temp ID said "maybe"
TEMP = {"temp", "temps", "temperature", "temperatures", "celsius", "fahrenheit", "tmax", "tmin", "tavg", "dewpoint", "dew",
        "windchill", "chill", "tempmax", "tempmin", "feelslike", "feelslikemax", "feelslikemin"}  # tempmax: Visual Crossing
SIGNED = TEMP | {"profit", "profits", "earnings", "margin", "margins", "gain", "gains", "loss", "losses", "pnl", "balance",
                 "balances", "return", "change", "changes", "chg", "delta", "diff", "difference", "variance", "var", "yoy",
                 "growth", "surplus", "deficit", "cashflow", "ebit", "ebitda", "elevation", "altitude", "latitude",
                 "longitude", "lat", "lon", "lng", "yield", "yields", "interest", "spread", "spreads", "anomaly",
                 "anomalies", "error", "errors", "residual", "residuals", "adjustment", "adjustments"}
# ...unless the header says it counts or names something else: Return qty, Change given, Temp ID (a temporary worker's),
# Error count
NOT_SIGNED = {"qty", "quantity", "units", "count", "counts", "items", "orders", "given", "id", "code", "codes", "type",
              "reason", "date", "agency", "worker", "workers", "staff", "employee", "employees", "contract",
              "absolute", "abs"}  # Absolute error, Abs diff: never below zero (AH-25 review 2)
# "Net" is signed with a money or flow word (Net income, Net change, Net cash flow), never alone with Weight or Units
NET_WITH = {"income", "change", "flow", "cashflow", "cash", "balance", "gain", "gains", "loss", "losses", "migration",
            "amount", "position", "worth", "value", "result", "profit", "earnings", "margin", "total"}
# High and Low are a weather sheet's on their own (Highs, Lows), never a stock's beside Open and Close, nor a Low stock
PRICES = {"open", "close", "volume", "adj", "price", "bid", "ask"}


def _signed(col, columns=()):
    """Profit, Net Income, P&L, P/L, Cash flow, Change, Balance, temp_max, TMAX, "High (°F)", Highs, Latitude, Yield, Spread,
    Error, Score to par: a column whose quantity can be negative."""
    name, w = str(col).casefold(), _words(col)
    ws = set(w) | set(re.findall(r"[a-z]+", name))  # PnL, YoY whole as well as split (pn + l, yo + y)
    if "°" in name or "+/-" in name or "over/under" in name.replace(" ", "") or w == ["p", "l"]:  # P/L, P L
        return True
    if "cash" in ws and "flow" in ws or "net" in ws and ws & NET_WITH or "par" in ws and ws & {"to", "vs", "score"} \
            or "operating" in ws and "income" in ws:  # an operating loss
        return True
    if ws & NOT_SIGNED:
        return False
    if ws & SIGNED:
        return True
    if ws & {"high", "highs", "low", "lows"}:  # alone (Highs, Daily High, High (C)), on a sheet that is not a stock's prices
        return len(set(w) - {"daily", "c", "f"}) == 1 and not any(set(_words(c)) & PRICES for c in columns if c != col)
    return False


def _steady(col, columns=()):
    """AH-373: a header that does not say it counts: Amount may hold refunds beside its payments, Units sold may not."""
    ws = set(_words(col)) | set(re.findall(r"[a-z]+", str(col).casefold()))
    return not _signed(col, columns) and not ws & (NOT_SIGNED | PRICES)


def _sentinel(v):
    """0, -1 and all-9 numbers (99, -999, 9999.0): what people type for "missing"."""
    return v in (0, -1) or (v == int(v) and abs(v) >= 99 and set(str(int(abs(v)))) == {"9"})


FEW = (2, 0.0025)  # the level-7+ list: a value past its usual limit that at most max(2, 0.25% of the column) others pass,
# and at most 2 others reach


SIBLINGS = 3  # rows either side where a counter-entry is looked for: the other line of a journal entry, a transfer's twin
SCALED = 0.25  # ...only in a column whose values vary on their own scale (spread a quarter of the median or more), as
# amounts do: 14 street trees placed at a latitude of 47.27 among 37.70-37.81 are one bad default, not a crowd
LOOKUP = 2  # rows that carry one code's figure before it is a lookup (AH-292)
RARE = (2, 0.005)  # ...written at most max(2, 0.5% of rows) times in the column that mirrors it: a match, not a habit
NEAR = 0.1  # within this share of a value's distance from the median, other values are its company: a payroll near
# 55,000 each month (median 5,400)


def _labelled_minus(df, column_types, x):
    """AH-198 fix round 2: the minus signs of a column, when they are exactly the rows of one label of a text column (2+
    rows, every row it labels, no other): the label's meaning, never a stray minus. A carrier's volume rebate, coded
    REBATE, credited as -150 on the 2 invoices that carry it. -> bool per row."""
    neg = x < 0
    if neg.sum() < 2:
        return np.zeros(len(x), bool)
    rows = set(np.flatnonzero(neg))
    for g in [c for c, t in column_types.items() if t == "text"][:64]:  # the first 64: a crafted wide sheet stays fast
        lab = df[g].astype(str).str.strip().where(df[g].notna() & ~np.isnan(x)).to_numpy(object)
        named = {lab[i] for i in rows}
        if len(named) == 1 and not pd.isna(next(iter(named))) and set(np.flatnonzero(lab == next(iter(named)))) == rows:
            return neg
    return np.zeros(len(x), bool)


OPENING = re.compile(r"\s*(?:opening|beginning|(?:owner'?s?\s+)?capital)\b", re.I)
OPENING_ROWS = 2  # the first rows of a sheet where an opening entry is looked for: a journal entry's two lines


def opens_books(df, column_types):
    """A first row (of OPENING_ROWS) whose own words say it opens the books (Opening balance, Beginning balance, Owner's
    capital). AH-325: such a row carries a balance in, so it has no date of its own. -> bool per row."""
    named, first = np.zeros(len(df), bool), slice(0, OPENING_ROWS)
    for c in [c for c, t in column_types.items() if t == "text"][:64]:
        named[first] |= df[c].iloc[first].astype(str).str.match(OPENING).to_numpy()
    return named


def _opening(df, column_types, cols):
    """AH-292: the entry that opens the books, never a slip: a first row (of OPENING_ROWS) whose own words say it opens
    them (Opening deposit, Beginning balance, Owner's capital), and the other line of that entry, the same amount. A 5000 opening deposit in a ledger of 64-2400 was Medium "(maybe 500)", and a tiny journal's 5000
    capital and its cash side, both. Only the first rows: a "capital" row later in the sheet is judged like any other.
    -> bool per row."""
    named, first = opens_books(df, column_types), slice(0, OPENING_ROWS)
    opens, v = named.copy(), df[cols].to_numpy(dtype=float)
    for i in range(min(OPENING_ROWS, len(df))):
        opens[i] |= any((np.isin(v[i], v[k]) & (v[i] != 0)).any() for k in np.flatnonzero(named[first]))
    return opens


def limits_detector(df, column_types, limits, typos_only=False, listing=False, quiet=(), *, held, computed, amounts=()):
    """Weird-limit breach = vote. Baseline-only breach = noted, no vote. likely[i] = {col: probable typo fix}.
    typos_only (strength 0): only breaches with an obvious typo behind them, or negatives in a column that never goes
    below 0, vote. listing (strength 7+): alone_reasons[i] = breaches only noted that few other values share (FEW), said
    with their count; never for a `quiet` column (protected ones, and ones whose limits the user saved).
    held = {col: [(rows, rule)]}, pipeline.confirm: where a rule of the row's own arithmetic holds and pins the cell,
    a breach is confirmed by the row, held_reasons[i] (worth a check), never a vote or a fix.
    computed = {col: rows whose cell holds a formula}: its value is its inputs', so it is never judged here (AH-198).
    A value the same number in another column of a sibling row (SIBLINGS) is a counter-entry, and one with 2+ others
    within NEAR of it and no typo behind it a recurring amount: either is noted, never a vote or a fix (AH-198).
    amounts (AH-386): columns of a trial balance's or ledger's account amounts, each the size of its own account: only a
    minus sign in them is judged, never how big a positive amount is."""
    n = len(df)
    cols = numbers(column_types)
    # the typed numbers of every number column: a formula's value repeats its inputs, so it corroborates nothing
    typed = df[cols].to_numpy(dtype=float).copy() if cols else np.zeros((n, 0))
    for j, c in enumerate(cols):
        if c in computed:
            typed[computed[c], j] = np.nan

    def mirrored(i, j, v):
        """A typo changes one cell: the same value typed in another column a few rows away is the entry's other side (a
        storno's -18,400 debit and -18,400 credit, a 486,500 purchase and its payable), a real record twice over. Only a
        number of 3+ significant digits that column seldom writes (RARE), and odd there too (past its usual limit): a
        hotel's 26 adults beside a week number 26 two rows down, a share of 87.5 beside an ordinary 87.5, met by chance.
        Or the same number with the opposite sign anywhere in its own column (AH-382): a void beside its payment, both
        past the limits a column of mostly small amounts gives, a reversal and no slip; a flipped sign has no twin, and a column with no minus signs of its own (supply On Hand 264, -264 by chance) has no voids."""
        if len(say(abs(v)).replace(".", "").strip("0")) < 3:
            return False
        twins = np.isclose(typed[:, j], -v, rtol=1e-12, atol=0).sum()  # AH-382: a payment and its void, one column
        if 0 < twins <= max(RARE[0], RARE[1] * n) and not (v < 0 and rare_minus):
            return True
        near = np.delete(typed[max(0, i - SIBLINGS):i + SIBLINGS + 1], min(i, SIBLINGS), axis=0)
        hit = np.isclose(near, v, rtol=1e-12, atol=0).any(axis=0)
        return any(hit[k] and np.isclose(typed[:, k], v, rtol=1e-12, atol=0).sum() <= max(RARE[0], RARE[1] * n)
                   and limits.get(cols[k]) and _crossed(v, *limits[cols[k]][:2]) is not None for k in range(len(cols)) if k != j)

    opens = _opening(df, column_types, cols)
    carried_in = opens | df.index.isin(df.attrs.get("total_rows", ()))
    labels = {}

    def lookup(x, v):
        """AH-292: v is a code's own number: the rows holding it (2+) are every row of one label of a text column of 3+
        labels, and that label sits on no other row, and every label of 2+ rows carries one figure (a customer whose two rows differ makes
        the column no lookup). The same code always comes with the same figure (a currency's rate:
        JPY 190, twice in each of two rate columns, was Medium 3 times); a typo changes one cell, never every row of a label."""
        at = np.flatnonzero(x == v)
        for g in [c for c, t in column_types.items() if t == "text"][:64] if len(at) >= LOOKUP else ():
            if g not in labels:
                t = df[g].astype(str).str.strip()
                labels[g] = t.where(df[g].notna() & (t != "")).to_numpy(object)
            lab = labels[g]
            first = lab[at[0]]
            if not pd.isna(first) and (lab == first).sum() == len(at) and pd.Series(lab).nunique() >= 3:
                each = pd.DataFrame({"l": lab, "x": x}).dropna(subset=["l"]).groupby("l")["x"]
                if (each.nunique()[each.size() >= LOOKUP] <= 1).all():
                    return True
        return False

    r = {**_result(n), "noted": np.zeros(n, bool), "noted_reasons": [[] for _ in range(n)], "likely": [{} for _ in range(n)],
         "maybe": [{} for _ in range(n)],
         "alone_reasons": [[] for _ in range(n)], "top_reasons": [[] for _ in range(n)], "held_reasons": [[] for _ in range(n)]}
    for j, col in enumerate(cols):
        if not limits.get(col):
            continue
        b_lo, b_hi, w_lo, w_hi = limits[col]
        formula = computed.get(col, np.zeros(n, bool))
        x = np.where(formula, np.nan, df[col].to_numpy(dtype=float))  # a Total =SUM(lines) is no line: it hid a x10 slip it holds (AH-294)
        lines = np.where(carried_in, np.nan, x)
        filled = int(df[col].notna().sum())  # the column's size counts its formulas too: 12 of 30 are no short list
        sd, st = spread(x) or 1.0, None  # st: column_stats, built on the first breach only
        # a value repeated in >= 0.1% of rows (and 5+ times) is a tariff/category (JFK rate code 2, the 5.76 toll),
        # not a typo: noted, never weird. Except "missing" codes, which repeat too: 0, -1, 99, 999, 9999...
        vals, cnt = np.unique(x[~np.isnan(x)], return_counts=True)
        common = {v for v in vals[cnt >= max(5, 0.001 * len(x))] if not _sentinel(v)}
        sv, med = np.sort(x[~np.isnan(x)]), float(np.nanmedian(x)) if len(vals) else 0.0
        crowd = max(5, 0.0005 * len(sv))
        # likely_value's own test for a minus-sign slip; under a header whose quantity can go below zero (a temperature),
        # with 5+ negatives, a negative is one of its values, judged by its crowd like any other (AH-177, limits._limits)
        rare_minus = (sv >= 0).sum() >= 0.99 * (len(sv) - 1) and not (_signed(col, column_types) and (sv < 0).sum() >= 5)
        top = None if typos_only else _alone_top(sv)
        rules = held.get(col, ())
        ruled = lambda i: next((t for m, t in rules if m[i]), None)  # the rule this row's arithmetic holds to
        meant = _labelled_minus(df, column_types, x) if (x < 0).any() else np.zeros(n, bool)

        def in_tail(v):
            """Other values crowd the way back to the median (hours 1-99 around a usual 40, survey weights up to 8x
            the median): the column's own long tail, not a slip. A slip stands alone; copies of itself don't count.
            Halfway back is the nearer of the two midpoints: a low positive one on the ratio scale (Sq Ft 19 for 1915
            is 100x small - the 600 sq ft flats between don't make it normal). Counted as far again on the other side:
            the lowest of 24 honest Friday peaks (480 of 480-520, every other day 200) had none between it and halfway
            back, and 5-7 of them were Medium; a slip past the column's top has none beyond it either (AH-150)."""
            if v < 0 and rare_minus:  # On Hand -26 by stock of 0-21 (median 69): no column's tail crosses zero
                return False
            mid = np.sqrt(v * med) if 0 < v < med else (v + med) / 2
            a, b = sorted((mid, v * v / mid if 0 < v < med else 2 * v - mid))
            return np.searchsorted(sv, b, "right") - np.searchsorted(sv, a, "left") - cnt[np.searchsorted(vals, v)] >= crowd

        def company(v, lim):
            """Other values past lim within NEAR of v's distance from the median, its own copies left out (common holds
            those). Of the distance, never of v: 10% of a year 2084 is every year since 1876. Past the limit too: an age of
            -1 has 0, 1 and 2 near it, inside the limits, and no company. Different values: an age of 936 beside two of 1024
            is one more slip, not a crowd. Below the median of a positive column, on the ratio scale: room and board of 30
            beside 76.4 (median 10,000) are two slips."""
            d = NEAR * abs(v - med)
            a, b = (v / (med / v) ** NEAR, v * (med / v) ** NEAR) if 0 < v < med else (v - d, v + d)  # a low positive one on the ratio scale, as in_tail
            lo = np.searchsorted(sv, max(a, lim), "right") if v > lim else np.searchsorted(sv, a, "left")
            hi = np.searchsorted(sv, min(b, lim), "left") if v < lim else np.searchsorted(sv, b, "right")
            return len(np.unique(sv[lo:hi])) - 1

        for i, v in enumerate(x):
            if np.isnan(v) or meant[i] or opens[i] or col in amounts and v >= 0 or _crossed(v, b_lo, b_hi) is not None and lookup(x, v):
                continue
            weird, fix = _crossed(v, w_lo, w_hi), None
            if weird is not None and mirrored(i, j, v):  # a counter-entry: past its limit, but no slip
                weird = None
            said_before = len(r["reasons"][i]) + len(r["alone_reasons"][i]) + len(r["held_reasons"][i])
            # past the usual limit, alone, with an exact x10/x100 behind it: a typo, even under a skewed column's wide
            # weird limit (First Response 430 hrs for 4.3 by a median 4.9 - blind bench, 3 of 3 seeds only noted)
            if weird is None and v not in common and _crossed(v, b_lo, b_hi) is not None and not in_tail(v) and not mirrored(i, j, v):
                if (fix := likely_value(v, st := st or column_stats(lines), b_lo, b_hi)) is not None:
                    weird = _crossed(v, b_lo, b_hi)
            # the row adds up with this value in it (TotalComp = AnnualSalary + Bonus, Line Total = Qty x Unit Price): any
            # change to this one cell would break the row's own rule, so it is no slip to vote on and no typo to offer. The
            # chaos audit's real top earner (2026-10-30, AH-74) was Medium with "Bonus 400000 (likely 4000)", a card that
            # would have broken its sum; California's three fruit columns, real and adding up, were "likely /1000" (AH-21).
            # Worth a check, as a real record past a hard top is (AH-29), said with the limit it crossed (the usual one, where
            # only an x10 behind it made it count). Strength 0 shows only typos, and this is none
            if v not in common and weird is not None and not in_tail(v) and (rule := ruled(i)) is not None:
                if not typos_only:
                    r["held_reasons"][i].append(Why(f"{col} {say(v)} is {'above' if v > weird else 'below'} its usual limit of {weird:g}, "
                                                    f"but the row adds up ({rule}): worth a check", col))
            elif v not in common and (lim := weird) is not None and not in_tail(v) and not (
                    (fix := fix if fix is not None else likely_value(v, st := st or column_stats(lines), b_lo, b_hi)) is None
                    and not (v < 0 and rare_minus) and sd >= SCALED * abs(med) and company(v, weird) >= 2) and not (
                    filled < PROVE and not (v < 0 and rare_minus) and fix is None):
                # three payrolls near 55,000 past a limit of 30,000: the column's own amount. A list shorter than PROVE cannot
                # prove its spread: a 6-line expense list's Wages 4,100 by 1,200 rent was "weird limit 2500". Only a typo
                # reading (a lone value 4x past the rest) votes, so an honest 5x biggest line may too: John's choice (AH-294)
                st = st or column_stats(lines)
                negative = v < 0 and st["nonneg"] >= 0.95 * (st["n"] - 1)  # a minus sign in a column that has none
                if typos_only and fix is None and not negative:  # basics: an obvious typo or a stray minus sign
                    continue
                r["votes"][i] = True
                with np.errstate(over="ignore"):
                    r["magnitude"][i] = max(r["magnitude"][i], min(BIG, abs(v - lim) / sd))
                # a typo the numbers cannot tell from a real value is never "likely" (AH-21). A value too small (DC's real 4%
                # for 0.4; Sq Ft 19 for 1915, whose lost digits are not 00) is offered as a guess the user confirms. A tenth
                # in a column of small whole numbers is offered nothing: a real 20 floors among 1-5 is a rating 20 typed for
                # 2 to the numbers, and real counts offered a tenth is why the 1-5 scale rule was dropped (John, AH-16)
                small = fix is not None and fix != -v and abs(fix) < abs(v) and st["whole"] and \
                    st["mags"][-2 if st["mags"][-1] == abs(v) else -1] <= 10
                # ...and a column too short to prove its usual size gets a guess, never "likely": drug use by age, 17 age
                # groups, read the oldest's real median of 364 days as "likely 3.64" (blind round 37, AH-54)
                said = None if fix is None or small or unproven_slip(v, fix, st, col, df, i) else "maybe" if (fix != -v and abs(fix) > abs(v)) or (fix == -v and _signed(col, column_types)) \
                    or st["n"] < PROVE or (fix != -v and rival_step(v, fix, st)) else "likely"
                if said:
                    r[said][i][col] = fix
                r["reasons"][i].append(Why(f"{col} weird limit is {lim:g}; this is {say(v)}" + (f" ({said} {say(fix)})" if said else ""), col))
            elif (lim := _crossed(v, b_lo, b_hi)) is not None:
                r["noted"][i] = True
                r["noted_reasons"][i].append(Why(f"{col} baseline limit is {lim:g}; this is {say(v)}", col))
                # a stricter level lists it when few other values are past the same limit: the gains (a 10 on a 1-5 scale,
                # story points 50 by a usual 30) had 0-1, an honest tail of bulk orders 43-49 (AH-14 review). Counted,
                # not "near it": "with few values near it" was shown with 32 values between it and the median. Never on a
                # protected column (honest people aged 91-98 were listed for their age, AH-17) nor past a limit the user
                # saved. Listed, never a vote; its real limit, value and count: nothing invented
                if listing and col not in quiet and v not in common:
                    up = v > lim
                    others = int(len(sv) - np.searchsorted(sv, lim, "right") if up else np.searchsorted(sv, lim, "left")) - 1
                    # ...and at most FEW[0] others as far out as it: on 30,000 clean normal rows every value past the usual
                    # limit had under 0.25% of company (129 rows listed); only a column's own extremes stand that alone
                    level = int(len(sv) - np.searchsorted(sv, v, "left") if up else np.searchsorted(sv, v, "right")) - 1
                    if others <= max(FEW[0], FEW[1] * len(sv)) and level <= FEW[0]:
                        r["alone_reasons"][i].append(Why(f"{col} {say(v)} is {'above' if v > lim else 'below'} its usual limit of {lim:g}, and "
                                                         + ("no other value is too" if not others else f"{others} other value{'s are' if others > 1 else ' is'} too"), col))
            # AH-29, see _alone_top. Worth a check, never a vote: one real record above a column with a hard top looks the
            # same (a 45,000 wholesale order over orders up to 20,000, a CEO's 400,000 over a pay scale capped at 150,000,
            # a 450 product over prices to 200: each was Medium, "probably wrong", AH-29 review)
            if top is not None and v == top[0] and len(r["reasons"][i]) + len(r["alone_reasons"][i]) == said_before:
                r["top_reasons"][i].append(Why(f"{col} {say(v)} stands alone above the rest of the column, whose next highest is {say(top[1])}", col))
    # one slip changes one cell: 2+ cells of a row off by the same step (California's fruit, all "/1000", adding up
    # exactly) are a real row or another unit, so none of them is offered as a typo (the card already held them back;
    # the reason still said "likely", AH-21). The cells stay flagged
    for i in range(n):
        steps = {}
        for kind in ("likely", "maybe"):
            for col, fix in r[kind][i].items():
                v = float(df[col].iloc[i])
                if fix and v:  # likely_value never offers 0, nor a fix for 0
                    steps.setdefault("sign" if fix == -v else int(round(np.log10(abs(v / fix)))), []).append((kind, col, fix))
        # ...and every minus sign the row's reasons name counts, offered a flip or not: a child-spending row with 3 cells
        # below zero kept "likely" on the one big enough to be offered once the smaller two no longer were (AH-47)
        named = {m[1] for t in r["reasons"][i] if (m := re.match(r"(.+) weird limit is \S+; this is -", t))}
        # ...and a cell the row confirms (pipeline.in_step: a share of its other cells) is one more such cell: a row's raw,
        # inflation-adjusted and per-child spending all below zero kept "likely" on the third once the first two were
        # confirmed in step with each other (AH-208)
        named |= {t.cols[0] for t in r["held_reasons"][i] if float(df[t.cols[0]].iloc[i]) < 0}
        offered = {col for kind, col, _ in steps.get("sign", [])}
        steps.setdefault("sign", []).extend((None, col, None) for col in named - offered)
        for same in steps.values():
            for kind, col, fix in same if len(same) >= 2 else ():
                if kind is None:
                    continue
                del r[kind][i][col]
                r["reasons"][i] = [Why(s.replace(f" ({kind} {say(fix)})", ""), *s.cols) if s.startswith(f"{col} weird limit is") else s
                                   for s in r["reasons"][i]]
    return r


def _beat(x, p):
    """x[p] is one beat of a regular cycle: the same value recurs 3+ times, mostly at one spacing (a price that
    resets every 4 days). A one-off jump does not recur."""
    q = np.flatnonzero(np.isclose(x, x[p], rtol=1e-9, atol=0))
    g = np.diff(q)
    return len(q) >= 3 and (g == np.median(g)).mean() >= 0.5


# A jump moves a value further than twice the series' usual one-row step. On a smooth line the local median is the
# value itself, so the spread of the gaps is ~0 and every bend of the curve votes: the series check called 49-64% of
# real CO2 and jobs-report months unusual at level 5, each 17-30x past its line (AH-31 review). A spike or a level
# shift still moves further in one row than the series usually does: 1-20% planted jumps are found as before.
STEP = 2
# ...and 3 where the cycle is taken out, both for the one-row step and for the spread at the row's position: what is
# left carries the error of the cycle's own median and its year-to-year shape. At 2 steps the real CO2 series (vega)
# stood out on 17 more honest months; at 4, 21 of Council B's planted jumps that main finds went unconfirmed and were
# lost; at 3 every one is kept (AH-64 try 1 and 2 reviews)
CYCLE_STEP = 3
# A cycle is a period whose cycle (what a moving average of that length leaves) correlates this well with itself one
# period on: Seattle's hourly bike counts, small and noisy, reach 0.63 by the day and 0.65 by the week (0.8 found none,
# and 233 Medium+ hours stayed); noise or a trend is near 0
CYCLE_FIT = 0.6
CYCLES = (5, 7, 12, 24, 52, 168)  # business days of a week (AH-150), days of a week, months, hours of a day, weeks of a
# year, hours of a week: no other


def _centred_median(a, half=3):
    """Each value's local median over the same number of rows on each side: 3, or at the series' ends as many as there
    are. A one-sided window reads a trend as a jump: the first and last months of a smooth series were its strongest
    votes, 10-38x the line (AH-31 review). The very first and last values have no neighbour on one side, so the trend
    check leaves them to the difference checks and the column's limits."""
    m = pd.Series(a).rolling(2 * half + 1, center=True, min_periods=1).median().to_numpy(copy=True)
    n = len(a)
    for p in sorted({*range(min(half, n)), *range(max(0, n - half), n)}):
        w = a[p - min(p, n - 1 - p):p + min(p, n - 1 - p) + 1]
        m[p] = np.nanmedian(w) if (~np.isnan(w)).any() else np.nan
    return m


def far_off(d, least=pd.Timedelta(days=30)):
    """(far, lo, hi) for a column of dates: the dates more than the column's whole span away from it (a 2018 sheet with
    2084 in it). The span leaves at least one date past each end: in 48 months the 99% point reached 2084 itself
    (AH-31 review). Birthdates spread over decades widen the span themselves."""
    q = max(0.01, 1.5 / len(d))
    lo, hi = d.quantile([q, 1 - q])
    span = max(hi - lo, least)
    return (d < lo - span) | (d > hi + span), lo, hi


def series_gate(df, column_types, order_by=None):
    """Is the sheet one series in time? -> (the order column or None, its values, the rows in its order, the gaps between
    its steps, why not or None). The sequence check's own gate, so /profile says before a scan what it will do (AH-169)."""
    by = order_by or next((c for c, t in column_types.items() if t == "date"), None)
    if by is None:
        return None, None, None, None, "no order column"
    if len(df) < 30:
        return by, None, None, None, "fewer than 30 rows"
    # many rows per date = transactions (100k taxi trips: 94% of its votes were false alarms), not one series
    if df[by].nunique() < 0.5 * df[by].notna().sum():
        return by, None, None, None, f"not a time series (many rows share each {by})"
    order = df[by]
    idx = order.sort_values(kind="mergesort").index.to_numpy()
    if order.dtype.kind == "M" and order.notna().sum() >= 30:
        # a month typed 2084 is not part of the series (far_dates names it): sorted last, its ordinary value read as
        # a jump in the months before it (AH-31 review)
        far = far_off(order.dropna())[0].reindex(order.index, fill_value=False).to_numpy()
        idx, order = idx[~far[idx]], order.where(~far)
    # a series is evenly spaced (order 1..n, days, months 28-31): 70% of steps within 10% of the usual step.
    # Timestamped trips (unique seconds) pass the gate above but arrive at random gaps.
    gap = order.sort_values().diff().dropna()
    gap = gap.dt.total_seconds() if gap.dtype.kind == "m" else gap.astype(float)
    if (abs(gap - gap.median()) <= 0.1 * gap.median()).mean() < 0.7:
        return by, order, idx, gap, f"not a time series ({by} is not evenly spaced)"
    return by, order, idx, gap, None


def sequence_detector(df, column_types, order_by=None, k=K):
    """Rows sorted by order column. Vote on spikes vs rolling-median trend and on 1st/2nd/3rd differences."""
    n = len(df)
    by, order, idx, gap, why = series_gate(df, column_types, order_by)
    if why:
        return _result(n, why)
    r = _result(n)

    def hit(pos, mag, col, what):
        i = idx[pos]
        r["votes"][i] = True
        r["magnitude"][i] = max(r["magnitude"][i], mag)
        if (why := f"{col} {what} near {order.iloc[i]}") not in r["reasons"][i]:
            r["reasons"][i].append(Why(why, col))

    dated_at = np.flatnonzero(order.loc[idx].notna().to_numpy())
    when = order.loc[idx]
    when = ((when - when.min()).dt.total_seconds() if when.dtype.kind == "M" else when.astype(float)).to_numpy()

    def judge(s, keep, ends, bar=STEP):
        """main's checks on the series s -> [(row, magnitude, what)] for the rows keep allows; ends: also the first and
        last values."""
        found = []
        trend = s.to_numpy() - _centred_median(s.to_numpy())
        step = np.abs(s.diff().to_numpy())
        usual = np.nanmedian(step) if (~np.isnan(step)).any() else 0.0
        votes, mag = robust_vote(trend, k)
        for p in np.where(votes & keep)[0]:
            if abs(trend[p]) > bar * usual and not _beat(trend, p):
                found.append((p, mag[p], "is unusual relative to its local trend"))
        # the very first and last dated values: against the next 3 on their one side, past 4 usual steps (a straight
        # line puts the end 2 steps from that median, a bend a little more; a slip in row 1 of a series went unseen, AH-31
        # try 2 review). Rows with no date are no end of the series
        vals, dated = s.to_numpy(), np.flatnonzero(order.loc[idx].notna().to_numpy() & ~np.isnan(s.to_numpy()))
        if ends and len(dated) >= 8 and usual > 0:
            line = k * np.nanmedian(np.abs(trend - np.nanmedian(trend))) * 1.4826
            for p, side in ((dated[0], dated[1:4]), (dated[-1], dated[-4:-1])):
                off = vals[p] - np.median(vals[side])
                if abs(off) > (STEP + 2) * usual and abs(off) > line:
                    found.append((p, abs(off) / usual, "is unusual relative to its local trend"))
        d = s
        for _ in (1, 2, 3):
            d = d.diff()
            votes, mag = robust_vote(d.to_numpy(), k)
            for p in np.where(votes)[0]:
                if _beat(d.to_numpy(), p) or not np.nanmax(step[max(1, p - 2):p + 1], initial=0) > bar * usual:
                    continue  # the cycle's own reset, or a bend in a smooth line: no one-row move past its usual steps
                # blame biggest trend gap in last 4 rows, not the diff's own row
                w = trend[max(0, p - 3):p + 1]
                b = p if np.isnan(w).all() else max(0, p - 3) + int(np.nanargmax(np.abs(w)))
                if keep[b]:
                    found.append((b, mag[p], "jumped sharply"))  # 1st/2nd/3rd differences see the same jump: one reason
        return found

    for col in numbers(column_types):
        s = pd.Series(df[col].to_numpy(dtype=float)[idx])
        whole = s  # zeros and all: night hours' zeros are the daily cycle's own (Seattle's bikes, round 38)
        v = s.dropna()
        if len(v) and (v >= 0).mean() >= 0.95 and (v == 0).mean() >= 0.05:  # weekend / closed-day zeros are not spikes
            s = s.where(s != 0)
        # A daily or weekly cycle is no jump: hourly counts climb to the afternoon and fall at night every day, and each
        # day's steep hours were read as jumps against the local median (round 38, AH-64). A period P (CYCLES, no other:
        # the same sheet costs the same) is the series' when what is left after a P-row moving average correlates
        # CYCLE_FIT+ with itself P rows on: the first that does, read on every value, zeros too (Seattle's night hours
        # are the cycle's, masked they hid it), or a multiple of it that fits 0.01 better (a plain cycle's multiples fit
        # 0.003 better at most on Council B's probe; Seattle's week 0.023). A row with 3 full periods on each side is then
        # also judged without its part of the cycle: the median of what the moving average leaves at the same position
        # in those 7 periods (a trend cancels, a growing swing is followed, one slip cannot move it), with the checks' own
        # one-row step and centred median on what is left; see "The cycle only takes away" below
        inside, fits = np.zeros(len(s), dtype=bool), {}
        for per in CYCLES:
            if whole.notna().sum() < 8 * per or len(dated_at) < 8 * per:
                break
            rest = (whole - whole.rolling(per, center=True, min_periods=per).mean()).to_numpy()
            x, y = rest[:-per], rest[per:]
            ok = ~np.isnan(x) & ~np.isnan(y)
            if ok.sum() >= 3 * per and np.std(x[ok]) > 0 and np.std(y[ok]) > 0:  # a flat series has no cycle
                fits[per] = (np.corrcoef(x[ok], y[ok])[0, 1], rest)
        per = next((p for p in fits if fits[p][0] >= CYCLE_FIT), None)
        if per:  # a cycle inside a longer one: Seattle's weekday and weekend hours repeat by the week
            per = max((p for p in fits if p == per or p % per == 0 and fits[p][0] >= fits[per][0] + 0.01), key=lambda p: fits[p][0])
        if per:
            # ...and only with 3 whole periods on each side, each the same time away: Mauna Loa's missing months of
            # 1958-1964 put March 12 rows after a May, and 21 honest early months were called jumps (AH-64 try 1 review)
            # (a month's usual gap is its mean, 30.4 days, over the even steps: their median, 31, put 3 years 20 days off)
            rest, at, usual_gap = fits[per][1], np.arange(len(s)), gap[abs(gap - gap.median()) <= 0.1 * gap.median()].mean()
            # ...one period being its usual time (5 business days are 7 days: per x the usual 1-day step read all 120
            # rows of a 5-day week as broken, AH-150)
            span = np.nanmedian(when[per:] - when[:-per])
            inside = np.ones(len(s), dtype=bool)
            shifted = []
            for j in range(-3, 4):
                there = np.clip(at + j * per, 0, len(s) - 1)
                inside &= (at + j * per >= 0) & (at + j * per < len(s))
                inside &= np.abs(when[there] - when - j * span) <= 0.5 * usual_gap
                shifted.append(rest[there])
            shifted = np.stack(shifted)
            inside &= (~np.isnan(shifted)).sum(axis=0) >= 5  # a moving average has no value half a period from either end
            cycle = np.full(len(s), np.nan)
            cycle[inside] = np.nanmedian(shifted[:, inside], axis=0)
            # ...and a row stands out only where it is further from its position's median than the 7 at that position
            # usually stand from theirs, read near it (the median of that spread at the same position in the 7 nearest
            # periods): Mauna Loa's Septembers vary by 0.4 ppm year to year (AH-64 try 1 review), and Seattle's summer
            # evenings far more than its winter ones: one spread for the whole year confirmed 13 of 159 honest summer
            # evenings on a synthetic year, read near them 6 (AH-64 try 2 review)
            mad = np.full(len(s), np.nan)
            mad[inside] = np.nanmedian(np.abs(shifted[:, inside] - cycle[inside]), axis=0)
            spread_at = np.full(len(s), np.nan)
            near_mad = np.stack([np.where((at + j * per >= 0) & (at + j * per < len(s)), mad[np.clip(at + j * per, 0, len(s) - 1)], np.nan)
                                 for j in range(-3, 4)])
            seen = (~np.isnan(near_mad)).any(axis=0)
            spread_at[seen] = np.nanmedian(near_mad[:, seen], axis=0)
            far = inside & (np.abs(rest - cycle) > CYCLE_STEP * 1.4826 * spread_at)
        # The cycle only takes away: every row is judged exactly as before, and where a cycle is proven around a row,
        # those reasons stay only if the row also stands out without its cycle. Read off the cycle alone (try 1), an
        # in-range 35 on a swing of 60 was found that main misses, but Seattle's honest summer evenings (a year's swing
        # on top of the week's) were 184 new Lows (AH-64 try 2 review): a highlight is a claim about a cell, so the cycle
        # never makes one the series check did not
        confirmed = {p for p, _, _ in judge(pd.Series(np.where(inside, whole.to_numpy() - cycle, np.nan)), inside & far, False, CYCLE_STEP)} \
            if inside.any() else set()
        for p, mag, what in judge(s, np.ones(len(s), dtype=bool), True):
            if not inside[p] or p in confirmed:
                hit(p, mag, col, what)
    return r


def _scaled(df, cols):
    """Median-fill NaN, then (x - median) / spread per column."""
    out = {}
    for c in cols:
        x = df[c].to_numpy(dtype=float)
        med = np.nanmedian(x) if (~np.isnan(x)).any() else 0.0
        with np.errstate(over="ignore"):  # capped: _ecod refuses infinity (an engine error on a crafted sheet, 2026-10-16)
            out[c] = np.clip((np.where(np.isnan(x), med, x) - med) / (spread(x) or 1.0), -BIG, BIG)
    return pd.DataFrame(out)


def _ecod(x):
    """ECOD (Li et al. 2022), the same maths as pyod 3.6.6: per column, -log of the share of values at or past each one,
    on the tail the column's skew points to; summed over columns. pyod brought numba, llvmlite, matplotlib and
    scikit-learn into the exe for this alone (146 MB, minutes to download, 2026-10-19)."""
    if not np.isfinite(x).all():  # pyod refused these too: a blank or infinity here is an engine bug, never a score
        raise ValueError("ECOD needs finite numbers")
    n, t = len(x), np.ascontiguousarray(x.T)  # one row per column: each sort runs on contiguous memory
    order = np.argsort(t, axis=1)
    s = np.take_along_axis(t, order, 1)
    le, ge = np.empty_like(t), np.empty_like(t)  # how many values are <= / >= each value (ties count fully)
    for j in range(len(t)):
        le[j, order[j]] = np.searchsorted(s[j], s[j], "right")
        ge[j, order[j]] = n - np.searchsorted(s[j], s[j], "left")
    left, right = -np.log(le.T / n), -np.log(ge.T / n)
    with warnings.catch_warnings():  # scipy warns on a constant column; its NaN skew means both tails, like pyod
        warnings.simplefilter("ignore", RuntimeWarning)
        sk = np.sign(np.nan_to_num(skew(x, axis=0)))
    return np.maximum(np.maximum(left, right), left * -np.sign(sk - 1) + right * np.sign(sk + 1)).sum(axis=1)


def ecod_detector(df, column_types, k=K, limits=None):
    """ECOD outlier score on scaled numbers. The cell it names ("mainly") is the one most off its column's median in
    spreads, among the row's cells past their own usual limits where it has one (limits: {col: (b_lo, b_hi, ...)}): a
    sparse column's spread is tiny (rain's 0.24 mm), so a storm's honest 9.8 mm was "mainly Rainfall" on the hour a
    pressure was typed in kPa, and the rain cell was coloured Medium (AH-208, episode 6)."""
    n, cols = len(df), numbers(column_types)
    if why := ("fewer than 30 rows" if n < 30 else None if cols else "no numeric columns"):
        return _result(n, why)
    x = _scaled(df, cols)
    votes, mag = robust_vote(_ecod(x.to_numpy()), k)
    size = x.abs().to_numpy()
    with np.errstate(invalid="ignore"):
        past = np.column_stack([(df[c].to_numpy(dtype=float) < lim[0]) | (df[c].to_numpy(dtype=float) > lim[1])
                                if (lim := (limits or {}).get(c)) and lim[0] is not None and lim[1] is not None
                                else np.zeros(n, bool) for c in cols])
    worst = np.where(past.any(axis=1), np.where(past, size, -1).argmax(axis=1), size.argmax(axis=1))
    reasons = [[Why(f"Unusual combination of values, mainly {cols[w]}", cols[w])] if v else [] for v, w in zip(votes, worst)]
    return {**_result(n), "votes": votes, "magnitude": mag, "reasons": reasons}

