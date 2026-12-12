"""limits.csv: read analyst's, or suggest one. Baseline = median +/- 3 spread, weird = +/- 6."""
import math

import numpy as np
import pandas as pd

from anomaly_hunter.engine.detectors import _signed, _steady, spread
from anomaly_hunter.engine.load import numbers
from anomaly_hunter.engine.pipeline import summary_rows
from anomaly_hunter.powerbi import FORMULA_START, inert

FEW_AMOUNTS = 2  # amounts a mostly-zero column needs before it is judged on them rather than on its zeros
COLS = ["column", "baseline_low", "baseline_high", "weird_low", "weird_high"]


def _num(v):
    return None if pd.isna(v) or not str(v).strip() else float(v)


def read_limits(path, column_types):
    """-> ({col: (b_lo, b_hi, w_lo, w_hi)}, warnings). Blank cell = no limit."""
    t = pd.read_csv(path, dtype=str).reindex(columns=COLS)
    # a header written inert ("'=HYPERLINK...", suggest_limits) names its column as the data does
    t["column"] = t["column"].map(lambda c: c[1:] if isinstance(c, str) and c[:1] == "'" and c[1:].startswith(FORMULA_START) else c)
    ok = t["column"].isin(numbers(column_types))
    warnings = [f"limits.csv names column '{c}', " + ("an identifier, not a measurement" if column_types.get(c) == "id" else "not found in the data")
                + " - skipped" for c in t["column"][~ok]]
    return {r[0]: tuple(map(_num, r[1:])) for r in t[ok].itertuples(index=False)}, warnings


def _round(v, step, up):
    """Round outward to a whole number of steps, so rounding never narrows a limit."""
    return float(f"{(math.ceil if up else math.floor)(v / step) * step:.12g}") if step else v


MOST_EXP = 700.0


def suggest_limits_dict(df, number_columns, k=6, formulas=None):
    """{col: (b_lo, b_hi, w_lo, w_hi)}, rounded outward on the spread's scale (so limits never collapse to a point),
    totals rows left out, and a formula's cell where formulas are under half the column (a Total =SUM of the lines is
    no line, and its size stretched the limits past a x10 slip it held, AH-294). All-blank column skipped. k = how many spreads out "weird" starts (strength; 6 = default)."""
    keep = ~summary_rows(df)
    out = {}
    for c in number_columns:
        j = list(df.columns).index(c)
        calc = np.array([row[j] is not None for row in formulas]) if formulas else np.zeros(len(df), bool)
        x = df.loc[keep & ~(calc & (2 * calc.sum() < len(df))), c].dropna()
        try:
            if len(x):
                out[c] = _limits(x, k, _signed(c, df.columns), _steady(c, df.columns))
        except (ValueError, OverflowError):  # 1e-100 next to 1e99: no usual range exists - no limits, not a crash
            continue
    return out


def _end_of_run(x, limit, gap):
    """A weird limit that cuts through a run of honest values (bank Amount: a quarter of rows are deposits spread up
    to +3200, "weird" at 2700) -> the run's end: from the last value inside, step to each next one while it is within
    gap (one spread). A typo (x10, x100) sits far past the run, so it stays weird."""
    inside, past = x[x <= limit], np.sort(x[x > limit].to_numpy(dtype=float))
    end = inside.max() if len(inside) else limit
    for v in past:
        if v - end > gap:
            break
        end = v
    return max(limit, end)


def _log_shaped(pos, med, q10, q90):
    """Right-skewed, and more even on the log scale than as is (minutes, fares, response times). It was "upper spread
    over 2x the lower": a log-normal this wide reads 2.0 on average, so 22 of 60 random telecom sheets fell under it,
    got even-sided limits, and an honest heavy user (2,410 minutes by a median 408) was called wrong."""
    up, down = q90 - med, med - q10
    if up <= 1.3 * down:
        return False
    if down <= 0:
        return True
    l10, lmed, l90 = np.log(pos.quantile([0.1, 0.5, 0.9]))
    return lmed - l10 > 0 and abs(math.log((l90 - lmed) / (lmed - l10))) < abs(math.log(up / down))


def _limits(x, k, signed=False, steady=False):
    """One column's (b_lo, b_hi, w_lo, w_hi) - see suggest_limits_dict."""
    # A column of 0s and 1s is a yes/no flag: a rare 1 is a "yes", never a value past a limit. Bob Ross's MOON, 1 in 3
    # of 403 paintings, read "weird limit is 0.056; this is 1", 36 Medium+ rows on a clean table (round 37, AH-56).
    # Its limits are its two values, so a 2 or a 10 typed into it (a few, as a slip) is still weird
    flag = x.isin((0, 1))
    if len(x) >= 10 and x.eq(0).any() and x.eq(1).any() and (~flag).sum() <= max(2, 0.005 * len(x)):
        return (0.0, 1.0, 0.0, 1.0)
    med, sd = float(x.median()), spread(x)
    step = 10 ** math.floor(math.log10(sd)) if sd > 0 else None
    v = [_round(med + m * sd, step, m > 0) for m in (-3, 3, -k, k)]
    q10, q90 = x.quantile([0.1, 0.9])
    pos = x[x > 0]
    # long right tail (fares, tips), or mostly 0 (capital losses: 96% none, the rest $155-4,356 - judge the amounts)
    # ...down to 2 amounts: a column of 10 zeros and 2 honest amounts (an aging bucket) has a mean-abs spread of its own two
    # values over 12 rows, so each of them stood past 6 of it (31-60 = 800, weird at 700; AH-292)
    if (x >= 0).mean() >= 0.95 and (len(pos) >= 10 and _log_shaped(pos, med, q10, q90) or len(pos) >= FEW_AMOUNTS and (x == 0).mean() >= 0.5 and (len(pos) >= 10 or pos.max() <= 10 * pos.min())):
        lg = np.log(pos)  # highs on log scale, positives only: 42% zero tips would widen it 20x
        lmed, lsd = float(lg.median()), spread(lg)
        v[1], v[3] = (max(v[j], _round(float(np.exp(lmed + m * lsd)), step, True)) for j, m in ((1, 3), (3, k)))
    # counts/prices: a negative is weird, so lows stop at 0. Not under a header whose quantity can go below zero where the
    # column writes 5+ negatives: a weather table's 113 honest sub-zero temperatures (-1 to -39 F in 17,983) were each
    # Medium past a weird low of 0 (blind round 2, AH-177). A lone minus there still stands alone (a flipped Balance)
    if (x >= 0).mean() >= 0.95 and not (signed and (x < 0).sum() >= 5):
        v[0], v[2] = max(v[0], 0.0), max(v[2], 0.0)
        if (x == 0).mean() >= 0.05:  # zero is a regular value (weekends, no-sale days), not an error
            v[0] = v[2] = 0.0
    if len(x) >= 10 and (x > 0).all():  # all positive: >=15x below typical is weird too (sq ft 19 for 1915)
        logs = np.log10(x)
        low = 10 ** (logs.median() - max(6 * spread(logs), math.log10(15)))
        v[2] = max(v[2], _round(low, 10 ** math.floor(math.log10(low)), False))  # its own scale: 57 -> 50, not 0
        v[0] = max(v[0], v[2])  # baseline is never tighter than weird
    if (x >= 0).mean() < 0.95:  # signed columns only: in a positive one, 0 and "15x below typical" are hard bounds
        v[3] = max(v[3], _round(_end_of_run(x, v[3], sd), step, True))
        v[2] = min(v[2], _round(-_end_of_run(-x, -v[2], sd), step, False))
    if steady and (x >= 0).mean() >= 0.95 and (x < 0).sum() >= max(5, 0.02 * len(x)) and (nsd := spread(x[x < 0])) > 0:
        nmed, ng = float(x[x < 0].median()), np.log(-x[x < 0])
        lmed, lsd = float(ng.median()), spread(ng)
        v[0], v[2] = (min(v[j], _round(min(nmed - m * nsd, -math.exp(min(lmed + m * lsd, MOST_EXP))), step, False)) for j, m in ((0, 3), (2, k)))
    # A column of at most 5 whole values from 0 to 9 is a code (sex 0/1/2, an answer 1-3): a code it writes 5+ times is one
    # of its own, inside its limits. producer_male (1 x1081, 2 x84, 0 x7, 3 x1) had a weird low of 0.4, and its 7 honest
    # 0s were Medium: limits_detector excuses a value written 5+ times, but never a 0, a "missing" stand-in elsewhere
    # (blind round 1, AH-174). One written 4 times or fewer keeps its limits (the lone 3, a 0 typed into a 1-5 scale)
    codes = x.value_counts()
    if len(codes) <= 5 and x.between(0, 9).all() and (x == x.round()).all() and (codes >= 5).any():
        often = codes.index[codes >= 5].astype(float)
        v[0], v[2] = min(v[0], float(often.min())), min(v[2], float(often.min()))
        v[1], v[3] = max(v[1], float(often.max())), max(v[3], float(often.max()))
    if not all(math.isfinite(t) for t in v):  # an infinite limit can't even be sent to the pane as JSON
        raise ValueError("no usual range")
    return tuple(v)


def suggest_limits(df, number_columns, out_path):
    # the CLI tells the user to open this file: a header "=HYPERLINK(...)" is written as text, never live (AH-160)
    rows = [(inert(c), *b) for c, b in suggest_limits_dict(df, number_columns).items()]
    pd.DataFrame(rows, columns=COLS).to_csv(out_path, index=False)
