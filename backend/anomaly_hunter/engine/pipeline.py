"""Score a loaded DataFrame: 3 detector votes + hygiene facts -> severity, bucket, reason per row.
Shared by CLI and server."""
import collections
import datetime
import functools
import hashlib
import itertools
import os
import re

import numpy as np
import pandas as pd

from anomaly_hunter.engine import fairness
from anomaly_hunter.engine.depreciation import check as depreciation
from anomaly_hunter.engine.schedules import check as schedules, named_once, opening
from anomaly_hunter.engine.ledger import UNNAMED, WORDS, account_amounts, accounts, broad, is_report, labels, layout_rows, lists_accounts, reads_as_ledger, trial_balance_amounts
from anomaly_hunter.engine.detectors import SIBLINGS as ENTRY_ROWS, Why, _result, ecod_detector, far_off, limits_detector, OPENING_ROWS, opens_books, say, sequence_detector, unexplained
from anomaly_hunter.engine.load import EXCEL_ERROR, NO_VALUE_WORD, PLACEHOLDER, TEXT_FEW, _blank, _dates, _in_sequence, _orders, numbers
from anomaly_hunter.powerbi import FORMULA_START

def _reads_as_sum(rows, cell):
    """-> per column: the Totals row's cell is a sum of the rows above it. A cell that is one of those numbers (a register's
    closing balance, a VAT rate the Totals row repeats) or, over numbers that are all 0 or more, no bigger than the
    biggest (an average, a share) is no sum: a register's Totals row was a data row, its honest Balance "not adding up"
    (AH-292)."""
    with np.errstate(invalid="ignore"):
        return ~(np.isclose(rows, cell, rtol=1e-9, atol=1e-9).any(axis=0) | (np.fmin.reduce(rows, axis=0) >= 0) & (cell <= np.fmax.reduce(rows, axis=0)))


def summary_rows(df):
    """Rows that summarise the data instead of being data -> bool array: fully blank rows, rows labelled
    Total/Subtotal/Mean/... that are sparser than a normal row ("Total Wine" the vendor is a full row), and
    unlabelled rows whose numbers equal the sum of the rows above them."""
    if df.empty:  # headers only: nothing to summarise (np.median of nothing warns)
        return np.zeros(len(df), dtype=bool)
    cols = [c for c in df.columns if c != "source_file"]
    count = (~df[cols].apply(_blank)).sum(axis=1).to_numpy()
    nums = [c for c in cols if df[c].dtype.kind in "fi"]
    # no text filled in (a date may be: a month-end subtotal is dated) - on a sheet with no text, no date either
    labels = [c for c in cols if c not in nums and df[c].dtype.kind != "M"] or [c for c in cols if c not in nums]
    unlabelled = df[labels].apply(_blank).all(axis=1).to_numpy()
    rows_with = lambda key: df.index.isin(df.attrs.get(key, ()))  # set by load, before coercion
    sparse = count < np.median(count)  # a totals row leaves the label/date/text cells empty
    # "Total" + sparse; "Average"/"Mean" only if half empty ("Average" can be a rating in a normal row)
    mask = (count == 0) | (rows_with("total_rows") & sparse) | (rows_with("stat_rows") & (count <= np.median(count) / 2))
    x = df[nums].to_numpy(dtype=float)
    run = np.vstack([np.zeros(len(nums)), np.nancumsum(x, axis=0)])  # run[i] = sum of rows before i
    start = 0
    total = rows_with("total_rows")
    for i in np.flatnonzero(mask | sparse | total):  # only sparse rows can be unlabelled totals, a labelled one adds up whatever its width
        if mask[i]:
            start = i + 1
            continue
        above = run[i] - run[start]
        have = ~np.isnan(x[i]) & (above != 0)
        if total[i] and i - start >= 2:
            have &= _reads_as_sum(x[start:i], x[i])
        if i - start >= 2 and have.any() and (np.abs(x[i][have] - above[have]) <= (0.005 if sparse[i] and unlabelled[i] else 1e-9 if total[i] else -1) * np.abs(above[have])).all():
            mask[i], start = True, i + 1
    return mask


TAIL_ROWS = 2  # trailing rows a typed total may stop short of before the sum is its proof: 2 rows that add to the gap exactly


def _stops_short(col, rows, gap, grid, j):
    """A typed total that is `gap` under (or over, a negative gap) the sum of the rows above, where the last TAIL_ROWS+ typed rows of the column
    alone add up to the gap to the last digit (a total never stretched over the rows added under it, 3 of them): those
    rows' values, or [] where none or two counts do."""
    typed = [col[r] for r in np.flatnonzero(rows) if np.isfinite(col[r]) and not (grid and grid[r][j] is not None)]
    tail = np.cumsum(typed[::-1])
    hits = [k + 1 for k in range(TAIL_ROWS - 1, len(typed) - 1) if abs(tail[k] + gap) <= 1e-9 * (1 + abs(gap)) and typed[-k - 1:][0] != 0]
    return typed[-hits[0]:] if len(hits) == 1 else []


SUBTOTAL = re.compile(r"(?i)(?<![a-z])(?:sub-?totals?|totals?|net|gross)(?![a-z])")


def _after_subtotals(col, rows, named):
    """AH-415 fix round 2: a statement's column read down its rows (a mask): the sum of the rows after its last subtotal, a
    row that is the sum of the 2+ rows just above it, back to any row (Net sales = Sales + Sales returns, Gross profit = Net
    sales + Cost of goods sold), so that a Total operating expenses adds its expenses only. Sums to 4 decimals (one pass).
    AH-417: only a row whose label reads as a subtotal (`named`: Total, Subtotal, Net, Gross): a list of invoices 120, 80,
    200 has a row that is the sum of the two above it by chance, and its Total 1360 for 1760 went unsaid."""
    at = [r for r in np.flatnonzero(rows) if np.isfinite(col[r])]
    run, seen, last, start = 0.0, set(), None, 0
    for p, r in enumerate(at):
        if col[r] != 0 and named[r] and round(run - col[r], 4) in seen:
            start = p + 1
        if last is not None:
            seen.add(last)
        last, run = round(run, 4), run + col[r]
    return float(sum(col[r] for r in at[start:]))


def _one_of(names):
    """["the total", "Amount 12.3", "Amount 56.9"] -> "the total, Amount 12.3 or Amount 56.9"."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"


def typed_totals(df, column_types, skip, grid=None):
    """A Totals row's typed number that is not what the rows above it add up to (AH-292: a journal's 6680 over rows adding
    to 8680, a bank rec's 138 over -162, a "Total" with no date, which was skipped unread). Only the first labelled one
    (a later Total adds Subtotals as well); never a trial balance's Debit and Credit (`ledger.accounts` says it), a cell a formula wrote (`subtotals`), nor a cell
    that is no sum (`_reads_as_sum`); exact, float noise aside: no rounding allowance (John, 2026-12-04 and 2026-12-06). Neutral words, no fix: the total or one of the rows may be the slip. -> reasons per row.
    AH-429: a gap that two digits swapped in a typed line above would close names that line beside the total, as a question
    with no value: the total may be the slip as well, and the line may be pinned by its own row (Gross pay 630 = 35 x 18;
    AH-365's card wrote 603 there). A total that stops short of its last 2+ rows names them, again as a question with no
    value (AH-442): the full sum was no proof, since a line typed with a zero too many, two lines entered twice, "Less:"
    rows, another section under the total (Drawings under Total expenses, Tax and Shipping above a Subtotal) or a journal's
    Debit total that must equal its Credit total look the same."""
    out = [[] for _ in range(len(df))]
    said = sorted(df.attrs.get("total_rows", ()))
    cols = [c for c in numbers(column_types) if c not in trial_balance_amounts(df, column_types, skip)]
    if not said or not cols:
        return out
    i = df.index.get_loc(said[0])
    plain = df[[c for c in df.columns if c != "source_file"]].apply(_blank).all(axis=1).to_numpy()
    rows = ~skip[:i] & ~plain[:i]
    if not rows.any():
        return out
    a = df[cols].to_numpy(dtype=float)
    if (np.isfinite(a[i]) & ~np.isfinite(a[:i][rows]).any(axis=0)).any():  # a number under a column of nothing sums nothing: Total Wine's 5000 Credit is a vendor's row
        return out
    mine = np.isfinite(a[i]) & (np.sum(np.isfinite(a[:i][rows]), axis=0) >= 2) & _reads_as_sum(a[:i][rows], a[i])
    named = df[[c for c in df.columns if c not in cols and c != "source_file" and df[c].dtype.kind not in "fiM"]].apply(lambda v: v.astype(str).str.contains(SUBTOTAL)).any(axis=1).to_numpy()
    for k in np.flatnonzero(mine):
        if grid and grid[i][list(df.columns).index(cols[k])] is not None:
            continue
        above, t = np.nansum(a[:i][rows, k]), a[i, k]
        texted = [a[j, k] for j in np.flatnonzero(rows) if j in df.attrs.get("texted", {}).get(cols[k], ())]
        if abs(t - above) > 1e-9 * (1 + abs(above)) and abs(t - _after_subtotals(a[:i, k], rows, named)) > 1e-9 * (1 + abs(t)):
            if any(abs(abs(t - above) - abs(g)) <= 1e-9 * (1 + abs(t)) for g in ((*texted, sum(texted)) if texted else ())):  # counted above, skipped by Excel's SUM: the text row says it
                continue
            typed = [(cols[k], j, a[j, k], -1) for j in np.flatnonzero(rows) if not (grid and grid[j][list(df.columns).index(cols[k])] is not None)]
            found = _swap_closes(t - above, typed + [(cols[k], i, t, 1)])
            lines = list(dict.fromkeys(f"{c} {say(v)}" for c, j, v, w in found if j != i))
            left = _stops_short(a[:i, k], rows, t - above, grid, list(df.columns).index(cols[k]))
            named_left = [f"{cols[k]} {say(v)}" for v in left]
            tail = (_one_of(["the total", *lines]) + " may be the slip" + SWAPPED if lines
                    else f"the first rows alone add up to {say(t)}, so the total may leave out the last {len(left)} rows "
                         f"({', '.join(named_left[:-1])} and {named_left[-1]}), or a line may be the slip" if left
                    else "the total or one of those rows may be the slip")
            out[i].append(Why(f"{cols[k]} {say(t)} on the totals row, but the rows above add up to {say(above)} "
                              f"(a difference of {say(round(abs(t - above), 9))}): {tail}", cols[k]))
    return out


# AH-222: a cell read by its fixed row number (R5C, R6C4, R4C[1]) in the pane's R1C1 text: never on another sheet ('Cash
# Flow'!R5C), never an end of a range (R5C9:R910C9), never inside a relative reference (R[-1]C) or a name
FIXED = re.compile(r"(?<![\w\]!:.$'\"])R(\d+)C(?:\d+|\[-?\d+\])?(?![\w\[:(])")
PARAM_ROWS = 3  # other rows whose formulas read a row by its fixed number before that row is the table's parameters
JUMPS = (10, 100, 1000)  # a parameter read across: a value this many times both its neighbours, a decimal point or zeros
NEIGHBOURS = 2  # ...where the two neighbours agree within this factor


def parameter_rows(df, column_types, grid, start_row):
    """AH-222: a row PARAM_ROWS+ other rows' formulas read by its fixed row number is the table's parameters (a
    cash flow's S-curve weights read by =ROUND(RC2*R5C,0), a marks book's weights by =RC4*R6C4+..., a summary's From/To
    dates by ">="&R4C), never a record: each column's checks judged a weight among amounts (66 Medium cells on one cash
    flow, 7 and a trap on a marks book, 2 on a summary: complex bench). Data row i sits on sheet row start_row + 2 + i.
    -> (the parameter rows, reasons per row): read across instead, a number JUMPS times both the numbers beside it, which
    agree within NEIGHBOURS, is a slip of its decimal point or zeros (a weight 0.184 between 0.0172 and 0.0195)."""
    n = len(df)
    out, read = [[] for _ in range(n)], collections.defaultdict(set)
    if not grid or start_row is None:
        return np.zeros(n, bool), out
    for i, row in enumerate(grid):
        for f in row:
            for k in FIXED.findall(f or ""):
                if 0 <= (r := int(k) - start_row - 2) < n and r != i:
                    read[r].add(i)
    params = np.zeros(n, bool)
    params[[r for r, by in read.items() if len(by) >= PARAM_ROWS]] = True
    nums = [c for c in df.columns if column_types.get(c) == "number"]
    for r in np.flatnonzero(params):
        cells = [(c, float(df[c].iat[r])) for c in nums if pd.notna(df[c].iat[r])]
        for (a, x), (c, v), (b, y) in zip(cells, cells[1:], cells[2:]):
            lo, hi = sorted((x, y))
            if lo <= 0 or hi > NEIGHBOURS * lo or v <= 0:
                continue
            k = next((k for k in JUMPS for w in (v / k, v * k) if lo * (1 - 1e-9) <= w <= hi * (1 + 1e-9)), None)
            if k:
                out[r].append(Why(f"{c} {say(v)} is {k} times the values beside it in this row the table's formulas read "
                                  f"({a} {say(x)}, {b} {say(y)})", c))
    return params, out


DOC_HEAD = re.compile(r"invoice|\binv\b|\bbill\b|receipt|voucher|\bdoc\b|document|\bref\b", re.I)
DOC_OFF = 0.05  # a document number's repeats may be at most max(1, this share) of its rows: a slip, not how the column is
SWAPPED = " (a gap that divides by 9 is often two digits swapped)"
LEDGER_SIDES = (re.compile(r"(?i)(?<![a-z])(debits?|dr)(?![a-z])"), re.compile(r"(?i)(?<![a-z])(credits?|cr)(?![a-z])"))
WAYS = ((-1, re.compile(r"(?i)(fees?|charges?|tax(es)?|withdrawals?|payments?|debits?)")),
        (1, re.compile(r"(?i)(deposits?|credits?|dividends?|refunds?)")))
NO_SIDE = re.compile(r"(?i)(payments?|credits?|debits?)")


def _way(name):
    """AH-352: which way a column's header says it moves a balance, read only when the header is that one word (a second
    word can turn it round: Tax rebate, Fee waived, Deposit returned): -1 for Fee, Charge, Tax, Withdrawal, Payment or
    Debit, 1 for Deposit, Credit, Dividend or Refund, 0 for any other header. Interest is none: overdraft interest takes
    away what interest earned adds (John, 2026-12-07)."""
    return next((sign for sign, word in WAYS if word.fullmatch(str(name).strip())), 0)


def _facing(moves):
    """AH-352: 1 when the rule's worded columns show a balance of money held, moved the way their headers say (Deposits added,
    Withdrawals taken away), else 0: a card's balance owed adds its Charges, a Payment moves both kinds the same way, and a
    supplier's ledger owed adds its Credits, so none of those tells them apart."""
    signs = {sign * _way(c) for c, sign in moves if c is not None and _way(c) and not NO_SIDE.fullmatch(str(c).strip())}
    return 1 if signs == {1} else 0


def _closes(gap, value, way, tol):
    """AH-352: a one-off number closes a balance's gap in the way its header says (`way`), or either way when it is 0; its size
    counts, never its sign, since a bank export may type a fee as -15."""
    return min(abs(gap - sign * abs(value)) for sign in ((way,) if way else (1, -1))) <= tol


def document_numbers(df, column_types, skip):
    """AH-287: a code column (90% of its values with a digit, 90% with no space: an Invoice No, a Check No, never a name or
    an address) used once on almost every row, MANY+ rows, with at most max(1, DOC_OFF) of them repeating: each repeat
    is a different row with the same number, a double payment to check. Never a repeat of a whole row (`duplicates`'s),
    and a column used on purpose by many rows (a journal's Entry No) is far from unique. A whole-number column whose header
    says Invoice, Inv, Bill, Receipt, Voucher, Doc or Ref (`DOC_HEAD`) counts too, from REUSED rows, when the later row
    shares an amount with the first (one invoice split over lines, or its payment, differs in them)."""
    out = [[] for _ in range(len(df))]
    money = [c for c, t in column_types.items() if t == "number"]
    for c in [c for c, t in column_types.items() if t in ("text", "id") or t == "number" and DOC_HEAD.search(str(c))][:64]:
        gone = skip | _blank(df[c])
        if column_types[c] == "number":
            n = pd.to_numeric(df[c], errors="coerce")
            if not n[~gone].mod(1).eq(0).all():
                continue
            v = n.astype("Int64").astype(str).where(~gone & n.notna())
        else:
            v = df[c].astype(str).str.strip().where(~gone)
        v = v.where(~v.fillna("").str.fullmatch(NO_VALUE_WORD)).to_numpy(object)
        known = pd.Series(v).dropna()
        extra = len(known) - known.nunique()
        short = column_types[c] == "number"
        if len(known) < (REUSED if short else MANY) or not 0 < extra <= max(1, DOC_OFF * len(known)) \
                or known.str.contains(r"\d").mean() < 0.9 or known.str.contains(r"\s").mean() > 0.1:
            continue
        first, uses = {}, known.value_counts()
        for i, x in enumerate(v):
            if isinstance(x, str) and first.setdefault(x, i) != i:
                if short and not any(df[m].iat[i] == df[m].iat[first[x]] and pd.notna(df[m].iat[i]) for m in money if m != c):
                    continue
                said = f"is used twice: here and on row {first[x] + 2}" if uses[x] == 2 else f"is used {uses[x]} times, first on row {first[x] + 2}"
                out[i].append(Why(f"{c} {_shown(df[c].iat[i])} {said}", c))
    return out


TYPED_TOTAL = 0.05  # a typed Total this close to its column's sum (a dropped digit or a mistyped figure is within it) is a slip of the sum; farther off, the total is some other number and the limits judge it


def near_totals(df, column_types, skip, grid=None):
    """AH-307: a row labelled Total (not an exact one, those are summary rows) whose number is within TYPED_TOTAL of the sum of the
    rows above it since the last summary row, over 3+ rows -> the cell, naming that sum. A cell with a formula is judged
    by it (subtotals). A trial balance's Totals are judged by its own check."""
    out = [[] for _ in range(len(df))]
    totals = df.index.isin(df.attrs.get("total_rows", ())) & ~skip
    if not totals.any() or trial_balance_amounts(df, column_types, skip):
        return out
    cols = numbers(column_types)
    label = next((c for c in df.columns if c not in cols and df[c].dtype.kind not in "fiM" and c != "source_file"), None)
    start = 0
    for i in range(len(df)):
        if skip[i]:
            start = i + 1
        if not totals[i]:
            continue
        rows = [j for j in range(start, i) if not totals[j]]
        for c in cols:
            if grid and grid[i][df.columns.get_loc(c)]:
                continue
            typed, above = pd.to_numeric(df[c].iat[i], errors="coerce"), pd.to_numeric(df[c].iloc[rows], errors="coerce")
            real = above.sum()
            if above.notna().sum() >= 3 and pd.notna(typed) and real != 0 and 1e-9 * abs(real) < abs(typed - real) <= TYPED_TOTAL * abs(real):
                out[i].append(Why(f"{c} {df[label].iat[i] if label else 'Total'} {say(typed)} is not the sum of the rows above ({say(real)})", c))
        start = i + 1
    return out


def ledger_pair(column_types):
    """AH-306: (the Debit column, the Credit column) when the sheet has exactly one number column named for each side."""
    sides = [[c for c in numbers(column_types) if rx.search(str(c))] for rx in LEDGER_SIDES]
    return (sides[0][0], sides[1][0]) if all(len(s) == 1 for s in sides) else None


SIDE_OTHERS = 2


def side_minus(df, column_types, skip):
    """AH-400: in a sheet with a Debit and a Credit column the column says the side, so its amounts are written positive
    (70 real as-posted Debit/Credit sheets: 1,255 nonzero amounts, 0 negatives). The one negative amount of such a column
    whose other SIDE_OTHERS+ nonzero amounts are all positive is a minus sign typed: said, with the amount without it. A
    column of a few amounts was read as signed by that very minus (s04's Credit -6100, 36500, 600: limits down to -60000),
    so the limits never saw it. A column of 2+ negatives writes contra amounts that way, and is left alone.
    -> (reasons per row, {column: value} per row)."""
    out, fix = [[] for _ in range(len(df))], [{} for _ in range(len(df))]
    if not (pair := ledger_pair(column_types)):
        return out, fix
    lines = ~skip & ~df.index.isin(df.attrs.get("total_rows", ()))
    for c in pair:
        x = pd.to_numeric(df[c], errors="coerce").where(lines).to_numpy(dtype=float)
        neg = np.flatnonzero(x < 0)
        twin = pd.to_numeric(df[pair[c == pair[0]]], errors="coerce").to_numpy(dtype=float)
        if len(neg) == 1 and (x > 0).sum() >= SIDE_OTHERS and not np.isin(x[neg[0]], twin[max(0, neg[0] - ENTRY_ROWS):neg[0] + ENTRY_ROWS + 1]):
            i, v = neg[0], x[neg[0]]
            out[i].append(Why(f"{c} {say(v)} has a minus sign, but this {c} column writes every other amount as a positive number", c))
            fix[i][c] = -v
    return out, fix


SIDE_HOLD = 2  # other steps that move a balance it carries on before it speaks of a side column's minus sign
ENTRY_FIRST = 0.7  # ...and a journal's entries start where a column headed Entry is filled, on at most this share of rows


def minus_proof(df, column_types, skip, i, c, computed, errors=()):
    """AH-413: what the sheet's own equations say of side column c's minus sign on row i: "typed" where one holds with it
    as typed (nothing to say), "fix" where the running balance proves it (the card), None where none does (a question).
    AH-419: a sign is proven only from both sides, as `_swapped_balance` proves a swap: a balance column, never a formula
    (it repeats the slip, AH-224), that carries from its line before, above or below, in the sheet or in its group (a
    text column of 2 to GROUPS labels), plus or minus Debit - Credit, on SIDE_HOLD+ other steps that move it and 4 for
    each that breaks (CARRY_MOST), breaks on row i as typed and holds with the sign dropped, where the line before it in
    reading order has a typed balance (no blank balance between) that carries on from the line before it as typed (a
    balance typed 200 short above a right refund -100 got the card), the line after it has one too that carries on from
    row i's as typed (so both balances are right and the slip is row i's amount), and the minus is row i's only amount. One
    equation off by one amount that many cells could explain proves nothing (four reviews found a wrong sure card each
    time): an entry's debits = credits (a cash book's day that nets to 0 without a correct refund's minus), a trial
    balance's (a contra "Accum. Depr." Dr -2000 where Capital 23000 was typed for 19000), a balance over a line whose
    balance was left blank (a swapped sale in the same span closes the gap), a sheet's last line. A balance over such a
    span carries over every line since it was last typed, never over a line whose Debit or Credit is no number (`errors`:
    a #VALUE! or NA, AH-417). An entry read from an entry number (`_entry_ids`, or a column headed Entry filled on its first
    line only: 3+ of them, on at most ENTRY_FIRST of the rows, the first on row 1; a cheque Ref never) that holds with the
    minus as typed is a correction or a contra written that way, even where most entries are off; an entry dated on its first
    line and a trial balance that hold are `held`'s."""
    pair = ledger_pair(column_types)
    n, lines = len(df), ~np.asarray(skip) & ~df.index.isin(df.attrs.get("total_rows", ()))
    raw = {k: pd.to_numeric(df[k], errors="coerce").where(lines) for k in pair}
    x = {k: raw[k].fillna(0).to_numpy(dtype=float) for k in pair}
    gone = {k: {r for r, col, _ in errors if col == k} | set(df.attrs.get("no_value", {}).get(k, ((),))[0])
            | set(df.attrs.get("codes", {}).get(k, ((),))[0]) for k in pair}  # #VALUE!, NA, a -999 code: read as blank, never 0
    unknown = lines & np.any([(~_blank(df[k])).to_numpy() & raw[k].isna().to_numpy() | np.isin(np.arange(n), list(gone[k]))
                              for k in pair], axis=0)
    step = x[pair[0]] - x[pair[1]]
    dropped = step[i] - 2 * x[c][i] * (1 if c == pair[0] else -1)
    alone = not x[pair[c == pair[0]]][i]  # both sides filled: which one is the slip is unknown
    said = set()
    groups = [None] + [g for g, t in column_types.items() if t == "text" and 2 <= df[g][lines].nunique() <= GROUPS]
    for t in numbers(column_types):
        if t in pair or computed.get(t, np.zeros(n, bool)).any():
            continue
        bal = pd.to_numeric(df[t], errors="coerce").where(lines).to_numpy(dtype=float)
        tol = np.maximum(0.005, 1e-9 * np.abs(np.nan_to_num(bal)))
        for g in groups:
            lab = np.zeros(n, object) if g is None else df[g].astype(str).str.strip().to_numpy(object)
            for order in (range(n), range(n - 1, -1, -1)):
                before, moved, cover, one = np.full(n, -1), np.zeros(n), np.full(n, -1), np.zeros(n, bool)
                last, run = {}, collections.defaultdict(list)
                for k in (k for k in order if lines[k]):
                    run[lab[k]].append(k)
                    if np.isfinite(bal[k]):
                        span = run.pop(lab[k])
                        if lab[k] in last and not unknown[span].any():
                            before[k], moved[k], cover[span], one[k] = last[lab[k]], step[span].sum(), k, len(span) == 1
                        last[lab[k]] = k
                k = cover[i]
                if k < 0:
                    continue
                ok = before >= 0
                after = np.flatnonzero(before == i)  # the line after row i in reading order, where row i's balance is typed
                for sign in (1, -1):
                    gap = np.full(n, np.inf)
                    gap[ok] = np.abs(bal[ok] - bal[before[ok]] - sign * moved[ok])
                    others = ok & (moved != 0) & (np.arange(n) != k)
                    hold = others & (gap <= tol)
                    if hold.sum() < SIDE_HOLD or CARRY_MOST * (others & ~hold).sum() > hold.sum():
                        continue
                    if gap[k] <= tol[k]:
                        said.add("typed")
                    elif abs(bal[k] - bal[before[k]] - sign * (moved[k] - step[i] + dropped)) <= tol[k] \
                            and one[i] and one[before[i]] and gap[before[i]] <= tol[before[i]] \
                            and alone and len(after) and one[after[0]] and gap[after[0]] <= tol[after[0]]:
                        said.add("fix")
    entry = next(iter(_entry_ids(df, column_types, skip).values()), None)
    for g in [g for g in df.columns if g not in pair and ENTRY_HEAD.search(str(g))] if entry is None else ():  # numbered on its first line only
        starts = np.flatnonzero(~df[g].map(lambda v: pd.isna(v) or str(v).strip() in ("", "0")).to_numpy())
        if 3 <= len(starts) <= ENTRY_FIRST * n and starts[0] == 0:
            entry = np.cumsum(np.isin(np.arange(n), starts))
            break
    if entry is not None and entry[i] >= 0 and abs(step[entry == entry[i]].sum()) <= 0.005:
        said.add("typed")
    return "typed" if "typed" in said else "fix" if "fix" in said else None


ONE_SIDED = 4


def both_sides(df, column_types, skip):
    """AH-403: in a sheet with a Debit and a Credit column a line writes its amount on one side. The one line with an
    amount on both (a posted journal's Rent expense Dr 30,000 and Cr 5,000), where ONE_SIDED+ other lines hold one side
    only, is asked about: which side is right is unknown, so no card. A sheet that writes both on 2+ lines is left alone."""
    out = [[] for _ in range(len(df))]
    if not (pair := ledger_pair(column_types)):
        return out
    a, b = pair
    lines = ~skip & ~df.index.isin(df.attrs.get("total_rows", ()))
    x = {c: pd.to_numeric(df[c], errors="coerce").where(lines).fillna(0).to_numpy(dtype=float) for c in pair}
    on = (x[a] != 0) & (x[b] != 0)
    if on.sum() == 1 and ((x[a] != 0) ^ (x[b] != 0)).sum() >= ONE_SIDED:
        i = np.flatnonzero(on)[0]
        out[i].append(Why(f"{a} {say(x[a][i])} and {b} {say(x[b][i])} are both on this line, where every other line writes "
                          f"one side only: which side is right?", a, b))
    return out


SAME_LABEL = 1.5
LATE_OPENING = re.compile(r"\s*(?:opening|beginning|initial|brought forward|b/f)\b", re.I)


def slip_evidence(df, column_types, i, c):
    """AH-405: an accounting sheet's own proof that row i's lone breach in column c is a slip, not an account's own size
    (AH-396 asks about the size alone): its label's 2+ other rows hold one steady amount, the largest at most SAME_LABEL
    times the smallest, and this one is that far outside them by 10, 100 or 1000 (Office rent 12000 beside 1200 twice;
    AH-423: an honest yearly Rent 18000 among monthly 1500s is no such step); the other line of its
    entry, beside it on the same date with the other side only, is this amount over 10, 100 or 1000 (Rent expense 90000,
    Cash 900); or its words open the books after the first OPENING_ROWS rows, where no opening entry sits (a 5000 Opening
    deposit on row 5; AH-423: never a capital contribution, which an owner honestly makes mid-year)."""
    x = pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=float)
    v, others = x[i], np.arange(len(df)) != i
    texts = [t for t, k in column_types.items() if k == "text"]
    for t in texts:
        label = df[t].iat[i]
        if _blank(pd.Series([label])).iat[0]:
            continue
        same = x[others & (df[t] == label).to_numpy() & np.isfinite(x) & (x != 0)]
        lo, hi = (np.abs(same).min(), np.abs(same).max()) if len(same) >= 2 else (0, np.inf)
        if hi <= SAME_LABEL * lo and not lo / SAME_LABEL <= abs(v) <= hi * SAME_LABEL \
                and any(lo - 0.005 <= abs(v) * f <= hi + 0.005 for k in SLIP_SCALES for f in (k, 1 / k)):
            return True
    pair, dates = ledger_pair(column_types) or (), [d for d, k in column_types.items() if k == "date"]
    if c in pair and dates:
        side = pd.to_numeric(df[pair[c == pair[0]]], errors="coerce").to_numpy(dtype=float)
        for j in (i - 1, i + 1):
            if 0 <= j < len(df) and all(df[d].iat[j] == df[d].iat[i] for d in dates) and not (np.isfinite(x[j]) and x[j]) \
                    and np.isfinite(side[j]) and side[j] and any(abs(v / k - side[j]) <= 0.005 for k in SLIP_SCALES):
                return True
    return i >= OPENING_ROWS and any(LATE_OPENING.match(str(df[t].iat[i])) for t in texts)


def trial_balance(df, column_types, skip):
    """AH-287: a sheet with one Debit and one Credit number column (a header word, the first check to read one: Dr, Debits),
    no date column (a dated ledger or a bank statement never balances), amounts on both sides (a vendor list's Total Wine is
    no total) and a row labelled Total: the two columns' sums over the other rows must agree, to the half cent. Said on the last Total row holding an amount."""
    out = [[] for _ in range(len(df))]
    totals = df.index.isin(df.attrs.get("total_rows", ()))
    if not (pair := ledger_pair(column_types)) or "date" in column_types.values() or trial_balance_amounts(df, column_types, skip):
        return out
    a, b = pair
    x = {c: pd.to_numeric(df[c], errors="coerce") for c in (a, b)}
    rows = ~skip & ~totals
    d = round(x[a][rows].sum() - x[b][rows].sum(), 6)
    held = np.flatnonzero(totals & (x[a].notna() | x[b].notna()).to_numpy())
    if abs(d) >= 0.005 and len(held) and x[a][rows].notna().any() and x[b][rows].notna().any():
        out[held[-1]].append(Why(f"{a} adds up to {say(x[a][rows].sum())} and {b} to {say(x[b][rows].sum())} over the rows "
                                 f"above, {_gap(d)}", a, b))
    return out


_OWN = r"(?:(?:(?:stock|share)holder|owner)(?:['\u2019]?s['\u2019]?|['\u2019])? )?"
BALANCE_ROWS = {k: re.compile(rx, re.I) for k, rx in (
    ("assets", r"total assets"), ("liabilities", r"total liabilities"), ("equity", rf"total {_OWN}equity"),
    ("both", rf"total liabilities (?:and|&) {_OWN}equity"))}


def balance_sheet(df, column_types, skip):
    """AH-290: a sheet with one row each labelled Total Assets, Total Liabilities and Total Equity (the first text column's labels, read as typed;
    Stockholders', Shareholders', Owner's all count) holds Assets = Liabilities + Equity in
    every number column (a year each), to the half cent; a Total Liabilities and Equity row is what Assets is held against
    instead. Said on the Total Assets row, no fix: which side is wrong is unknown. Any needed row missing or twice: nothing."""
    out = [[] for _ in range(len(df))]
    label = next((df[c].astype(str).str.strip() for c, t in column_types.items() if t == "text"), None)
    if label is None:
        return out
    at = {k: np.flatnonzero(label.str.fullmatch(rx).to_numpy()) for k, rx in BALANCE_ROWS.items()}
    one = {k: len(v) == 1 for k, v in at.items()}
    if not one["assets"] or not (one["both"] or one["liabilities"] and one["equity"]):
        return out
    parts = at["both"] if one["both"] else [at["liabilities"][0], at["equity"][0]]
    a = at["assets"][0]
    for c in numbers(column_types):
        x = pd.to_numeric(df[c], errors="coerce")
        if x.iloc[[a, *parts]].isna().any():
            continue
        right = x.iloc[parts].sum()
        d = round(x.iat[a] - right, 6)
        if abs(d) >= 0.005:
            said = f"{label.iat[parts[0]]} is {say(right)}" if len(parts) == 1 else \
                f"{' + '.join(f'{label.iat[p]} {say(x.iat[p])}' for p in parts)} make {say(right)}"
            out[a].append(Why(f"{label.iat[a]} is {say(x.iat[a])} but {said}, {_gap(d)}", c))
    return out


def _gap(d):
    """A difference said as "off by N", and where it is a whole number of cents that divides by 9, that it often means two
    digits swapped (AH-287: 6,320 typed 3,620 is off by 2,700)."""
    cents = abs(d) * 100
    return f"off by {say(round(abs(d), 6))}" + (SWAPPED if abs(cents - round(cents)) < 1e-6 and round(cents) % 9 == 0 else "")


PASTED = 5  # copies of this many consecutive rows in a row: a range pasted again


def duplicates(df, errors_log, column_types, skip):
    """Row equal to an earlier row in every column but source_file. Text typed into a number or date column is compared as
    that text: loading had blanked it, so "R+33.2" and "D+6.3" rows looked equal (513 false duplicates, 2026-10-16).
    -> (reasons per row, notes per row): max(MANY, SHARE of the rows) repeats found in every fifth of the sheet are one
    note on the first (AH-48: a hotel table with no ID repeats 4,324 bookings); a few, or a block, are each a slip."""
    cols = [c for c in df.columns if c != "source_file"]
    cells, at = df[cols].astype(str).to_numpy(copy=True), {c: k for k, c in enumerate(cols)}
    for i, c, raw in errors_log:
        cells[i, at[c]] = f"text:{raw}"
    # a name not kept ("?", "*", Unknown) in a column whose labels mostly differ row to row (as many as half its cells) is no
    # proof of one record: a contest's unknown entrants with tied scores were 41 "Duplicate of row N" (AH-173)
    kind = {c: column_types.get(c, "text" if df[c].dtype == object else "") for c in cols}
    known = {}
    for c in cols:
        v, filled = df[c].astype(str).str.strip(), ~_blank(df[c])
        known[c] = filled & ~(v.str.fullmatch(NO_VALUE_WORD) | ~v.str.contains(r"\w"))
    # a row with its own id or name (a column 95% distinct over 20+ known values) is told apart by it, whatever "NA" sits
    # elsewhere: lunala copied exactly, its url_icon "NA" like 229 of 950 rows, was no duplicate (Pokemon, blind round 1,
    # AH-173 fix round 1). A measure never names a row: a score to the hundredth is 97% distinct, and two "?" entrants
    # tied on it were one record again (AH-173 fix round 2)
    ids = [c for c in cols if kind[c] in ("text", "id") and known[c].sum() >= MANY
            and df[c][known[c]].astype(str).str.strip().nunique() >= 0.95 * known[c].sum()]
    named = np.logical_or.reduce([known[c].to_numpy() for c in ids]) if ids else np.zeros(len(df), bool)
    for c in cols:
        if kind[c] not in ("text", "id"):
            continue
        v, filled = df[c].astype(str).str.strip(), ~_blank(df[c])
        unknown = filled & ~known[c]
        if unknown.any() and v[known[c]].nunique() >= 0.5 * filled.sum():
            for i in np.flatnonzero(unknown.to_numpy() & ~named):
                cells[i, at[c]] = f"unknown:{i}"
    # AH-198 fix round 2: in a tree a row is also where it hangs: a shared sub-assembly listed again under another product
    # is the layout, never a copy (1,700 cells of one costed bill were "Duplicate of row N"); the same row twice under one
    # parent still is
    for parent in itertools.islice(_tree(df, column_types, skip).values(), 1):
        cells = np.column_stack([cells, parent.astype(str)])
    seen, out = {}, []
    # a totals row is no record: its numbers left out, 150 subtotal rows reading only "Total" were "many repeats", and the
    # one note on a skipped row hid a real copy (blind round 2, AH-178)
    keys = [("total row", i) if skip[i] else tuple(row) for i, row in enumerate(cells)]
    # when most rows repeat, a repeat is the data: 4 agree/disagree answers from 1,529 voters gave 199 different rows,
    # and 1,330 were "Duplicate of row N" (real survey, 2026-10-16). A double entry repeats a row that is otherwise unique
    notes = [[] for _ in keys]
    kept = [k for k, s in zip(keys, skip, strict=True) if not s]
    if len(set(kept)) < 0.5 * len(kept):
        return [[] for _ in keys], notes
    first = [seen.setdefault(key, i) for i, key in enumerate(keys)]
    n, copies = len(keys), [i for i, j in enumerate(first) if j != i]
    # many repeats through the whole sheet, with nothing (an ID) to tell two real records apart, are how the data is:
    # two bookings of the same room type, dates and rate. A slip is rare, or a range pasted twice, all in one place
    # A range pasted again is copies of 5+ consecutive rows, one after another, wherever it lands: 5 ranges of 12 rows,
    # one in each fifth of the sheet, were one note (AH-48 review). The hotel table repeats real bookings in pairs and
    # threes (65 runs of 2, one of 3, one of 4 in round 36), never 5
    step = [0 < i and first[i] != i and first[i - 1] != i - 1 and first[i] == first[i - 1] + 1 for i in range(n)]
    pasted, k = set(), 0
    while k < n:
        e = k + 1
        while e < n and step[e]:
            e += 1
        if e - k >= PASTED and first[k] != k:
            pasted.update(range(k, e))
        k = e
    spread = [i for i in copies if i not in pasted]
    # a column no two different rows share (an Order ID, an invoice code) tells records apart: a row that repeats it is the
    # same record twice. 120 orders imported twice and sorted by date were one note saying "nothing like an ID" (AH-48 review)
    distinct = df.iloc[[i for i in range(n) if first[i] == i and not skip[i]]]
    def ident(c):
        t, v = (column_types or {}).get(c), distinct[c]
        whole = t == "id" or t == "text" or (t == "number" and pd.to_numeric(v, errors="coerce").dropna().mod(1).eq(0).all())
        return whole and len(v) >= MANY and v.notna().all() and v.is_unique
    if len(spread) >= max(MANY, SHARE * n) and len({i * 5 // n for i in spread}) == 5 and not any(map(ident, cols)):
        notes[spread[0]].append(Why(f"{len(spread)} of {n} rows repeat an earlier row exactly, all through the sheet: "
                                    f"the first is this one, a copy of row {first[spread[0]] + 2}", *cols))
        copies = set(copies) - set(spread)
    copies = set(copies)
    for i, j in enumerate(first):
        src = f" ({df['source_file'].iloc[j]})" if "source_file" in df else ""  # CLI path only
        out.append([Why(f"Duplicate of row {j + 2}{src}", *cols)] if i in copies else [])  # the whole row is the copy
    return out, notes


def _short(t):
    """Cell text quoted in a reason, at most 60 characters: a 32k-character cell keeps the reason readable."""
    t = str(t)
    return t if len(t) <= 60 else t[:57] + "..."


MISSING = re.compile(r"na|nan|none|missing", re.I)


def _shape(raw):
    """R+51.5 -> a+9.9, 16A -> 9a: the pattern of a code, not its value."""
    return re.sub(r"[^\W\d_]+", "a", re.sub(r"\d+", "9", str(raw).strip()))


def _serial(text):
    """A whole number Excel could hold as a date -> that date as Excel's 1900 date system reads it, else None. Serial 1 is
    1900-01-01, and Excel counts a 1900-02-29 that never was (Lotus 1-2-3's leap-year bug), so from 61 on a serial is
    a day past 1899-12-30; 2958465 is 9999-12-31, its last."""
    try:
        n = float(text) if len(text) <= 20 else 0.0  # never a long digit run through float()
    except ValueError:
        return None
    if not (n.is_integer() and 1 <= n <= 2958465):
        return None
    if n == 60:
        return "1900-02-29"
    # (datetime, not pandas: a pandas timestamp ends in 2262)
    return (datetime.date(1899, 12, 30 if n > 60 else 31) + datetime.timedelta(days=int(n))).isoformat()


TRAILING_MINUS = re.compile(r"[$€£]?((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)-")


def type_errors(df, errors_log, column_types):
    """Text in a number or date column. A text shape the column repeats 5+ times is its own code system (partisan lean
    "R+51.5", district "16A": 8,000 false rows on one real sheet, 2026-10-16), not a slip; placeholders and missing-value
    words (N/A, -, NA) never are. The cells stay in errors_log: they are text, for duplicates and blanks alike.
    -> (reasons, notes): a placeholder the column writes max(MANY, NO_VALUE_SHARE of the rows) times through 4 of the 5
    fifths of the sheet is its code for "no value", one note (AH-45: a survey's 1-5 rating of Italy's cuisine, "N/A" 67 times)."""
    n = len(df)
    out, notes = [[] for _ in range(n)], [[] for _ in range(n)]
    ph = collections.defaultdict(lambda: collections.defaultdict(list))  # column -> spelling -> rows
    other = collections.Counter()  # text that is no word for no value
    for i, col, raw in errors_log:
        if PLACEHOLDER.fullmatch(str(raw).strip()) and str(raw).strip().upper() != "ERROR":
            ph[col][str(raw).strip().upper()].append(i)
        else:
            other[col] += 1
    coded = set()
    for col, spelt in ph.items():
        # every spelling of no value counted together, the export's NA read as missing too: 47 "N/A", 26 "NA", 6 "-" and
        # 3 "None" each fell short of the bar and were each Medium; and where the column is already a fifth empty (any
        # spelling or blank), another spelling is one more of them, never a slip (blind round 2, AH-177)
        rows = sorted(i for r in spelt.values() for i in r)
        said = df.attrs.get("no_value", {}).get(col, ((),))[0]
        every = sorted(set(rows) | set(said))
        if len(every) >= max(MANY, NO_VALUE_SHARE * n) and _spread(every, n) or _blank(df[col]).sum() - other[col] >= EMPTY * n:
            coded |= {(i, col) for i in rows}
            words = sorted(spelt, key=lambda k: (-len(spelt[k]), min(spelt[k])))
            raws = [next(str(r).strip() for j, c, r in errors_log if j == spelt[k][0] and c == col) for k in words]
            notes[rows[0]].append(Why(f'{col} is {" or ".join(chr(34) + _short(r) + chr(34) for r in raws)} (no value) in {len(rows)} of {n} rows', col))
    code = lambda raw: not (EXCEL_ERROR.match(str(raw).strip()) or PLACEHOLDER.fullmatch(str(raw).strip())
                            or MISSING.fullmatch(str(raw).strip()))
    shapes = collections.Counter((col, _shape(raw)) for _, col, raw in errors_log if code(raw))
    for i, col, raw in errors_log:
        kind, text = "date" if column_types[col] == "date" else "number", str(raw).strip()
        if code(raw) and shapes[col, _shape(raw)] >= 5 or (i, col) in coded:
            continue
        raw = _short(raw)
        # a number in a column of dates is usually a date cell Excel shows as its serial (a column whose first row is text
        # reaches the pane as numbers): say which day it would be, a hint to check, never a fix (AH-76)
        if kind == "date" and (day := _serial(text)):
            out[i].append(Why(f"{col} {say(float(text))} is a number in a column of dates (an Excel date serial for {day}?)", col))
            continue
        if kind == "number" and (m := TRAILING_MINUS.fullmatch(text)):  # AH-252: "830-" is -830, written the accountant's way
            out[i].append(Why(f'{col} "{raw}" is typed as text, so Excel\'s SUM and AVERAGE skip it (the minus sign is after the '
                              f"number: {say(-float(m[1].replace(',', '')))})", col))
            continue
        out[i].append(Why(f"Excel error {raw} in {col}" if EXCEL_ERROR.match(text) else f'Placeholder "{raw}" in column {col}'
                          if PLACEHOLDER.fullmatch(text) else f'Text "{raw}" in {kind} column {col}', col))
    for col, cells in df.attrs.get("as_text", {}).items():  # AH-210: "48 " typed as text among numbers
        for i, raw in cells.items():
            out[df.index.get_loc(i)].append(Why(f'{col} "{_short(raw)}" is a number typed as text, a space beside it: '
                                                "Excel's SUM and averages leave it out", col))
    return out, notes


TEXT_SHARE = 0.5

PLAIN = str.maketrans("İıАВЕКМНОРСТХаеорсухіјѕΑΒΕΖΗΙΚΜΝΟΡΤΥΧο", "IiABEKMHOPCTXaeopcyxijsABEZHIKMNOPTYXo")
LOOKALIKE = re.compile("[" + "".join(map(chr, PLAIN)) + "]")
LOOK_SHARE = 0.01  # a lookalike in at most max(2, this share) of a column's cells is a slip; a column that writes them is how it is written
LOOK_SHAPE = 5  # other cells that write the code's shape when the column does not hold the plain code itself


def lookalikes(df, column_types, skip):
    """AH-252: a code typed with a letter that only looks like the plain one (a dotted capital İ for I, Cyrillic А, Е, О,
    Greek Ο): a lookup, a pivot and COUNTIF never match it and the eye cannot tell. Only where it is alone and every
    non-ASCII letter of the cell has a plain twin: İstanbul in a Turkish list, José, Москва and a column written all in
    Cyrillic are how they are written. The plain form must be a code the column holds (then the card offers it, a guess
    the user confirms) or have the shape of LOOK_SHAPE other cells with a digit (flag only). -> (reasons, {col: plain} per row)"""
    out, maybe = [[] for _ in range(len(df))], [{} for _ in range(len(df))]
    for col, t in column_types.items():
        if t != "text":
            continue
        s = df[col][~skip].dropna().astype(str).str.strip()
        hit = s.str.contains(LOOKALIKE)
        if not hit.any() or hit.sum() > max(2, LOOK_SHARE * len(s)):
            continue
        held, shapes = set(s[~hit]), collections.Counter(map(_shape, s[~hit]))
        for i in s.index[hit]:
            plain = s[i].translate(PLAIN)
            if not plain.isascii():
                continue
            exact = plain in held
            if exact or any(c.isdigit() for c in plain) and shapes[_shape(plain)] >= LOOK_SHAPE:
                swaps = ", ".join(dict.fromkeys(f"{c} for {c.translate(PLAIN)}" for c in s[i] if LOOKALIKE.fullmatch(c)))
                out[i].append(Why(f'{col} "{_short(s[i])}" has a lookalike letter ({swaps}), so it will not match '
                                  + (f'"{_short(plain)}"' if exact else "the column's other codes"), col))
                if exact:
                    maybe[i][col] = plain
    return out, maybe


def text_numbers(df, column_types, skip):
    """A number typed as text ("1234.50", "845.10 ", "$12.50") among cells the pane sent as numbers: Excel's SUM and
    AVERAGE skip it, the commonest "my total is too low" on the forums (AH-250). A column the pane sent as text all
    through, and a file (every cell text), is how it is written: only a minority of text cells is a slip each, or, in a
    sparse column, fewer than TEXT_FEW and no more than its real numbers (one "10000.00" beside one 167000, AH-401). A
    text column's few were weighed by the loader (`load.sparse_texted`). The cells AH-210 already named for their space
    are left to it."""
    out = [[] for _ in range(len(df))]
    sparse = df.attrs.get("sparse_texted", {})
    for col, cells in [*df.attrs.get("texted", {}).items(), *sparse.items()]:
        mine = {i: raw for i, raw in cells.items() if not skip[i] and i not in df.attrs["as_text"].get(col, ())}
        n = df[col].notna().sum()
        if mine and (col in sparse or len(cells) < TEXT_SHARE * n or len(cells) <= min(n - len(cells), TEXT_FEW - 1)):
            for i, raw in mine.items():
                out[i].append(Why(f'{col} "{_short(raw)}" is typed as text, so Excel\'s SUM and AVERAGE skip it', col))
    return out


def lost_zeros(df, column_types, skip):
    """A digit code shorter than the width its column writes ("2134" among ZIPs "02134", EmployeeID "123" among "000101"):
    its leading zeros were lost, usually by a cell formatted as a number (AH-75). Flag only, never a fix: padding is a
    guess about the source, and a card never writes into an ID column."""
    out = [[] for _ in range(len(df))]
    for col, width in df.attrs.get("padded", {}).items():
        v = df[col][~skip].astype(str).str.strip()
        # ...only as many as the column's codes write: a ZIP "02134" among ZIP+4s "021341234" (2 leading zeros at most)
        # cannot have lost 4, and 44 were flagged on one grants table (AH-173)
        full = v[v.str.fullmatch(r"\d+") & (v.str.len() == width)]
        zeros = (full.str.len() - full.str.lstrip("0").str.len()).max() or 2  # none kept a zero: up to 2 (AH-251)
        for i in v.index[v.str.fullmatch(r"\d+") & (v.str.len() < width) & (width - v.str.len() <= zeros)]:
            k = len(v[i])
            out[i].append(Why(f'{col} "{v[i]}" is {k} digit{"s" if k > 1 else ""} where the column writes {width}: '
                              f'did it lose its leading zero{"s" if width - k > 1 else ""}?', col))
    return out


def placeholders(df, column_types, skip):
    """ERROR / UNKNOWN / N/A / NULL / ? / - left in a text column, when that word is rare (< 8% of the column: more often
    it's a real category, like Status "Error"). Excel errors (#N/A) always: they are a broken formula, never a category.
    -> (reasons per row, notes per row): a word the column writes max(MANY, NO_VALUE_SHARE of it) times through 4 of the 5
    fifths of the sheet is its own code for "no value", one note on its first row (AH-45): water points' "Unknown" 797 times and "NULL" 436 times, a survey's "N/A"
    173 times were each a Medium row in blind round 36, like R's NA (AH-27). A rarer one is still each a slip."""
    out, notes = [[] for _ in range(len(df))], [[] for _ in range(len(df))]
    for col, t in column_types.items():
        if t != "text":
            continue
        v = df[col].astype(str).str.strip()
        err = v.str.match(EXCEL_ERROR)
        ph, key = v.str.fullmatch(PLACEHOLDER) & ~skip, v.str.upper()
        filled = (~_blank(df[col]) & ~skip).sum()
        times = key.map(key[ph].value_counts()).fillna(0)
        rare = times <= max(1, 0.08 * filled)
        # ...never ERROR: a log's Level ERROR on 3% of rows is a real category, not "no value" (AH-45 review), so it keeps
        # the rare-word flag it always had
        code = ph & rare & (key != "ERROR")
        # every spelling of no value counted together ("N/A", "NA", "-", "None": each short of the bar, each Medium), and
        # where the column is already a fifth empty (any spelling or blank) another spelling is one more, never a slip (AH-177)
        said = (code | v.str.fullmatch(NO_VALUE_WORD)) & ~_blank(df[col]) & ~skip
        at = np.flatnonzero(said.to_numpy())
        # ...found in 4 of the 5 fifths of the sheet, like blanks (AH-28, AH-142): a block of 50 "?" in a census's first 150 rows is a
        # paste or an export that went wrong, still each a slip (test_wild_census)
        # ...or sparse among real values where it is: a contest sorted newest first wrote "?" for its oldest years'
        # unknown entrants, 1 in 18 of the rows it spanned, 164 Medium rows (AH-173)
        many = len(at) >= max(MANY, NO_VALUE_SHARE * filled) and (_spread(at, len(df)) or not _block(at))
        code &= many or (said | _blank(df[col]) & ~skip).sum() >= EMPTY * (~skip).sum()
        if code.any():
            words = [v[code & (key == k)].mode().iloc[0] for k in key[code].value_counts().index]
            notes[df.index[code][0]].append(Why(f'{col} is {" or ".join(chr(34) + w + chr(34) for w in words)} (no value) in {int(code.sum())} of {(~skip).sum()} rows', col))
        hit = (err & ~skip) | (ph & rare & ~code)
        if hit.any():
            for i in df.index[hit]:
                out[i].append(Why(f"Excel error {v[i]} in {col}" if err[i] else f'Placeholder "{v[i]}" in column {col}', col))
    return out, notes


MANY = 20  # blanks in one column: from here, spread through the sheet, they are how the data is (AH-28)
SHARE = 0.01  # ...and at least 1% of its rows: 20 values gone from a 20,000-row column are still each a slip (AH-28 review)
# a blank or a placeholder from 0.5%: 1% made a ZIP's 280 unknowns in 28,156 rows (0.99%) and a coo_name's 459 "Unknown"
# in 50,000 each a Medium row (AH-142); 20 in 20,000 (0.1%) are still each a slip
NO_VALUE_SHARE = 0.005
OPTIONAL = 2
FREE = 0.5
EITHER = 2  # fills of a number column, all on rows another number column leaves blank: the two are one-or-the-other (AH-292)
EMPTY = 0.2  # a column a fifth empty already: another word for no value in it is one more of them (AH-177)


def _spread(pos, n):
    """Found in 4 of the 5 fifths of the sheet: rodents' tag, blank for 2,064 animals never tagged from row 6,772 on, had
    none in the first fifth and was 2,064 Medium rows (AH-142). A block (a paste, an export that stopped) sits in one or two:
    a fifth counts only with 2% of the cells, so 300 deleted in a row beside 3 strays elsewhere stay each a slip (AH-142
    review: a fifth of one cell counted, and 093's names, fifths 2/2/89/33/0, were one note)."""
    c = np.bincount(np.asarray(pos, dtype=int) * 5 // n, minlength=5)
    return (c >= 0.02 * len(pos)).sum() >= 4


BLOCK = 1 / 8  # a block fills at least 1 in 8 of the rows it spans: a paste or an export gone wrong fills 1 in 4 or more


def _block(pos):
    """Positions that fill the stretch they sit in (BLOCK of its rows), 2% at each end left out as strays (AH-173)."""
    k = int(0.02 * len(pos))
    core = np.sort(np.asarray(pos))[k:len(pos) - k]
    return len(core) >= BLOCK * (core[-1] - core[0] + 1)


def _sorted_end(s, blank, skip):
    """The blanks at the very end of a table sorted by this column (Marvel's APPEARANCES, most first): Excel's sort puts
    blank cells last, both ways (AH-46). -> their positions, or none when the column's values are in no order."""
    live = np.flatnonzero(~np.asarray(skip))
    tail = len(live) - next((k + 1 for k in range(len(live) - 1, -1, -1) if not blank[live[k]]), 0)
    v = s.iloc[live[:len(live) - tail]][~blank[live[:len(live) - tail]]].dropna()
    # a few blanks stay each a slip: 3 deleted invoice numbers at the end of a list in number order are no sort's doing
    if tail < MANY or len(v) < 20 or v.nunique() < 5:  # a constant or two-label column is in order by itself
        return live[:0]
    v = v.astype(str).str.casefold() if v.dtype.kind not in "biufmM" else v  # A-Z as Excel sorts, any capitals
    # in order but for a slip or two: round 36's x10 plant (528 typed 5280) stood against the order once in 15,280 rows
    # ...counted against the column's changes of value: Manager grouped by a sorted Region (Dave, Alice, Eve, Bob, Carol)
    # changes 4 times, 2 of them against any order, and is in no order at all
    step = np.sign(np.diff(v.rank(method="min").to_numpy()))
    step = step[step != 0]
    against = min((step > 0).sum(), (step < 0).sum())
    return live[len(live) - tail:] if against <= max(2, 0.001 * len(v)) and against <= 0.05 * len(step) else live[:0]


# a header that asks: "Do you ever gamble?", "How worried are you about the Big One?" - never "Paid?" or "Shipped?", an
# orders sheet's yes/no columns, which are one or two words
ASKING = re.compile(r"(?i)^\s*(?:q\d+[.:)]?\s*)?(?:how|what|which|who|whom|whose|when|where|why|do|does|did|are|is|was|were|"
                    r"would|could|should|have|has|had|will|can|please|to what|in general|if you)\b")


def _asks(col):
    """A header that is a question: 3+ words ending in "?", or 4+ words opening as one."""
    return len(w := str(col).split()) >= 3 and str(col).strip().endswith("?") or len(w) >= 4 and bool(ASKING.match(str(col)))


def _survey(cols):
    """A sheet is a survey when 3+ of its headers, and half of them, are questions: its answers may be left unanswered,
    a blank is no slip (AH-56). Half, not a quarter: an orders sheet with 3 of its 8 headers worded as questions ("Is this
    a repeat customer?") passed a quarter, and its deleted Revenue cells were read as skipped answers (AH-56 review)."""
    asked = [c for c in cols if _asks(c)]
    return len(asked) >= 3 and len(asked) >= 0.5 * len(cols)


POINTS = 0.99  # a column whose filled cells name this share of values another column holds points at that column's rows
DEPTH = 64  # levels of a tree, at most: a bill of materials or an org chart is a dozen deep


def _tree(df, column_types, skip):
    """AH-198 fix round 2: an indented list (a bill of materials, a chart of accounts, an org chart printed as a tree) is
    written depth first: each row's pointer names a row on the path above it (its parent, or an ancestor's sibling's
    parent). A shared sub-assembly is listed again under every product that uses it, so the part numbers repeat and no
    one row is named, and 1,700 cells of one costed bill were "Duplicate of row N". Read by walking the rows with the path
    so far: a pointer found on it is a child of that row; POINTS of a column's 20+ filled pointers (5+ different values,
    never a copy of its id column on 90% of rows) must be found. A country of asylum among countries of origin is found on
    no path. -> {pointer column: parent row per row, -1 for a root or none}. The first 64 text or id columns."""
    cols = [c for c, t in column_types.items() if t in ("text", "id")][:64]
    said = {c: df[c].astype(str).str.strip().where(~skip & ~_blank(df[c])).to_numpy(object) for c in cols}
    out, values = {}, {c: set(v[~pd.isna(v)]) for c, v in said.items()}
    for p in cols:
        has = ~pd.isna(said[p])
        if has.sum() < MANY or len(values[p]) < 5:
            continue
        for k in cols:  # a pointer's values are its id column's: anything else is never walked
            if k == p or pd.Series(said[p][has]).isin(values[k]).mean() < POINTS or (said[p][has] == said[k][has]).mean() > 0.1:
                continue
            parent, path, missed = np.full(len(df), -1), [], 0
            for i in range(len(df)):
                if skip[i] or pd.isna(said[k][i]):
                    continue
                if pd.isna(said[p][i]):
                    path = [i]
                    continue
                at = next((d for d in range(len(path) - 1, -1, -1) if said[k][path[d]] == said[p][i]), None)
                if at is None:
                    missed += 1
                    if missed > (1 - POINTS) * has.sum():
                        break
                    continue
                parent[i], path = path[at], path[:at + 1] + [i]
                if len(path) > DEPTH:  # a chain (each row the next one's parent) is no tree, and would walk forever
                    break
            else:
                out[p] = parent
                break
    return out


def _pointers(df, column_types, skip, blank):
    """Columns that point at rows of their own table: a Parent Part whose every value is a Part Number above or below it,
    a Manager that is an Employee ID. Its blank is a root (a top-level assembly, the boss), never a value left out: a
    bill of materials' 4 top assemblies were each "Blank cell in column Parent Part" (AH-198). 5+ different values, nearly
    all of them (POINTS) a value another text or id column writes once, so each names one row: a country of asylum is
    also a country of origin, but of many rows, and its blank is a value left out. And that column's own value on nearly
    every row (90%) another one: a column that copies its neighbour is no pointer. The first 64 text or id columns, in
    sheet order: a crafted wide sheet stays fast. -> the columns among `blank` (those with a blank to judge) that point."""
    said = {c: df[c][~skip & ~_blank(df[c])].astype(str).str.strip()
            for c in [c for c, t in column_types.items() if t in ("text", "id")][:64]}
    held = {c: set((n := v.value_counts()).index[n == 1]) for c, v in said.items()}  # each names one row
    out = {c for c in _tree(df, column_types, skip) if c in blank}
    for c in (c for c in said if c in blank and c not in out):
        counts = said[c].value_counts()
        if len(counts) >= 5 and any(k != c and counts[counts.index.isin(held[k])].sum() >= POINTS * len(said[c]) and
                                    (said[c] != df[k][said[c].index].astype(str).str.strip()).mean() >= 0.9 for k in said):
            out.add(c)
    return out


ALMOST = 0.02  # a group of 20+ rows blank on all but this share of them (or one row) is still blank by layout


def _all_blank(per, size):
    """-> per group: a column's blanks are the group's layout. All its rows, 5 or more; or all but max(1, ALMOST) of
    20 or more: one cell filled where it should not be is that cell's mistake, never 50 blanks'. A bank reconciliation's
    outstanding cheques have no bank date or amount, 50 of 51 (the 51st cleared, a planted slip), and its 100 valid
    blank cells were each Medium (AH-208, adversarial episode 5)."""
    return (per == size) & (size >= 5) | (per >= size - np.maximum(1, ALMOST * size)) & (size >= 20)


FILLS = 0.95  # a group that fills a column on this share of its rows, beside groups that leave it empty
LABEL_SLIP = 2  # columns a row fills where its label leaves them empty, from which the label is the row's one slip


def group_gaps(df, column_types, skip, computed):
    """AH-208 fix round 2: one cell filled where its group leaves the column empty (blank, or 0 for a number), the
    mirror of _all_blank: a close date on one of 61 open claims, a deductible on one of 120 health claims, state tax on
    one of 47 periods in a state with none (episodes 6-8, 7 of their misses; a cleared date on an outstanding cheque in
    episode 5). Only where a text column of 2-50 labels decides the column: every label of 20+ rows leaves it empty on
    all but max(1, ALMOST) of them or fills it on FILLS of them, and one label fills it. A bonus paid on 12% of every
    department's rows, rain on 2% of every station's hours: no label decides those, so nothing is said. Never a
    protected label (a person's cell is never judged by their sex or race), nor a formula's cell (its inputs are).
    -> (reasons, explained: per row, the blank cells a label's slip explains)."""
    out, explained = [[] for _ in range(len(df))], [set() for _ in range(len(df))]
    prot = set(fairness.protected(column_types))
    cols, labels, blank = list(column_types)[:200], {}, {}
    for c in cols:  # each text read once, as a label and as a cell (twice took 3 s on 100,000 rows x 16 labels)
        if column_types[c] != "number":
            s = df[c].astype(str).str.strip()
            blank[c] = (df[c].isna() | (s == "")).to_numpy(bool)
            if column_types[c] == "text" and c not in prot and len(labels) < 16:
                lab = s.where(~skip & ~blank[c])
                if 2 <= lab.nunique() <= 50:
                    labels[c] = pd.factorize(lab)[0]
    if not labels:
        return out, explained
    # every column at once, a label at a time: one pass a column took 8 s on 100,000 rows
    num = lambda c: np.nan_to_num(df[c].to_numpy(dtype=float)) == 0  # a number column: blank (NaN) or 0
    empty = np.column_stack([num(c) if column_types[c] == "number" else blank[c] for c in cols])
    live = np.column_stack([~np.asarray(skip, bool) & ~computed.get(c, np.zeros(len(df), bool)) for c in cols])
    filled_in = live & ~empty
    found = collections.defaultdict(list)  # (row, label column) -> the reasons of the cells it fills where its label leaves them empty
    # AH-211: ...and the columns it leaves empty where its label fills them, each with the labels that leave it empty
    unfilled, fillers = collections.defaultdict(list), {}
    for g, code in labels.items():
        on = code >= 0
        at = (code[on][:, None] * len(cols) + np.arange(len(cols))).ravel()  # (label, column) of each cell, counted at once
        count = lambda m, at=at, on=on, g=len(np.unique(code[on])): np.bincount(at, weights=m[on].ravel(), minlength=g * len(cols)).reshape(g, -1).astype(int)
        sizes, fills = count(live), count(filled_in)
        for j, col in enumerate(cols):
            if col == g:
                continue
            size, filled, x, typ = sizes[:, j], fills[:, j], df[col], column_types[col]
            big = size >= 20
            empty_g = big & (filled <= np.maximum(1, ALMOST * size))
            full_g = big & (filled >= FILLS * size)
            if not full_g.any() or not empty_g.any() or (big & ~empty_g & ~full_g).any():
                continue
            fillers[g, col] = set(np.flatnonzero(full_g))
            for i in np.flatnonzero(live[:, j] & empty[:, j] & np.isin(code, np.flatnonzero(full_g))):
                unfilled[i, g].append((col, set(np.flatnonzero(empty_g))))
            if not (empty_g & (filled > 0)).any():
                continue
            for i in np.flatnonzero(live[:, j] & ~empty[:, j] & np.isin(code, np.flatnonzero(empty_g & (filled > 0)))):
                k = code[i]
                said = "blank" if typ != "number" else "blank or 0"
                found[i, g].append(Why(f"{col} {_shown(x.iat[i])} is filled where {g} {_short(df[g].iat[i])} leaves it {said} "
                                       f"on {int(size[k] - filled[k])} of {int(size[k])} rows", col))
    # AH-210: one slip changes one cell: a row that fills two or more columns its label leaves empty is the label's slip
    # (a house listed as Land, with its bathrooms, living area and year built), named alone: its filled cells were each
    # coloured wrong (2 tuning episodes)
    for (i, g), said in found.items():
        filled = [r.cols[0] for r in said]
        if len(said) >= LABEL_SLIP:
            said = [Why(f"{g} {_short(df[g].iat[i])} does not fit this row, which fills {', '.join(filled[:-1])} and "
                        f"{filled[-1]}, where {g} {_short(df[g].iat[i])} leaves them empty", g)]
        # AH-211: a row that fills a column its label leaves empty and leaves empty one its label fills, both as one other
        # label has them, is that label's row: a salaried employee typed Hourly, with a salary and no hourly rate, had
        # Annual Salary coloured (valid) and the Pay Type slip missed (adversarial episode 17)
        elif gone := [c for c, empties in unfilled.get((i, g), ()) if set.intersection(empties, *(fillers[g, f] for f in filled))]:
            said = [Why(f"{g} {_short(df[g].iat[i])} does not fit this row, which fills {', '.join(filled)} and leaves "
                        f"{', '.join(gone)} blank, where {g} {_short(df[g].iat[i])}'s other rows do the opposite", g)]
            explained[i].update(gone)
        out[i] += said
    return out, explained


FIRST_ROWS = 0.8  # share of an entity column's first rows (a vehicle's, a meter's) a column leaves blank, 5 or more


def _firsts(df, column_types, skip):
    """The first row of each value of the first 64 text or id columns (a crafted wide sheet stays fast), one mask each."""
    out = []
    for c in [c for c, t in column_types.items() if t in ("text", "id")][:64]:
        v = df[c].astype(str).str.strip().where(~skip & ~_blank(df[c]))
        out.append((v.notna() & ~v.duplicated()).to_numpy())
    return out


def _first_rows(firsts, b):
    """AH-210: a column blank on each entity's first row (a vehicle's first fill has no distance since its previous one, a
    meter's first read no previous read): the first row of each value of a text or id column (`_firsts`), when FIRST_ROWS
    of those first rows (and 5 or more) are blank and they hold FIRST_ROWS of the column's blanks: 30 incomes deleted at
    the top of a sheet hold every city's first row, and are still each a slip. -> those rows, or none. A blank on any
    later row is still each a slip."""
    for first in firsts:
        if (b & first).sum() >= max(5, FIRST_ROWS * first.sum(), FIRST_ROWS * b.sum()):
            return b & first
    return np.zeros(len(b), bool)


STAGE = 0.2  # share of a label's rows left blank (5+) where the rest fill a column: a stage the label allows
OPEN = 0.98  # rows (of DATE_ROWS+) on which a date column is on or after another before its blanks can be ends not reached


def _unpaid(df, col, cols, column_types, skip, b):
    """AH-370: an open invoice leaves Paid blank. A blank number cell is that row's nothing yet when two other number
    columns A and D satisfy D = A - col on every row that fills all three, and D = A on the blank row (Due equals Amount:
    nothing was paid). A blank on a row whose D is not A, or has no D, is still a slip. -> those blank rows."""
    num = {c: pd.to_numeric(df[c], errors="coerce").to_numpy(float) for c in cols if column_types[c] == "number"}
    if col not in num:
        return np.zeros(len(b), bool)
    x, live = num.pop(col), ~np.asarray(skip, bool)
    for a, av in list(num.items())[:64]:
        for d, dv in num.items():
            both = live & ~np.isnan(x) & ~np.isnan(av) & ~np.isnan(dv)
            if a != d and both.any() and np.allclose(dv[both], av[both] - x[both], atol=0.005, rtol=0):
                return b & live & np.isclose(av, dv, atol=0.005, rtol=0)
    return np.zeros(len(b), bool)


def _open_end(df, col, cols, column_types, skip, b, when):
    """AH-210: an end date not reached yet (an item still out, a case still open): a date column on or after another on
    OPEN of the rows that fill both, blank on 5+ rows that fill the other, half of those among its latest quarter: what
    started most recently has most often not ended. 22 of a library's 25 blank return dates were its last 41 loans.
    -> (those rows, the start column), or None. A blank on a row of no such order, or spread evenly, is still a slip.
    when: each date column read once, shared by every call."""
    if column_types.get(col) != "date":
        return None
    read = lambda c: when[c] if c in when else when.setdefault(c, pd.to_datetime(df[c], errors="coerce", utc=True).where(~skip))
    end = read(col)
    for a in [c for c in cols if c != col and column_types[c] == "date"][:DATE_COLS]:
        start = read(a)
        both = start.notna() & end.notna()
        at = b & start.notna().to_numpy()
        if both.sum() < DATE_ROWS or (end[both] >= start[both]).mean() < OPEN or at.sum() < 5:
            continue
        if start[at].median() > start[both].quantile(0.75):
            return at, a
    return None


def _stage(df, col, pos, groups, labels, prot, n, notes):
    """AH-210: a stage one label allows (an open ticket not yet given an agent): a label of 20+ rows holding STAGE of its
    rows (5 or more) among blanks that would each be a slip, where all but 1% of the other rows fill the column. Its blanks
    are one note on the first; a blank under any other label is still each a slip (a closed ticket with no agent). Never
    by a protected label. -> the positions still each a slip."""
    b = np.zeros(len(df), bool)
    b[pos] = True
    for g, (code, size, _) in groups.items():
        if g == col or g in prot:
            continue
        now = np.bincount(code[code >= 0], weights=b[code >= 0], minlength=len(size)).astype(int)
        for k in np.flatnonzero((size >= 20) & (now >= np.maximum(5, STAGE * size)) & (b.sum() - now <= 0.01 * (n - size))):
            at = np.flatnonzero(b & (code == k))
            lab = _short(labels[g].iat[at[0]])
            notes[df.index[at[0]]].append(Why(f"{col} is blank on {len(at)} of the {size[k]} rows of {g} {lab}, where the other "
                                              f"rows fill it: a blank {lab} allows", col))
            b[at] = False
    return np.flatnonzero(b)


def blanks(df, column_types, skip, errors_log, threshold=0.80, computed=None, agreeing=None):
    """Blank cell in a column that is >= 80% filled (summary rows not counted): a required field left empty. Mostly-empty
    columns (notes, optional extras) are left alone. Was 95%: a credit sheet's Income, 92% filled, hid 39 blanks.
    -> (blank reasons per row, notes per row): 20+ blanks found in 4 of the 5 fifths of the sheet are one note on the first.
    AH-386: how full a column is counts its blanks before the first rows of a label are set aside (a column empty on every
    row was "otherwise filled" on the second Cash line), a column with no header of its own is the table's layout, and so
    is the empty side of a Debit/Credit pair on a row whose entry balances (`agreeing`, `_agreeing`): a deleted amount would
    have unbalanced it."""
    out, prot = [[] for _ in range(len(df))], fairness.protected(column_types)
    notes = [[] for _ in range(len(df))]
    wrong = {}  # text/errors already named as such are not blanks
    for i, c, _ in errors_log:
        wrong.setdefault(c, []).append(i)
    # a blank its whole category group shares is the sheet's layout (a long-format sheet fills "value" for some metrics,
    # "pct" for others: 17,852 false rows on one real sheet, 2026-10-16); a blank inside an otherwise filled group is a slip
    labels = {}
    for g, t in column_types.items():
        lab = df[g].astype(str).str.strip().where(~skip & ~_blank(df[g])) if t == "text" else None
        # 200 labels of 5+ rows on average, never an ID's or a note's: outer space objects' Code is blank for the 13 of 110
        # entities with no ISO code, and the old cap of 50 made all 142 Medium (AH-142)
        many = lab is not None and (lab.nunique() <= 50 or lab.nunique() <= 200 and lab.count() >= 5 * lab.nunique())
        if many and len(labels) < 64:  # 64: a crafted 1,000-column sheet stays fast
            labels[g] = lab
    cols = list(column_types)
    if not cols:
        return out, notes
    # a negative code the column writes for "no value" (-1, -9999) is held as a blank: one note for the column, never a
    # blank cell to fill (AH-62)
    codes = df.attrs.get("codes", {})
    for c, (rows, code) in codes.items():
        first = min(rows)
        notes[first].append(Why(f"{c} {say(code)} is written {len(rows)} times: the column's code for no value", c))
    # AH-210: a formula's own blank (=IF(B2="","",...)) is its inputs' to judge, never a value left out
    computed = computed or {}
    blank = np.column_stack([(_blank(df[c]) & ~skip & ~df.index.isin(wrong.get(c, [])) & ~df.index.isin(list(codes.get(c, ((),))[0])))
                             .to_numpy(bool) & ~computed.get(c, np.zeros(len(df), bool)) for c in cols])
    opening = opens_books(df, column_types)
    for j, c in enumerate(cols):
        if column_types[c] == "date":
            blank[:, j] &= ~opening
    n = max(1, (~skip).sum())
    # a bank register's Payment and Deposit: each row fills one, never both, so each leaves the other blank by layout
    # (3 deposits in 25 rows were 3 Medium "otherwise filled" on honest rows, AH-292). A number column filled in EITHER+
    # rows, all of them rows another leaves blank, explains that column's blanks there; a row blank in both stays a blank
    amounts = [j for j, c in enumerate(cols) if column_types[c] == "number"][:64]
    layout = np.zeros_like(blank)  # ...still counted as blank when a column is judged mostly filled or not: Deposit stays sparse
    if len(amounts) >= 2 and blank.any():
        filled = np.column_stack([~_blank(df[cols[j]]).to_numpy(bool) & ~skip for j in amounts]).astype(int)
        shared = filled.T @ filled
        for a, j in enumerate(amounts):
            for b in range(len(amounts)):
                if a != b and filled[:, b].sum() >= EITHER and shared[a, b] == 0:
                    layout[:, j] |= blank[:, j] & filled[:, b].astype(bool)
                    blank[:, j] &= ~filled[:, b].astype(bool)
    if agreeing is not None and (pair := ledger_pair(column_types)):
        for c in pair:
            blank[agreeing, cols.index(c)] = False
    bare = blank | layout
    firsts, when = None, {}  # read once, and only for a sheet with a blank: each column reading them made a wide scan 3x slower
    for j, col in enumerate(cols):  # AH-210: blanks the sheet's own course explains, before any is read as a slip
        if not blank[:, j].any():
            continue
        firsts = _firsts(df, column_types, skip) if firsts is None else firsts
        blank[:, j] &= ~_first_rows(firsts, blank[:, j])
        blank[:, j] &= ~_unpaid(df, col, cols, column_types, skip, blank[:, j])
        if (ended := _open_end(df, col, cols, column_types, skip, blank[:, j], when)) is not None:
            at, a = ended
            notes[df.index[np.flatnonzero(at)[0]]].append(Why(
                f"{col} is blank in {at.sum()} of {n} rows, half of them or more among the latest by {a}: an end not reached "
                "yet (an item still out, a case still open)", col))
            blank[:, j] &= ~at
    for run, rows in _grids(cols, column_types, blank):  # AH-222: a grid's blanks are how it is filled in, one note
        k = int(blank[np.ix_(rows, run)].sum())
        notes[df.index[rows[blank[np.ix_(rows, run)].any(axis=1)][0]]].append(Why(
            f"{cols[run[0]]} to {cols[run[-1]]} are blank in {k} of their {n * len(run)} cells, spread through the sheet: "
            "how this grid is filled in", *[cols[j] for j in run]))
        blank[np.ix_(rows, run)] = False
        bare[np.ix_(rows, run)] &= layout[np.ix_(rows, run)]
    # blanks per label per column, counted for every column at once: grouping each label column against each column
    # took 168 s on a crafted 64 x 1,500-column sheet (AH-16 build, 2026-10-22)
    groups = {}
    for g, lab in labels.items():
        code = pd.factorize(lab)[0]
        keep = np.flatnonzero(code >= 0)
        order = keep[np.argsort(code[keep], kind="stable")]
        if not len(order):
            continue
        starts = np.flatnonzero(np.r_[True, np.diff(code[order]) != 0])
        size = np.diff(np.r_[starts, len(order)])
        groups[g] = (code, size, np.add.reduceat((blank | layout)[order].astype(np.int32), starts, axis=0))
    def _stopped(slip):  # -> (the rows with a slip in most of the usually filled columns: unfinished records, those columns)
        full = np.flatnonzero(1 - (blank | layout).sum(axis=0) / n >= threshold)
        gone = slip[:, full].sum(axis=1)
        return (gone >= 3) & (gone >= 0.5 * len(full)) & (len(full) >= 4), full

    roots = _pointers(df, column_types, skip, {c for j, c in enumerate(cols) if blank[:, j].any()})  # AH-198
    survey, pend = _survey(cols), []  # pend: (column, its blanks each a slip, the sentence for one) - said after the loop
    events = []  # in column order: ("note", row, why), ("pend", column, rows, sentence), ("part", column, rows, said so, word)
    for j, col in enumerate(cols):
        b = blank[:, j].copy()
        if col in roots or UNNAMED.fullmatch(str(col).strip().lower()):  # a pointer's blank is a root of the table's tree
            continue
        if b.any() and 1 - bare[:, j].sum() / n >= threshold:
            for g, (code, size, per) in groups.items():
                # a group all blank before the groups above took theirs; the rest counted again on what is left
                if g == col or not _all_blank(per[:, j], size).any() or not (b & (code >= 0)).any():
                    continue
                now = np.bincount(code[code >= 0], weights=b[code >= 0], minlength=len(size))
                b &= ~np.isin(code, np.flatnonzero(_all_blank(now, size)))
            # an unknown age on 177 of 891 Titanic passengers, a film with no cast listed: one Medium per row was 1,401 rows
            # on two real tables (blind round 23). Many blanks in every fifth of the sheet are the data; a few, or a block
            # (a paste or an export that stopped), are still each a slip
            # Where the export writes "NA" for no value, those cells and the truly empty ones are judged apart: R never
            # leaves a cell empty, so an empty one among 638 bye-week NAs is a deleted value (blind round 23's NFL plant).
            # An "NA" the column writes 5+ times is its convention, like a code it repeats (type_errors), even in a block:
            # the Tour de France's first 8 years have no times, on purpose; a one-off is still a blank
            said, word = df.attrs.get("no_value", {}).get(col, (frozenset(), ""))
            coded = df.index.isin(list(said))
            end = _sorted_end(df[col], b & ~coded, skip)
            if len(end):
                events.append(("note", df.index[end[0]], Why(f"{col} is blank in {len(end)} of {n} rows, all at the end of the table, which is sorted by {col}", col)))
                b[end] = False
            for said_so in (True, False):
                events.append(("part", j, np.flatnonzero(b & (coded if said_so else ~coded)), said_so, word))
        elif b.any():
            # a long-format sheet fills Value for some indicators and Pct for others, so Value is 2/3 filled, under the bar,
            # and a blank in a GDP row went unseen (AH-17 stress hunt, 9 of 9 missed). A group that fills the column
            # (95%+, 20+ rows) next to one that leaves it empty (20% or less, 20+ rows) is the layout; a blank in the filled group
            # is a slip. Never judged by a protected group: a person's blank is not measured against their sex or race
            for g, (code, size, per) in groups.items():
                if g == col or g in prot or not 2 <= len(size) <= 20:
                    continue
                fill = 1 - per[:, j] / size
                full = np.flatnonzero((fill >= 0.95) & (size >= 20))
                # ...and the empty group is layout only with 20+ rows of its own: a real planets table's distance (96% filled
                # for one method) had only 1 of 5 Pulsar rows empty-ish, and 23 real gaps were called a slip (blind round 22)
                empty = (fill <= 0.2) & (size >= 20)
                # ...and only when the groups explain the column's blanks: in a long-format sheet nearly every blank is in
                # a group that never fills it. DC's HAIR is blank for an eye colour or two and for many others besides:
                # "otherwise filled for EYE Brown Eyes" was 43 honest unknowns on a wide sheet (round 37, AH-56)
                if len(full) and empty.any() and per[empty, j].sum() >= 0.8 * b.sum():
                    pos = np.flatnonzero(b & np.isin(code, full))
                    if len(pos) >= max(MANY, NO_VALUE_SHARE * len(b)) and _spread(pos, len(b)):  # many and spread: the data
                        events.append(("note", df.index[pos[0]], Why(f"{col} is blank in {len(pos)} of {n} rows where {g} would fill it, spread through the sheet", col)))
                    else:
                        events.append(("pend", j, pos, lambda i, col=col, g=g: f"Blank cell in column {col}, which is otherwise filled for {g} {_short(labels[g][i])}"))
                    break
    # In a survey, the respondents who stopped are taken out before a column's blanks are read as spread through the
    # sheet: 60 dropouts passed the bar in each question they left, so every such column was one note, and the one
    # respondent who skipped a question had no row or cell of their own (round 38, AH-64). Who stopped is judged as if
    # every blank were each a slip; on a data table nothing is taken out (20 deleted values stay each a slip, AH-28)
    drop = np.zeros(len(df), dtype=bool)
    if survey:
        slip = np.zeros_like(blank)
        for e in events:
            if e[0] == "pend" or e[0] == "part" and not (e[3] and len(e[2]) >= 5):
                slip[e[2], e[1]] = True
        drop = _stopped(slip)[0]
    for e in events:
        if e[0] == "note":
            notes[e[1]].append(e[2])
            continue
        if e[0] == "pend":
            pend.append(e[1:])
            continue
        _, j, pos, said_so, word = e
        col, live = cols[j], pos if said_so else pos[~drop[pos]]
        if len(pos) >= 5 if said_so else len(live) >= max(MANY, NO_VALUE_SHARE * len(blank)) and _spread(live, len(blank)):
            notes[df.index[live[0]]].append(Why(f'{col} is "{word}" (no value) in {len(pos)} of {n} rows' if said_so
                                                else f"{col} is blank in {len(live)} of {n} rows, spread through the sheet", col))
            pos = pos[drop[pos]]  # ...and those who stopped still count toward their unfinished record, below
        if len(pos) and not said_so:
            pos = _stage(df, col, pos, groups, labels, prot, n, notes)
        if len(pos):
            pend.append((j, pos, lambda i, col=col: f"Blank cell in column {col}, which is otherwise filled"))
    # A row with a blank in most of the columns that are otherwise filled, each a blank no layout, sort or export explains,
    # is one unfinished record (a respondent who stopped the survey): one note, not a Medium a column. Round 37: 25 of
    # sleeping alone's 27 flagged rows were 80-100% blank, the earthquake survey's 12 were 50-80% blank; round 36's
    # Thanksgiving's 6 were 63 of 65. Counted after the layouts: a respondent routed past a page is not one (AH-56)
    slip = np.zeros_like(blank)
    for j, pos, _ in pend:
        slip[pos, j] = True
    quit, full = _stopped(slip)
    for i in np.flatnonzero(quit):
        miss = [cols[k] for k in full if slip[i, k]]
        notes[df.index[i]].append(Why(f"{len(miss)} of the {len(full)} usually filled cells in this row are blank: an unfinished "
                                      "record (in a survey, a respondent who stopped answering)", *miss))
    for j, pos, say_it in pend:
        pos = pos[~quit[pos]]
        if len(pos) and not _unanswered(df, cols[j], column_types[cols[j]], pos, n, survey, notes):
            for i in df.index[pos]:
                out[i].append(Why(say_it(i), cols[j]))
    return out, notes


GRID = 5  # columns side by side, of one kind, each with a blank: a grid (a timetable's periods), never one column
GRID_SHARE = 0.05  # ...whose blanks are this share of its cells: a thin scatter (deletions) is still each a slip
GRID_ROW = 0.8  # a row blank in this share of the run is a record left unfinished, never the grid's scatter


def _grids(cols, column_types, blank):
    """AH-222: runs of GRID+ columns side by side, of one kind, each with a blank, whose blanks together are MANY+,
    GRID_SHARE of their cells and spread through the sheet (`_spread`): a timetable's free periods, each period column
    70-97% filled, were 97 Medium cells, every one "otherwise filled" (complex bench, B episode 9). As one column's many
    spread blanks (MANY), they are how the grid is filled in; a few, a block or a thin scatter are still each a slip.
    A row blank in GRID_ROW of the run or more is no grid's scatter but a record left unfinished (a survey's dropouts,
    blank in every question they left): counted apart, left to the unfinished-record note; a part-timer's row of free
    periods, 17 of 30 blank, is the grid's. -> [(column positions, the other rows)]."""
    out, run = [], []
    for j, c in enumerate([*cols, None]):
        if c is not None and blank[:, j].any() and (not run or column_types[c] == column_types[cols[run[-1]]]):
            run.append(j)
            continue
        if len(run) >= GRID:
            rows = np.flatnonzero(blank[:, run].sum(axis=1) < GRID_ROW * len(run))
            pos = rows[np.nonzero(blank[np.ix_(rows, run)])[0]]
            if len(pos) >= max(MANY, GRID_SHARE * len(blank) * len(run)) and _spread(pos, len(blank)):
                out.append((run, rows))
        run = [j] if c is not None and blank[:, j].any() else []
    return out


def _unanswered(df, col, kind, pos, n, survey, notes):
    """In a survey, a question left blank is one the respondent skipped: the religion survey's 175 Medium+ rows were 144
    respondents who answered nearly everything and left a question or two (round 37, AH-56). One note for the column, not
    a Medium a cell; never an ID's blank, and never on a data table (20 deleted values stay each a slip, AH-28). Each
    skipped answer is a note on its own row (many spread ones are already one note, above): one note on the first hid
    the others' rows and cells, and a data table with three questions for headers lost a deleted Revenue (AH-56 review)."""
    # ...and only an answer: a column whose header is a question, or a survey's category answer (US Region, an age band:
    # the religion survey's top 50); never a number its header does not ask for, an order's Revenue (AH-56 review)
    if not survey or not len(pos) or kind == "id" or _ID_HEAD.search(str(col)) or not (_asks(col) or kind == "text"):
        return False
    for i in df.index[pos]:
        notes[i].append(Why(f"{col} is unanswered in {len(pos)} of {n} rows: a survey question a respondent may skip", col))
    return True


_ID_HEAD = re.compile(r"(?i)(?:^|[\s_])(?:id|key|respondent ?id|code|no\.?|number|#)$")


def whole_numbers(df, column_types, skip, held=None):
    """A lone decimal in a column of whole numbers: study day 7.3 typed for 73, between days 72 and 74 - no limit can
    catch it (real clinical sheet, 2026-10-16). Worth a check (Low), no fix: the slip could be anywhere in the number.
    AH-362: a cell a rule of its row's own arithmetic pins (`held`: a Debit 412.5 the running balance carries) is no slip."""
    out = [[] for _ in range(len(df))]
    for col, t in column_types.items():
        x = df[col][~skip].dropna() if t == "number" else ()
        if len(x) < 30 or x.nunique() < 3:
            continue
        odd = (x - x.round()).abs() > 1e-9 * x.abs().clip(lower=1)  # float noise (2.99 - 1.99) is still whole
        # A part the column writes 3+ times is its own way of writing: 69 honest half-kilo weights among 15,553 athletes
        # each read "not a whole number - every other weight is" (blind round 23, AH-38), untrue. A slip's part is its
        # own (73 typed 7.3, 42 typed 4.2): a few of those, up to 0.5% of the column, are each worth a check. Counting
        # every decimal instead, with a fixed 2, lost 3 slips on 1,000 rows and 8 on 2,000 (AH-38 review); 3 are allowed on
        # any sheet (3 on 300 rows were lost too): on 158 real tables it still names only mpg's displacement 97.5
        part = (x - np.floor(x)).round(6)
        usual = [f for f, c in part[odd].value_counts().items() if c >= 3]
        slip = odd & ~part.isin(usual)
        # ...one or two such parts (halves; quarters); more is a column of decimals (fares, prices), never "whole"
        if len(usual) <= 2 and 1 <= slip.sum() <= max(3, 0.005 * len(x)):
            ends = " or ".join(f"{f:g}".lstrip("0") for f in sorted(usual))
            # with 2+ slips, "the other values are whole or end in .5" is untrue: the other slip is neither (AH-38 try 2 review)
            rest = (f"every other {col} is" if slip.sum() == 1 else f"only {int(slip.sum())} {col} values are not") if not usual else \
                f"the other {col} values are whole or end in {ends}" if slip.sum() == 1 else \
                f"only {int(slip.sum())} {col} values are neither whole nor end in {ends}"
            for i in x.index[slip]:
                if any(m[i] for m, _ in (held or {}).get(col, ())):
                    continue
                out[i].append(Why(f"{col} {say(x[i])} is not a whole number: {rest}", col))
    return out


PERSON_AGE = {"patient", "participant", "victim", "actor", "actress", "employee", "customer", "respondent", "applicant", "student",
              "member", "client", "worker", "player", "passenger", "athlete", "person", "child", "mother", "father", "driver",
              "rider", "voter", "resident", "subject", "defendant", "suspect", "officer", "candidate", "ceo", "senator", "artist",
              "author", "winner", "borrower", "tenant", "user", "donor", "inmate", "pupil", "teacher", "nurse", "doctor", "spouse"}
# "Birth month", "birth_month", "start month": a month too (round 37 missed a 13 in both; AH-55), never a count of months
# ("Months", "Months since"), a day of it, or what happened in one ("per month", "last month")
BOUNDED = [(r"(?:(?!(?:of|per|a|an|each|every|this|last|next|prev|previous|current|same|prior|that|in|by|the)\b)[a-z]+ )?month", 1, 12), (r"quarter|qtr", 1, 4), (r"hour", 0, 24), (r"minute|second", 0, 59),
           (r"weekday|day of week", 0, 7), (r"lat|latitude", -90, 90), (r"lon|lng|long|longitude", -180, 180),
           # a person's age: "age" alone or after a word for a person (victim age, actor 1 age, age years): LA riots' 310
           # for 31 in 62 rows was said nothing at level 5 (AH-47). A thing's age is not a person's: a tree's 180, a
           # building's 135, an account's or a bond's could each be said "outside what it can be" (AH-47 review). Not one
           # in days, weeks or months, and not Average, Mileage or Age group
           (r"(?:(?:" + "|".join(sorted(PERSON_AGE)) + r") )?(?:\d+ )?age(?: years| in years| yrs)?", 0, 120)]
AGE_UNITS = re.compile(r"\b(days?|weeks?|months?|hours?|minutes?|seconds?|hrs?|mins?|ms|d|wk|mo)\b")
SCALE = re.compile(r"\(\s*(\d+)\s*(?:-|–|to)\s*(\d+)\s*\)|\bout of (\d+)\b", re.I)


def _bounds(col):
    """What a column's name says its numbers can be: the header IS the name ("date of month" and "count per hour" are
    not), or it writes its own scale ("Rating (1-5)", "out of 10"). Long headers are questions or notes, not names."""
    # camelCase is words too: a birthMonth 13 among 1-12 went unseen (round 38, AH-64); "monthsActive" stays a count.
    # One lookbehind and one lookahead a position: linear on a 100,000-character header
    h = " ".join(re.sub(r"[_.]+", " ", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(col))).split()).lower()
    if len(h) > 200:
        return None
    if m := SCALE.search(h):
        return (float(m[1]), float(m[2])) if m[1] else (0.0, float(m[3]))
    # Not a percentage: a name says % far more often than it says "share of a whole". Attendance, utilization, occupancy,
    # markup, ROI, CPU, debt of GDP and a speed's % of its limit pass 100, inflation and a % increase go below 0, and a
    # 0-100 bound said "outside what it can be" of every one (AH-30 review); a 233.4 among 0-100 stands alone (AH-29)
    whole = re.sub(r"\([^()]*\)", "", h).strip()  # "Month (number)" is still Month
    return next(((float(lo), float(hi)) for pat, lo, hi in BOUNDED if re.fullmatch(pat, whole)
                 and not (hi == 120 and AGE_UNITS.search(h))), None)


# A share of a whole by its name: "Percent", "cocoa_percent", "Rate (%)". Never a percentile (a wage), "Tax 5%" (an
# amount), or one the feature map (docs/MAP.md) says can pass 100: a change, a return, attendance, occupancy,
# utilization, markup, ROI, CPU, debt of GDP, a % of a target or a limit (AH-30 review)
PERCENT = re.compile(r"percent(?:age)?\b|\bper cent\b|\bpct\b|(?<![\d.\s])\s*%|\(%\)|^%")
NOT_SHARE = re.compile(r"chang|growth|increas|decreas|diff|return|\broi\b|markup|margin|gain|loss|yoy|\bvar|attend|occupan|"
                       r"utili[sz]|cpu|gdp|debt|limit|speed|target|goal|budget|quota|plan\b|capacity|over|above|error")


def _share_over(col, x):
    """A percentage far past 100 in a column whose every other value is a share of a whole (0 to 100): a 200 among 40
    rows was found only at level 10, as an odd combination (round 37, AH-55). Far past: more than 150, as a slip writes
    it (x2, x10, 233.4); an honest 100.4 (a bonus share rounded up, 1 of 48,711 real rows in round 36) stays quiet, and
    a column with a third value over 100, or any below 0, is not a share at all."""
    h = " ".join(re.sub(r"[_.]+", " ", str(col)).split()).lower()
    if len(h) > 200 or not PERCENT.search(h) or NOT_SHARE.search(h) or len(x) < 20 or x.min() < 0:
        return ()
    over = x[x > 100]
    return over.index if 1 <= len(over) <= 2 and (over > 150).all() else ()


def named_bounds(df, column_types, skip):
    """A number past what its column's name allows: Month 13, Hour 25, a 6 on "Rating (1-5)" - each just past the other
    values, so no limit can call it (John's "syntactically correct but contextually impossible", AI council 2026-10-16).
    Quiet when more than max(2, 1%) break the bound: then the name means something else (yyyymm months, visit month 0,
    longitudes on 0-360). 40 random real tables: 13 such columns, 0 flags. Worth a check (Low), no fix."""
    out = [[] for _ in range(len(df))]
    for col, t in column_types.items():
        b = _bounds(col) if t == "number" else None
        x = df[col][~skip].dropna() if b else ()
        bad = x[(x < b[0]) | (x > b[1])] if b else ()
        if 1 <= len(bad) <= max(2, 0.01 * len(x)):
            for i in bad.index:
                out[i].append(Why(f"{col} {say(x[i])} is outside what {col} can be ({b[0]:g} to {b[1]:g})", col))
        if t == "number" and not b:
            x = df[col][~skip].dropna()
            for i in _share_over(col, x):
                rest = "every other" if len(x[x > 100]) == 1 else "every other but one"
                out[i].append(Why(f"{col} {say(x[i])} is over 100, and {rest} {col} is a share between 0 and 100", col))
    return out


YEAR_FIRST = r"^(\d{4})([-/.])\d{1,2}\2\d{1,2}(?:$|[T ])"  # 2024-01-05, 2024/1/5, "2024-01-05 08:30:00"
SPLIT_YEAR_LAST = r"^(\d{1,2})([-/.])(\d{1,2})\2(\d{4}|\d{2})(?:$|[T ])"  # 05/01/2024, 5.1.24
TIME_ONLY = r"\s*\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?\s*(?:[AaPp]\.?[Mm]\.?)?\s*"  # 17:43, 0:00:00, 5:30 PM
SHARE_OF_FORM = 0.8  # a form this much of a column writes is the column's own; under it, the column has none


def date_forms(df, column_types, skip):
    """A date typed in another form than its column's (31/12/2023 among YYYY-MM-DD): it was read by guessing its order,
    and an export or a paste is the usual cause. Read as 2023-12-31 without a word in the chaos audit (AH-76), and
    03/04/2024 is April 3rd in London and March 4th in New York. -> (reasons, notes): a date in another form than the one
    80%+ of the column writes is flagged with how it was read, or both readings when its day and month could swap; a
    column with no such form gets one note naming its forms. Among dates written with the year last, one that can only
    be read in the order fewer of them show (12/25 where 25/12 is the rule) is flagged too: the column mixes two orders."""
    n = len(df)
    out, notes = [[] for _ in range(n)], [[] for _ in range(n)]
    for col, text in df.attrs.get("written", {}).items():
        if column_types.get(col) != "date":
            continue
        d = df[col][~skip].dropna()
        if len(d) < 5:
            continue
        t = text[d.index]
        if t.str.fullmatch(TIME_ONLY).all():  # times with no day: each was "read as" the day of the scan (AH-142)
            continue
        # a year alone has no day or month to misread, only less of the date: a film list's 241 "2017" among "26-Oct-12"
        # were each a Medium row (AH-142); written 5+ times it is one note, a few still each a date to check
        year = t.str.fullmatch(r"\d{4}")
        if year.sum() >= 5:
            notes[t.index[year][0]].append(Why(f"{col} gives only the year in {year.sum()} rows, read as 1 January", col))
            d, t = d[~year], t[~year]
            if t.empty:
                continue
        told = _orders(text.where(text.str.len() <= 64, ""))
        dayfirst = told[0] > told[1]  # as load read the column (a cell a date fits in, load._dates)
        yf, yl = t.str.extract(YEAR_FIRST), t.str.extract(SPLIT_YEAR_LAST)
        first, second = yl[0].astype(float), yl[2].astype(float)
        key = pd.Series("other", index=t.index)
        key[t.str.contains(r"[A-Za-z]{3}")] = "name"
        key[yl[0].notna()] = "?" + yl[1] + "?" + yl[1] + yl[3].str.len().map({2: "YY", 4: "YYYY"})
        key[yf[0].notna()] = "YYYY" + yf[1] + "MM" + yf[1] + "DD"
        other = key == "other"  # a form of its own: its shape, "20240105" -> 99999999
        # a run of digits is one 9: "0:00:00" and "17:43:00" are one form (388 Medium rows on eclipse_partial_2024, AH-142)
        key[other] = "shape:" + t[other].str.split(r"[T ]", n=1).str[0].str.replace(r"\d+", "9", regex=True)

        def label(k, t=t, key=key, dayfirst=dayfirst):
            if k.startswith("?"):
                a, b = ("DD", "MM") if dayfirst else ("MM", "DD")
                return f"{a}{k[1]}{b}{k[1]}{k[4:]}"
            return "the month's name" if k == "name" else f'like "{_short(t[key == k].iloc[0])}"' if k.startswith("shape:") else k

        count = key.value_counts()
        main = count.index[0]
        on = lambda i, d=d: f"{d[i]:%Y-%m-%d}"
        odd = key != main
        if count.iloc[0] >= SHARE_OF_FORM * len(key):
            for i in key.index[odd]:
                raw, k = _short(t[i]), key[i]
                if k.startswith("?") and first[i] <= 12 and second[i] <= 12 and first[i] != second[i]:
                    y = d[i].year
                    out[i].append(Why(f'{col} "{raw}" is written with the year last where the column writes {label(main)}: it '
                                      f'could be {y}-{int(second[i]):02d}-{int(first[i]):02d} or {y}-{int(first[i]):02d}-'
                                      f'{int(second[i]):02d}', col))
                    continue
                how = ("day-first" if first[i] > 12 else "month-first" if second[i] > 12 else "with the year last") \
                    if k.startswith("?") else "with the month's name" if k == "name" else "in another form" \
                    if k.startswith("shape:") else f"as {k}"
                out[i].append(Why(f'{col} "{raw}" is written {how} where the column writes {label(main)} (read as {on(i)})', col))
        elif len(count) > 1:
            forms = ", ".join(f"{label(k)} ({c})" for k, c in count.items())
            notes[key.index[odd][0]].append(Why(f"{col} writes its dates in {len(count)} forms: {forms}", col))
        # two regional orders in one column: each date only the rarer order can read is flagged, not read silently
        days, months = int((first > 12).sum()), int((second > 12).sum())
        if days and months:
            mine, theirs, many = ("month", "day", days) if dayfirst else ("day", "month", months)
            for i in key.index[(second > 12) if dayfirst else (first > 12)]:
                if not out[i]:
                    out[i].append(Why(f'{col} "{_short(t[i])}" is written {mine}-first where {many} of the column\'s dates can '
                                      f'only be {theirs}-first (read as {on(i)})', col))
    return out, notes


def far_dates(df, column_types, skip, computed):
    """Date more than the column's whole span away from it (a 2018 sheet with 2084 in it; detectors.far_off, whose span
    leaves at least one date past each end). Birthdates spread over decades widen the span themselves. ponytail: misses a near miss like 2019 in a 2018 sheet - no rule knows that.
    AH-222: a formula's cell is never named, as the limits never judge one: its date is its inputs' (a Period worked out
    from a Date typed 2035 coloured a second cell for one slip on 3 ledgers of the complex bench)."""
    out = [[] for _ in range(len(df))]
    for col, t in column_types.items():
        d = df[col][~skip].dropna() if t == "date" else ()
        if t == "text":
            # a column of dates before 1900 is text (Excel keeps them so): read for this check alone, its type unchanged,
            # so a Nobel laureate born in 2862 among the 1800s is caught (blind round 23, AH-32)
            v = df[col][~skip & ~_blank(df[col])]
            # a cell too long for a date is none, unparsed: a crafted 100,000-character cell doubled the scan (AH-32 review)
            w = _dates(v.where(v.astype(str).str.strip().str.len() <= 40), wide=True) if len(v) >= 30 else v.iloc[:0]
            d = w.dropna() if len(w) and w.notna().mean() >= 0.9 and (w.dt.year < 1900).any() else ()
        if t == "number" and {"year", "yr"} & set(fairness._words(col)):
            # a year typed as a number (year, Yr, release_year, yearBuilt) is a date too: 2084 among 1981-2022 passed
            # (blind round 2, AH-178). The same span rule, in years; never "years_of_service" or "Yearly sales"
            x = df[col][~skip].dropna()
            if len(x) >= 30 and ((x == x.round()) & x.between(1000, 2200)).mean() >= 0.95:
                far, lo, hi = far_off(x.astype(float), least=pd.Timedelta(days=30) / pd.Timedelta(days=365.25))
                for i in x.index[far]:
                    out[i].append(Why(f"{col} {say(x[i])} is far outside the column's years ({lo:.0f} to {hi:.0f})", col))
            continue
        if len(d) < 30:
            continue
        far, lo, hi = far_off(d)
        for i in d.index[far & ~computed.get(col, np.zeros(len(df), bool))[d.index]]:
            out[i].append(Why(f"{col} {d[i]:%Y-%m-%d} is far outside the column's dates ({lo:%Y-%m-%d} to {hi:%Y-%m-%d})", col))
    return out


def _across(grid, order, cols):
    """AH-222: the rows that write one formula in every one of these columns, from the pane's R1C1 text: a ratio row
    (Gross margin % =IFERROR(R[-1]C/R[-6]C,0) in each month and in FY2025) is that formula in its total too, never the
    sum of its parts ("FY2025 0.535 does not add up" coloured 13 honest cells of a P&L, complex bench episode 1)."""
    js = [order.index(c) for c in cols]
    return {i for i, row in enumerate(grid or ()) if row[js[0]] is not None and all(row[j] == row[js[0]] for j in js)}


def sums(df, column_types, skip, held, grid=None):
    """A column that is the sum of others in >= 95% of rows (Total = Fare + Tip + Tax): the other rows don't add up.
    Least squares finds the parts; kept only when every weight is 0 or 1 (a plain sum, found once, from the total's
    side). ponytail: plain sums only - a weighted rule (tax 8.25%) or a difference written as a sum of +1s only.
    A row that writes one formula across the total and its parts is never judged by the sum (`_across`)."""
    out = [[] for _ in range(len(df))]
    cols = numbers(column_types)
    done = _totals(df, cols, skip, out, held, grid)
    x = df[cols][~skip]
    x = x.fillna({c: 0 for c in cols if x[c].isna().mean() >= SPARSE}).dropna()  # as _totals: a part blank on 95%+ of rows
    if len(cols) < 3 or len(x) < 20 * len(cols):  # few rows: least squares "fits" anything
        return out
    a = x.to_numpy(dtype=float)
    for t, col in enumerate(cols):
        if col in done:
            continue
        y, rest = a[:, t], np.delete(a, t, axis=1)
        w = np.linalg.lstsq(rest, y, rcond=None)[0]
        res = np.abs(y - rest @ w)
        keep = res <= np.quantile(res, 0.9)  # refit without the worst 10%: broken rows must not bend the weights
        w = np.linalg.lstsq(rest[keep], y[keep], rcond=None)[0]
        ones = np.round(w)
        if (np.abs(w - ones) > 0.02).any() or not set(ones) <= {0.0, 1.0} or ones.sum() < 2:
            continue
        got = rest @ ones
        bad = np.abs(y - got) > np.maximum(_cent(y), 1e-6 * np.abs(y))  # 1 cent (or the column's own last digit) + float slack
        # ...or within what rounding explains where 3+ rows miss so, as _totals: half of each part's last written digit
        # (none for whole numbers) and the total's own half. Coffee's ten scores to the hundredth summed to 86.85 for a
        # total_cup_points of 86.83: 47 rows called wrong (round 38, AH-64 try 1 review); one or two such misses are slips
        slack = sum(_half(rest[:, j]) for j in np.flatnonzero(ones))
        near = bad & (np.abs(y - got) <= slack + 0.5 * 10.0 ** -_decimals(y) + 1e-9 * np.abs(y))
        if near.sum() >= 3:
            bad &= ~near
        if bad.mean() > 0.05:
            continue
        part = [c for c, o in zip(np.delete(np.array(cols, dtype=object), t), ones) if o]
        bad &= ~_left_out(a, y - got, [t, *(cols.index(c) for c in part)]) & ~x.index.isin(list(_across(grid, list(df.columns), [col, *part])))
        signed = _signed({c: x[c].to_numpy(dtype=float) for c in [col, *part]})
        for i, v, g in zip(x.index[bad], y[bad], got[bad]):  # the total and every part: any one of them may be the slip
            out[i].append(_added(col, v, part, {c: x.at[i, c] for c in part}, g, signed, list(df.columns)))
    return out


SIGNED = 0.05  # a column negative and positive each on this share of rows takes both signs: the difference of a sum (AH-337), as `sums` allows 5% slips


def _signed(columns):
    """AH-337: the one column of a sum's that takes both signs, else None: Debit = Credit + Amount is Amount = Debit - Credit."""
    signed = [c for c, v in columns.items() if (v < 0).mean() >= SIGNED and (v > 0).mean() >= SIGNED]  # Churned MRR, always below 0, is a part
    return signed[0] if len(signed) == 1 else None


def _added(total, v, parts, values, got, signed, order):
    """A row a sum misses. Where one part takes both signs, a ledger (Debit = Credit + Amount) and a P&L (Net = Revenue +
    Adjustments) look alike, so no column can be read as the result: "Debit 0 does not add up" was said of a slipped
    Amount (AH-326), and leading with Amount instead blamed a P&L's honest Adjustments (AH-337 review). The three cells
    are named and none is blamed; the row's own fix, where it has one, names the slip. values: the parts' cells."""
    if signed in parts:
        cells = [f"{c} {say(v if c == total else values[c])}" for c in order if c == total or c in parts]
        return Why(f"{', '.join(cells[:-1])} and {cells[-1]} do not add up: {total} = {' + '.join(parts)}, off by {abs(v - got):.10g}",
                   total, *parts)
    return Why(f"{total} {say(v)} does not add up: {' + '.join(parts)} = {got:.10g}", total, *parts)


SMALL = 20  # rows from which `sums`, `_totals` and `pairs` read a sheet: under them least squares fits anything
RELATION_ROWS = 9  # rows an exact relation must be read on before its one miss is provable (AH-292)
RELATION_COLS = 12  # number columns tried, in sheet order: a crafted wide sheet stays fast
PARTS = 4  # parts a sum or difference may have: Tax + Social Security + Medicare + Other = Total deductions


def small_sums(df, column_types, skip, grid=None, held=None):
    """A column that is, to the cent, the sum or difference of 2-4 others in every row but one, on a sheet too small for
    `sums` and `pairs` (student sheets run 8-19 rows; AH-292: Net + VAT = Gross in 11 of 12 rows, Opening value - Depreciation
    = Closing value in 9 of 10, Tax + Social Security + Medicare + Other = Total deductions in 9 of 10). An exact relation
    cannot hold on 7+ rows by chance, so the one row that breaks it is provable; every column of it is named, as the total
    and every part may be the slip, and no value is offered. The rightmost column of the relation is read as its result, and
    each column of it is not 0 on 3+ rows, so a part that is nearly always 0 makes no rule. The rows it holds on confirm
    every cell of it (`confirm`, as `sums` does), where one way of adding and taking off holds on all of them or all but
    one: a stock's honest first month, Opening 1000 under limits made by the months after it, was Medium (AH-292).
    -> reasons per row."""
    out = [[] for _ in range(len(df))]
    cols = numbers(column_types)[:RELATION_COLS]
    a, index = df[cols].to_numpy(dtype=float)[~skip], df.index[~skip]
    if len(cols) < 3 or len(a) >= SMALL:
        return out
    cent = [_cent(a[:, j]) for j in range(len(cols))]
    for size in range(3, PARTS + 2):
        signs = np.array(list(itertools.product((1, -1), repeat=size - 1)))
        signs = signs.T  # each way of adding or taking off the parts
        for combo in itertools.combinations(range(len(cols)), size):
            *parts, t = combo
            ok = np.isfinite(a[:, combo]).all(axis=1) & (a[:, combo] != 0).any(axis=1)
            if ok.sum() < RELATION_ROWS or (a[ok][:, combo] != 0).sum(axis=0).min() < 3:
                continue
            y, got = a[ok, t][:, None], a[ok][:, parts] @ signs
            miss = np.abs(y - got) > np.maximum(cent[t], 1e-6 * np.abs(y))
            misses = miss.sum(axis=0)
            one, exact = np.flatnonzero(misses == 1), np.flatnonzero(misses == 0)
            named, across = [cols[j] for j in combo], _across(grid, list(df.columns), [cols[j] for j in combo])
            said = lambda way: " ".join(f"{'+' if k > 0 else '-'} {cols[j]}" for j, k in sorted(zip(parts, signs[:, way]), key=lambda p: -p[1])).removeprefix("+ ")
            for way in (exact if len(exact) == 1 else one if len(one) == 1 else ()):
                if held is not None:
                    confirm(held, len(df), [i for i in index[ok][~miss[:, way]] if i not in across], f"{cols[t]} = {said(way)}", named)
            if len(one) != 1:  # no one way of adding and taking off breaks it on exactly one row
                continue
            way = int(one[0])
            row = np.flatnonzero(miss[:, way])[0]
            if index[ok][row] in across:
                continue
            rule = said(way)
            out[index[ok][row]].append(Why(f"{cols[t]} {say(y[row, 0])} does not add up: {rule} = {got[row, way]:.10g}", *named[-1:], *named[:-1]))
    for t, factors, rule, got in _small_products(a, cols):
        y = a[:, t]
        live = np.isfinite(y) & np.isfinite(got) & ((y != 0) | (got != 0))
        if live.sum() < RELATION_ROWS or 3 > np.count_nonzero(a[live][:, [t, *factors]], axis=0).min():
            continue
        miss = np.abs(y - got) > np.maximum(1e-6 * np.abs(y), cent[t])
        if (miss & live).sum() != 1:
            continue
        row = np.flatnonzero(miss & live)[0]
        if out[index[row]]:
            continue
        out[index[row]].append(Why(f"{cols[t]} {say(y[row])} does not add up: {rule} = {got[row]:.10g}", cols[t], *(cols[j] for j in factors)))
    return out


def _small_products(a, cols):
    """What a small sheet's rate maths may be: Amount x (1 + Rate), Amount x (1 - Rate) with Rate a column of 0 to 1 (a flat
    rate too), and Principal x Rate x Time, any column the result (AH-338; Amount x Rate alone is
    `pairs`' on 8+ rows, and a flat rate of 0.5 is that: x (1 - 0.5)). A factor moves (3+ values) or is one flat rate; a product of 2+ flat columns says nothing. -> (result, factors, rule, product)."""
    n = len(cols)
    moves = [len(np.unique(a[:, j][np.isfinite(a[:, j])])) >= 3 for j in range(n)]
    flat = [len(np.unique(a[:, j][np.isfinite(a[:, j])])) == 1 for j in range(n)]
    rate = [(moves[j] or flat[j]) and np.nanmin(a[:, j]) >= 0 and np.nanmax(a[:, j]) <= 1 for j in range(n)]
    for t in range(n):
        for x, r in itertools.product([j for j in range(n) if moves[j] and j != t], [j for j in range(n) if rate[j] and j != t]):
            if x != r:
                yield t, (x, r), f"{cols[x]} × (1 + {cols[r]})", a[:, x] * (1 + a[:, r])
                if (a[:, r] != 0.5).any():
                    yield t, (x, r), f"{cols[x]} × (1 - {cols[r]})", a[:, x] * (1 - a[:, r])
        for f in itertools.combinations([j for j in range(n) if j != t and (moves[j] or flat[j])], 3):
            if sum(moves[j] for j in f) >= 2:
                yield t, f, " × ".join(cols[j] for j in f), a[:, f[0]] * a[:, f[1]] * a[:, f[2]]


SPARSE = 0.95  # a number column blank on this share of rows: where blank, it adds nothing to a total (AH-174)


# a header that says its column adds others up: "Total", "Total population", "All ages", "Sum", "TOTAL_CASES"
TOTAL_HEAD = re.compile(r"\b(?:totals?|sum|all)\b")


def named_totals(cols):
    """The columns whose header says they add others up; /profile names them before a scan (AH-169)."""
    return [c for c in cols if len(h := " ".join(re.sub(r"[_.]+", " ", str(c)).split()).lower()) <= 200 and TOTAL_HEAD.search(h)]


def _totals(df, cols, skip, out, held, grid=None):
    """A column headed Total, Sum or All that is, to the cent, the other number columns added up, or the 3+ number
    columns beside it, on 95% of rows: the other rows don't add up. Round 37 missed Male + Female + Intersex = Total on 48
    rows and 8 age groups = Total on 200: least squares needs 20 rows a column, and an extra Year or Area column bends
    it. An exact sum cannot hold by chance on 10 rows with something to add, so no such minimum; two parts are pairs'.
    Capped in sheet order (20 totals, 40 columns a side), never by a clock: the same sheet gives the same answer.
    Adds its reasons to out, and the rows each held on to held (see confirm); -> the totals it explained, so least squares
    does not judge them again (AH-55)."""
    done, order, nums = set(), list(df.columns), {c: k for k, c in enumerate(cols)}
    named = named_totals(cols)
    # ...and any other number column, as the sum of 3+ beside it: a "Budget" or a "Field4" that adds up Salaries + Rent +
    # Travel was judged only by least squares, 20 rows a column, so on 60 rows its slip was missed and a real Travel -123
    # whose row adds up got "likely 123" (AH-150). Same flags under other headers (test_schema_agnostic)
    heads = named + [c for c in cols if c not in named]
    rows = df.index[~skip]
    a = df.loc[rows, cols].to_numpy(dtype=float) if len(cols) > 3 else None
    # a part blank on 95%+ of rows adds nothing there: read as 0, so the rule is judged on the rows it is blank on and
    # the 0-part rule below settles the rest. Left blank, every try with it had no rows: a total beside a part blank on
    # 99.9% of rows was never judged, and its 51 for 15 was missed (blind round 1, AH-174)
    b = None if a is None else np.where(np.isnan(a) & (np.isnan(a).mean(axis=0) >= SPARSE), 0.0, a)
    halves = {}  # as pairs: a column of whole numbers is exact, one written to d decimals off by up to half its last digit
    half = lambda c: halves.setdefault(c, _half(a[:, nums[c]]))
    for col in heads[:20] if a is not None else ():
        y, at, tries = a[:, nums[col]], order.index(col), [[c for c in cols if c != col]] if col in named else []
        own = 0.5 * 10.0 ** -_decimals(y)
        for step in (-1, 1):  # the number columns right beside it, nearest first, up to the first other column
            run, j = [], at + step
            while 0 <= j < len(order) and order[j] in nums and len(run) < 40:
                run.append(order[j])
                j += step
            ks = range(3, len(run) + 1)
            if col not in named and len(run) >= 3:  # a running sum that meets the column on under 10 rows is no try: every
                # column of 30,000 rows x 45 tried every run in full took 100 s (AH-150)
                tol = np.maximum(0.011, 1e-6 * np.abs(y))[:, None] + np.cumsum([half(c) for c in run]) + own
                hit = (np.abs(y[:, None] - np.cumsum(b[:, [nums[c] for c in run]], axis=1)) <= tol).sum(axis=0)
                ks = [k for k in ks if hit[k - 1] >= 10]
            tries += [run[:k] for k in ks]
        best = None
        # the exact cent first; then, where it fails, what the rounding of the parts and the total explains, never looser:
        # ten parts written to 1 decimal and a total rounded from the unrounded ones miss by up to 0.55 (round 38, AH-64)
        for loose in (False, True):
            for parts in tries:  # one column more each try: a sum of a few thousand rows, not a copy of the sheet
                judged = None
                for _ in range(2):  # a second pass judges the candidate again without the parts the first showed are none
                    if len(parts) < 3:
                        break
                    p = b[:, [nums[c] for c in parts]]
                    ok = ~np.isnan(y) & ~np.isnan(p).any(axis=1)
                    if not (p[ok] != 0).any(axis=0).all():  # every part counts somewhere
                        break
                    got = p[ok].sum(axis=1)
                    tol = np.maximum(0.011, 1e-6 * np.abs(y[ok]))  # 1 cent + float slack, as sums
                    if loose:  # half of each part's last written digit (none for whole numbers), and the total's own half
                        tol = np.maximum(tol, sum(half(c) for c in parts) + own + 1e-9 * np.abs(y[ok]))
                    bad = np.abs(y[ok] - got) > tol
                    # a part that is 0 in most rows shows it belongs only on the rows where it is not. One that adds up on
                    # none of them is no part: an "Adjustment" beside the total, 0 in 96% of rows, "held" on the rest and
                    # flagged its 16 other rows (AH-55 review); left in, it was named in the sentence, "Food + Drinks + Merch
                    # + Adjustment" (AH-55 review 3), so the candidate is judged again without it. One that adds up on most
                    # of them (all but 20%, or under 5 rows all but a minority) is a part, every row judged: Refunds on 9-14
                    # of a stand's 90 days, a slip on one found. Between (1 of 2 days adds up) nothing shows which: those
                    # rows are left unjudged, never called wrong
                    none, judged = [], np.ones(len(bad), dtype=bool)
                    for k in np.flatnonzero((p[ok] != 0).mean(axis=0) < 0.2):
                        on = p[ok][:, k] != 0
                        if not (~bad[on]).any():
                            none.append(parts[k])
                        elif bad[on].sum() > (0.2 * on.sum() if on.sum() >= 5 else (on.sum() - 1) // 2):
                            judged &= ~on
                    if not none:
                        break
                    parts, judged = [c for c in parts if c not in none], None
                if judged is None:
                    continue
                live, bad = (p[ok] != 0).any(axis=1) & judged, bad & judged
                share = bad[judged].mean() if judged.any() else 1.0
                if (~bad[live]).sum() < 10 or share > 0.05 or (best and share >= best[0]):
                    continue
                # ...and once a rule holds, a miss within that rounding is rounding where 3+ rows miss so: coffee's ten
                # scores to the hundredth summed to 86.85 for a total of 86.83 on 47 rows (round 38, AH-64 try 1 review);
                # one or two such misses are still each a slip
                near = bad & (np.abs(y[ok] - got) <= sum(half(c) for c in parts) + own + 1e-9 * np.abs(y[ok]))
                slip = bad & ~near if near.sum() >= 3 else bad
                best = (share, sorted(parts, key=order.index), rows[ok][judged & ~slip], rows[ok][slip], y[ok][slip], got[slip])
            if best:
                break
        if best:
            done.add(col)
            across = _across(grid, order, [col, *best[1]])
            for i, v, g in zip(*best[3:]):
                if i in across:
                    continue
                out[i].append(Why(f"{col} {say(v)} does not add up: {' + '.join(best[1])} = {g:.10g}", col, *best[1]))
            confirm(held, len(df), best[2], f"{col} = {' + '.join(best[1])}", [col, *best[1]])  # a sum: changing any one of its cells breaks it
    return done


STEP_BAND = 5  # a ratio band at most this wide (high end / low end): a x10 slip of one cell always leaves it
STEP_ROWS = 20  # rows where both columns hold a number other than 0, to read the band from
BAND_ROWS = 5000  # rows a ratio band is read from, evenly spaced (see in_step)


def _reads(grid, cols):
    """{column: the columns its formulas read on their own row, all the way down}, from the pane's R1C1 text: a value
    worked out from another repeats it, so it is no witness for it."""
    out = {}
    for row in grid or ():
        for j, f in enumerate(row):
            if f:
                out.setdefault(cols[j], set()).update(cols[j + int(k or 0)] for k in re.findall(r"(?<![\w\]])RC(?:\[(-?\d+)\])?", str(f))
                                                      if 0 <= j + int(k or 0) < len(cols))
    for seen in out.values():
        todo = list(seen)
        while todo:
            for d in out.get(todo.pop(), ()):
                if d not in seen:
                    seen.add(d)
                    todo.append(d)
    return out


def in_step(df, column_types, skip, limits, reads, held):
    """A typo changes one cell. A value past its usual limits that keeps its usual ratio to another column on its row,
    itself past its own usual limits there, is a big row, never a slip: an executive's 40,000 bonus made Gross Pay big,
    and Federal Tax, 27% of it as on that person's other periods, was Medium beside it (AH-208, episodes 6-8: 3 traps
    and 6 valid cells); a house fire's approval kept its 92% of a big claim. Confirmed, as a row that adds up is (see
    confirm): worth a check, never a vote or a fix. The ratio band is read where both columns hold a number other than
    0 (STEP_ROWS of them), from the 1st to the 99th percentile, one sign, at most STEP_BAND wide: a x10 slip of either
    cell always leaves it. Never a witness worked out from the value itself (=Hours*Rate repeats an 800 hours typed for
    80), nor a column of formulas on that row (a formula's value is never judged here)."""
    cols = [c for c in numbers(column_types) if limits.get(c) and limits[c][0] is not None and limits[c][1] is not None][:64]
    if len(cols) < 2:
        return
    rows = df.index[~skip]
    a = df.loc[rows, cols].to_numpy(dtype=float)
    lo, hi = np.array([limits[c][0] for c in cols]), np.array([limits[c][1] for c in cols])
    with np.errstate(invalid="ignore"):
        out = (a < lo) | (a > hi)
    nz = np.isfinite(a) & (a != 0)
    # the band from at most BAND_ROWS rows, evenly spaced, so 64 columns that all move together stay a second's work on
    # 100,000 rows (10 s reading every row), and the same sheet gives the same band on any PC
    seen = np.unique(np.linspace(0, len(a) - 1, min(len(a), BAND_ROWS)).astype(int))
    for j, col in enumerate(cols):
        if not (past := np.flatnonzero(out[:, j])).size:
            continue
        # a witness must be past its own limits on one of these rows: that settles nearly every pair before the band is
        # read (100,000 rows x 64 columns took 8 s reading every band)
        for k in np.flatnonzero(out[past].any(axis=0)):
            other = cols[k]
            if k == j or col in reads.get(other, ()):
                continue
            both = seen[nz[seen, j] & nz[seen, k]]
            if len(both) < STEP_ROWS:
                continue
            q1, q99 = np.quantile(a[both, j] / a[both, k], [0.01, 0.99])
            if q1 * q99 <= 0 or max(abs(q1), abs(q99)) > STEP_BAND * min(abs(q1), abs(q99)):
                continue
            # ...and 1% either side: ratios of amounts rounded to the cent wobble, and a band's own end (a 27% rate on a
            # few periods) fell outside its 99th percentile by 1e-7
            s, cand = np.sign(q1), past[nz[past, j] & nz[past, k] & out[past, k]]
            r = a[cand, j] / a[cand, k]
            at = cand[(s * r >= min(s * q1, s * q99) / 1.01) & (s * r <= max(s * q1, s * q99) * 1.01)]
            if len(at):
                confirm(held, len(df), df.index.get_indexer(rows[at]), f"{col} keeps its usual share of {other}", [col])


def confirm(held, n, at, rule, pinned):
    """held[col] += (rows, rule): the rows where a rule of the row's own arithmetic holds, and the cells it pins, the
    ones no single change could leave the rule holding on. The chaos audit (2026-10-30, AH-74): an HR sheet's real top
    earner, AnnualSalary 1150000 + Bonus 400000 = TotalComp 1550000, was Medium with "Bonus ... (likely 4000)", a card
    that would break the row's own sum. limits_detector reads this: such a value is confirmed, never a vote or a fix."""
    m = np.zeros(n, dtype=bool)
    m[np.asarray(at, dtype=int)] = True
    for c in pinned:
        held.setdefault(c, []).append((m, rule))


ROUNDED = 3  # rows a held exact rule misses within its columns' rounding: that many are rounding, never slips (AH-211)
LEFT_OUT = 0.8  # a column 0 or blank on this share of rows can be a part a rule holding on 95% of rows never sees


def _left_out(a, miss, rule):
    """-> per row: the rule misses by exactly another cell of the row (to the cent, either sign), from a column 0 or blank
    on LEFT_OUT of the rows and not in the rule: a part the rule leaves out, never a slip. A payroll's Gross Pay =
    Regular Pay + Overtime Pay held on 95% of rows because Bonus is 0 on all but 30 of 640; on those 30, "Gross Pay does
    not add up" named 95 valid cells, each missing by exactly its Bonus (AH-208, adversarial episode 4). A rule that held
    with that part in it is another rule: only columns outside this one count."""
    hit = np.zeros(len(miss), dtype=bool)
    with np.errstate(invalid="ignore"):
        for k in range(a.shape[1]):
            v = a[:, k]
            if k in rule or (np.nan_to_num(v) == 0).mean() < LEFT_OUT:
                continue
            hit |= (v != 0) & (np.abs(np.abs(miss) - np.abs(v)) <= np.maximum(_cent(v), 1e-6 * np.abs(v)))
    return hit


def _restated(grid, order, cols, rows):
    """-> f(rule's columns) = per row: one of the rule's cells holds a formula that reads all its other columns, so the
    rule is that formula said again and its row can never break it by a slip: only the formula's own rounding or its
    other inputs move it. A pharmacy's Days Supply =ROUND(Qty/(Units per Dose x Doses per Day),0) made "Qty = Doses per
    Day x Days Supply", and a liquid's 5 mL a dose broke it on 4 valid cells; a box score's FG% =ROUND(FGM/FGA,3) made
    FGM = FGA x FG% (AH-211 episodes 18 and 19). A typed value there is still judged (and the formula check names it)."""
    reads = _reads(grid, order)
    worked = {c: np.array([row[j] is not None for row in grid])[rows] for j, c in enumerate(order) if c in reads and c in cols}

    def on(rule):
        named = {cols[k] for k in rule}
        hit = np.zeros(int(rows.sum()), dtype=bool)
        for c in named & set(worked):
            if named - {c} <= reads[c]:
                hit |= worked[c]
        return hit
    return on


def _cent(x):
    """How near counts as equal "to the cent": a cent, or one unit of the column's own last digit when it is written finer.
    College admissions' rates, all under 0.06, were each within a cent of any product of two others: 474 Medium rows and
    10 wrong "likely" values from rules no column follows (blind round 37, AH-54)."""
    return min(0.011, 1.1 * 10.0 ** -_decimals(x))


def _decimals(x):
    """How many decimals a column is written with: the fewest that hold 95% of its values (0 = whole numbers)."""
    x = x[np.isfinite(x)]
    if not len(x):  # no number on the rows read (all on a skipped row): the mean of nothing was an HTTP 500 (fuzz, 2026-11-16)
        return 0
    return next((d for d in range(7) if (np.abs(x - np.round(x, d)) < 1e-9).mean() >= 0.95), 6)


def _half(x):
    """Half the last digit a column is written to; 0 for whole numbers, which are exact (units, laps)."""
    d = _decimals(x)
    return 0.0 if d == 0 else 0.5 * 10.0 ** -d


FLAT_ROWS = 10
FLAT_COLS = 8  # such columns read, in sheet order: a crafted wide sheet stays fast

RATES = 64
PAIR_HOLDS = 7
RATE_HOLDS = 20
RATE_SPREAD = 0.05


def _is_total(a, vary, j, t):
    """Column j is the rated column t plus one other on 80% of the first 64 rows: a gross is 120% of its net only because it is net + VAT."""
    s, others = a[:64], [k for k in vary if k not in (j, t)]
    with np.errstate(invalid="ignore"):
        hit = (np.abs(s[:, others] + s[:, [t]] - s[:, [j]]) <= _cent(a[:, j])).any(axis=1)
    return bool(hit.mean() >= 0.8)


def _rates(a, vary):
    """AH-288: the fixed rates some number column is of another (Tax = 8.25% x Net, VAT 20%, a 10% Commission): [(x, rate)]
    with the rate a share under 1, found from the first 64 rows like pairs' own sample and refined on the rows near it, written
    to 5 decimals. Only a guess where to look: `pairs` holds the rate to its own bar (the cent, on 95% of the rows)."""
    found = {}
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        for x in vary:
            ratio = a[:64, vary] / a[:64, [x]]
            for k, t in enumerate(vary):
                r = ratio[:, k][np.isfinite(ratio[:, k]) & (a[:64, t] != 0)]
                if t == x or not len(r) or not 0 < (m := float(np.median(r))) < 1 or (np.abs(r - m) <= RATE_SPREAD * m).mean() < 0.8:
                    continue
                near = (a[:, x] != 0) & (np.abs(a[:, t] - m * a[:, x]) <= RATE_SPREAD * m * np.abs(a[:, x]))
                if near.any() and not _is_total(a, vary, x, t):
                    big = near & (np.abs(a[:, x]) >= np.median(np.abs(a[near, x])))
                    found.setdefault((x, round(float(np.median(a[big, t] / a[big, x])), 5)), None)
    return list(found)[:RATES]


def pairs(df, column_types, skip, limits=None, held=None, grid=None):
    """A column that is two others multiplied or added in >= 95% of rows, or multiplied in all but one on 8-19 (Line Total = Qty x Unit Price, Net New =
    New + Churned), or two multiplied after a 0-1 discount (Units x Unit Price x (1 - Discount)): the other rows don't
    add up. Tried pair by pair, so a x10 typo elsewhere can't bend it the way it
    bends sums' least squares, and small sheets (48 months) are checked too. To the cent, like sums; both columns must
    vary (x 1, or x a 0/1 flag, is no rule). Pairs are tried on a 64-row sample first, so a 50-column sheet stays fast.
    -> (reasons, fixes, fits, picks, rate). A broken row with exactly ONE cell outside its usual range gets that cell solved from the
    other two (Units -5 with Total 170.43 = Units x 2.99 -> 57) when the answer is a usual value written like its
    column: exact, where the pane would otherwise offer the median. Two odd cells: the arithmetic can't say which.
    fits[i][col](v): the rule holds on row i, to the cent or within its columns' rounding, with that cell set to v.
    held: filled with the rows each rule holds on (see confirm). grid: the pane's R1C1 formulas (see _restated).
    rate: the reasons of rules with a column that never changes (a flat rate), kept apart: they say again a slip another
    rule of the row says, and are said only where none does (AH-292)."""
    out, fix, fits, picks = [[] for _ in range(len(df))], [{} for _ in range(len(df))], [{} for _ in range(len(df))], [{} for _ in range(len(df))]
    rate = [[] for _ in range(len(df))]
    cols = numbers(column_types)
    a = df[cols][~skip].to_numpy(dtype=float)
    index = df.index[~skip]
    restated = _restated(grid, list(df.columns), cols, ~skip)
    if len(cols) < 2 or len(a) <= PAIR_HOLDS:
        return out, fix, fits, picks, rate
    bounds = lambda j: (limits or {}).get(cols[j]) or (None, None, None, None)
    usual = lambda j, v: (bounds(j)[0] is None or v >= bounds(j)[0]) and (bounds(j)[1] is None or v <= bounds(j)[1])
    # the first 64 varying columns: pairs x fractions grows with the cube of the width (160 columns took 20 s, 2026-10-16)
    vary = [j for j in range(len(cols)) if len(np.unique(a[:, j][~np.isnan(a[:, j])])) >= 3][:64]
    fixed = [j for j in range(len(cols)) if len(np.unique(a[:, j][~np.isnan(a[:, j])])) == 1 and abs(np.nanmax(a[:, j])) not in (0, 1)][:FLAT_COLS]
    real = len(cols)
    rates = [(x, r) for x, r in _rates(a, vary) if not any(abs(r - np.nanmax(a[:, f])) <= 1e-5 for f in fixed)]
    cols += [f"{r * 100:.10g}%" for _, r in rates]
    a = np.column_stack([a, *[np.full(len(a), r) for _, r in rates]])
    cent = np.array([_cent(a[:, j]) for j in range(len(cols))])  # 1 cent, or the column's own last digit (AH-54)
    near = lambda y, got, c: np.abs(y - got) <= np.maximum(c, 1e-6 * np.abs(y))  # + float slack
    # ...or within what rounding can explain, where the exact rule does not hold: a race time = laps x an average lap time
    # written to the cent, so 16 laps carry 16 x 0.005 s (marbles, blind round 23: never learnt, a 26.1 typed 261 passed).
    # A column of whole numbers is exact (laps, units); one written to d decimals is off by up to half its last digit
    half = np.array([_half(a[:, j]) if j < real else 0.0 for j in range(len(cols))])
    # ...and where rounding explains it, the total is rounded too: a gross written to the dollar from one with cents. Its
    # own half unit, whole numbers included: Broadway's gross missed avg ticket price (to the cent) x seats by 1.0004-1.009
    # times the half cent per seat, 62 Medium rows in blind round 37 (AH-54)
    own = np.array([0.5 * 10.0 ** -_decimals(a[:, j]) for j in range(len(cols))])

    def rounded(y, cs, op, rows):
        if len(cs) != 2:
            return None  # the discount rule stays exact
        p, q = (a[rows, c] for c in cs)
        slack = half[cs[0]] * np.abs(q) + half[cs[1]] * np.abs(p) if op is np.multiply else np.full(len(p), half[cs[0]] + half[cs[1]])
        return slack, 1e-9 * np.abs(y)
    sample = a[:64]
    rules = [((p, q), f"{cols[p]} {sign} {cols[q]}", op) for (p, q), (sign, op) in
             itertools.product(itertools.combinations(vary, 2), (("×", np.multiply), ("+", np.add)))]
    # order sheets: Units x Unit Price x (1 - Discount). The fraction column is 0 to 1 in 99% of rows, so one
    # Discount typed 25 for 0.25 doesn't hide the rule it breaks
    rules += [((p, q), f"{cols[p]} × {cols[q]}", np.multiply) for p, q in itertools.product(vary, fixed)]
    fracs = [j for j in vary if np.nanmin(a[:, j]) >= 0 and np.nanquantile(a[:, j], 0.99) < 1]
    rules += [((p, q, f), f"{cols[p]} × {cols[q]} × (1 - {cols[f]})", lambda x, y, z: x * y * (1 - z))
              for p, q in itertools.combinations([j for j in vary if j not in fracs], 2) for f in fracs]
    rules += [((x, real + k), f"{cols[x]} × {cols[real + k]}", np.multiply) for k, (x, _) in enumerate(rates)]
    for cs, said, op in rules:
        got_s = op(*(sample[:, c] for c in cs))
        hits = near(sample, got_s[:, None], cent[None, :]).mean(axis=0)
        if (r := rounded(sample, cs, op, slice(0, len(sample)))) is not None:
            tol = r[0][:, None] + own[None, :] + r[1]
            hits = np.maximum(hits, (np.abs(sample - got_s[:, None]) <= tol).mean(axis=0))
        for t in np.flatnonzero(hits >= 0.8):
            if t in cs or t >= real:
                continue
            y, got = a[:, t], op(*(a[:, c] for c in cs))
            ok = ~np.isnan(y) & ~np.isnan(got)
            # judged where the numbers aren't all zero: 0 = 0 x anything made a rule of three TV-spot columns that were 0
            # in 91% of weeks - it held in 64 of the 120 weeks with spots (real sheet, 2026-10-16)
            live = ok & ((y != 0) | (got != 0))
            # ...and a sum where every term carries weight: tornado records' sn (0/1) "= ns + f3" held in 97% of rows
            # only because f3, a third county's code, is 0 in 97.5% of them (648 Medium rows, blind round 37, AH-54).
            # A sum must also hold on the rows where none of its terms is 0: on 5 of them at least, all but 5% or one.
            # The tornado rule breaks on nearly all of f3's own rows; an honest New + Reactivated = Net adds, Reactivated
            # 0 in 80-90% of 60 months, holds on its 6-12 (a 20-row minimum there lost the rule and its slip, AH-54 review)
            full = ok & np.all([a[:, c] != 0 for c in cs], axis=0) if op is np.add else live
            rated = cs[-1] >= real
            alike = (np.abs(y[ok] - np.median(y[ok])) <= cent[t]).mean() if rated and ok.any() else 0
            need = FLAT_ROWS if set(cs) & set(fixed) else RATE_HOLDS if rated else SMALL if op is np.add else PAIR_HOLDS
            holds = lambda good: (alike < 0.95 and (good & (y != 0)).sum() >= need and (good & live).sum() >= live.sum() - max(1, 0.05 * live.sum())
                                  and (good & full).sum() >= 5 and (full & ~good).sum() <= max(1, 0.05 * full.sum()))
            good, loose = ok & near(y, got, cent[t]), False
            r = rounded(y, cs, op, slice(None))
            # rounding explains part of a total, never all of it: on a trial balance's one-sided row (debit 0.00, credit
            # 59,177.61) a product's room is half a cent x 59,177.61, so period 1-12 sat "within rounding" of 0 and held
            # as debit_total x credit_total on 577 of 602 rows, flagging the 25 two-sided ones (AH-343)
            within = good | ok & (np.abs(y - got) <= r[0] + own[t] + r[1]) & (np.abs(y - got) < np.abs(y)) if r is not None else good
            if not holds(good):  # the exact rule first; then what rounding explains, never looser than that
                good, loose = within, True
                if not holds(good):
                    continue
            elif (within & ~good).sum() >= ROUNDED:
                # ...and once the exact rule holds, a miss within that rounding is rounding where ROUNDED+ rows miss so,
                # as _totals: FGM = FGA x FG%, FG% =ROUND(FGM/FGA,3), held to the cent on 96% of a box score's rows, and
                # 17 rows with 20+ attempts missed by up to 0.0135 (51 valid cells, AH-211 episode 18); one or two such
                # misses are still each a slip
                good, loose = within, True
            if held is not None:
                # a cell is pinned where no change to it alone keeps the rule: every cell of a sum; the total of a product,
                # and a factor only where the other factors are not 0 (0 x anything is 0: Qty 0 says nothing of the price)
                rule, named = f"{cols[t]} = {said}", [cols[t], *(cols[c] for c in cs)]
                confirm(held, len(df), index[np.flatnonzero(good & live)], rule, named if op is np.add else named[:1])
                if op is not np.add:  # the factors of Units x Price x (1 - Discount): Units, Price, 1 - Discount
                    f = [a[:, c] if k < 2 else 1 - a[:, c] for k, c in enumerate(cs)]
                    for k, c in enumerate(cs):
                        if c < real:
                            others = np.all([g != 0 for m, g in enumerate(f) if m != k], axis=0)
                            confirm(held, len(df), index[np.flatnonzero(good & live & others)], rule, [cols[c]])
            def answer(i, j):  # what cell j of row i must be for the rule to hold
                with np.errstate(divide="ignore", invalid="ignore"):
                    if j == t:
                        return got[i]
                    if op is np.add:
                        return y[i] - a[i, cs[1] if j == cs[0] else cs[0]]
                    if len(cs) == 3 and j == cs[2]:  # the fraction: 1 - Total / (Units x Price)
                        return 1 - y[i] / (a[i, cs[0]] * a[i, cs[1]])
                    return y[i] / np.prod([a[i, c] if k < 2 else 1 - a[i, c] for k, c in enumerate(cs) if c != j])  # one factor: Total / the others

            def fits_with(i, j, w, t=t, cs=cs, op=op):  # the rule holds on row i with cell j set to w: to the cent, or within the columns' rounding
                row = a[i].copy()
                row[j] = w
                y1, got1 = row[t], op(*(row[c] for c in cs))
                if near(y1, got1, cent[t]):
                    return True
                if len(cs) != 2:
                    return False
                p, q = row[cs[0]], row[cs[1]]
                slack = half[cs[0]] * abs(q) + half[cs[1]] * abs(p) if op is np.multiply else half[cs[0]] + half[cs[1]]
                return bool(abs(y1 - got1) <= slack + own[t] + 1e-9 * abs(y1))

            def exactly(i, j):  # an answer that is a usual value written exactly like its column
                v, d = answer(i, j), _decimals(a[:, j])
                w = np.round(v, d)
                return bool(np.isfinite(v) and usual(j, w) and (rated and j == t or abs(v - w) < 0.01 * 10.0 ** -d + 1e-9 * abs(v)))

            def written(i, j):
                """Cell j of row i has an answer that is a usual value written like its column and makes the row add up: exactly,
                or, where the rule itself only holds within rounding, within it (so a rounded cell cannot hide a second answer)."""
                v = answer(i, j)
                return exactly(i, j) or bool(loose and np.isfinite(v) and usual(j, np.round(v, _decimals(a[:, j]))) and fits_with(i, j, np.round(v, _decimals(a[:, j]))))

            flat = bool(set(cs) & set(fixed))
            for i in np.flatnonzero(ok & ~good & ~_left_out(a, y - got, [t, *cs]) & ~restated((t, *(c for c in cs if c < real)))):
                shown = np.round(got[i], _decimals(y)) if rated or flat else got[i]
                signed = _signed({cols[j]: a[:, j] for j in (t, *cs)}) if op is np.add else None
                (rate if flat else out)[index[i]].append(
                    _added(cols[t], y[i], [cols[c] for c in cs], {cols[c]: a[i, c] for c in cs}, shown, signed, list(df.columns)) if signed
                    else Why(f"{cols[t]} {say(y[i])} does not add up: {said} = {shown:.10g}", cols[t], *(cols[c] for c in cs if c < real)))
                if flat:  # said, never solved: a VAT of 3.16 for a net of 15.83 gives 15.8, rounded off
                    continue
                if rated and any(usual(cs[0], a[i, cs[0]] * 10.0 ** k) and fits_with(i, cs[0], a[i, cs[0]] * 10.0 ** k) for k in (-3, -2, -1, 1, 2, 3)):  # a base a power of ten off explains the row better than a new rated cell: Net x10 left its Tax right
                    continue
                if rated and any(len(say(w)) == len(say(a[i, cs[0]])) and usual(cs[0], w) and fits_with(i, cs[0], w) for w in _swaps(a[i, cs[0]])):
                    continue
                cells = [j for j in (t, *cs) if j < real and not (rated and (j != t or y[i] == 0 or any(m[index[i]] for m, _ in (held or {}).get(cols[j], ()))))]
                odd = [j for j in cells if not usual(j, a[i, j])]
                # no odd cell (row 42 of a shop sheet: Total 30.93 for 7 x 2.99, every cell inside its range) is still
                # solved when exactly one cell has an answer written like its column that makes the row add up (AH-237)
                if len(odd) != 1:
                    odd = [j for j in cells if written(i, j)]
                    # two or three cells that could each be the slip: every answer goes to the user, who picks (AH-238, AH-243)
                    if 2 <= len(odd) <= 3 and all(exactly(i, j) for j in odd):
                        picks[index[i]] = {cols[j]: float(f"{np.round(answer(i, j), _decimals(a[:, j])):.10g}") for j in odd}
                if len(odd) != 1:
                    continue
                j = odd[0]
                v = answer(i, j)
                d = _decimals(a[:, j])

                fit = lambda w, i=i, j=j, fw=fits_with: fw(i, j, w)
                # the answer is the column's own rounding of the arithmetic where that holds the rule within its rounding:
                # Clicks / Impressions = 0.04405 for a CTR written to 3 places, 0.044, never the /1000 a typo pattern guessed
                if np.isfinite(v) and usual(j, np.round(v, d)) and (
                        abs(v - np.round(v, d)) < 0.01 * 10.0 ** -d + 1e-9 * abs(v) or (j != t or rated) and fit(np.round(v, d))):
                    fix[index[i]][cols[j]] = float(f"{np.round(v, d):.10g}")
                    fits[index[i]][cols[j]] = fit
    return out, fix, fits, picks, rate


def _one_edit(a, b):
    """a and b differ by one wrong letter, two neighbours swapped, or one letter typed twice ("NOTT DONE", "itraconazolle",
    4 of 9 blind misspellings, 2026-10-16). Any other added or dropped letter is left out on purpose: too often a different
    word (Laptop/Laptops, Sara/Sarah, Jon/John)."""
    long, short = (a, b) if len(a) > len(b) else (b, a)
    if len(long) == len(short) + 1:
        return any(long[k] == long[k - 1] and long[:k] + long[k + 1:] == short for k in range(1, len(long)))
    if a == b or len(a) != len(b):
        return False
    d = [k for k in range(len(a)) if a[k] != b[k]]
    return len(d) == 1 or _swapped(a, b)


def _dropped(rare, usual, vowel=False):
    """rare is usual with one letter left out inside a word ("Grmany", "parietl", "Nuclear Enrgy": 4 of 6 misspellings
    blind round 22 planted in real tables were missed, AH-23). Never a word's first or last letter (Laptop/Laptops,
    Sara/Sarah, "Phone Case"/"Phones Case": a different word or a plural) and never a space; vowel: only a, e, i, o, u.
    Measured on the 10,000 commonest English words: one inner letter dropped gives another word for 2.2% (vowel) and 5.8%
    (consonant) of 5-letter words - one wrong letter, which _one_edit allows, does for 60.8% of them."""
    if len(usual) != len(rare) + 1:
        return False
    return any(usual[:k] + usual[k + 1:] == rare and usual[k].isalpha() and usual[k - 1] not in " -" and usual[k + 1] not in " -"
               and (not vowel or usual[k] in "aeiou") for k in range(1, len(usual) - 1))


def _swapped(a, b):
    """a and b are the same letters with two neighbours swapped ("rian" for "rain")."""
    d = [k for k in range(len(a)) if len(a) == len(b) and a[k] != b[k]]
    return len(d) == 2 and d[1] == d[0] + 1 and a[d[0]] == b[d[1]] and a[d[1]] == b[d[0]]


def _misspelt(rare, usual):
    """Is rare (casefolded, 1-2 rows) a slip of usual (5+ rows, 5x as common)? 5+ letters each: one wrong letter, two
    neighbours swapped, a letter typed twice (_one_edit) or one inner letter dropped (_dropped). 4 letters: only two
    neighbours swapped (4.9% of 4-letter words have such a twin: form/from) or a vowel dropped from a 5-letter label
    ("japn" for "japan": 7.2%, plan/plain). Never one wrong letter in 4 (89%: Iran/Iraq, Mark/Mary), a consonant
    dropped (14.8%: Chad/Chard) or anything in 3 (Jon/John)."""
    # words joined by hyphens are read word by word: "Month-to-mnoth" was never read as words (blind round 36), and the
    # word that differs is judged by its own length, so a region "Russia-SW" is no slip of "Russia-SE" (round 22, AH-32).
    # So are words between any other marks: "East Aisa & Pacific", "ulrta_low_sulfur", "Irish Poundd (Punt)" were never
    # judged (blind round 1, AH-174). The marks and digits between them must agree: "Room 1" is no slip of "Room 11"
    if not (rare + usual).replace(" ", "").isalpha():
        a, b = re.split(r"([\W\d_]+)", rare), re.split(r"([\W\d_]+)", usual)
        diff = [(k, x, y) for k, (x, y) in enumerate(zip(a, b)) if x != y]  # words at even places, marks at odd
        return len(a) == len(b) and len(diff) == 1 and diff[0][0] % 2 == 0 and _misspelt(*diff[0][1:])
    word = lambda w, lo: lo <= len(w) <= 60 and w.replace(" ", "").isalpha()
    if word(rare, 5) and word(usual, 5):
        return _one_edit(rare, usual) or _dropped(rare, usual)
    if len(rare) == 4 and rare.isalpha():
        return (len(usual) == 4 and usual.isalpha() and _swapped(rare, usual)) or (
            len(usual) == 5 and usual.isalpha() and _dropped(rare, usual, vowel=True))
    return False


def _short_for(short, label):
    """Is short a short form of label (both casefolded)? See spellings()."""
    w, v = short.split(), label.split()
    if len(w) > 1:
        return len(w) == len(v) and all(b.startswith(a) for a, b in zip(w, v))
    if label.startswith(short):
        return len(short) <= 4
    # a contraction keeps the word's first and last letters (Std, Mgmt, Dept, Bldg): "Iran" is not one of "Ireland"
    rest = iter(label[1:])
    return (len(short) <= 4 and short[0] == label[0] and short[-1] == label[-1]
            and sum(ch in "aeiou" for ch in short[1:]) <= 1 and all(ch in rest for ch in short[1:]))


# a column of people's names: one-slip twins are honest there (Thomson/Thompson, Philips/Phillips, Mathew/Matthew).
# Measured on the 10,000 commonest US surnames and first names (AH-24): one inner letter dropped gives another real
# name for 21% of surnames and 37% of first names (4.8% of common words), a letter typed twice 4% and 13% (0.3%)
PERSON = {"surname", "surnames", "forename", "forenames", "firstname", "lastname", "fullname"}
# a role that is a person on its own ("Employee", "Sales Rep"): AH-24 try 1 read only "<role> name", so Employee, Patient,
# Driver, Author and Customer columns still called Thomson a misspelling of Thompson (Council A)
ROLE = {"customer", "client", "employee", "emp", "staff", "patient", "student", "pupil", "contact", "person", "member", "user",
        "owner", "manager", "author", "applicant", "candidate", "teacher", "doctor", "driver", "rep", "buyer", "player",
        "guest", "passenger", "mother", "father", "spouse", "tenant", "volunteer", "attendee", "participant", "respondent",
        "recipient", "sender", "holder",
        # AH-26 (Council A, AH-24 try 2: these still called Thomson a misspelling of Thompson)
        "physician", "nurse", "assignee", "salesperson", "athlete", "coach", "instructor", "reviewer"}
# "<this> name" is a person's; on their own these are often not ("Agent" is a browser's in a log, a "Partner" a company)
PERSON_NAME = ROLE | {"first", "last", "given", "family", "middle", "full", "maiden", "nick", "christian", "legal", "preferred",
                      "agent", "seller", "parent", "partner", "donor"}
# a winner, a champion, a laureate or a rider is a person only beside a person's age, sex or birth date, like a plain
# "Name": a Tour de France winner (age, born) and a Nobel laureate (gender, birth_date) are people (blind round 23 called a
# winner's name a misspelling), but a World Cup's winner is a country, an election's a party, a product test's a phone and
# an insurance policy's rider a cover ("Accidentl Death"): all silenced as people (AH-32 review)
BESIDE = {"winner", "winners", "champion", "champions", "laureate", "laureates", "rider", "riders"}
# a customer or client that is a company: its names are checked like any label
COMPANY = {"inc", "ltd", "llc", "llp", "corp", "corporation", "co", "company", "gmbh", "plc", "group", "pty", "ag", "sa", "bv"}


# a person's age, in years: "Age", "Age (years)", "Patient age". A stock's "Age (days)" or "Stock age" is not (AH-26)
YEARS = {"age", "years", "year", "yrs", "yr", "in"}


def _person_name(col, columns, labels):
    """A column of people's names: Surname, LastName, "First name", "Customer name", "Name of patient", "Name (Last,
    First)", a role on its own ("Employee", "Sales Rep") unless its labels are companies, and a plain "Name" only beside a
    person's age, sex or birth date (Titanic): on its own it named products, cities, car models and airports (Council A:
    all 3 plain "name" columns in blind round 22's 59 real tables). "Product name", "Company name", "City" are labels."""
    w = fairness._words(col)
    if PERSON & set(w):
        return True

    role = len(w) <= 2 and set(w) & BESIDE and set(w) <= BESIDE | {"name", "names"}

    def personal(c):
        cw = fairness._words(c)
        if set(cw) & {"sex", "gender", "dob", "birth", "birthday", "birthdate"}:
            return True
        # ...or, for a Rider, Winner or Champion, a column that is a nationality and nothing else: a cyclist roster (Rider,
        # Team, Nationality) called "Thomson" a misspelling of "Thompson" (AH-51). Not for a plain "Name": a ship's
        # beside its flag's Nationality, a dish's beside its cuisine's, lost their spelling check; nor "Host nationality"
        # beside a World Cup's winners (AH-51 review). A "Country" alone is a place
        if role and cw in (["nationality"], ["nationalities"], ["citizenship"]):
            return True
        return "age" in cw and (set(cw) <= YEARS or (len(cw) == 2 and cw[1] == "age" and cw[0] in ROLE))
    if w in (["name"], ["names"]) or role:
        return any(personal(c) for c in columns if c != col)
    named = bool(w) and w[-1] in ("name", "names") and len(w) > 1 and w[-2] in PERSON_NAME
    named |= len(w) > 1 and w[0] in ("name", "names") and (w[1] in PERSON_NAME or w[1:2] == ["of"] and w[2:3] and w[2] in PERSON_NAME)
    if named:
        return True
    if w and len(w) <= 2 and (w[-1] in ROLE or w[-2:] == ["assigned", "to"]):
        companies = sum(bool(set(fairness._words(v)) & COMPANY) for v in labels)
        return companies < max(1, len(labels) / 10)
    return False


USUAL = 2000  # the commonest labels a misspelling guess compares with: bounds the work on a crafted list, in count order


def spellings(df, column_types, skip):
    """Same category typed differently ("Sales" / "sales " / "SALES"): a stray space splits SUMIFS, COUNTIF and pivots (they ignore case).
    Only case/space differences, only in category-like columns (<= 50 distinct). Every spelling but the right one is
    flagged, however common ("employed" 77 times next to "Employed" 82): the right one is written like the column's other
    labels (capitalised or not), then the most common. A common second spelling in the column's own style is one note
    for the column (AH-64). Plus possible misspellings: a rare word (1-2 times) one slip from
    a usual one (5+ times and 5x as common): one letter wrong, two swapped, one typed twice or one dropped inside a word,
    both 5+ letters; at 4 letters only a swap or a dropped vowel (_misspelt) - no digits ("A101"/"A102" are codes), no
    short names (Mark/Mary). -> (reasons, {col: usual spelling}, misspelling reasons (worth a check, not "wrong"),
    {col: usual spelling} for misspellings - a guess, never auto-fixed, {col: usual} when 5x as common - auto-fixable)."""
    n = len(df)
    out, fix, missed = [[] for _ in range(n)], [{} for _ in range(n)], [[] for _ in range(n)]
    maybe, exact = [{} for _ in range(n)], [{} for _ in range(n)]
    for col, t in column_types.items():
        if t != "text":
            continue
        s = df[col][~skip].dropna().astype(str)
        # formula-like text is never a "spelling": Excel reads a full-width ＝ as = too (AH-160: its capitals fix was a formula)
        s = s[(s.str.strip() != "") & ~s.str.lstrip().str[:1].isin(FORMULA_START)]
        # category-like: 50 labels; and for a misspelling guess (below), any number that repeat 10 times each on average -
        # 68 countries over 2,530 bars of chocolate hid "Frnace", 51 menu items over 4,622 orders "Chiken Bowl" (blind
        # rounds 36 and 23, AH-32), and past 200 labels "Hoorror", "Abgentina", "Bankign" (blind round 2, AH-178). Not
        # for capitals: 1,222 Medium rows of "Yes"/"yes" and "9th place Match" came with it
        many = s.nunique() > 50
        if many and len(s) < 10 * s.nunique():
            continue
        keys = s.map(lambda v: " ".join(v.split()).casefold())
        capital = lambda v: v.strip()[:1].isupper()
        shouted = lambda v: v.isupper()
        labels = list(s.drop_duplicates())
        up = sum(map(capital, labels))
        caps = up >= len(labels) / 2  # the column's style: most labels start with a capital
        # ...and a style only when 2/3 of the labels share it: codes (domus, New, MusCal, aim82NM) have none, and "Misc" 38
        # times beside "misc" 207 was "off style", a card a row auto-applied (blind round 2, AH-177)
        styled = max(up, len(labels) - up) >= 2 * len(labels) / 3
        rights, spelt = {}, {}  # label -> its right spelling; label -> {raw spelling: rows}
        for raw, c in s.value_counts().items():  # one count per column, not per label: 400 columns took 20 s (2026-10-16)
            spelt.setdefault(" ".join(raw.split()).casefold(), {})[raw] = c
        for key, counts in spelt.items():
            right = rights[key] = max(counts, key=lambda v: (capital(v) == caps and v == " ".join(v.split()), counts[v]))
            if NO_VALUE_WORD.fullmatch(key):  # "NA" beside "na" both say no value: 3,213 Medium rows on one real table (AH-142)
                continue
            for raw, c in counts.items():
                if raw == right or many:
                    continue
                # a second spelling the source writes 5+ times, itself in the column's style (capitalised like it, clean
                # spaces), is its way of writing: "Collins glass" 150 times beside "Collins Glass" 200 was 150 Medium
                # rows (round 38, AH-64). One note for the column, both spellings and their counts; a rare one, or one
                # off the column's style ("employed" 77 times beside "Employed" 82), is still each a slip. A count, not
                # a share: on the round 22-38 sheets every such variant written 4+ times was the source's own, however
                # rare beside the usual one (wildlife strikes' ARRIVAL 7 of 20,000, cocktails' Highball Glass 75 beside
                # 302, under AH-64's third), and one written 2-4 times stays a slip to check (AH-67)
                # also one note, written 5+ times: more often than the "right" one (LazyData "true" 5,156 beside "TRUE"
                # 790: each card rewrote a correct cell to the minority's form), or only its spaces differ (shelter
                # color1 "brown " 2,415 beside "brown" 4,482, from a split): 21,572 Medium rows on 16 of 323 real tables (AH-142)
                if c >= 5 and (not styled or capital(raw) == caps and raw == " ".join(raw.split()) or c >= counts[right]
                               or raw.split() == right.split()):
                    missed[s.index[s == raw][0]].append(Why(f'{col} is written "{_short(raw)}" {c} times and "{_short(right)}" '
                                                            f'{counts[right]} time{"s" * (counts[right] > 1)} (same word, different capitals/spaces)', col))
                    continue
                for i in s.index[s == raw]:
                    out[i].append(Why(f'{col} "{_short(raw)}" looks like "{_short(right)}" (same word, different capitals/spaces)', col))
                    if shouted(right) and not shouted(raw):
                        continue
                    fix[i][col] = right
                    if counts[right] >= 5 * c:  # auto-fix only when the right spelling is plainly the usual one
                        exact[i][col] = right
        cnt = keys.value_counts()
        if _person_name(col, column_types, labels):  # capitals/spaces of the very same name above, never a guess at another name (AH-24)
            continue
        # 3 letters only in a closed set: 16% of the 664 three-letter words among the 10,000 commonest have a swap twin
        # (own/won), so "Yse" once beside "Yes" 20+ times in a column of 6 labels or fewer, never an open list (AH-139)
        three = lambda r, u, c, m: len(cnt) <= 6 and c == 1 and m >= 20 and len(r) == len(u) == 3 and r.isalpha() and _swapped(r, u)
        # over 60 characters is a note, not a label: crafted 32,000-character labels took 58 s here (council, 2026-10-16)
        # Every slip _misspelt and three allow is one letter changed, swapped, added or dropped, so the two labels share
        # a spelling with one letter left out: only those are compared. Every rare label against every usual one grew
        # with the square of the labels once the 200-label cap went (5,000 x 5,000 crafted: minutes, AH-178), and the
        # commonest USUAL usual labels bound what is kept
        usual_ = [(u, m) for u, m in cnt.items() if m >= 5 and len(u) <= 60][:USUAL]
        near = collections.defaultdict(list)  # a spelling with at most one letter left out -> the usual labels it comes from
        for r, (u, _) in enumerate(usual_):
            for v in {u, *(u[:k] + u[k + 1:] for k in range(len(u)))}:
                near[v].append(r)
        for rare, c in cnt[cnt <= 2].items():
            if NO_VALUE_WORD.fullmatch(rare) or len(rare) > 60:  # "Blank" is no race, never a misspelling of "Black" (AH-50)
                continue
            ranks = sorted({r for v in {rare, *(rare[:k] + rare[k + 1:] for k in range(len(rare)))} for r in near.get(v, ())})
            usual = next((u for u, m in (usual_[r] for r in ranks) if m >= 5 * c
                          and (_misspelt(rare, u) or three(rare, u, c, m))), None)
            if usual is None:
                continue
            word = s[keys == usual].value_counts().index[0]  # how the usual one is usually written
            for i in keys.index[keys == rare]:
                missed[i].append(Why(f'{col} "{_short(s[i])}" looks like a misspelling of "{_short(word)}"', col))
                maybe[i][col] = word
        if many:  # past 50 labels the misspelling guess alone (see the cap above)
            continue
        # a short form of exactly one other label (5+ rows, 2+ letters longer): its start ("EMP" for "Employed"), each
        # word's start ("In Prog" for "In Progress"), or a contraction ("Std" for "Standard": same first letter, the rest
        # in order, at most one vowel - "Fee" is not short for "Free")
        # A whole word of another label is a label of its own: Periode "II" next to "II-III?" (blind real sheet, 123
        # correct cells offered "II-III?", 2026-10-16), "Pen" next to "Pen Set"
        # ...words split at any mark: "mm" is a word of "mm_prediction_random_forest", no short form of it (AH-177)
        tokens = collections.Counter(w for u in cnt.index for w in set(re.split(r"[\W_]+", u)))
        whole = lambda short: tokens[short] > 1  # a word of some other label too, not only of itself
        for short in cnt.index:
            # a short form is the rarer spelling - the full label at least twice as common: "CAF" (51 rows) is not short
            # for "CONCACAF" (30), nor "VI" for "VIII" - 71 cards would have overwritten correct labels (real sheets, 2026-10-16)
            longer = [u for u, m in cnt.items() if m >= max(5, 2 * cnt[short]) and len(u) >= len(short) + 2 and _short_for(short, u)]
            if 2 <= len(short.replace(" ", "")) <= 6 and short.replace(" ", "").isalpha() and len(longer) == 1 and not whole(short) \
                    and not NO_VALUE_WORD.fullmatch(short):
                for i in keys.index[keys == short]:
                    missed[i].append(Why(f'{col} "{_short(s[i])}" looks like a short form of "{_short(rights[longer[0]])}"', col))
                    maybe[i][col] = rights[longer[0]]
        # a label written in lowercase where the column's 3+ other labels all start with a capital ("retired" next to
        # "Employed", "Unemployed"): sorts and reads as a different label in a pivot
        if len(cnt) >= 4:
            for key, right in rights.items():
                if right.islower() and right.replace(" ", "").replace("-", "").isalpha() and all(
                        capital(r) for k, r in rights.items() if k != key):
                    for i in keys.index[keys == key]:
                        missed[i].append(Why(f'{col} "{_short(s[i])}" is lowercase where the column\'s other labels are capitalised', col))
                        maybe[i][col] = right[:1].upper() + right[1:]
    return out, fix, missed, maybe, exact


ORDER_ROWS = 1000  # rows with both filled before an order is judged: blind round 2's probe of 42 real tables found the
# planted swaps and 1 false row from 1,000 rows, about 25 false rows from 100 (AH-178)
# Only headers that name an order are judged (AH-178 fix round 1): any two neighbours that merely sat in order on 99.9% of
# rows were judged, and blind rounds 2-3 got about 60 false Medium rows from unrelated pairs (UFC's b_draw under b_wins,
# hotels' booking_changes under agent and required_car_parking_spaces under adr, age under height, lng under lat).
# Two headers name an order when their words are the same but one each, and those two are (low end, high end) here,
# or ranks that climb (10th < 90th, p10 < p90, q1 < q3, Quantile 25 < Quantile 75); the order is the one the words give
LOWS, MIDS, HIGHS = {"min", "minimum", "lowest", "low"}, {"avg", "average", "mean", "median"}, \
    {"max", "maximum", "top", "peak", "highest", "high"}
ORDER_WORDS = {("min", "max"), ("minimum", "maximum"), ("low", "high"), ("lowest", "highest"), ("lower", "upper"),
               ("lo", "hi"), ("start", "end"), ("begin", "end"), ("first", "last"), ("earliest", "latest"), ("from", "to"),
               ("open", "high"), ("close", "high"), ("low", "open"), ("low", "close")} \
    | set(itertools.product(LOWS, MIDS)) | set(itertools.product(MIDS, HIGHS))
ORDER_VOCAB = {w for pair in ORDER_WORDS for w in pair}
# A number is a rank only when it says so (AH-178 fix round 2): an ordinal (10th), a tag (p10, q3, pct25) or a header that
# says quantile; a plain number (Sales 2019/Sales 2020, Score 1/Score 2) is a growth series or two scores, no order
RANK = re.compile(r"(p|q|pct)?(\d{1,9})(st|nd|rd|th)?")  # 9 digits at most: int() refuses a 4,300-digit run
QUANTILE = {"percentile", "percentiles", "quantile", "quartile", "decile", "pctile", "centile"}
ORDER_COLS, ORDER_PAIRS = 300, 100  # in sheet order: a crafted wide sheet costs at most 300 columns' headers, 100 pairs


def _order_words(col):
    """'Hourly 10th Percentile' -> ['hourly', '10th', 'percentile']; 'minTemp' -> ['min', 'temp']: camelCase and any
    mark split words, digits kept. A header of over 8 words names no order (and a 100,000-character one costs nothing)"""
    w = re.findall(r"[a-z]*\d+(?:st|nd|rd|th)?|[a-z]+", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(col)).lower())
    return w if len(w) <= 8 else []


def _names_order(x, y):
    """Do header words x name the low end of an order whose high end y names?"""
    diff = [(p, q) for p, q in zip(x, y) if p != q]
    if not x or len(x) != len(y) or len(diff) != 1:
        return False
    p, q = diff[0]
    m, n = RANK.fullmatch(p), RANK.fullmatch(q)
    if (p, q) in ORDER_WORDS:
        return True
    return bool(m and n and m[1] == n[1] and int(m[2]) < int(n[2]) and (m[1] or m[3] and n[3] or QUANTILE & set(x)))


def order(df, column_types, skip):
    """A number column at most another on every other row (max(2, 0.1%) rows may break it), their headers naming the
    order and their values meeting where it holds: the row where it is above (a 10th percentile above its 90th, a Low
    above its High). Which of the two cells is wrong is unknown, so never a fix."""
    out = [[] for _ in range(len(df))]
    words = {c: _order_words(c) for c, t in column_types.items() if t == "number"}
    cols = [c for c, w in words.items() if any(x in ORDER_VOCAB or RANK.fullmatch(x) for x in w)][:ORDER_COLS]
    pairs = (p for p in itertools.permutations(cols, 2) if _names_order(words[p[0]], words[p[1]]))
    for lo, hi in itertools.islice(pairs, ORDER_PAIRS):
        u, v = (pd.to_numeric(df[c], errors="coerce").to_numpy(float) for c in (lo, hi))
        both = ~skip & ~np.isnan(u) & ~np.isnan(v)
        if both.sum() < ORDER_ROWS:
            continue
        above, holds = both & (u > v), both & (u <= v)
        if 0 < above.sum() <= max(2, 0.001 * both.sum()) and u[holds].max() > v[holds].min():
            for i in np.flatnonzero(above):
                out[i].append(Why(f"{lo} {say(df[lo].iat[i])} is above {hi} {say(df[hi].iat[i])}, where {lo} is at "
                                  f"most {hi} on {holds.sum()} of {both.sum()} rows", lo, hi))
    return out


DATE_COLS = 20  # date columns whose pairs are read, in sheet order: a crafted wide sheet stays fast
DATE_ROWS = 50  # rows with both dates before an order between two date columns is read: the same bar as a check's 50


def date_order(df, column_types, skip, far, records=None):
    """AH-198: two date columns where one is on or after the other on every row but max(1, 0.1%), their dates meeting
    where it holds (a sample resulted on or after it was drawn, delivered on or after it shipped): a row where it comes
    before is a contradiction. Which date is wrong is unknown, unless one column is the sheet's own order (its dates
    never go back down the rows, at most the same few) and this row keeps that order: then the other is named alone. Two
    breaks in 64 or 1,181 rows were a medicines register's re-examined opinions, honest. A date already far outside its
    column (far) is that date's slip, said once. AH-253: where the one date named, read with day and month swapped, puts
    the pair in order, the sentence says so and the card offers it as a question. records: see _odd_line.
    -> (reasons per row, {column: the swapped date} per row)"""
    out, maybe = [[] for _ in range(len(df))], [{} for _ in range(len(df))]
    cols = [c for c, t in column_types.items() if t == "date"][:DATE_COLS]
    odd = _odd_line(df, records or {}, cols)
    when = {c: pd.to_datetime(df[c], errors="coerce", utc=True).where(~skip) for c in cols}  # utc: a +02:00 beside a plain date
    # AH-210: a date already far outside its column is that date's slip, never a row against the order: a checkout typed
    # in 2125 made "returned before checked out" a second break, and the real one went unsaid (3 of 4 tuning episodes)
    off = {c: np.array([any(c in r.cols for r in said) for said in far], bool) for c in cols}
    broken = []  # (row, a, b, sentence, the cells named)
    for a, b in itertools.permutations(cols, 2):
        u, v = when[a], when[b]
        both = (u.notna() & v.notna()).to_numpy() & ~off[a] & ~off[b]
        if both.sum() < DATE_ROWS:
            continue
        before, holds = both & (v < u).to_numpy(), both & (v >= u).to_numpy()
        if not 0 < before.sum() <= max(1, 0.001 * both.sum()) or not u[holds].max() > v[holds].min():
            continue
        for i in np.flatnonzero(before):
            named = [c for c in (b, a) if not _in_order(when[c], i, before.sum())] or [b, a]
            broken.append((i, a, b, f"{b} {v.iat[i]:%Y-%m-%d} is before {a} {u.iat[i]:%Y-%m-%d}, where {b} is on or after {a} "
                                    f"on {holds.sum()} of {both.sum()} rows", named))
    # AH-210: one slip changes one date: the date of the row that breaks its order with more of the row's other dates
    # than its partner does is the odd one (a ticket closed a month before it was opened and first answered), named alone
    hits = collections.Counter((i, c) for i, a, b, *_ in broken for c in (a, b))
    for i, a, b, text, named in broken:
        if hits[i, a] != hits[i, b]:
            named = [a if hits[i, a] > hits[i, b] else b]
        # AH-211: ...and so is the one that also differs from its own record's other lines, where every record shares that
        # date (a report's Submitted date, a day before its expense and a month before the report's other line)
        elif len(named) == 2 and len(lone := [c for c in named if odd[c][i]]) == 1:
            named = lone
        fits = [(c, w) for c in named if (w := _swap(when[c].iat[i])) is not None
                and (w >= when[a].iat[i] if c == b else w <= when[b].iat[i])]
        if len(fits) == 1:
            c, w = fits[0]
            text += f", but read with day and month swapped, {c} is {_iso(w)}, which is on or {'after' if c == b else 'before'} {a if c == b else b}"
            maybe[i][c] = _as_typed(df, c, i, w)
        out[i].append(Why(text, *named))
    return out, maybe


def _odd_line(df, records, cols):
    """AH-211: {column: per row, its value differs from another line of its record}, for a column every record of 2+
    lines (RECORDS+ of them) writes once but max(1, 1%), as same_in_record reads one, besides the row's own record (the
    slip being judged: a report submitted early and another late were 2 of 165, episode 19); all False for any other
    column. A record of 2 lines cannot say which line is odd: only a second contradiction (date_order's) can."""
    out = {c: np.zeros(len(df), dtype=bool) for c in cols}
    for run in records.values():
        keep = run >= 0
        for c in cols:
            v = pd.Series(df[c].astype(str).str.strip().where(~_blank(df[c])).to_numpy(object)[keep])
            kinds = v.groupby(run[keep]).nunique(dropna=False)
            if len(kinds) >= RECORDS and (kinds > 1).sum() - 1 <= max(1, 0.01 * len(kinds)):
                out[c][np.flatnonzero(keep)[np.isin(run[keep], kinds.index[kinds > 1])]] = True
    return out


def _in_order(d, i, slack):
    """d's dates never go back down the rows (at most `slack` times: the rows a contradiction may hold), and row i keeps
    to that order: the column the sheet is sorted by, its date on row i not the odd one."""
    x = d.dropna()
    if (x.diff() < pd.Timedelta(0)).sum() > slack:
        return False
    k = x.index.get_loc(d.index[i])
    return (k == 0 or x.iat[k - 1] <= x.iat[k]) and (k == len(x) - 1 or x.iat[k] <= x.iat[k + 1])


def _swap(t):
    """t read with its day and month the other way round: none where that is no month (a day over 12). 04-04 swaps to
    itself, which never fits where it did not."""
    return t.replace(month=t.day, day=t.month) if t.day <= 12 else None


def _iso(t):
    return f"{t:%Y-%m-%d}" + ("" if t == t.normalize() else f" {t:%H:%M:%S}")


def _as_typed(df, c, i, w):
    """The swapped date w as the cell writes its dates: a text "03/04/2024" gets "04/03/2024" back, never ISO in a column
    of another form; a real date cell (the pane sends it as ISO) gets ISO."""
    m = re.fullmatch(r"(\d{1,2})([/.-])(\d{1,2})([/.-].*)", str(df.attrs.get("written", {}).get(c, {}).get(i, "")))
    return f"{m[3]}{m[2]}{m[1]}{m[4]}" if m else _iso(w)


def _grouped(s):
    """A text column the sheet is grouped by: each value in one run down the sheet, 2+ rows each on average (a column of
    one value never changes, so never splits a step down)."""
    v = s[~_blank(s)].astype(str).str.strip()
    runs = int((v != v.shift()).sum())
    return v.nunique() <= len(v) / 2 and runs == v.nunique()


SWAP_ROWS = 8


def date_swaps(df, column_types, skip, offered, records, computed):
    """AH-253: a US date read the other way round (March 4 typed as April 3) is still a real date. In a column sorted by
    date but for one, a date out of order that would sit between its neighbours with day and month swapped is that slip:
    one date out of order is sorted, two are no order at all. The day and the month of the date as the column read it, so
    a day-first column is judged by its own reading. With one step down in the whole column, a date that fits between its
    neighbours is the only one that can be the odd one. A step down where a group column changes is the next group
    starting (Store A's last day, then Store B's first), never a slip; an order's lines (records) are no group, so the
    slip on an order's last line is still asked. A step whose one fit date_order already offered a swap for (offered) is
    that slip, said once: its other side is never offered in its place. A formula's dates are never read (AH-292).
    -> (reasons per row, {column: the swapped date} per row)"""
    out, maybe = [[] for _ in range(len(df))], [{} for _ in range(len(df))]
    for c in [c for c, t in column_types.items() if t == "date"][:DATE_COLS]:
        x = pd.to_datetime(df[c], errors="coerce", utc=True).where(~skip & ~computed.get(c, np.zeros(len(df), bool))).dropna()
        if len(x) < SWAP_ROWS:
            continue
        down = np.flatnonzero(np.diff(x.astype("int64").to_numpy()) < 0)
        if len(down) != 1:
            continue
        p, q = x.index[down[0]], x.index[down[0] + 1]
        if any(df.at[p, g] != df.at[q, g] for g, t in column_types.items() if t in ("text", "id") and g not in records and _grouped(df[g])):
            continue
        fit = []
        for j in (down[0], down[0] + 1):
            if 0 < j < len(x) - 1 and (w := _swap(x.iat[j])) is not None and x.iat[j - 1] <= w <= x.iat[j + 1]:
                fit.append((j, w))
        if len(fit) == 1 and c not in offered[x.index[fit[0][0]]]:
            j, w = fit[0]
            i = x.index[j]
            out[i].append(Why(f"{c} {_iso(x.iat[j])} is out of order in a column that is otherwise sorted, but read with day and "
                              f"month swapped, {c} is {_iso(w)}, which fits between {_iso(x.iat[j - 1])} and {_iso(x.iat[j + 1])}", c))
            maybe[i][c] = _as_typed(df, c, i, w)
    return out, maybe


BALANCE_COLS = 40  # number columns whose pairs are summed per record, in sheet order: a crafted wide sheet stays fast
RECORDS = 20  # records of 2+ lines a column must hold before its lines are read as one record's
HOMEWORK_RECORDS = 5
ENTRY_MIN = 3
ENTRY_OFF = 0.5


def _need(column_types):
    return HOMEWORK_RECORDS if ledger_pair(column_types) else RECORDS


def _records(df, column_types, skip, need=None):
    """Text or id columns that split a record over lines (a journal entry, an order's items): each value's rows one run
    down the sheet, `_need` values on 2+ rows (or need), at most 10 rows each in the middle, half the rows in such a run. -> {column:
    run number per row, -1 where none}. The first 64 such columns in sheet order: a crafted wide sheet stays fast."""
    out = {}
    need, pair = need or _need(column_types), ledger_pair(column_types) or ()
    for c in [c for c, t in column_types.items() if t in ("text", "id") or t == "number" and pair and c not in pair][:64]:
        if len(out) == 3:  # a sheet has one record column, two at most (an order and its invoice): 3 bounds the work
            break
        v = df[c].astype(str).str.strip().where(~skip & ~_blank(df[c]))
        if v.isna().all():
            continue
        start = (v != v.shift()).cumsum().where(v.notna())
        runs = start.groupby(v).nunique()
        size = v.value_counts()
        multi = size[size >= 2]
        if (runs > 1).any() or len(multi) < need or multi.median() > 10 or multi.sum() < 0.5 * (~skip).sum():
            continue
        out[c] = np.where(v.isin(multi.index), start.fillna(-1), -1).astype(int)
    return out


def _books(df, column_types, skip, records, computed):
    """AH-386: `_balanced` of the records, and of a journal's entries (`_entries`), which need only ENTRY_MIN of them,
    and may be off in ENTRY_OFF of them: an entry is a unit that must balance, whatever the other entries do."""
    entries = {g: run for g, run in _entries(df, column_types, skip).items() if g not in records}
    return (_balanced(df, column_types, skip, records, computed)
            + _balanced(df, column_types, skip, entries, computed, ENTRY_MIN, ENTRY_OFF))


ENTRY_HEAD = re.compile(r"(?i)(?<![a-z])(je|jv|entry|journal|voucher|(txn|transaction)[\W_]*(id|no|num|number))(?![a-z])")
ENTRY_ID = re.compile(r"[A-Za-z]{1,4}[-_ #./]?\d+")


def _entry_ids(df, column_types, skip):
    """AH-403: in a sheet with a Debit/Credit pair, the first column whose header names an entry (je_number, Entry No,
    Voucher) or whose every value is an entry number (JE-101), each value one run of lines as `_records` reads them,
    ENTRY_MIN of them on 2+ lines. -> {column: run number per row, -1 where none}, or {}."""
    pair = ledger_pair(column_types)
    for c in [c for c, t in column_types.items() if t in ("text", "id", "number") and c not in (pair or ())][:64] if pair else ():
        v = df[c][~skip & ~_blank(df[c])].astype(str).str.strip()
        if (ENTRY_HEAD.search(str(c)) or len(v) and v.str.fullmatch(ENTRY_ID).all()) and (run := _records(df, {c: "text"}, skip, ENTRY_MIN)):
            return run
    return {}


def _entries(df, column_types, skip):
    """AH-386: a journal's entries where only the first line of each carries a date or number of its own (a textbook's
    Date, filled on the entry's first line and empty on the lines under it): the first column, left of the pair, filled on
    ENTRY_MIN or more lines but not all, whose first line is filled. AH-403: the entries `_entry_ids` names come first: a
    posted journal of 4 entries had its memo, filled on some lines, read as the entries. -> {column: run number per row,
    -1 on a skipped row}, like `_records`, or {}."""
    if ids := _entry_ids(df, column_types, skip):
        return ids
    pair = ledger_pair(column_types)
    live = ~skip
    for c in [c for c in df.columns if c != "source_file" and c not in (pair or ())][:64] if pair else ():
        start = (~_blank(df[c]) & live).to_numpy()
        if live.any() and start[np.argmax(live)] and ENTRY_MIN <= start.sum() < live.sum():
            return {c: np.where(live, np.cumsum(start), -1).astype(int)}
    return {}


def _agreeing(df, column_types, skip, records, computed):
    """AH-386: the rows whose debits equal their credits, and so need no other proof that an amount is honest: the lines of
    each entry that adds up (`_balanced`), or, where the sheet has no entries to read, every row when its whole Debit column
    equals its whole Credit column (a trial balance), both over lines that are no total. -> bool per row."""
    out = np.zeros(len(df), bool)
    for g, run, a, b, _, ta, tb in (books := _books(df, column_types, skip, records, computed)):
        out |= np.isin(run, ta.index[(ta - tb).round(6).abs() < 0.005])
    if not books and (pair := ledger_pair(column_types)):
        lines = ~skip & ~df.index.isin(df.attrs.get("total_rows", ()))
        x = {c: pd.to_numeric(df[c], errors="coerce")[lines] for c in pair}
        if min(x[pair[0]].notna().sum(), x[pair[1]].notna().sum()) >= 1 and abs(x[pair[0]].sum()) > 0.005 and abs(x[pair[0]].sum() - x[pair[1]].sum()) < 0.005:
            out |= lines
    return out


def _shown(v):
    """A cell as a sentence quotes it: a date as its day, a number as typed, text cut short."""
    return f"{v:%Y-%m-%d}" if isinstance(v, pd.Timestamp) else say(v) if pd.api.types.is_number(v) else _short(v)


def same_in_record(df, column_types, skip, records, computed=()):
    """AH-198: a column the same on every line of a record (an entry's posting date), in every record of 2+ lines but
    max(1, 1%): the one line of a record of 3+ that differs from its other lines, which agree, is wrong (a journal
    entry's third line posted two weeks earlier). Never the record's own column, one that differs in many, a formula's
    (its inputs are judged) nor a blank (the blanks check judges those)."""
    out = [[] for _ in range(len(df))]
    for g, run in records.items():
        keep = run >= 0
        for c in [c for c in df.columns if c != g and c in column_types and c not in computed][:200]:
            v = df[c].astype(str).str.strip().where(~_blank(df[c])).to_numpy(object)
            v[pd.isna(v)] = None
            per = pd.Series(v[keep]).groupby(run[keep])
            kinds = per.nunique(dropna=False)
            off = kinds.index[kinds > 1]
            if len(kinds) < RECORDS or len(off) > max(1, 0.01 * len(kinds)) or pd.Series(v[keep]).nunique() < 2:
                continue
            for r in off:
                rows = np.flatnonzero(run == r)
                counts = collections.Counter(v[rows])
                (usual, _), *rest = counts.most_common()
                if len(rows) >= 3 and len(rest) == 1 and rest[0][1] == 1 and None not in counts:
                    i = next(i for i in rows if v[i] != usual)
                    out[i].append(Why(f"{c} {_shown(df[c].iat[i])} differs from the other lines of {g} "
                                      f"{_short(df[g].iat[i])}, which all have {_shown(df[c].iat[rows[0] if rows[0] != i else rows[1]])}", c))
    return out


KEY_GROUPS = 10  # groups of 2+ rows a key must hold before a column is read as one value for each of them
KEY_OFF = 0.05  # ...and at most max(1, this share) of its groups of 2+ rows with more than one value
KEY_CAP = 2  # ...and never more than 2: an id whose 1,526 items kept 5 second names, a player id 173 positions, an
# album id 122 featured artists, is how those tables are, never 173 slips (public tables, AH-198 fix round 2)
KEYS = 8  # key columns read, in sheet order, each against the first 64 columns: a crafted wide sheet stays fast


def same_by_key(df, column_types, skip, computed):
    """AH-198 fix round 2: a column one value for each value of a key column (a part's unit cost, an account's name, a
    child's level under its parent) in all but max(1, KEY_OFF), at most KEY_CAP, of the key's KEY_GROUPS+ groups of 2+
    rows: in a group with one other value, written once against 2+ rows that agree, that cell is wrong (a part costed
    0.4 on one line of its 12, 0.04 on the rest). The key a code; never a blank or a word for no value, a formula's
    cell, a column of 2 values (a flag), a key whose values each sit in one run (a record's lines: same_in_record
    reads those, from 20 records) nor a protected key."""
    out = [[] for _ in range(len(df))]
    prot = set(fairness.protected(column_types))
    cols = [c for c in column_types][:64]
    said = {c: df[c].astype(str).str.strip().where(~skip & ~_blank(df[c])) for c in cols}
    # a key is a code (P-10222, 2000, S01-101: 90% of its values with a digit and no space): a name is no key, two people
    # or two carousels share one, nor a date, which two presidents' nominations shared (public tables, AH-198 fix round 2)
    code = lambda v: v.str.contains(r"\d").mean() >= 0.9 and not v.str.contains(r"\s").mean() > 0.1 \
        and not v.str.fullmatch(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}").mean() > 0.1
    keys = [k for k, t in column_types.items() if t in ("text", "id") and k not in prot and k in said
            and said[k].notna().any() and code(said[k].dropna())]
    said = {c: v.where(~v.fillna("").str.fullmatch(NO_VALUE_WORD)) for c, v in said.items()}  # "NA", "-", Unknown: no value
    found = 0
    for k in keys:
        if found == KEYS:
            break
        kc = pd.factorize(said[k])[0]
        size = np.bincount(kc[kc >= 0]) if (kc >= 0).any() else np.zeros(0, int)
        at = kc[kc >= 0]
        runs = np.bincount(at[np.r_[True, at[1:] != at[:-1]]], minlength=len(size))  # each value's runs down the sheet
        if (size >= 2).sum() < KEY_GROUPS or (runs == 1).all():  # one run each: a record's lines, same_in_record's
            continue
        found += 1
        for a in cols:
            if a == k or said[a].nunique() < 3:
                continue
            ac = pd.factorize(said[a])[0]
            both = (kc >= 0) & (ac >= 0) & ~computed.get(a, np.zeros(len(df), bool))
            pair = pd.DataFrame({"k": kc[both], "a": ac[both], "i": np.flatnonzero(both)})
            n = pair.groupby("k")["a"].agg(["size", "nunique"])
            multi = n[n["size"] >= 2]
            off = multi.index[multi["nunique"] > 1]
            if len(multi) < KEY_GROUPS or len(off) > min(KEY_CAP, max(1, KEY_OFF * len(multi))):
                continue
            for g in off:
                rows = pair[pair["k"] == g]
                counts = rows["a"].value_counts()
                if len(counts) != 2 or counts.iloc[1] != 1 or counts.iloc[0] < 2:
                    continue
                i = int(rows["i"][rows["a"] == counts.index[1]].iloc[0])
                usual = df[a].iat[int(rows["i"][rows["a"] == counts.index[0]].iloc[0])]
                out[i].append(Why(f"{a} {_shown(df[a].iat[i])} differs from the other {counts.iloc[0]} rows of {k} "
                                  f"{_short(df[k].iat[i])}, which all have {_shown(usual)} ({a} is one value for each {k} "
                                  f"in {(multi['nunique'] == 1).sum()} of {len(multi)})", a))
    return out


STEADY = 1.2  # a record's values this close (largest over smallest) are one entity's own size: a subject's weight
READ_BACK = 1.05  # a value one slip reads back inside its record's range, give or take 5%
# a decimal point or zeros, or a minus sign: a unit read back too (pounds, miles, inches...) met a county's honest
# populations of other years 1.6 or 2.2 times apart by chance (public tables, AH-198 fix round 2)
SCALES = (lambda v: v * 10, lambda v: v / 10, lambda v: v * 100, lambda v: v / 100, lambda v: v * 1000, lambda v: v / 1000,
          lambda v: -v)


def own_scale(df, column_types, skip, records, computed):
    """AH-198 fix round 2: a number column steady inside each record (its 3+ values within STEADY of each other in 90% of
    RECORDS+ records: a subject's weight, a part's price) holds one entity's own size. A value off its record's other
    values, which agree, and read back among them by a slip of the decimal point or a minus sign (SCALES), is that slip
    (an income of 576,510 on a line of its record whose others read 57,651). Never a formula's cell; never a fix: which
    of the entity's values it was is unknown. In sheet order: the first 50 number columns."""
    out = [[] for _ in range(len(df))]
    for g, run in records.items():
        for c in [c for c, t in column_types.items() if t == "number" and 2 * computed.get(c, np.zeros(1)).sum() <= len(df)][:50]:
            x = pd.to_numeric(df[c], errors="coerce").where(~skip & (run >= 0) & ~computed.get(c, np.zeros(len(df), bool)))
            have = x.notna().to_numpy() & (x != 0).to_numpy()
            per = pd.Series(x[have].abs().to_numpy()).groupby(run[have])
            size = per.size()
            ratio = (per.max() / per.min())[size >= 3]
            if len(ratio) < RECORDS or (ratio <= STEADY).mean() < 0.9:
                continue
            for r in ratio.index[ratio > STEADY]:
                rows = np.flatnonzero((run == r) & have)
                for i in rows:
                    rest = x.iloc[[k for k in rows if k != i]].to_numpy(dtype=float)
                    lo, hi, v = rest.min(), rest.max(), float(x.iat[i])
                    if len(rest) < 2 or lo <= 0 or hi / lo > STEADY:
                        continue
                    if any(lo / READ_BACK <= f(v) <= hi * READ_BACK for f in SCALES):
                        out[i].append(Why(f"{c} {say(v)} is {abs(v) / np.median(rest):.1f} times the other {c} values of {g} "
                                          f"{_short(df[g].iat[i])} ({say(lo)} to {say(hi)}): a slip of the decimal point or the sign", c))
    return out


def coded_spellings(df, column_types, skip, maybe):
    """AH-198: a possible misspelling (spellings' guess, maybe = {column: usual spelling} per row) its row's own code
    proves: another column whose every value names one label of this column (Account 2000 is "Accounts Payable" on its
    10+ codes of 2+ rows but max(1, 1%) besides the row's own), and whose other rows of this code all read the usual
    spelling. "Acounts Payable" on Account 2000 is then no other payee, but a slip. Only the cells the spelling check
    already guessed at."""
    out = [[] for _ in range(len(df))]
    seen = {}
    for i in (i for i in range(len(df)) if maybe[i]):
        for col, usual in maybe[i].items():
            for k, t in list(column_types.items())[:64]:  # the first 64 columns: a crafted wide sheet stays fast
                if k == col or t not in ("text", "id", "number") or pd.isna(df[k].iat[i]):
                    continue
                if (k, col) not in seen:
                    both = ~skip & ~_blank(df[k]) & ~_blank(df[col])
                    kinds = df[col][both].astype(str).str.strip().groupby(df[k][both]).agg(["nunique", "size"])
                    multi = kinds[kinds["size"] >= 2]
                    seen[k, col] = (len(multi) >= 10, set(multi.index[multi["nunique"] > 1]), max(1, 0.01 * len(multi)))
                # ...besides the row's own code, whose second name is the slip judged (AH-211: "Finannce" on an employee,
                # and another employee moved to another department for one period, episode 20)
                enough, off, allowed = seen[k, col]
                if not enough or len(off - {df[k].iat[i]}) > allowed:
                    continue
                same = df[col][(df[k] == df[k].iat[i]) & ~skip & (df.index != df.index[i])].astype(str).str.strip()
                if len(same) >= 2 and (same == usual).all():
                    out[i].append(Why(f'{col} "{_short(df[col].iat[i])}" differs from the other rows of {k} '
                                      f'{_shown(df[k].iat[i])}, which all read "{_short(usual)}"', col))
                    break
    return out


SCALE_FIT = 0.5  # share of a column's spread (of its log sizes) its category explains before the category sets its scale
# ...and the categories' usual sizes this many times apart: potassium near 4 beside a CRP near 50. It was 10: a small
# product line priced 3x the big one (40 of 440 rows) had its decimal slips (300 -> 30) caught 0 times in 20, the big
# line's 18: the slip sat inside the big line's prices (AH-223, "judge normal within each group"). Benches unmoved
SCALE_SPAN = 2


def scale_groups(df, column_types, skip, computed=()):
    """{number column: (the label column that sets its scale, its values, every label column read)}, see by_scale. Before
    you scan names these too (AH-223: "show why"), from the same reading."""
    # AH-223 (John, 2026-11-25): a location sets its own normal (a South region's salaries); a person's own group never
    prot = {c for c, why in fairness.protected(column_types).items() if why != fairness.PROXY}
    labels = {g: df[g].astype(str).str.strip().where(~skip & ~_blank(df[g])) for g, t in list(column_types.items())[:64]
              if t == "text" and g not in prot}  # the first 64 columns, then 16 label columns at most below
    labels = dict(list({g: lab for g, lab in labels.items() if 2 <= lab.nunique() <= 50 and lab.count() >= 10 * lab.nunique()}.items())[:16])
    out = {}
    for c in [c for c, t in column_types.items() if t == "number" and c not in computed][:50]:
        x = pd.to_numeric(df[c], errors="coerce").where(~skip)
        ok = x.notna() & (x != 0)
        if ok.sum() < 40:
            continue
        lx = np.log10(x[ok].abs())
        spread_all = ((lx - lx.mean()) ** 2).sum()
        best = None
        for g, lab in labels.items():
            have = ok & lab.notna()
            if have.sum() < 0.9 * ok.sum() or not spread_all:
                continue
            fit = 1 - (lx[have] - lx[have].groupby(lab[have]).transform("mean")).pow(2).sum() / spread_all
            med = x[have].abs().groupby(lab[have]).median()
            if fit >= SCALE_FIT and med.max() >= SCALE_SPAN * med.min() and (best is None or fit > best[0]):
                best = (fit, g)
        if best is not None:
            out[c] = (best[1], x, labels)
    return out


def by_scale(df, column_types, skip, k, computed=(), voted=()):
    """AH-198: a long sheet keeps many quantities in one column, a text column saying which (a lab's Result by Test, a
    freight amount by its currency, a weight by the shipment's mode). Judged as a whole, potassium 44 (for 4.4) sat among
    sodium near 140, and a courier parcel of 1700 kg among containers. Where one text column of 2-50 labels, 10+ rows a
    label on average and never a person's own group (a location may: AH-223), explains SCALE_FIT of the column's log sizes and its labels' usual sizes
    are SCALE_SPAN apart, each label's 20+ values get their own limits, and a value past them (its usual limit, AH-223)
    votes only with a slip of zeros or the decimal point behind it (detectors.likely_value): a real critical potassium of 6.8 has none. Never a
    fix: a gram typed for a kilo looks like 100 or 1000 the same. Never a formula's cell, nor one the limits named.
    In sheet order: 16 label columns of the first 64, the first 50 number columns."""
    from anomaly_hunter.engine.detectors import _crossed, _signed, _steady, column_stats, likely_value
    from anomaly_hunter.engine.limits import _limits  # limits imports this module: here, never at the top

    out, normal = [[] for _ in range(len(df))], set()
    for c, (g, x, labels) in scale_groups(df, column_types, skip, computed).items():
        for name, idx in x.groupby(labels[g]).groups.items():
            v = x[idx].dropna()
            if len(v) < 20:
                continue
            b_lo, b_hi, w_lo, w_hi = _limits(v, k, _signed(c, df.columns), _steady(c, df.columns))
            st = column_stats(v.to_numpy(dtype=float))
            for i, y in v.items():
                if (usual := _crossed(y, b_lo, b_hi)) is None:
                    normal.add((i, c))
                # ...and past its usual limit, as limits_detector's lone slip: a small group's spread is wide, so its
                # weird limit took a dropped decimal point (271.4 -> 27.14, weird low 20) as its own (AH-223)
                lim, said = (_crossed(y, w_lo, w_hi), "weird limit")
                if lim is None:
                    lim, said = usual, "usual limit"
                if lim is None or c in voted[i]:
                    continue
                fix = likely_value(y, st, b_lo, b_hi)
                if fix is not None and fix != -y:
                    out[i].append(Why(f"{c} {say(y)} is far outside the other {c} values for {g} {_short(name)} ({said} "
                                      f"{lim:g}), {max(abs(y / fix), abs(fix / y)):.0f} times {'a usual one' if abs(y) > abs(fix) else 'smaller than a usual one'}: "
                                      "a slip of zeros or the decimal point", c))
    return out, normal


RELATION_OFF = 0.1


def swapped_sums(df, column_types, skip, computed):
    """AH-365: three typed number columns of which two add up to the third, a blank counting as 0 (a Balance Due is Amount -
    Paid, with Paid blank on unpaid invoices), each not 0 on 3 rows that hold it, and break it on at most RELATION_OFF of
    the rows read (so on 10+ rows, one break in a tenth): a row that breaks it by what two digits swapped in one of its cells would close is
    flagged (Medium), the one cell said and its swapped value the "likely" fix, where exactly one cell has such a swap; where
    two or three do (Amount 4308.09 and Paid 4380.09 with a Balance Due of 0), every one is named, no fix: which of them is
    wrong is unknown. A total or parameter row (blank here) and a column with a formula on a data row say nothing, and a
    row is said once; one a sum check already says (`score`) is not said again, nor written (a TotalComp hard-coded 9,000 over Salary + Bonus is no swap of the Salary). The first RELATION_COLS number columns; triples are tried on the first 64 rows read.
    -> (reasons per row, likely per row)."""
    n = len(df)
    out, fix = [[] for _ in range(n)], [{} for _ in range(n)]
    cols = [c for c in numbers(column_types) if not (computed.get(c, np.zeros(n, bool)) & ~skip).any()][:RELATION_COLS]
    if len(cols) < 3:
        return out, fix
    x = np.column_stack([pd.to_numeric(df[c], errors="coerce").to_numpy(dtype=float) for c in cols])
    live, y = ~skip & np.isfinite(x).any(axis=1), np.nan_to_num(x)
    head = np.flatnonzero(live)[:64]
    cent = [_cent(x[:, j]) for j in range(len(cols))]
    for combo in itertools.combinations(range(len(cols)), 3):
        for s in combo:
            a, b = (j for j in combo if j != s)
            tol = max(cent[j] for j in combo)
            if (np.abs(y[head, a] + y[head, b] - y[head, s]) <= tol).mean() < 0.8:
                continue
            gap = y[:, a] + y[:, b] - y[:, s]
            good, bad = live & (np.abs(gap) <= tol), live & (np.abs(gap) > tol)
            if not bad.any() or bad.sum() > RELATION_OFF * live.sum() or 3 > (y[good][:, [a, b, s]] != 0).sum(axis=0).min():
                continue
            rule = f"{cols[s]} = {cols[a]} + {cols[b]}"
            for i in np.flatnonzero(bad):
                if out[i]:
                    continue
                found = _swap_closes(gap[i], [(cols[j], i, y[i, j], 1 if j != s else -1) for j in (a, b, s)])
                if len(found) == 1:
                    c, _, v, w = found[0]
                    out[i].append(_swap_said(c, v, w, f"{rule} on {good.sum()} of {live.sum()} rows, and {say(w)} makes it hold here"))
                    fix[i][c] = float(w)
                elif found:
                    said = " or ".join(f"{c} {say(v)} for {say(w)}" for c, _, v, w in found)
                    out[i].append(Why(f"{rule} on {good.sum()} of {live.sum()} rows, but not here (off by {say(round(abs(gap[i]), 6))}): two digits swapped in "
                                      f"{said} would close it, and which is wrong is unknown", *(c for c, *_ in found)))
                elif len(minus := [j for j in combo if np.isfinite(x[i, j]) and y[i, j] < 0 and (y[good, j] >= 0).all()
                                   and abs(gap[i] - 2 * (-1 if j == s else 1) * y[i, j]) <= tol]) == 1:
                    out[i].append(Why(f"{cols[minus[0]]} {say(y[i, minus[0]])} has a minus sign: {rule} on {good.sum()} of {live.sum()} rows, "
                                      f"and it holds here as {say(-y[i, minus[0]])}", cols[minus[0]]))
                    fix[i][cols[minus[0]]] = float(-y[i, minus[0]])
                elif len(pairs := [(p, q) for p, q in itertools.combinations(combo, 2) if _closes_exchanged(gap[i], y[i], combo, s, p, q, tol, x[i])]) == 1:
                    p, q = pairs[0]
                    out[i].append(Why(f"{cols[p]} {say(y[i, p])} and {cols[q]} {say(y[i, q])} are in each other's column: {rule} on {good.sum()} "
                                      f"of {live.sum()} rows, and it holds here when they change places", cols[p], cols[q]))
                    fix[i][cols[p]], fix[i][cols[q]] = float(y[i, q]), float(y[i, p])
    return out, fix


def _closes_exchanged(gap, y, combo, s, p, q, tol, typed):
    """AH-383: two typed cells of a row's rule (neither 0, not equal) that put in each other's column make it hold: the gap
    a + b - s after they change places."""
    if not (np.isfinite(typed[[p, q]]).all() and y[p] != 0 and y[q] != 0 and y[p] != y[q]):
        return False
    way = lambda j: -1 if j == s else 1
    return abs(gap + (way(p) - way(q)) * (y[q] - y[p])) <= tol


def _swaps(v):
    """Every value two neighbouring digits of v swapped give, as typed (6747.67 -> 7647.67, 6477.67, ...)."""
    t = say(v)
    return {float(t[:k] + t[k + 1] + t[k] + t[k + 2:]) for k in range(len(t) - 1)
            if t[k].isdigit() and t[k + 1].isdigit() and t[k] != t[k + 1]}


MINUS_TYPED = "a minus sign typed"


def _slips(v):
    """AH-386: (value, how) for each value one slip of v could have been: two neighbouring digits swapped (`_swaps`), the
    minus sign typed (a negative amount in a column of positive ones), a zero too many (a whole number ending in 0, 27500 for 2750).
    AH-419: an entry off by a minus sign is no proof of it (another line's amount typed wrong closes the same gap): the minus
    is kept only so that a swap it ties with is no proof either. AH-423: a zero dropped (2750 for 27500) is a slip too, so an
    entry of Debit 2750 and Credit 27500 has two cells that close it and proves neither."""
    return [(w, "two digits swapped") for w in _swaps(v)] + ([(-v, MINUS_TYPED)] if v < 0 else []) + (
        [(v / 10, "a zero too many")] if v == round(v) and v % 10 == 0 and v else []) + ([(v * 10, "a zero dropped")] if v == round(v) and v else [])


def _swap_closes(gap, cells):
    """AH-365: gap is what a row's typed side is over the side its arithmetic gives, and a cell (column, row, value, 1 or
    -1: how the gap moves with it) is closed by the value it gets with two neighbouring digits swapped (`_swaps`, written as
    long as it was: 12.00 for 21.00, never 1.2 for 01.20) when that value changes the gap by exactly -gap -> every such
    (column, row, value, new value). The slip is named only where exactly one cell has such a swap."""
    return [(c, r, v, w) for c, r, v, sign in cells if np.isfinite(v) for w in _swaps(v)
            if len(say(w)) == len(say(v)) and abs(v - sign * gap - w) <= min(0.005, 1e-9 * max(abs(v), abs(w)))]


def _minus_closes(gap, cells):
    """A typed negative cell (column, row, value, 1 or -1: how the gap moves with it) whose minus sign dropped changes the
    gap by exactly -gap -> every such (column, row, value, value without the sign)."""
    return [(c, r, v, -v) for c, r, v, sign in cells if np.isfinite(v) and v < 0 and abs(v - sign * gap + v) <= min(0.005, 1e-9 * abs(v))]


def _minus_said(c, v, why):
    return Why(f"{c} {say(v)} has a minus sign: {why}", c)


def _swap_said(c, v, w, why):
    return Why(f"{c} {say(v)} looks like {say(w)} with two digits swapped: {why}", c)


def _swapped_balance(gap, t, r, parts, bal, prev, below, above, plain=()):
    """AH-365: balance column t breaks at row r alone by gap (bal there, prev above), its parts [(column, value, the sign it
    moves t with)]: the one part that one swap puts right, so that t carries on from the row above, where the row below
    carries on from t (below) and t above carries on from the row above it (above): both balances are pinned, so the break
    is the part's. AH-414 fix round 2: without them a balance could be the slip as well, and a part is not proven: on the
    sheet's last row, Debit 250 right under a Balance typed 2615 for 2345, the card was 520. -> (row, column, new value,
    sentence) or None."""
    if not (below and above):
        return None
    cells = [(c, r, v, -sign) for c, v, sign in parts]
    found = _swap_closes(gap, cells)
    signed = _minus_closes(gap, [cell for cell in cells[:len(parts)] if cell[0] in plain])
    if len(found) + len(signed) != 1:
        return None
    if signed:
        if sum(bool(np.nan_to_num(v)) for _, v, _ in parts) > 1:  # AH-419: Debit -100 beside a Credit 40: which is the slip is unknown
            return None
        c, row, v, w = signed[0]
        return row, c, w, _minus_said(c, v, f"the {t} carries on from the row above with {say(w)}")
    c, row, v, w = found[0]
    return row, c, w, _swap_said(c, v, w, f"the {t} carries on from the row above with {say(w)}")


BALANCE_OFF = 0.02  # records of a pair that may be off, at most max(1, this share): 3 slips in a 181-entry journal


def _balanced(df, column_types, skip, records, computed, need=None, off=BALANCE_OFF):
    """Two number columns whose sums agree in every record of 2+ lines but max(1, BALANCE_OFF) (an entry's debits and
    credits): RECORDS+ records with amounts, the two seldom filled on one line (never a pair, `pairs`), neither column
    mostly formulas (a journal's VAT and payable lines are formulas, its total rows SUMs: their values still add).
    Of a Debit/Credit pair a 0 is the empty side (AH-403: a posted journal writes 0 there, so every line held both).
    -> [(record column, run per row, a, b, x, the records' sums of a and b)]."""
    need = need or _need(column_types)
    cols = [c for c in numbers(column_types) if 2 * computed.get(c, np.zeros(1)).sum() <= len(df)][:BALANCE_COLS]
    x = {c: pd.to_numeric(df[c], errors="coerce").where(~skip) for c in cols}
    out = []
    for g, run in records.items():
        keep = run >= 0
        total = {c: x[c][keep].groupby(run[keep]).sum() for c in cols}
        for a, b in [ledger_pair(column_types)] if need < RECORDS else itertools.combinations(cols, 2):
            if a not in x or b not in x:
                continue
            both = ((x[a].fillna(0) != 0) & (x[b].fillna(0) != 0) if need < RECORDS else x[a].notna() & x[b].notna())[keep]
            if both.mean() > 0.5 or len(total[a]) < need or (total[a] != 0).sum() < need:  # never all 0
                continue
            diff = (total[a] - total[b]).round(6)
            if (diff.abs() >= 0.005).sum() <= max(1, off * len(diff)):
                out.append((g, run, a, b, x, total[a], total[b]))
    return out


def balances(df, column_types, skip, records, computed=None):
    """AH-198: two number columns whose sums agree in every record but a few (`_balanced`: an entry's debits and
    credits): a record off is one slip, and where swapping two neighbouring digits of one of its typed cells makes it
    agree, that cell is the slip ("likely" the swapped value: the record's own sums prove it). Where two cells could each
    close it (a receipt's 12,952.36 debit against its 12,592.36 credit), the record is flagged with no value: AH-198 fix
    round 2 took the one whose value the sheet writes again outside the record as the real amount, and a journal's
    Supplies 640 typed 460, a value another entry holds, made the honest Credit 640 "likely 460" (AH-425). A record off
    with no one such cell says nothing: which line is wrong is unknown. -> (reasons, likely)."""
    out, likely = [[] for _ in range(len(df))], [{} for _ in range(len(df))]
    computed = computed or {}
    typed = lambda c, i: not computed.get(c, np.zeros(len(df), bool))[i]
    for g, run, a, b, x, ta, tb in _books(df, column_types, skip, records, computed):
        diff = (ta - tb).round(6)
        for r in diff.index[diff.abs() >= 0.005]:
            d, rows = diff[r], np.flatnonzero(run == r)
            found = [(i, c, w, how) for c, sign in ((a, -1), (b, 1)) for i in rows if pd.notna(x[c].iat[i]) and typed(c, i)
                     for w, how in _slips(x[c].iat[i]) if abs(x[c].iat[i] + sign * d - w) < 0.005]
            if len(found) == 1 and found[0][3] != MINUS_TYPED:  # AH-419: a sign is proven only by a running balance, from both sides
                i, c, w, how = found[0]
                out[i].append(Why(f"{c} {say(x[c].iat[i])} leaves {g} {_shown(df[g].iat[rows[0]])} off by {abs(d):.10g} ({a} "
                                  f"{ta[r]:.10g}, {b} {tb[r]:.10g}), where every other {g} agrees: {how} "
                                  f"(likely {say(w)})", c))
                likely[i][c] = w
            else:
                out[rows[0]].append(Why(f"The lines of {g} {_shown(df[g].iat[rows[0]])} add to {a} {say(ta[r])} and {b} "
                                        f"{say(tb[r])}, {_gap(d)}", a, b))
    return out, likely


ONE_UNIT = 1.0001
CARRY = 8  # steps a row-to-row rule holds on before a step that breaks it is a slip (AH-292)
CARRY_MOST = 4  # ...and it holds on this many steps for each that does not (a break, a restart, a new group's first row): a rule
# that most steps leave aside held on 10 of 95 rows of a backlog by chance, and a column that follows it on 60% of rows is no rule
CARRY_COLS = 12  # number columns tried as the rule's parts, in sheet order: a crafted wide sheet stays fast


def _whole(columns):
    """AH-386: every number of these columns is a whole number (no cents typed), so a break of one unit is rounding."""
    return all((np.abs(c[np.isfinite(c)] % 1) < 1e-9).all() for c in columns)


def _from_below(df, skip, computed):
    """AH-374: the sheet upside down (a bank export lists the newest row first, so a balance is the balance of the row below
    plus this row's amounts): df, skip and the formula marks, last row first."""
    return df.iloc[::-1].reset_index(drop=True), np.asarray(skip)[::-1], {c: m[::-1] for c, m in (computed or {}).items()}


def _upright(reasons):
    """AH-374: reasons said of the upside-down sheet, said of the real one: last row first, and an above there is a below here."""
    flip = lambda m: "below" if m[0] == "above" else "above"
    return [[Why(re.sub(r"(?<![A-Za-z])(above|below)(?![A-Za-z])", flip, r), *r.cols) for r in row] for row in reasons[::-1]]


def _both_ways(carry):
    """AH-374: a row-to-row check that reads the sheet from the top and, where that says nothing, from the bottom (a
    newest-first export): its rule needs 4 held steps for each break, so only the way the balance really runs can speak, and
    a sheet that fits neither says nothing. Its fix cards come back to their own rows."""
    @functools.wraps(carry)
    def either(df, column_types, skip, computed):
        got = carry(df, column_types, skip, computed)
        if any(got[0] if isinstance(got, tuple) else got):
            return got
        back = carry(_from_below(df, skip, computed)[0], column_types, *_from_below(df, skip, computed)[1:])
        return (_upright(back[0]), back[1][::-1]) if isinstance(back, tuple) else _upright(back)
    return either


def _own_moves(x, src, cols, r):
    """AH-383: the move of `cols` that carries column src on from the row above on CARRY+ steps (4 for each that does not)
    and on row r too, where it is not 0 -> the move, or None: row r's own numbers say what the row above left."""
    tol = np.maximum(_cent(x[src]), 1e-6 * np.abs(x[src][1:]))
    for moves in _moves(cols):
        with np.errstate(invalid="ignore"):
            step = sum((sign * x[c][1:] for c, sign in moves), np.zeros(len(tol)))
            gap = x[src][1:] - (x[src][:-1] + step)
            ok = np.isfinite(gap)
            held = ok & (np.abs(gap) <= tol)
        if held.sum() >= CARRY and CARRY_MOST * (ok & ~held).sum() <= held.sum() and held[r - 1] and step[r - 1] != 0 and (step[held] != 0).mean() >= 0.5:
            return moves
    return None


def _exchanged(gap, parts, tol):
    """AH-383: a row breaks its balance by exactly -2 x its move, and its move is two cells of opposite signs (a Deposit and a
    Withdrawal, neither 0, not equal): put in each other's column the balance carries on from the row above -> the two columns."""
    if len(parts) != 2 or parts[0][2] == parts[1][2]:
        return None
    (a, v, sign), (b, w, _) = parts
    return (a, b) if np.isfinite([v, w]).all() and v != 0 and w != 0 and v != w and abs(gap + 2 * sign * (v - w)) <= tol else None


def _rows_swapped(x, moves, r, s, holds):
    """AH-444: two neighbouring rows r and s whose amounts are typed in each other's rows (a receipt of 465 on the 85 row
    and 85 on the 465 row, or a Debit and a Credit) break both steps while every balance is right, which is also how a
    balance typed wrong between two right ones looks. Every exchange of one column's amounts between rows r and s, and of
    the rows' whole moves (a Debit row and a Credit row): `holds(move of r, move of s)` -> the first that makes both steps
    hold, said ("Debit 85 and 465"), or None."""
    def move(vals):
        parts = [sign * vals[c] for c, sign in moves]
        return parts[0] if len(parts) < 2 else (np.nan if np.isnan(parts).all() else np.nansum(parts))
    a, b = {c: x[c][r] for c, _ in moves}, {c: x[c][s] for c, _ in moves}
    tries = [({**a, c: b[c]}, {**b, c: a[c]}, f"{c} {say(a[c])} and {say(b[c])}") for c, _ in moves
             if np.isfinite(a[c]) and np.isfinite(b[c]) and a[c] != b[c]]
    tries.append((b, a, "the amounts of this row and the row below"))
    return next((said for p, q, said in tries if holds(move(p), move(q))), None)


def _moves(others):
    """What a row may add to the balance above it: one column either way, or two as a difference or a sum."""
    yield from (((c, sign),) for c in others for sign in (1, -1))
    for c, e in itertools.combinations(others, 2):
        yield from (((c, 1), (e, -1)), ((c, -1), (e, 1)), ((c, 1), (e, 1)))


def _move(x, moves, n):
    """What a row moves the balance by, per step: the signed sum of its `moves` columns, a blank counting as 0 where one of
    two or more is filled (a Debit blank on a Credit row), and no step where none is."""
    parts = np.array([sign * x[c][1:] for c, sign in moves]) if moves else np.zeros((1, n - 1))
    return parts.sum(axis=0) if len(moves) < 2 else np.where(np.isnan(parts).all(axis=0), np.nan, np.nansum(parts, axis=0))


def _by_held(x, t, rules, tol, n):
    """The rules (source column, moves) of column t, the one that carries t on from the row above on most steps first: a
    Receipts-only rule that holds on the receipts rows is not the rule the payments rows follow too."""
    def held(rule):
        src, moves = rule
        with np.errstate(invalid="ignore"):
            return int((np.abs(x[t][1:] - (x[src][:-1] + _move(x, moves, n))) <= tol).sum())
    return sorted(rules, key=lambda rule: -held(rule))


@_both_ways
def carried(df, column_types, skip, computed):
    """AH-292: a number column that starts each row where the row above left off, on 4 steps in 5 of 8+: an
    opening stock that is last month's closing (Opening 1400 under a Closing of 1420), or a running balance (On Hand = On
    Hand above + Received - Sold, -25 for 25). The step that breaks it is the slip. A running total that starts again from
    0 is a new total, not a break, and neither is the first row of a group (a new asset, a new account). Never a formula's column (its inputs are judged), and a column that does not change
    from step to step (a flat code) is no rule. Where two steps in a row break a balance and the row above and the row
    below agree on one value, that cell is the slip, the sentence says what they agree on and that value is its "likely" fix
    (two witnesses, AH-363); every other break is flagged with no fix. -> (reasons per row, likely per row)."""
    n = len(df)
    out = [[] for _ in range(n)]
    fix = [{} for _ in range(n)]
    cols = [c for c in numbers(column_types) if not computed.get(c, np.zeros(n, bool)).any()][:CARRY_COLS]
    if len(cols) < 2 or n <= CARRY:
        return out, fix
    x = {c: df[c].to_numpy(dtype=float) for c in cols}
    # a column whose label changes are where the rule breaks (an asset, an account number: more than half of its changes) groups
    # the rows: there a new group starts and its first row is no step of the rule. A date with two moves a day, a price block
    # or a Type the balance carries across groups nothing, so a slip on its first row is a slip
    changes = {}
    for c in [c for c in column_types if c != "source_file"][:64]:
        v = df[c].astype(str).str.strip().where(~_blank(df[c])).to_numpy(object)
        if not pd.isna(v).any():
            changes[c] = v[1:] != v[:-1]
    for t in cols:
        if len(np.unique(x[t][np.isfinite(x[t])])) < 3:
            continue
        tol = np.maximum(_cent(x[t]), 1e-6 * np.abs(x[t][1:]))
        others = [c for c in cols if c != t]
        for src, moves in _by_held(x, t, itertools.chain(((c, ()) for c in others), ((t, m) for m in _moves(others))), tol, n):
            with np.errstate(invalid="ignore"):
                step = _move(x, moves, n)
                gap = x[t][1:] - (x[src][:-1] + step)
                ok = np.isfinite(gap)
                held = ok & (np.abs(gap) <= tol)
                again = ok & ~held & (np.abs(x[t][1:] - step) <= tol) if moves else np.zeros(n - 1, bool)  # a total that starts over
                if held.sum() < CARRY or CARRY_MOST * (ok & ~held).sum() > held.sum():
                    continue
                new = np.zeros(n - 1, bool)
                for c, ch in changes.items():
                    if c not in {t, src, *(m for m, _ in moves)} and (held & ch).sum() * 2 < (ok & ch).sum():  # never the rule's own columns
                        new |= ch
                broke = ok & ~held & ~again & ~new
                if not (step[held] != 0 if moves else x[t][1:][held] != x[t][:-1][held]).mean() >= 0.5:
                    continue
            said = "".join(f" {'+' if sign > 0 else '-'} {c}" for c, sign in moves)
            rows = np.flatnonzero(broke) + 1
            once = [c for c in cols if c not in {t, src, *(m for m, _ in moves)} and not np.nan_to_num(x[c][1:][held]).any()]
            rows = [r for r in rows if not any(np.isfinite(x[c][r]) and x[c][r] != 0 and _closes(gap[r - 1], x[c][r], _facing(moves) * _way(c), tol[r - 1]) for c in once)]
            if not moves:  # a figure of 3+ significant digits the other column holds a few rows away is that entry's other side (a ledger's debit and credit), AH-198
                rows = [r for r in rows if len(say(abs(x[t][r])).replace(".", "").strip("0")) < 3
                        or not np.isclose(x[src][max(0, r - ENTRY_ROWS):r + ENTRY_ROWS + 1], x[t][r], rtol=1e-12, atol=0).any()]
            blank_zero = len(moves) > 1 and any(np.isnan(x[c][1:]).any() for c, _ in moves)
            if moves:
                singles = []
                for _, run in itertools.groupby(enumerate(rows), lambda e: e[1] - e[0]):
                    run = [r for _, r in run]
                    if len(run) == 1:
                        singles += run
                    elif len(run) == 2:
                        r = run[0]
                        want = x[src][r - 1] + step[r - 1]
                        if r + 1 < n and abs(x[t][r + 1] - step[r] - want) <= tol[r] and not out[r]:
                            other = _rows_swapped(x, moves, r, r + 1, lambda p, q: abs(x[t][r] - x[src][r - 1] - p) <= tol[r - 1]
                                                  and abs(x[t][r + 1] - x[src][r] - q) <= tol[r])
                            out[r].append(Why(f"{t} {say(x[t][r])} does not follow the row above: {src} {say(x[src][r - 1])}{said} = {say(want)}, "
                                              f"and the row below starts from {say(want)} too ({t} follows the row above on {held.sum()} of {ok.sum()} rows)"
                                              + (f"; or {other} are typed in each other's rows, and then every {t} holds as typed: which is it?" if other else ""),
                                              t, *([c for c, _ in moves] if other else [])))
                            if not other:  # AH-444: a balance typed wrong is a card only where no two rows' amounts exchanged explain it as well
                                fix[r][t] = float(want)
                rows = [] if blank_zero else singles
            for r in (r for r in rows if not out[r]):  # one problem, one flag: the row has said it already
                if moves and (swap := _swapped_balance(gap[r - 1], t, r, [(c, x[c][r], sign) for c, sign in moves], x[t][r], x[t][r - 1],
                                                       r + 1 < n and held[r], r >= 2 and held[r - 2],
                                                       {c for c, _ in moves if not (x[c][1:][held] < 0).any()})) and not out[swap[0]]:
                    out[swap[0]].append(swap[3])
                    fix[swap[0]][swap[1]] = float(swap[2])
                    continue
                if moves and (pair := _exchanged(gap[r - 1], [(c, x[c][r], sign) for c, sign in moves], tol[r - 1])):
                    a, b = pair
                    out[r].append(Why(f"{a} {say(x[a][r])} and {b} {say(x[b][r])} are in each other's column: {t} {say(x[t][r])} follows the row above "
                                      f"({src} {say(x[src][r - 1])}{said}) when they change places, where it does on {held.sum()} of {ok.sum()} rows", a, b, t))
                    fix[r][a], fix[r][b] = float(x[b][r]), float(x[a][r])
                    continue
                above = f"{src} {say(x[src][r - 1])}{said}" if moves else f"the {src} of the row above"
                proof = None if moves else _own_moves(x, src, [c for c in cols if c not in {t, src}], r)
                out[r].append(Why(f"{t} {say(x[t][r])} does not follow the row above ({above}"
                                  + (f" = {say(x[src][r - 1] + step[r - 1])}" if moves else f", {say(x[src][r - 1])}")
                                  + f"), where it does on {held.sum()} of {ok.sum()} rows"
                                  + (f", and {src} {say(x[src][r])} = {src} {say(x[src][r - 1])}{''.join(f' {'+' if s > 0 else '-'} {c}' for c, s in proof)}"
                                     f" on this row, so it starts from {say(x[src][r - 1])}" if proof else ""), t, *(c for c, _ in moves)))
                if proof:
                    fix[r][t] = float(x[src][r - 1])
            break
    return out, fix


GROUP_HOLD = 2  # steps that move the balance a group list's rule holds on before its slip is said (a pipe's two: 5 rows)


@_both_ways
def carried_by_group(df, column_types, skip, computed):
    """AH-375: a balance kept per group in one list (a running balance for each account, customer or pipe, its rows in
    blocks or in turn): a number column that carries from the row above in its own group, never from the row above in the
    sheet, plus or minus the row's amounts. A text column of 2 to GROUPS labels that splits the rows, a move found by
    `_moves`, held in 2+ groups on GROUP_HOLD+ steps that move it, and broken by no step but the slips: a cell the group's own
    next row carries on from (it starts from the value the row above makes, the card), or the group's last row after a
    step that held. One slip alone, or 4 held steps for each, and no step broken that is neither (a real movement
    nobody can prove). A total that starts again from the amount alone is no break. AH-414: the last row breaks one step
    only, so its balance or its amount could be the slip (Amount 52 typed for 25 under a right Balance 425 got a card of
    452): flagged with no card, as `carried` flags a single break. -> (reasons per row, likely per row)."""
    n = len(df)
    out, fix = [[] for _ in range(n)], [{} for _ in range(n)]
    cols = [c for c in numbers(column_types) if not computed.get(c, np.zeros(n, bool)).any()][:CARRY_COLS]
    if len(cols) < 2 or n < 4:
        return out, fix
    x = {c: df[c].to_numpy(dtype=float) for c in cols}
    for g in [c for c, t in column_types.items() if t == "text"][:64]:
        lab = df[g].astype(str).str.strip().where(~skip & ~_blank(df[g])).to_numpy(object)
        groups = collections.defaultdict(list)
        for i in range(n):
            if not pd.isna(lab[i]):
                groups[lab[i]].append(i)
        if not 2 <= len(groups) <= GROUPS:
            continue
        prev = np.array([i for rows in groups.values() for i in rows[:-1]])
        cur = np.array([i for rows in groups.values() for i in rows[1:]])
        for t in cols:
            if len(np.unique(x[t][np.isfinite(x[t])])) < 3 or not len(cur):
                continue
            tol = np.maximum(_cent(x[t]), 1e-6 * np.abs(x[t]))
            others = [c for c in cols if c != t]
            for moves in _moves(others):
                with np.errstate(invalid="ignore"):
                    move = lambda r: sum((sign * x[c][r] for c, sign in moves), np.zeros(len(r)))
                    want = x[t][prev] + move(cur)
                    gap = x[t][cur] - want
                    ok = np.isfinite(gap)
                    held = ok & (np.abs(gap) <= tol[cur])
                    again = ok & ~held & (np.abs(x[t][cur] - move(cur)) <= tol[cur])
                slips, used = {}, set()
                for k in np.flatnonzero(ok & ~held & ~again):
                    below, above = k + 1 < len(cur) and prev[k + 1] == cur[k], k and cur[k - 1] == prev[k]
                    if k in used:
                        continue
                    if below and ok[k + 1] and not held[k + 1] and abs(x[t][cur[k + 1]] - want[k] - move(cur[k + 1:k + 2])[0]) <= tol[cur[k + 1]]:
                        slips[int(cur[k])], used = (float(want[k]), "below"), used | {k, k + 1}
                    elif not below and above and held[k - 1]:
                        slips[int(cur[k])], used = (float(want[k]), "last"), used | {k}
                stray = (ok & ~held & ~again).sum() - len(used)
                steps = held.sum()
                if stray or not slips or len({lab[i] for i in cur[held]}) < 2 or (np.abs(move(cur))[held] > 0).sum() < GROUP_HOLD                         or len(slips) > 1 and CARRY_MOST * len(slips) > steps:
                    continue
                said = "".join(f" {'+' if sign > 0 else '-'} {c}" for c, sign in moves)
                for r, (value, kind) in slips.items():
                    k = int(np.flatnonzero(cur == r)[0])
                    ending = (f"the row below it in the group starts from {say(value)} too" if kind == "below"
                              else "no row below it in the group shows whether it or its amount is wrong")
                    s_ = int(cur[k + 1]) if kind == "below" else None
                    other = kind == "below" and _rows_swapped(x, moves, r, s_, lambda p, q: abs(x[t][r] - x[t][prev[k]] - p) <= tol[r]
                                                               and abs(x[t][s_] - x[t][r] - q) <= tol[s_])
                    out[r].append(Why(f"{t} {say(x[t][r])} does not follow the row above in its group: {t} {say(x[t][prev[k]])}{said} = {say(value)} "
                                      f"({g} {_shown(df[g].iat[r])}), and {ending} ({t} follows its group's row above on {steps} of {ok.sum()} rows)"
                                      + (f"; or {other} are typed in each other's rows of the group, and then every {t} holds as typed: which is it?" if other else ""),
                                      t, *([c for c, _ in moves] if other else [])))
                    if kind == "below" and not other:  # AH-444: as `carried`
                        fix[r][t] = value
                return out, fix
    return out, fix


FLIP_HOLD = 3  # steps with a movement a cash book's rule holds on before one sign slip is said


@_both_ways
def flipped_balance(df, column_types, skip, computed):
    """AH-375: a short cash book (under CARRY rows, where `carried` is silent) whose balance is the balance above plus
    and minus its columns (Credit - Debit) on FLIP_HOLD+ steps that move it, and breaks on one step alone, by exactly
    twice a part of that row: a debit of 12 that raised the balance (a poster's real slip: 5 became 17, not -7). A blank
    part is 0. Only a rule whose worded columns (`_way`: Debit, Credit, Deposit) all move the balance the way
    their headers say is tried: with one debit in the whole book, adding it fits as well as taking it off. Medium on the row, the balance and the part named; no card, since every row below carries on from the
    wrong balance and one cell put right would break them. -> reasons per row."""
    n = len(df)
    out = [[] for _ in range(n)]
    cols = [c for c in numbers(column_types) if not computed.get(c, np.zeros(n, bool)).any()][:CARRY_COLS]
    if len(cols) < 2 or n < FLIP_HOLD + 2:
        return out
    x = {c: df[c].to_numpy(dtype=float) for c in cols}
    for t in cols:
        if len(np.unique(x[t][np.isfinite(x[t])])) < 3:
            continue
        tol = np.maximum(_cent(x[t]), 1e-6 * np.abs(x[t][1:]))
        tries = []
        for moves in _moves([c for c in cols if c != t]):
            if len({sign * _way(c) for c, sign in moves if _way(c)}) != 1:
                continue
            with np.errstate(invalid="ignore"):
                step = sum((sign * np.nan_to_num(x[c][1:]) for c, sign in moves), np.zeros(n - 1))
                gap = x[t][1:] - (x[t][:-1] + step)
                ok = np.isfinite(gap)
                held = ok & (np.abs(gap) <= tol)
            if (step[held] != 0).sum() >= FLIP_HOLD:
                tries.append((moves, gap, np.flatnonzero(ok & ~held), held.sum(), ok.sum()))
        if any(not len(broke) for _, _, broke, _, _ in tries):
            continue
        for moves, gap, broke, held, ok in tries:
            if len(broke) != 1:
                continue
            k = int(broke[0])
            for c, sign in moves:
                if np.nan_to_num(x[c][k + 1]) and abs(gap[k] + 2 * sign * x[c][k + 1]) <= tol[k]:
                    out[k + 1].append(Why(f"{t} {say(x[t][k + 1])} is {say(x[t][k])} {'+' if sign < 0 else '-'} {c} {say(x[c][k + 1])}, "
                                          f"where every other row of {t} {'takes' if sign < 0 else 'puts'} {c} {'off' if sign < 0 else 'on'} "
                                          f"({t} follows the row above on {held} of {ok} rows)", t, c))
                    return out
    return out

REUSED = 8  # codes a column holds before its one repeat is read as a number used twice (AH-292)


def reused_ids(df, column_types, skip):
    """AH-292: a column of codes (PAY-0608: 90% with a digit, none with a space) that holds REUSED+ of them, every one
    written once but one written twice, whose two rows differ in one other cell only: one entry typed twice, then changed
    on its second line. A customer code that comes back, or an order's two lines (which differ in more), is no slip.
    Said once on the later row, naming each such column the two rows share (a payment's reference and its invoice). A
    whole copy is `duplicates`'. -> reasons per row."""
    out = [[] for _ in range(len(df))]
    shared = {}
    for c in [c for c, t in column_types.items() if t in ("text", "id")][:64]:
        v = df[c].astype(str).str.strip().where(~skip & ~_blank(df[c]))
        v = v.where(~v.fillna("").str.fullmatch(NO_VALUE_WORD)).dropna()
        if len(v) < REUSED or v.str.contains(r"\d").mean() < 0.9 or v.str.contains(r"\s").any():
            continue
        size = v.value_counts()
        if (size >= 2).sum() == 1 and size.iloc[0] == 2:
            shared.setdefault(tuple(np.flatnonzero((df[c].astype(str).str.strip() == size.index[0]).to_numpy() & ~skip)), []).append(c)
    cells = df[[c for c in df.columns if c != "source_file"]].astype(str)
    for (i, j), names in shared.items():
        differ = [c for c in cells.columns if cells[c].iat[i] != cells[c].iat[j]]
        if len(differ) == 1 and column_types.get(differ[0]) != "date":  # one person on two dates is a timesheet, not a typed twice
            said = " and ".join(f"{c} {_short(df[c].iat[j])}" for c in names)
            out[j].append(Why(f"{said} {'is' if len(names) == 1 else 'are'} on row {i + 2} too, which differs from this row only in {differ[0]}: "
                              f"one entry typed twice?", *names))
    return out


def fractions(df, column_types, skip):
    """A ratio above 100% (Credit_Utilization 1.026) in a column of fractions: 98%+ of its values between 0 and 1, most
    of them not whole numbers (a 0/1 flag or a count is no fraction). Worth a check, not wrong: an over-limit card exists,
    a slip is likelier. Below 0 is the limits check's (a column that never goes negative)."""
    out = [[] for _ in range(len(df))]
    for col in numbers(column_types):
        x = df[col][~skip].dropna().astype(float)
        inside = x.between(0, 1)
        if len(x) < 20 or inside.all() or inside.mean() < 0.98 or (x[inside] == x[inside].round()).mean() > 0.5:
            continue
        for i in x.index[x > 1]:
            out[i].append(Why(f"{col} {say(x[i])} is above 100%: the rest of the column stays between 0 and 1", col))
    return out


def codes(df, column_types, skip):
    """A column's top value is all 9s (999, 9999, 99999) and over twice the next one: a code for "missing" or "too big to
    record" (census capital gains stop at 41,310, then 244 people have 99999), not an amount - it wrecks every average.
    Repeats don't hide it: the code is typed the same way each time. -> (reasons, notes): one written 5+ times through 4
    of the 5 fifths of the sheet is one note, like a negative code (AH-142: the real census's 99999, 148 to 244 times in
    every fifth, was 551 Medium rows on 3 copies); a block of them is still each a code to check."""
    out, notes = [[] for _ in range(len(df))], [[] for _ in range(len(df))]
    for col in numbers(column_types):
        x = df[col][~skip].dropna().astype(float)
        top = np.sort(x.unique())[-2:]
        if len(x) < 20 or len(top) < 2 or not top[1].is_integer() or top[1] < 999 or set(str(int(top[1]))) != {"9"} \
                or top[1] < 2 * top[0]:
            continue
        hit = x.index[x == top[1]]
        if len(hit) >= 5 and _spread(df.index.get_indexer(hit), len(df)):
            notes[hit[0]].append(Why(f"{col} {say(top[1])} is written {len(hit)} times: the column's code for no value or "
                                     f"too big to record", col))
            continue
        for i in hit:
            out[i].append(Why(f"{col} {say(top[1])} is all 9s: often a stand-in for no value (over twice the next "
                              f"highest, {say(top[0])})", col))
    return out, notes


def shifted(df, column_types, skip):
    """A text value typed into the wrong column ("East" in Item): once in its own column, 3+ times in another one, and
    the two columns otherwise share under 20% of their values (Origin/Destination, Home/Away share most: left alone).
    Category-like columns only (<= 50 distinct). Placeholders (N/A, ?) are the placeholder check's. -> reasons per row
    (worth a check, never auto-fixed). Values that need MEANING to judge ("London" among products) are the AI text check's."""
    out = [[] for _ in range(len(df))]
    keys = {}
    for col, t in column_types.items():
        if t == "text":
            s = df[col][~skip].map(lambda v: " ".join(str(v).split()).casefold())
            s = s[(s != "") & ~s.str[:1].isin(list("=+-@")) & ~s.str.fullmatch(PLACEHOLDER)]
            if s.nunique() <= 50 and len(keys) < 100:  # every pair of columns: 400 crafted ones took 44 s (2026-10-16)
                keys[col] = s
    counts = {c: s.value_counts() for c, s in keys.items()}
    usual = {c: set(n.index[n >= 2]) for c, n in counts.items()}  # shared vocabulary: one-offs are suspects, not evidence
    for a, sa in keys.items():
        for v in counts[a].index[counts[a] == 1]:
            for b in keys:
                if b != a and counts[b].get(v, 0) >= 3 and len(usual[a] & usual[b]) < 0.2 * len(usual[a] | usual[b]):
                    i = sa.index[sa == v][0]
                    out[i].append(Why(f'{a} "{_short(df[a][i])}" looks like {"an" if b[:1].lower() in "aeiou" else "a"} {b} value', a))
                    break
    return out


OWN_CELL = re.compile(r"(?<![\w\]!.$'])R(?:\[0\])?C(?:\[0\])?(?![\w\[])")  # RC, R[0]C, RC[0]: this row and column
SAME_FORMULA = 0.8  # Excel's own "inconsistent formula" check, read down a column: this share of its filled cells


VARIANT = 5  # rows a second formula of a column is written on before it is the column's own


def outside_list(df, skip, errors_log, invalid=None):
    """AH-213: the cells Excel itself says break their data validation (a drop-down list's choices: "Reciept" in a list
    of Receipt, Issue, Return), as the pane reads them (Range.dataValidation.getInvalidCellsOrNullObject), [row, column]
    of this table. Excel knows the list; the engine only says it, the value as typed, never a fix. -> reasons per row."""
    out, raw = [[] for _ in range(len(df))], {(i, c): r for i, c, r in errors_log}
    for i, j in sorted({(i, j) for i, j in invalid or ()}):
        col = df.columns[j]
        v = raw.get((i, col), df[col].iat[i])
        if not skip[i] and not pd.isna(v) and str(v).strip():
            said = f'"{_short(v)}"' if isinstance(v, str) else _shown(v)
            out[i].append(Why(f"{col} {said} is not one of the choices its drop-down list allows", col))
    return out


MONEY_LOOK = 0.8  # a column wears one currency when this share of its numbers shows its sign
CASH = "$\u00a2-\u00a5\u20a0-\u20bf"
SIGN = re.compile(rf"\[\$([^\]-]*)[^\]]*\]|([{CASH}])")  # [$EUR-407], [$\u20ac-407], $, a pound, a euro...


@functools.lru_cache(maxsize=4096)
def currency_sign(fmt):
    """The currency a number format shows, or None: "$#,##0.00", its accounting padding (_($* #,##0.00_)), its negative
    sections and its colours all say "$", and so do "$"#,##0.00 and \\$#,##0.00 (a quoted or escaped sign is still the sign).
    The first section only, as it is the one a positive number wears."""
    first = re.sub(rf'"[^"{CASH}]*"|\\(?![{CASH}]).|_.|\*.|\[(?!\$)[^\]]*\]', "", fmt.split(";")[0])
    m = SIGN.search(first)
    return m and (m[1] or m[2]) or None


def _quoted(fmt):
    return f"'{_short(fmt)}'" if '"' in fmt else f'"{_short(fmt)}"'


def mixed_formats(df, column_types, shown):
    """AH-295: a cell of a money column shown another way: Amount's lines all wear "$#,##0.00", one "General" (1200.5 for
    $1,200.50) or "0%" (120050%). `shown` is what the pane read, a column's formats top to bottom as [format, rows]
    runs. A column wears a currency when 80%+ of its filled numbers show the same sign (decimals, padding and negative
    sections may differ; a totals row is blank here already). A cell that shows another is named, never fixed, unless its row wears that same look in
    every other money column: a ratio row (Gross margin % across a P&L) is a row's own format. -> reasons per row."""
    out = [[] for _ in range(len(df))]
    cols = {}
    rows = collections.defaultdict(list)
    for col, runs in zip(df.columns, shown or ()):
        if column_types.get(col) != "number":
            continue
        look = [f for f, n in runs for _ in range(n)]
        filled = [i for i in range(len(df)) if pd.notna(df[col].iat[i])]
        signs = collections.Counter(currency_sign(look[i]) for i in filled)
        sign, hits = signs.most_common(1)[0] if signs else (None, 0)
        if sign and hits >= MONEY_LOOK * len(filled):
            usual = collections.Counter(look[i] for i in filled if currency_sign(look[i]) == sign).most_common(1)[0][0]
            cols[col] = (look, filled, sign, usual)
            for i in filled:
                rows[i].append((col, look[i]))
    for col, (look, filled, sign, usual) in cols.items():
        for i in filled:
            if currency_sign(look[i]) == sign:
                continue
            peers = [f for c, f in rows[i] if c != col]
            if peers and all(p == look[i] for p in peers):
                continue
            out[i].append(Why(f'{col} {say(df[col].iat[i])} shows as {_quoted(look[i])} where the rest of {col} uses '
                              f'{_quoted(usual)}', col))
    return out


def underlines(df, skip, grid, borders):
    """AH-296: an accountant's final total has a double underline, and no other number does. The pane sends `borders`
    for the money columns that hold a total: the cells with a double border under them. The final total is the last
    formula of its column that reads the rows above, at or after its last SUM or SUBTOTAL (a net income under the
    totals, a balance sheet's liabilities and equity), with only totals rows under it. A formula row that reads the
    rows above may wear a double line (a balance sheet's two, a statement stacked over a schedule). -> reasons per row."""
    out = [[] for _ in range(len(df))]
    if not grid or not borders:
        return out
    double = {tuple(p) for p in borders["double"]}
    for j in sorted(set(borders["money"])):
        col = df.columns[j]
        adds = [i for i, row in enumerate(grid) if row[j]
                and (m := AGGREGATE.fullmatch(row[j].replace(" ", ""))) and (m[1] == "SUM" or m[2] in ("9", "109"))]
        if not adds:
            continue
        last = max(i for i, row in enumerate(grid) if row[j] and ABOVE.search(row[j]))
        if not skip[last + 1:].all():
            continue
        later = [i for i in range(max(adds) + 1, len(grid)) if grid[i][j] and ABOVE.search(grid[i][j])]
        if (last, j) not in double and not any((i, j) in double for i in later):
            out[last].append(Why(f"{col}'s final total has no double underline under it", col))
        for i, c in sorted(double):
            if c == j and not (grid[i][j] and ABOVE.search(grid[i][j])) and not skip[i] and pd.notna(df[col].iat[i]):
                out[i].append(Why(f"{col} {say(df[col].iat[i])} has a double underline under it, but only a final total gets one", col))
    return out


# AH-213: a subtotal is a formula of the rows above it in its own column, one range: =SUM(R[-9]C:R[-1]C),
# =SUBTOTAL(9,R[-9]C:R[-1]C), =AVERAGE(...) (SUBTOTAL's 1 and 101 average, 9 and 109 add)
AGGREGATE = re.compile(r"=(?:(SUM|AVERAGE)\(|SUBTOTAL\((1|9|101|109),)R\[-(\d+)\]C:R\[-(\d+)\]C\)")
ABOVE = re.compile(r"R\[-\d+\]")  # a reference to a row above, in R1C1
ASIDE = re.compile(r"^\W*(memo(randum)?|less|budget|note)\b|\bof which\b", re.I)  # a line a total leaves out on purpose (John, AH-293)
FULL = 2  # other subtotals of the column that add every row of their group: then adding them all is the column's way


def subtotals(df, skip, grid=None):
    """AH-213: a subtotal that leaves out a row of its own group, a total that adds subtotals and the rows they already
    add, and a subtotal typed over. The layout reader sends subtotal rows blank (AH-212), so their mistakes went unseen:
    9 planted ones on the complex bench's tuning episodes. Read from the pane's R1C1 text, never from the values alone. A
    row's group runs up from it to the nearest row that is blank, a totals row (skip) or worked out from rows above (a
    subtotal, a gross profit =R[-6]C-R[-1]C, a running balance: a column of those has no group to judge). A subtotal
    that leaves out rows of its group is judged only where FULL other subtotals of the column add all of theirs (an
    opening balance a Total movements leaves out is the layout) unless it is the column's only one and stops short of the rows right above it (AH-293: a lone Total missing
    the last row, never a Memo / Less / Budget / Note / "of which" line, John's list `ASIDE`); a SUBTOTAL skips the SUBTOTALs inside its range, as
    Excel does (a grand total of SUBTOTAL over the whole column counts nothing twice). -> reasons per row."""
    n, found = len(df), [{} for _ in range(len(df))]  # row -> {what is wrong: [(column, sentence)]}
    for j, col in enumerate(df.columns if grid else ()):
        f = [str(row[j]).replace(" ", "") if row[j] else None for row in grid]
        x = pd.to_numeric(df[col], errors="coerce").to_numpy(dtype=float)
        has = np.isfinite(x)
        agg = {}  # row -> (first row added, last row added, adds: SUM or SUBTOTAL 9/109, a SUBTOTAL)
        for i, v in enumerate(f):
            if v and (m := AGGREGATE.fullmatch(v)) and 0 < int(m[4]) <= int(m[3]) <= i:
                agg[i] = (i - int(m[3]), i - int(m[4]), m[1] == "SUM" or m[2] in ("9", "109"), m[1] is None)
        edge = [bool(skip[i] or i in agg or f[i] and ABOVE.search(f[i])) for i in range(n)]

        def group(i):
            t = i
            while t > 0 and not edge[t - 1]:
                t -= 1
            return t
        kind = lambda r: f[r] or "typed"  # a row's way of writing the column
        inside, left = {}, {}  # each subtotal within its group: the group's first row; the rows like its own it leaves out
        for i, (top, bot, _, _) in agg.items():
            if top >= (t := group(i)) and has[top:bot + 1].sum() >= 2:
                like = collections.Counter(kind(r) for r in range(top, bot + 1) if has[r]).most_common(1)[0][0]
                inside[i], left[i] = t, [r for r in [*range(t, top), *range(bot + 1, i)] if has[r] and kind(r) == like]
        full = sum(not lost for lost in left.values())
        adds = sum(not lost and agg[i][2] for i, lost in left.items())  # ...of them, those that add
        for i, lost in left.items():
            if full < FULL:
                lost = [r for r in lost if r > agg[i][1] and not any(
                    isinstance(c, str) and ASIDE.search(c.strip()) for c in df.iloc[r]
                )] if len(left) == 1 else []
            if lost:
                where = ("the row right above it" if lost == [i - 1] else "its first row" if lost == [inside[i]]
                         else f"{len(lost)} of them")
                word = "subtotal" if agg[i][2] else "average"
                found[i].setdefault(("left", *(i - r for r in lost)), []).append((col, (
                    f"The {word} in {col} adds {int(has[agg[i][0]:agg[i][1] + 1].sum())} of the {int(has[inside[i]:i].sum())} "
                    f"rows of its group and leaves out {where}")))
        for i, (top, bot, summed, sub) in agg.items():
            inner = [s for s in inside if top <= agg[s][0] and agg[s][1] <= bot and agg[s][2] and not (sub and agg[s][3])]
            twice = {r for s in inner for r in range(agg[s][0], agg[s][1] + 1) if has[r]}
            if summed and i not in inside and twice:
                many = len(inner) > 1
                found[i].setdefault(("twice", *(i - s for s in inner)), []).append((col, (
                    f"The total in {col} adds {len(inner)} subtotal{'s' if many else ''} and the {len(twice)} rows "
                    f"{'they' if many else 'it'} already add{'' if many else 's'}, so those rows count twice")))
        for i in range(n):  # a subtotal typed over: a totals row with a number and no formula, where the others add up
            if skip[i] and f[i] is None and has[i] and adds >= FULL and has[(t := group(i)):i].sum() >= 2:
                part = x[t:i][has[t:i]]
                total = round(float(part.sum()), _decimals(part))
                if abs(x[i] - total) > _cent(part) + 0.5 * 10.0 ** -_decimals(x[i:i + 1]):
                    found[i][("typed", col)] = [(col, f"{col} {say(x[i])} is typed where its other subtotals are formulas, "
                                                         f"and the rows of its group add up to {say(total)}")]
    # one slip a row: a subtotal filled right across its row leaves out the same rows in every column, said once, on the
    # first (the complex bench's planted skips were whole rows, each keyed to its first cell)
    also = lambda k: f", as {'do' if k > 1 else 'does'} {k} other column{'s' if k > 1 else ''} of this row" if k else ""
    return [[Why(said[0][1] + also(len(said) - 1), said[0][0]) for said in row.values()] for row in found]


def _role(df, column_types, skip, filled, off):
    """The rows of `off` (rows whose formula is not the column's usual one) that are every row of one label of a text
    column (5+ rows, never those of a label off writes partly): the label's own formula, a role, never a break."""
    out = set()
    for g in [c for c, t in column_types.items() if t == "text"][:64]:  # the first 64: a crafted wide sheet stays fast
        lab = df[g].astype(str).str.strip().where(~skip & ~_blank(df[g])).to_numpy(object)
        rows = collections.defaultdict(set)
        for i in filled:
            if not pd.isna(lab[i]):
                rows[lab[i]].add(i)
        out |= set().union(*(r for r in rows.values() if len(r) >= VARIANT and r <= off))
    return out


ROLE_ROWS = 10  # rows of a label that all hold a formula in a column but one typed: the label's own formula, typed over


def _typed_in_role(df, column_types, skip, filled, f):
    """-> (row, label column, label) for each typed cell of `filled` that is the only typed one among ROLE_ROWS+ filled
    rows of its label, in the first text column that shows it (the first 64 text columns)."""
    out, seen = [], set()
    for g in [c for c, t in column_types.items() if t == "text"][:64]:
        lab = df[g].astype(str).str.strip().where(~skip & ~_blank(df[g])).to_numpy(object)
        rows = collections.defaultdict(list)
        for i in filled:
            if not pd.isna(lab[i]):
                rows[lab[i]].append(i)
        for name, idx in rows.items():
            typed = [i for i in idx if f[i] is None]
            if len(idx) >= ROLE_ROWS and len(typed) == 1 and typed[0] not in seen:
                seen.add(typed[0])
                out.append((typed[0], g, name))
    return out


def formulas(df, column_types, skip, grid=None):
    """AH-152: a column worked out by one formula (Total =RC[-2]*RC[-1] in R1C1, the same text on every row) where a row
    holds a typed value, or another formula (=RC[-2]*R[1]C[-1], one row off). The values alone never show it: a typed
    250 that equals Qty x Price today is wrong the day Qty changes. grid = each cell's R1C1 formula or None, as the pane
    reads it; 80%+ of the column's filled cells, and 5+, must share one formula. A totals row's SUM is left out (skip).
    Never the first typed row of a column whose formula reads the row above (=R[-1]C+...): that row is the opening balance,
    and the card wrote =F1+D2-E2, reading the header (AH-389).
    -> (reasons, fix): fix[i] = {column: the shared formula}, the card's fix, known from the column, never invented."""
    out, fix = [[] for _ in range(len(df))], [{} for _ in range(len(df))]
    if not grid:
        return out, fix
    for j, col in enumerate(df.columns):
        f, blank = [row[j] for row in grid], _blank(df[col]).to_numpy()
        filled = [i for i in range(len(df)) if not skip[i] and (f[i] is not None or not blank[i])]
        # AH-198, Excel's own circular reference: a formula that names its own cell (=RC, =R[0]C[0]) shows 0 or its last
        # value, never its inputs', in a column of formulas or not (a bill of materials' rows each reach another row)
        own = {i for i in filled if f[i] is not None and OWN_CELL.search(re.sub(r'"[^"]*"', "", f[i]))}  # never in a string
        for i in own:
            out[i].append(Why(f"{col} refers to its own cell (a circular reference)", col))
        counts = collections.Counter(f[i] for i in filled if f[i] is not None)
        top = counts.most_common(1)
        if not top or top[0][1] < 5 or top[0][1] < SAME_FORMULA * len(filled):
            # AH-198 fix round 2, by role: where no one formula holds the column (a journal's Debit is typed, summed on its
            # total lines, worked out on its receivable lines), a typed value on the one row of a label of ROLE_ROWS+ rows
            # whose others all use a formula there (the receivable debited by hand) is that label's formula typed over
            for i, g, lab in _typed_in_role(df, column_types, skip, filled, f):
                v = df[col].iat[i]
                out[i].append(Why(f"{col} {_shown(v)} is typed where the other rows of {g} {_short(lab)} use a formula", col))
            continue
        # AH-198 fix round 2: a second formula the column writes on VARIANT+ rows is its own, as a spelling written 5+
        # times is the source's (62 yen invoices rounded to whole yen among 406 to the cent), and so is any formula on
        # every row of a label, those rows only (each assembly's roll-up, never a part's)
        variant = {i for i in filled if f[i] is not None and counts[f[i]] >= VARIANT} | _role(df, column_types, skip, filled, {
            i for i in filled if f[i] is not None and f[i] != top[0][0]})
        opening = filled[0] if CHAIN["col"].search(top[0][0]) else None  # a column that carries on from the row above starts from a typed row: the opening balance
        for i in filled:
            if i in variant - own or i == opening and f[i] is None:
                continue
            if f[i] is None:
                v = df[col].iat[i]
                said = f"{say(v)} is a typed number" if pd.api.types.is_number(v) and not isinstance(v, (bool, np.bool_)) \
                    else f'"{_short(v)}" is typed text'
                out[i].append(Why(f"{col} {said} where the column's other rows use a formula", col))
            elif f[i] != top[0][0] and i not in own:
                out[i].append(Why(f"{col} uses a different formula from the other rows of its column", col))
            if f[i] != top[0][0]:
                fix[i][col] = top[0][0]
    return out, fix


# AH-214: Excel's own "inconsistent formula" idea, read across a row as well as down a column, in a summary block too
SIBLINGS = 3  # cells of a row or column that share one formula before the one that breaks it is a slip
CALLS = re.compile(r"([A-Z][A-Z0-9.]*)\((\d+,)?")  # the functions a formula calls, in order: its shape
CHAIN = {"row": re.compile(r"(?<![\w\]])RC\[-1\]"), "col": re.compile(r"(?<![\w\]])R\[-1\]C(?![\[\d])")}  # the cell before
ABS_ROW = re.compile(r"(?<![\w\].$'\[])R(\d+)(?=C|:|[^\w\[]|$)")  # R6C6, R4C: an absolute row, never R[1], a name or a table


def _read(f):
    """A formula -> (its shape, its text with each absolute row a blank, those rows). Its shape is the functions it calls,
    a SUBTOTAL's or AGGREGATE's function number with them: SUBTOTAL(3,..) counts, SUBTOTAL(9,..) adds (a roster's
    subtotal row counts its IDs and adds its pay). Strings are never read."""
    shape = tuple(name + (num if name in ("SUBTOTAL", "AGGREGATE") else "")
                  for name, num in CALLS.findall(re.sub(r'"[^"]*"', '""', f)))
    rows = []
    blank = lambda m: (rows.append(int(m[1])), "R{}")[1]
    text = "".join(p if k % 2 else ABS_ROW.sub(blank, p) for k, p in enumerate(re.split(r'("[^"]*")', f)))
    return shape, text, tuple(rows)


def _distance(read, f, i):
    """=R6C6 on row 0 and =R7C6 on row 1 read as one formula, the cell 6 rows down: a column of links to the rows of
    another block (Budget FY =R6C6, =R7C6, ...) holds no two cells alike as typed."""
    _, text, rows = read[f]
    return (text, tuple(r - i for r in rows)) if rows else f


def _line(cells, chain):
    """cells: [(position, text)] of one shape in one row or column -> (the odd position or None, the pattern's text or
    None): the odd one where all the others, SIBLINGS or more, share one text; the pattern where over half do (2+). A
    chain (a running total, =RC[-1]+R[-1]C: `chain` finds the cell before it) has nothing before its first cell to
    add, so that cell has a formula of its own and sits out."""
    if len(cells) < 2:  # a cell alone: neither a pattern nor an odd one (a crafted column of 20,000 shapes stays quick)
        return None, None
    rest = collections.Counter(t for _, t in cells[1:]).most_common(1)
    if rest and cells[0][1] != rest[0][0] and chain.search(rest[0][0] if isinstance(rest[0][0], str) else rest[0][0][0]):
        cells = cells[1:]
    top = collections.Counter(t for _, t in cells).most_common(1)
    if not top or top[0][1] < 2 or 2 * top[0][1] <= len(cells):
        return None, None
    odd = [p for p, t in cells if t != top[0][0]]
    return (odd[0] if len(odd) == 1 and top[0][1] >= SIBLINGS else None), top[0][0]


def _runs(pos):
    """Positions of a line's formula cells, in order -> [(first position, positions)] of each unbroken run."""
    out = []
    for p in pos:
        if out and p == out[-1][1][-1] + 1:
            out[-1][1].append(p)
        else:
            out.append((p, [p]))
    return out


def formula_siblings(df, skip, grid=None):
    """AH-214: a formula whose row or column siblings, SIBLINGS or more of the same shape (the functions it calls), all
    share one formula that it breaks: a SUMIFS by region and quarter whose criteria point one row or column off, a
    COUNTIFS of the row above's code, a grand total that adds its "of which" rows. Down a column a formula is read as
    typed and with its absolute rows as distances (_distance), and a totals row sits out, as in formulas(). A cell that
    keeps the pattern of its other line is that line's way (the first month of a running balance, a corner total adding
    across) and never a break. Siblings are those of one unbroken run of formulas along the line: a blank or typed cell
    ends it (a cost per m2 past a blank row and a typed floor area, under a run of links, fix round 1 on the fresh
    held-out set). 6 planted on the complex bench's tuning episodes; the column check of AH-152 needs 5 rows
    and one text. Each formula text is read once: 600,000 cells of one SUMIFS stay quick. -> reasons per row, never a
    fix (which one is meant is unknown)."""
    n = len(df)
    out = [[] for _ in range(n)]
    if not grid:
        return out
    m = len(df.columns)
    f = [[str(row[j]) if row[j] else None for j in range(m)] for row in grid]
    read = {t: _read(t) for t in {t for row in f for t in row if t}}
    shape = [[read[t][0] if t else None for t in row] for row in f]
    # each line cut into runs at every cell with no formula, blank or typed: a cell is judged only against the siblings of
    # its own run (a cost per m2 past a blank row and a typed floor area is no sibling of the links above them)
    lines, run = {}, {}  # (axis, index, run's first position) -> {shape: (odd position, the pattern's texts)}; cell -> runs
    for i in range(n):
        for start, pos in _runs([j for j in range(m) if f[i][j]]):
            by = collections.defaultdict(list)
            for j in pos:
                by[shape[i][j]].append((j, f[i][j]))
                run[i, j] = {"row": ("row", i, start)}
            lines["row", i, start] = {s: (lambda o, p: (o, {p}))(*_line(c, CHAIN["row"])) for s, c in by.items()}
    for j in range(m):
        for start, pos in _runs([i for i in range(n) if f[i][j]]):
            lines["col", j, start], by = {}, collections.defaultdict(list)
            for i in pos:
                by[shape[i][j]].append(i)
                run[i, j]["col"] = ("col", j, start)
            for s, idx in by.items():
                got = []  # as typed (a SUMIFS copied down, its criteria row fixed) and read as distances (=R6C6, =R7C6)
                for how in (lambda t, i: t, lambda t, i: _distance(read, t, i)):
                    cells = [(i, how(f[i][j], i)) for i in idx]
                    # its pattern from every row, a totals row too; its odd cell only among the rows that are no total
                    got.append((_line([c for c in cells if not skip[c[0]]], CHAIN["col"])[0], _line(cells, CHAIN["col"])[1]))
                    if not any(read[f[i][j]][2] for i in idx):
                        break  # no absolute row: the distances are the text
                lines["col", j, start][s] = (next((o for o, _ in got if o is not None), None), {p for _, p in got})
    for i in range(n):
        for j in range(m):
            if not (t := f[i][j]):
                continue
            s, col, here = shape[i][j], df.columns[j], run[i, j]
            row_odd, col_odd = lines[here["row"]][s][0] == j, lines[here["col"]][s][0] == i
            if row_odd and not lines[here["col"]][s][1] & {t, _distance(read, t, i)}:
                names = [str(df.columns[k]) for k in range(m) if k != j and run.get((i, k), {}).get("row") == here["row"]
                         and shape[i][k] == s]
                more = f" and {len(names) - 3} more" if len(names) > 3 else ""
                out[i].append(Why(f"{col} is worked out differently from the {len(names)} other cells of its row that "
                                  f"share one formula ({', '.join(names[:3])}{more})", col))
            elif col_odd and not lines[here["row"]][s][1] & {t}:
                k = sum(1 for r in range(n) if r != i and not skip[r] and run.get((r, j), {}).get("col") == here["col"]
                        and shape[r][j] == s)
                out[i].append(Why(f"{col} is worked out differently from the {k} other rows of its column, which "
                                  "follow one pattern", col))
    return out


GROUP_ROWS = 5  # rows of a group, its odd one among them, before the start its other codes share is the group's own
GROUPS = 50  # labels a column holds at most to be read as the groups of a list
GROUP_COLS, CODE_COLS = 3, 16  # grouped columns and code columns read, in sheet order: a crafted wide sheet stays fast


def _code(v):
    """A cell as a code: text stripped, a whole number as its digits (an account 4000.0 as "4000"), else None."""
    if isinstance(v, str):
        return v.strip() or None
    if pd.api.types.is_number(v) and not isinstance(v, (bool, np.bool_)) and np.isfinite(v) and float(v).is_integer():
        return str(int(v))
    return None


def _start(prefix, digits):
    """The start some codes share (`prefix`, their os.path.commonprefix), cut back to before a run of digits it ends in
    (HTL-1001..HTL-1271 share "HTL-1": their start is "HTL-"); codes of digits alone (`digits`) keep theirs (accounts
    6000-6800 start with 6, their class)."""
    return prefix if digits or not prefix[-1:].isdigit() else prefix.rstrip("0123456789")


def _group_start(cs):
    """cs: [(row, code)] of one group -> (its start, (row, code) of the one code that alone breaks it, or None). The
    start without each code in turn, from the starts of the codes before and after it: a group of GROUP_ROWS+ rows
    whose codes but one share a longer start than all of them (8D-08..8D-32 and 8C-11 share only "8")."""
    c = [x for _, x in cs]
    digits = sum(x.isdigit() for x in c)
    whole = _start(os.path.commonprefix(c), digits == len(c))
    if len(c) >= GROUP_ROWS:
        pre, suf = [c[0]], [c[-1]]
        for x in c[1:]:
            pre.append(os.path.commonprefix([pre[-1], x]))
        for x in reversed(c[:-1]):
            suf.append(os.path.commonprefix([suf[-1], x]))
        suf.reverse()
        for y, x in enumerate(c):
            rest = [pre[y - 1]] if y else []
            rest += [suf[y + 1]] if y + 1 < len(c) else []
            s = _start(os.path.commonprefix(rest), digits - x.isdigit() == len(c) - 1)
            if len(s) > len(whole) and not x.startswith(s):
                return s, cs[y]
    return whole, None


def wrong_group(df, column_types, skip):
    """AH-214: a row filed under the wrong group. In a grouped list (a label of a text column on one block of rows, as
    the layout reader fills a merged label down), each group's codes in a text or id column share a start (HTL- for hand
    tools, 3. for the Build phase, 6 for operating expenses), its own, no other group's start nor a start of one. A code
    of a group of GROUP_ROWS+ rows that alone breaks its group's start and has another group's sits under the wrong
    heading (6 planted on the complex bench's tuning episodes). Two such codes in one group are a regrouping, never a
    slip. A row is said once, on the first column that shows it (a row moved whole carries its description too).
    -> reasons per row."""
    out, n, grouped = [[] for _ in range(len(df))], len(df), 0
    codes = {k: [_code(v) if not skip[i] else None for i, v in enumerate(df[k])]
             for k in [c for c, t in column_types.items() if t in ("text", "id")][:CODE_COLS]}
    for g in [c for c, t in column_types.items() if t == "text"][:64]:
        if grouped == GROUP_COLS:
            break
        lab = df[g].astype(str).str.strip().where(~skip & ~_blank(df[g])).to_numpy(object)
        rows, last = collections.defaultdict(list), None
        for i in range(n):
            if pd.isna(lab[i]):
                continue
            if lab[i] != last and lab[i] in rows or len(rows) > GROUPS:  # a label back after another: no block
                rows = None
                break
            rows[lab[i]].append(i)
            last = lab[i]
        if not rows or len(rows) < 2:
            continue
        grouped += 1
        for k, code in codes.items():
            if k == g:
                continue
            starts, odd = {}, {}
            for label, idx in rows.items():
                cs = [(i, code[i]) for i in idx if code[i]]
                if len(cs) >= 2 and (s := _group_start(cs))[0]:
                    starts[label] = s[0]
                    if s[1]:
                        odd[label] = (*s[1], len(cs) - 1)
            own = list(starts.values())
            if any(a != b and b.startswith(a) for a in own for b in own) or len(set(own)) < len(own):
                continue  # a start two groups share, or one inside another: no group has a start of its own
            for label, (i, c, m) in odd.items():
                theirs = [x for x, s in starts.items() if x != label and c.startswith(s)]
                if theirs and not out[i]:  # one at most: no start sits inside another
                    out[i].append(Why(f'{k} "{_short(c)}" starts like the rows under {theirs[0]} ("{starts[theirs[0]]}"), '
                                      f'not like the other {m} under {label} ("{starts[label]}")', k))
    return out


COPY_COLS = 300  # number columns compared, in sheet order: a crafted wide sheet costs at most 300 hashes


def repeated_columns(df, column_types, skip, grid=None):
    """AH-182: two number columns equal row for row, blank on the same rows: one series pasted twice (a student's data
    series; Pruitt's spider papers and a 2016 Cell paper retracted for copied blocks of numbers). Each needs 10+ numbers
    and 5+ distinct values, never in order (a time axis or an ID is no measurement) nor mostly formulas (=B2 is a copy
    by design). One note (worth a check) on the first row both fill: which copy is wrong is unknown. On 129 public tables
    one pair matched, a board-game table's max_playtime = playing_time, as the source has it."""
    out, seen = [[] for _ in range(len(df))], {}
    for j, col in [(j, c) for j, c in enumerate(df.columns) if column_types.get(c) == "number"][:COPY_COLS]:
        x = np.where(skip, np.nan, pd.to_numeric(df[col], errors="coerce").to_numpy(float))
        v = x[~np.isnan(x)]
        d = np.diff(v)
        if len(v) < 10 or len(np.unique(v)) < 5 or (d >= 0).all() or (d <= 0).all() \
                or grid and 2 * sum(row[j] is not None for row in grid) > len(v):
            continue
        first = seen.setdefault(hashlib.sha256(np.nan_to_num(x, nan=np.inf).tobytes()).digest(), col)
        if first != col:
            out[int(np.flatnonzero(~np.isnan(x))[0])].append(
                Why(f"{col} is the same {len(v):,} numbers as {first}, row for row: was one column pasted twice?", first, col))
    return out


SLIP_COLS, SLIP_EQUAL, SLIP_DISTINCT = 40, 8, 5
SLIP_SCALES = (10, 100, 1000)
SLIP_DIGITS = 3


def _digits_swapped(a, b):
    return b in _swaps(a) and len(say(a)) == len(say(b))


def _typo(a, b):
    """b as a slip typing a: two neighbouring digits swapped, one digit dropped or doubled, or the decimal point moved.
    Anything else is an honest difference (a budget's variance, a backorder, a discount: AH-314 review), and so is one
    digit wrong: 2 vs 3 shipped, 2013 vs 2014, 29.99 vs 24.99 differ that way honestly (John ruled, AH-314 round 3).
    Both need 3+ digits and one sign: ordered 10, shipped 0 or 2 is a backorder, -350 for 350 a flipped sign (round 4)."""
    s, t = say(a), say(b)
    if a * b < 0 or min(sum(c.isdigit() for c in v) for v in (s, t)) < SLIP_DIGITS:
        return False
    if _digits_swapped(a, b) or any(t == say(a * k) or s == say(b * k) for k in SLIP_SCALES):
        return True
    short, long = sorted((s, t), key=len)
    return len(long) == len(short) + 1 and any(long[:k] + long[k + 1:] == short for k in range(len(long)))


def posting_slips(df, column_types, skip, computed=()):
    """AH-314: two number columns equal on every filled row but one (a journal amount 350 posted as 530 in the ledger).
    8+ rows agree with 5+ distinct values (a 0/1 flag pair agrees by chance); two rows apart is two different columns;
    the one apart must read as a typo of its twin (`_typo`), else it is an honest change. Medium on that row, both
    cells named: which of the two is wrong is unknown, so never a fix. A Total row is never posted, so one apart alone
    is a wrong total for the totals checks (a two-year balance sheet's Total Assets, AH-290); a column mostly formulas
    is a copy by design, one typed over on purpose. The first 40 number columns, in sheet order (pairs grow with the
    square of the width)."""
    out = [[] for _ in range(len(df))]
    cols = [c for c in numbers(column_types) if not (c in computed and 2 * computed[c].sum() > len(df))][:SLIP_COLS]
    total = df.index.isin(df.attrs.get("total_rows", ()))
    x = {c: np.where(skip, np.nan, pd.to_numeric(df[c], errors="coerce").to_numpy(float)) for c in cols}
    for a, b in itertools.combinations(cols, 2):
        filled, both = ~np.isnan(x[a]) | ~np.isnan(x[b]), ~np.isnan(x[a]) & ~np.isnan(x[b])
        same = both & (x[a] == x[b])
        apart = np.flatnonzero(filled & ~same)
        if len(apart) != 1 or total[apart[0]] or same.sum() < SLIP_EQUAL or len(np.unique(x[a][same])) < SLIP_DISTINCT \
                or not _typo(x[a][apart[0]], x[b][apart[0]]):
            continue
        i = int(apart[0])
        swapped = " (the digits look swapped)" if _digits_swapped(x[a][i], x[b][i]) else ""
        out[i].append(Why(f"{b} {say(x[b][i])} is not {a} {say(x[a][i])}, though the two match on every other row{swapped}", a, b))
    return out


RUN_COLS, RUN_HOLD, RESET, RUN_MOST = 12, 8, 0.2, 4


def _running_drift(df, column_types, pins=None, computed=None, fixes=None):
    """AH-315: a balance that is the balance above plus one column minus another (or plus or minus one signed
    amount) on 8+ rows that move it, and breaks that on a few rows, 4 held for each (a student's Balance gained 100 from
    nowhere): Medium on each, the balance and its parts named; which of them is wrong is unknown, so never a
    fix. Two adjacent rows that break the run are no slip, unless they cancel: one balance cell typed wrong
    breaks its row and the next (AH-364). A row where a group column changes (a new account or item code, filled and never 0
    if a number, on at most a fifth of rows) starts its own balance, and a row with a number that closes the gap, in
    a column blank or 0 on every row that adds up (a one-off Fee), is explained by it and is never one of its parts,
    whose sign those rows never showed; so is a balance that is its row's amount alone where a date starts a new
    month (a year-to-date column back at January, or July for a fiscal year), or where a label column that repeats
    one cycle all the way down comes round to its first and the balance starts again at every such lap (Jan, 1 or
    Week 1 again on a sheet with no dates: a year-to-date starts again every lap, a cash book forgets once; anywhere
    else it forgot the balance above, which a monthly sheet cannot show). Equal means to 1e-12 of the balance, not
    of the amount: float noise on 12 million is 2e-9, a cent is 0.01, and a rate's 0.0011 is never 0.0038 plus
    0.0037. Totals and parameter rows come blanked (`score`), so no step reads them. The first 12 number columns, in
    sheet order (a try is a column and an ordered pair). AH-362: with `pins` (see confirm) the rows where it holds pin the
    balance and its parts, none of which is a formula (`computed`, AH-224): the balance carries a Debit of 412.5. AH-365: with
    `fixes` (a list of dicts), a break on one row alone that two digits swapped in one typed cell put right (`_swapped_balance`)
    is said of that cell and its value is `fixes`' "likely". AH-386: a break of one unit (`ONE_UNIT`) in a ledger of whole numbers only
    (no cents typed in the balance or its parts, AH-389) is no slip: an amortization schedule rounds each row's interest to the unit, so a textbook's Balance 154759 beside
    267949 + 18756 - 131947 = 154758 is rounding."""
    out = [[] for _ in range(len(df))]
    cols = numbers(column_types)[:RUN_COLS]
    if len(df) < RUN_HOLD + 1:
        return out
    v = {c: pd.to_numeric(df[c], errors="coerce").to_numpy(float) for c in cols}
    labels = [named_once(df[c]).to_numpy() if t in ("text", "id") else df[c].astype(str).to_numpy() for c, t in column_types.items()
              if t in ("text", "id") or t == "number" and np.nan_to_num(pd.to_numeric(df[c], errors="coerce").to_numpy(float)).all()]
    changed = [g[1:] != g[:-1] for g in labels]
    opens = opening(df, column_types)  # AH-442: a Balance b/d row starts the chain, read from the top or from the bottom
    reset = np.any([g for g in changed if g.mean() <= RESET] + [opens[1:] | opens[:-1]], axis=0)
    months = [(d.dt.year * 12 + d.dt.month).to_numpy(float) for d in (pd.to_datetime(df[c], errors="coerce") for c, t in column_types.items() if t == "date")]
    period = np.any([np.nan_to_num(np.diff(m)) != 0 for m in months] or [np.zeros(len(df) - 1, bool)], axis=0)
    laps = np.zeros(len(df) - 1, bool)
    for g in labels:
        p = np.flatnonzero(pd.Series(g).duplicated().to_numpy())[:1]
        if len(p) and (g[p[0]:] == g[:-p[0]]).all():
            laps[p[0] - 1::p[0]] = True
    moved = {c: np.nan_to_num(v[c][1:]) for c in cols} | {None: np.zeros(len(df) - 1)}
    for b in cols:
        step, known = np.diff(v[b]), ~np.isnan(v[b][1:]) & ~np.isnan(v[b][:-1]) & ~reset
        noise = 1e-12 * np.fmax(np.abs(v[b][1:]), np.abs(v[b][:-1]))
        others = [c for c in cols if c != b]
        for plus, minus in [(a, None) for a in others] + [(None, a) for a in others] + list(itertools.permutations(others, 2)):
            move = moved[plus] - moved[minus]
            fit = np.abs(step - move) <= noise
            alone = np.abs(v[b][1:] - move) <= noise
            restart = alone & (period | laps & alone[laps].all())
            held, broke = known & fit & (move != 0), np.flatnonzero(known & ~fit & ~restart)
            runs = [r for r in np.split(broke, np.flatnonzero(np.diff(broke) != 1) + 1) if len(r)]
            broke = [int(r[0]) for r in runs if len(r) == 1 or len(r) == 2 and abs(step[r[0]] - move[r[0]] + step[r[1]] - move[r[1]]) <= noise[r[1]]]
            if held.sum() < RUN_HOLD or any(c and not np.nan_to_num(v[c][1:][held]).any() for c in (plus, minus)):
                continue
            if pins is not None and 4 * len(np.unique(v[b][~np.isnan(v[b])])) > (~np.isnan(v[b])).sum() and not any(c in (computed or {}) for c in (b, plus, minus)):
                confirm(pins, len(df), np.flatnonzero(held) + 1, f"{b} = {b} above + {plus} - {minus}", [b, *(c for c in (plus, minus) if c)])
            if not broke or len(broke) < len(runs) or RUN_MOST * len(runs) > held.sum():
                continue
            said = False
            for k in (j + 1 for j in broke):
                gap = step[k - 1] - move[k - 1]
                if abs(gap) <= ONE_UNIT and _whole([v[c] for c in (b, plus, minus) if c]):
                    continue
                if any(not np.nan_to_num(v[c][1:][held]).any() and _closes(gap, v[c][k], _facing(((plus, 1), (minus, -1))) * _way(c), noise[k - 1]) for c in cols if c not in (b, plus, minus)):
                    continue
                typed = [(c, v[c][k], sign) for c, sign in ((plus, 1), (minus, -1)) if c and not (computed or {}).get(c, np.zeros(len(df), bool))[k]]
                if fixes is not None and (swap := _swapped_balance(gap, b, k, typed, v[b][k], v[b][k - 1], bool(known[k] and fit[k]) if k < len(df) - 1 else False,
                                                                                    bool(k >= 2 and known[k - 2] and fit[k - 2]),
                                                                                    {c for c, *_ in typed if not (np.nan_to_num(v[c][1:][held]) < 0).any()})) and not out[swap[0]]:
                    out[swap[0]].append(swap[3])
                    fixes[swap[0]][swap[1]] = float(swap[2])
                    said = True
                    continue
                parts = [(sign, c) for sign, c in (("+", plus), ("-", minus)) if c and np.nan_to_num(v[c][k])]
                terms = "".join(f" {sign} {c} {say(v[c][k])}" for sign, c in parts) + (f" = {say(v[b][k - 1] + move[k - 1])}" if parts else "")
                out[k].append(Why(f"{b} {say(v[b][k])} is not {say(v[b][k - 1])}{terms}, though every other row's {b} adds up that way", b, *[c for _, c in parts]))
                said = True
            if said:
                break
    return out


def running_drift(df, column_types, pins=None, computed=None, fixes=None):
    """AH-374: `_running_drift` of the sheet from the top and, where that says and pins nothing, from the bottom (a newest-first
    export, see `_both_ways`): the pins and cards of that way come back to their own rows."""
    pinned = lambda: sum(map(len, pins.values())) if pins is not None else 0
    before = pinned()
    out = _running_drift(df, column_types, pins, computed, fixes)
    if any(out) or pinned() > before:
        return out
    d, _, comp = _from_below(df, np.zeros(len(df), bool), computed)
    back_pins, back_fixes = {} if pins is not None else None, [{} for _ in range(len(df))] if fixes is not None else None
    back = _running_drift(d, column_types, back_pins, comp, back_fixes)
    for c, rules in (back_pins or {}).items():
        pins.setdefault(c, []).extend((m[::-1], rule) for m, rule in rules)
    for row, f in zip(fixes or (), (back_fixes or [])[::-1]):
        row.update(f)
    return _upright(back)


COUNTED = 0.95
GAPS_SHOWN = 5


def skipped_numbers(df, column_types, skip):
    """AH-288: an ID column of numbers (not codes typed as text, "000101") that counts up by 1 with a few numbers missing (checks 1041, 1042, 1045): the numbers an auditor
    asks about. `load._in_sequence` says the column is a sequence; 95%+ of the span present says it is nearly consecutive,
    so a column of random IDs, or one counting by 10, never gets a note. One note (worth a check) on the first row after
    the first gap, naming up to GAPS_SHOWN gaps: a missing number is a fact, not a slip, so no fix."""
    out = [[] for _ in range(len(df))]
    for col, t in column_types.items():
        s = df[col][~skip].dropna() if t == "id" and pd.api.types.is_numeric_dtype(df[col]) else ()
        if not len(s) or not _in_sequence(s):
            continue
        u = np.unique(s.to_numpy(dtype=float))
        at = np.flatnonzero(np.diff(u) > 1)
        if not len(at) or len(u) < COUNTED * (u[-1] - u[0] + 1):
            continue
        gaps = [say(u[k] + 1) if u[k + 1] - u[k] == 2 else f"{say(u[k] + 1)}-{say(u[k + 1] - 1)}" for k in at]
        said = f"{', '.join(gaps[:-1])} and {gaps[-1]}" if 1 < len(gaps) <= GAPS_SHOWN else \
            ", ".join(gaps[:GAPS_SHOWN]) + (f" and {len(gaps) - GAPS_SHOWN} more" if len(gaps) > GAPS_SHOWN else "")
        out[s.index[s == u[at[0] + 1]][0]].append(Why(f"{col} skips {said}", col))
    return out


GENE = re.compile(r"[A-Za-z]+[A-Za-z0-9.-]*")  # TP53, BRCA1, Sept2, HLA-DRB1: letters, then letters, digits, - and .
MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)"
AS_DATE = re.compile(rf"\d{{1,2}}-{MONTH}(?:-\d{{2,4}})?|{MONTH}-\d{{1,4}}|\d{{4}}-\d\d-\d\d(?:[T ][\d:.]+)?", re.I)
SERIALS = (36526, 73050)  # 2000-01-01 to 2099-12-31 as Excel's date serials: a date cell in a text column comes as one


def gene_dates(df, column_types, skip):
    """AH-182: Excel turns gene names into dates when they are typed or opened from a CSV (SEPT2 -> 2-Sep, MARCH1 ->
    1-Mar): 19.6% of papers with Excel gene lists (Ziemann 2016), 30.9% in 2014-2020 (Abeysooriya 2021). In a text column
    of gene symbols (20+ labels of 2 to 15 characters with a digit or in capitals, 90%+ of its filled cells, half of
    them with a digit), a cell that is a date, or a whole number 36526 to 73050 (its serial), is no gene. Never a fix:
    the old name is unknown."""
    out = [[] for _ in range(len(df))]
    for col, t in column_types.items():
        if t != "text":
            continue
        s = df[col][~skip & ~_blank(df[col]).to_numpy()].astype(str).str.strip()
        date = s.str.fullmatch(AS_DATE)
        serial = pd.to_numeric(s.where(s.str.fullmatch(r"\d{5}(?:\.0+)?")), errors="coerce").between(*SERIALS)
        digit = s.str.contains(r"\d")
        gene = ~date & s.str.fullmatch(GENE) & s.str.len().between(2, 15) & (digit | (s == s.str.upper()))
        # ...and half of them with a digit (TP53, BRCA1; HGNC's symbols mostly are): capitals alone were US states, whose
        # stray ZIP and ISO date were 12 "dates among gene names" on 129 public tables (AH-182 build)
        if gene.sum() < 20 or gene.mean() < 0.9 or 2 * (gene & digit).sum() < gene.sum():
            continue
        for i in s.index[date]:
            out[i].append(Why(f'{col} "{s[i]}" is a date among gene names: Excel turns names such as SEPT2 or MARCH1 into '
                              "dates when they are typed or opened from a CSV", col))
        for i in s.index[serial]:
            out[i].append(Why(f"{col} {say(float(s[i]))} is the date {_serial(s[i])} as Excel stores it, a date among gene "
                              "names: Excel turns names such as SEPT2 or MARCH1 into dates when they are typed or opened "
                              "from a CSV", col))
    return out


def knobs(strength=5):
    """How hard to look, 0-10 -> (level, k). k = how many robust spreads out a value must be to count as weird.
    5 = the tuned default (k 6, bench 51/51). Each step up lowers the bar ~10% and may add a check, so a row flagged
    at s stays flagged at s+1. 0: hygiene + obvious typos; 1+: values past their column's range; 3+: breaks in a
    series; 5+: odd mixes across columns; 7+: a value past its usual limit that few others pass is worth a check (Low;
    "few" = detectors.FEW, and the sentence says how many). The floor (k 3.5 at 10) stays above the baseline band of 3.
    k alone made 5 and 10 flag the same sure mistakes on every sheet John would scan (AH-14)."""
    s = min(10, max(0, int(strength)))
    return s, 6 * 0.9 ** (s - 5)


ALONE = 7  # from this level, a value past its usual limit that few others pass is listed (Low), not only noted
# AH-205: the kind of check behind each reason, one word, so the pane can stop one kind in one column ("Stop checking
# spelling in Glass") and what a Dismiss teaches is said of the checks it can teach. The checks of one cell's own value:
# a value the user dismissed there is accepted, in that column, on every row. Never a check of a row's arithmetic, an
# order, a record, a formula, a duplicate, a blank or a value read against its row's key, label or neighbours: the same
# value is wrong in the next row (accept must never silence a sum)
KINDS = ("duplicate", "type", "blank", "placeholder", "code", "far_date", "sum", "spelling", "lost_zero", "date_form",
         "formula", "order", "gene_date", "date_order", "record", "balance", "scale", "key", "own_scale", "shifted",
         "fraction", "whole_number", "named_bound", "repeated_column", "limits", "series", "combination", "subtotal",
         "validation", "group", "format", "rule", "ledger", "total", "number_gap", "depreciation", "schedule")
ONE_CELL = frozenset(("limits", "spelling", "type", "code", "far_date", "date_form", "lost_zero", "placeholder",
                      "gene_date", "fraction", "whole_number", "named_bound", "shifted", "validation", "scale"))
DETECTOR_KINDS = {"limits": "limits", "sequence": "series", "ecod": "combination"}
GROUP_NORMAL = frozenset(("limits", "combination"))  # the whole column's judgments a group's own normal answers (AH-223)


def _optional(df, skip, col):
    """AH-393: a ledger's text column a blank is no slip in: it is blank on OPTIONAL rows or more (a reference, a tracking
    department), or it is free text, FREE of its filled cells distinct (a memo, a payee, a reference: each row's own).
    A category the column repeats (a Dept "Ops" on every other row) with one blank is a value left out."""
    v = df[col][~skip & ~_blank(df[col])]
    return len(df) - len(v) - int(skip.sum()) >= OPTIONAL or len(v) > 0 and v.astype(str).nunique() >= FREE * len(v)


def free_text(df, column_types, skip):
    """AH-402: a ledger's free-text columns: named for a description (memo, narration, details), or not named for an
    account and FREE of their filled cells distinct. What a person wrote there is no accounting mistake: a posted journal's
    memo "amortize prepaid" was rewritten "Amortize prepaid", a wrong fix. An account's name is still spelt as the others."""
    out = set()
    for c, t in column_types.items():
        h, v = str(c).lower(), df[c][~skip & ~_blank(df[c])].astype(str)
        if t == "text" and (WORDS["description"].search(h) or not WORDS["account"].search(h) and len(v) and v.nunique() >= FREE * len(v)):
            out.add(c)
    return out


def _about(reason):
    """The column a reason is about: the first it names (the cell the pane colours first), or None."""
    return (getattr(reason, "cols", ()) or (None,))[0]


def report_rows(df, skip, texted, typed):
    """AH-380: the rows of a report or form: a number typed as text and a typed total that is wrong, each Medium, no card."""
    rows = []
    for i in range(len(df)):
        said = texted[i] + typed[i]
        rows.append({"severity": "Medium", "bucket": "Irregularities", "reason": "; ".join(said), "magnitude": 0.0,
                     "cells": [c for c in df.columns if any(c in r.cols for r in said)], "likely": {}, "maybe": {}, "choices": {}, "exact": {}, "formula": {},
                     "kinds": [["type" if r in texted[i] else "total", r.cols[0]] for r in said]} if said and not skip[i] else
                    {"severity": None, "bucket": None, "reason": "", "magnitude": 0.0})
    return rows


def _no_guess(lim, cols, proven=(), kinds=("likely", "maybe")):
    """AH-386: a Debit or Credit amount is the size of its account, so a limit built from the other accounts' amounts names
    no value the cell was meant to have (a textbook's 36,500 was "maybe 3650"): the cell may stay flagged, with no card
    and no guess in the sentence. A slip the entry's balance proves reaches the card by `balances`."""
    for kind in kinds:
        for i, said in enumerate(lim[kind]):
            for col in () if i in proven else cols:
                if (fix := said.pop(col, None)) is not None:
                    lim["reasons"][i] = [Why(r.replace(f" ({kind} {say(fix)})", ""), *r.cols) if r.startswith(f"{col} weird limit is") else r
                                         for r in lim["reasons"][i]]


SIZE_ROWS = 5  # numbers a column needs before a size alone is a Medium flag or a guess a card writes


def _no_size_guess(lim, df, cols, proven=()):
    """AH-451: in a column of fewer than SIZE_ROWS numbers a value that comes only from its size (a zero too many or dropped,
    "(maybe 24300)" for 243000) is never a card: the limits compare a cell with the other rows, and a real 243,000 among 18,000
    and 9,500 looks the same. The cell may stay flagged, with no value and no guess in the sentence; a sign flip is no size,
    and a slip the row's own arithmetic proves reaches the card by `balances`, `solved` or a sum."""
    for col in cols:
        if df[col].notna().sum() >= SIZE_ROWS:
            continue
        for kind in ("likely", "maybe"):
            for i, said in enumerate(lim[kind]):
                if i not in proven and (fix := said.get(col)) is not None and fix != -float(df[col].iat[i]):
                    del said[col]
                    lim["reasons"][i] = [Why(r.replace(f" ({kind} {say(fix)})", ""), *r.cols) if r.startswith(f"{col} weird limit is") else r
                                         for r in lim["reasons"][i]]


def score(df, column_types, errors_log, limits, order_by, strength=5, saved=(), grid=None, learned=None, invalid=None, ruled=None,
          start_row=None, shown=None, borders=None):
    """-> (rows, status). Severity = votes: 1 Low, 2 Medium, 3+ High. Weird limit or hygiene hit = at least Medium.
    Totals/summary rows are left out of every check (their numbers would distort the rest) and say so.
    learned (AH-205): (accepted, ignored, dismissed): the cells {(row, column)} holding a value the user dismissed in that
    column, the [kind, column] pairs the user stopped, and the rows left as they are (dismissed). A reason they mute is
    dropped before severity is decided. invalid (AH-213): [row, column] of each cell Excel says breaks its drop-down list.
    ruled (AH-217): the reasons per row of the subject rules the sheet kept (rules.kept), Medium as a sum's or an order's.
    start_row (AH-222): the header's 0-based sheet row, so a row the formulas read by its fixed number is found.
    shown (AH-295): each column's number formats as [format, rows] runs, for mixed_formats. borders (AH-296): see underlines."""
    n, skip = len(df), summary_rows(df)
    ledger_sheet = reads_as_ledger(df, column_types)
    measured, column_types = column_types, labels(df, column_types) if ledger_sheet else column_types
    empty = df[[c for c in df.columns if c != "source_file"]].apply(_blank).all(axis=1).to_numpy()  # before totals are blanked
    under = underlines(df, skip, grid, borders)  # before the totals are blanked
    sums_typed = typed_totals(df, column_types, skip, grid)  # AH-292: before the totals rows are blanked, like `tot`
    if is_report(df, column_types, skip, errors_log):
        return report_rows(df, skip, text_numbers(df, column_types, skip), sums_typed), {k: "sat out: this sheet looks like a report" for k in ("limits", "sequence", "ecod")}
    trial = trial_balance(df, column_types, skip)  # AH-287: before the totals rows' numbers are blanked
    above = ~skip & ~df.index.isin(df.attrs.get("total_rows", ()))
    sums_typed = [[r for r in s if not any(r.cols[0] in x.cols and abs(pd.to_numeric(df[r.cols[0]].iat[i]) - pd.to_numeric(df[next(o for o in x.cols if o != r.cols[0])][above]).sum()) < 0.005 for x in t)]
                   for i, (s, t) in enumerate(zip(sums_typed, trial, strict=True))]  # a typed total equal to the other side's rows: the gap trial_balance already says
    ledger = [t + b for t, b in zip(trial, balance_sheet(df, column_types, skip), strict=True)]  # AH-290: before the totals rows' numbers are blanked
    tot = subtotals(df, skip, grid)  # AH-213: the totals rows themselves, judged by their formulas, before they are blanked
    tot = [t + [w for w in k if not any(w.cols[0] in y.cols for y in said)] for t, k, said in zip(tot, near_totals(df, column_types, skip, grid), sums_typed, strict=True)]  # AH-307: and by their typed number
    params, jumps = parameter_rows(df, column_types, grid, start_row)  # AH-222: left out of every column check, as a total
    skip = skip | params
    df = df.copy()
    if nums := [c for c, t in column_types.items() if t in ("number", "id")]:  # (pandas 3 fails on an empty column list)
        df.loc[skip, nums] = np.nan
    errors_log = [e for e in errors_log if not skip[e[0]]]
    s, k = knobs(strength)
    # the row's own arithmetic first: a value in a cell of a rule that holds on its row is confirmed by it, never a slip
    # the limits vote on or offer a typo for (AH-74, see confirm)
    held = {}
    paired, solved, fits, picked, rate = pairs(df, column_types, skip, limits, held, grid)
    add = [list(dict.fromkeys(s + m + e + (r if not (s or m or e) else []))) for s, m, e, r in zip(
        sums(df, column_types, skip, held, grid), paired, small_sums(df, column_types, skip, grid, held), rate, strict=True)]
    # a formula's value is worked out from its inputs: its odd value is theirs, so the limits never judge or name it (Net
    # =Debit-Credit said every big debit twice), and a column of formulas adds nothing to a mix of values (AH-198)
    computed = {c: np.array([row[j] is not None for row in grid]) for j, c in enumerate(df.columns)
                if grid and any(row[j] is not None for row in grid)}
    relation, relation_fix = swapped_sums(df, column_types, skip, computed)
    fresh = [not a for a in add]
    both = [f or len(x) == 2 for f, x in zip(fresh, relation_fix, strict=True)]  # AH-383: an exchange is said beside a sum check's sentence
    add = [a + r if f else a for a, r, f in zip(add, relation, both, strict=True)]
    swap_fix = [r if f else {} for r, f in zip(relation_fix, both, strict=True)]
    records = _records(df, column_types, skip)  # AH-198: a journal entry's lines, an order's items
    # ...and a record's own arithmetic: an amount in an entry whose debits equal its credits is no lone slip, which would
    # break the balance (a 1,184,000 machine bought, "likely 11840", AH-198 fix round 2)
    for g, run, a, b, _, ta, tb in _books(df, column_types, skip, records, computed):
        agree = (ta - tb).round(6).abs() < 0.005
        confirm(held, len(df), np.flatnonzero(np.isin(run, agree.index[agree])), f"{g}'s {a} and {b} agree", (a, b))
    agreeing = _agreeing(df, column_types, skip, records, computed)
    if agreeing.any() and (pair := ledger_pair(column_types)):
        confirm(held, len(df), np.flatnonzero(agreeing), f"{pair[0]} and {pair[1]} agree", pair)
    drift_fix = [{} for _ in range(len(df))]
    drift = running_drift(df, column_types, held, computed, drift_fix)
    reads = _reads(grid, list(df.columns))
    in_step(df, column_types, skip, limits, reads, held)  # AH-208: a big row, not a slip
    # saved: the columns whose limits the user set - their limits win, so nothing is listed past the data's own band
    protected = fairness.protected(column_types)
    amounts = trial_balance_amounts(df, column_types, skip) + account_amounts(df, column_types)
    pooled = {c: t for c, t in measured.items() if c not in amounts}
    sides = {c for c in amounts if any(rx.search(str(c)) for rx in LEDGER_SIDES)}
    lim = limits_detector(df, {c: t for c, t in measured.items() if c in pooled or c in sides}, limits, typos_only=s < 1,
                          listing=s >= ALONE, quiet=set(protected) | set(saved), held=held, computed=computed, amounts=sides)
    pair = ledger_pair(column_types) or ()
    named = {c for c in numbers(column_types) if any(rx.search(str(c)) for rx in LEDGER_SIDES)}
    if not all(any(rx.search(str(c)) for c in column_types) for rx in LEDGER_SIDES):
        named = set()
    _no_guess(lim, {*pair, *amounts, *named})
    wide = broad(df, measured) if ledger_sheet else []
    accounting = ledger_sheet or lists_accounts(df, measured)
    # protected columns (Age, Gender, Location...) are checked for slips like any column (limits, blanks, spellings), but
    # never used to judge whether a person is unusual: a 74-year-old is not an anomaly for being 74 (fairness blueprint)
    judged = {c: t for c, t in pooled.items() if c not in protected
              and not (c in computed and 2 * computed[c].sum() > n)}
    # the sentence and the card name one value. Where the row's arithmetic and a typo pattern disagree, the typo wins only
    # when the rule holds with it within its own rounding: "Spend -3314.28 (likely 3314.28)" had a card of 3314.7, worked
    # out from a CPC rounded to the cent; else the arithmetic, said in the sentence too: "OnHand 1500 (likely 150)" had a
    # card of 15, StockValue 426.3 = 15 x 28.42 (AH-128)
    for i in range(n):
        for col, v in list(solved[i].items()):
            for kind in ("likely", "maybe"):
                if (old := lim[kind][i].get(col)) is None or old == v:
                    continue
                if fits[i][col](old):
                    del solved[i][col]
                    break
                del lim[kind][i][col]
                lim["reasons"][i] = [Why(r.replace(f" ({kind} {say(old)})", f" (likely {say(v)})"), *r.cols)
                                     if r.startswith(f"{col} weird limit is") else r for r in lim["reasons"][i]]
    dets = {"limits": lim,
            "sequence": sequence_detector(df, judged, order_by, k) if s >= 3 else _result(n, "strength below 3"),
            "ecod": ecod_detector(df, judged, k, limits) if s >= 5 else _result(n, "strength below 5")}
    # DBSCAN cut 2026-10-07: 90s/100k rows, 81% false alarms, bench same without it
    ran = [d for d in dets.values() if d["ran"]]
    (dup, repeats), (typ, typ_coded), (blank, spread) = duplicates(df, errors_log, column_types, skip), type_errors(df, errors_log, column_types), blanks(df, column_types, skip, errors_log, computed=computed, agreeing=agreeing)
    plain = layout_rows(df, column_types, errors_log) if ledger_sheet else np.zeros(n, bool)
    optional = functools.cache(lambda c: _optional(df, skip, c))
    soft = lambda r: ledger_sheet and column_types.get(_about(r)) in ("text", "id") and optional(_about(r))
    typ = [[] if plain[i] else t for i, t in enumerate(typ)]
    spread = [[] if plain[i] else s + [r for r in b if soft(r)] for i, (s, b) in enumerate(zip(spread, blank, strict=True))]
    dup = [[r for r in d if not (agreeing[i] and agreeing[int(re.match(r'Duplicate of row (\d+)', r)[1]) - 2])] for i, d in enumerate(dup)]
    blank = [[r for r in b if not soft(r) and not plain[i]] for i, b in enumerate(blank)]
    (hole, coded), far = placeholders(df, column_types, skip), far_dates(df, column_types, skip, computed)
    zeros = lost_zeros(df, column_types, skip)
    above = order(df, column_types, skip)  # AH-178: a 10th percentile above its 90th, a Low above its High
    before, before_maybe = date_order(df, column_types, skip, far, records)  # AH-198: delivered before it shipped
    slipped, slipped_maybe = date_swaps(df, column_types, skip, before_maybe, records, computed)
    same = same_in_record(df, column_types, skip, records, computed)
    owed, owed_fix = balances(df, column_types, skip, records, computed)
    (carry, carry_fix), twice = carried(df, column_types, skip, computed), reused_ids(df, measured, skip)  # AH-292: a balance that does not carry, a number used twice
    grouped, grouped_fix = carried_by_group(df, column_types, skip, computed)  # AH-375: ...kept per group in one list
    carry_fix = [f if c else g for c, f, g in zip(carry, carry_fix, grouped_fix, strict=True)]
    carry = [c or g for c, g in zip(carry, grouped, strict=True)]
    carry = [c or f for c, f in zip(carry, flipped_balance(df, column_types, skip, computed), strict=True)]
    carry = [[r for r in c if not set(r.cols) <= set(ledger_pair(column_types) or ())] for c in carry]
    owed = [o + t + c for o, t, c in zip(owed, ledger, carry, strict=True)]
    owing = {i for i, o in enumerate(owed) if o}
    _no_guess(lim, wide, owing)
    _no_guess(lim, numbers(measured) if ledger_sheet else (), owing, ("maybe",))
    _no_size_guess(lim, df, numbers(measured), owing)
    dup = [d or n for d, n in zip(dup, document_numbers(df, measured, skip), strict=True)]  # AH-287
    twice = [[r for r in t if not set(r.cols) <= {c for x in d for c in getattr(x, "cols", ())}] for d, t in zip(dup, twice, strict=True)]  # one number used twice, one flag
    # ...never a cell the limits named, nor one its row's arithmetic or its record's balance confirms (`held`): a real
    # entry 100x its account's usual size, its debits equal to its credits, was "a slip of zeros" (AH-223)
    named = [{c for r in said for c in r.cols} for said in lim["reasons"]]
    # AH-224: ...but a rule one of whose columns is a formula reading the cell is no witness for it, which repeats the
    # slip: a bill of quantities' Amount =Qty*Rate agreed with a Qty typed 7000 for 700 m2 (complex bench, granite BOQ)
    within = {}
    for c, rules in held.items():
        for _, rule in rules:
            within.setdefault(rule, set()).add(c)
    for c, rules in held.items():
        for m, rule in rules:
            if any(c in reads.get(d, ()) for d in within[rule]):
                continue
            for i in np.flatnonzero(m):
                named[i].add(c)
    scaled, normal = by_scale(df, column_types, skip, k, computed, named)
    calc, calc_fix = formulas(df, column_types, skip, grid)  # AH-152: a typed value or another formula among a column's formulas
    # AH-214: ...and a formula that breaks its row's or column's siblings, a totals row's too (the grand total that adds
    # its "of which" rows), each cell said once
    for i, said in enumerate(formula_siblings(df, skip, grid)):
        named = {c for r in calc[i] for c in r.cols}
        calc[i] += [r for r in said if r.cols[0] not in named]
    # ...and where it pins the broken cell, a sum about that cell names it alone: its inputs are fine (AH-198). A part of
    # the sum too, not only its total: Net Pay typed over =Gross-Fed-SS-Medicare made "Gross Pay does not add up" name
    # Gross Pay and three deductions that were right (8 valid cells in 2 payrolls, AH-211 episodes 17 and 20)
    for i, said in enumerate(calc):
        pinned = {c for r in said for c in r.cols}
        add[i] = [Why(r, *[c for c in r.cols if c in pinned]) if (" does not add up" in r or " do not add up: " in r) and pinned & set(r.cols) else r
                  for r in add[i]]
    # AH-323: one depreciation slip, one sentence: on a 12-year schedule a wrong Accumulated Depreciation was also said by
    # the sum (Year x Expense) and the running balance; the depreciation check reads the whole schedule, so it speaks alone
    # about the cells it reads (a slip of its own in other columns of that row, a Cost not Units x Rate, is still said)
    dep = depreciation(df, column_types, skip)
    for i, said in enumerate(dep):
        cols = {c for r in said for c in r.cols}
        add[i], owed[i] = [r for r in add[i] if not cols & set(r.cols)], [r for r in owed[i] if not cols & set(r.cols)]
    genes = gene_dates(df, column_types, skip)  # AH-182: a gene name Excel turned into a date
    forms, many_forms = date_forms(df, column_types, skip)
    code, coded_top = codes(df, column_types, skip)
    spell, spell_fix, missed, spell_maybe, spell_exact = spellings(df, column_types, skip)
    if written := free_text(df, column_types, skip) if accounting or pair else set():
        spell, missed = ([[r for r in said if _about(r) not in written] for said in x] for x in (spell, missed))
        spell_fix, spell_maybe, spell_exact = ([{c: w for c, w in f.items() if c not in written} for f in x] for x in (spell_fix, spell_maybe, spell_exact))
    spell, spell_fix, spell_exact, missed = ([[] for _ in range(n)], [{} for _ in range(n)], [{} for _ in range(n)], [m + s for m, s in zip(missed, spell, strict=True)]) if ledger_sheet else (spell, spell_fix, spell_exact, missed)
    if pair and not ledger_sheet:  # AH-449: a journal with a Debit and a Credit column but no date: capitals are a note, never a card...
        numbered = any(ENTRY_HEAD.search(str(c)) for c in df.columns if c not in pair)  # ...unless its entries are numbered and the first letter alone is the slip

        def first_letter(i, c, w):
            v = str(df[c].iat[i])
            return numbered and v[:1] != w[:1] and v[:1].lower() == w[:1].lower()  # "cash" for "Cash"; "Bank account" and "Bank Account" are two house styles
        kept = [{c: w for c, w in f.items() if first_letter(i, c, w)} for i, f in enumerate(spell_fix)]
        spell_exact = [{c: w for c, w in f.items() if first_letter(i, c, w)} for i, f in enumerate(spell_exact)]
        missed = [m + [r for r in said if r.cols and not all(c in k for c in r.cols)] for m, said, k in zip(missed, spell, kept, strict=True)]
        spell = [[r for r in said if r.cols and all(c in k for c in r.cols)] for said, k in zip(spell, kept, strict=True)]
        spell_fix = kept
        spell_maybe = [m if numbered else {c: w for c, w in m.items() if not any(r.cols == (c,) and "is lowercase where" in r for r in said)} for m, said in zip(spell_maybe, missed, strict=True)]
    proven = coded_spellings(df, column_types, skip, spell_maybe)  # AH-198: "Acounts Payable" on Account 2000
    if ledger_sheet:
        spell_maybe = [{c: w for c, w in m.items() if any(c in r.cols for r in p)} for m, p in zip(spell_maybe, proven, strict=True)]
    look, look_maybe = lookalikes(df, column_types, skip)  # AH-252: a code with a Cyrillic or dotted letter
    for fix, found in zip(spell_maybe, look_maybe, strict=True):
        fix.update(found)
    keyed = same_by_key(df, column_types, skip, computed)  # AH-198 fix round 2: a part's one unit cost
    gaps, explained = group_gaps(df, column_types, skip, computed)  # AH-208: a close date on one open claim
    # ...and a blank its label's slip explains is that slip, never a cell left out too (AH-211)
    blank = [[r for r in said if _about(r) not in explained[i]] for i, said in enumerate(blank)]
    own = own_scale(df, column_types, skip, records, computed)  # ...a x10 in one entity
    sided, sided_fix = side_minus(df, column_types, skip)
    # AH-413: ...said and written only where the sheet's own arithmetic proves it (`minus_proof`; an entry with an Entry
    # column it leaves off is `balances`' to say, with its card); never where it carries the minus as typed (that or `held`:
    # a correction written that way, whose card broke the sheet); where nothing speaks, a Low question with no card
    proof = [{c: "typed" if any(m[i] for m, _ in held.get(c, ())) else minus_proof(df, column_types, skip, i, c, computed, errors_log)
              for c in f} for i, f in enumerate(sided_fix)]
    asked = [[r for r in said if proof[i][r.cols[0]] is None] for i, said in enumerate(sided)]
    sided = [[r for r in said if proof[i][r.cols[0]] == "fix"] for i, said in enumerate(sided)]
    sided_fix = [{c: w for c, w in f.items() if proof[i][c] == "fix"} for i, f in enumerate(sided_fix)]  # AH-419: its line's only amount, so no other slip on it
    # each list of reasons with its kind (AH-205), in the order the row's sentence says them
    hyg = [("duplicate", dup), ("type", typ), ("blank", blank), ("placeholder", hole), ("code", code), ("far_date", far),
           ("sum", add), ("spelling", spell), ("lost_zero", zeros), ("date_form", forms), ("formula", calc), ("order", above),
           ("gene_date", genes), ("date_order", before), ("date_order", slipped), ("record", same), ("balance", owed), ("duplicate", twice), ("scale", scaled),
           ("spelling", proven), ("spelling", look), ("key", keyed), ("own_scale", own), ("blank", gaps), ("subtotal", tot),
           ("validation", outside_list(df, skip, errors_log, invalid)), ("group", wrong_group(df, column_types, skip)),
           ("series", jumps), ("type", text_numbers(df, column_types, skip)),
           ("ledger", accounts(df, column_types, skip)), ("ledger", sided), ("ledger", both_sides(df, column_types, skip)), ("total", sums_typed),
           ("repeated_column", posting_slips(df, column_types, skip, computed)), ("balance", [[w for w in d if not any(w.cols[0] == k.cols[0] for k in said) and not {c for r in gone for c in r.cols} & set(w.cols)] for d, said, gone in zip(drift, carry, dep, strict=True)]),
           ("depreciation", dep)] + (
              [("rule", ruled)] if ruled else [])
    sched = schedules(df, column_types, skip)  # AH-425: flags only, never a value
    told = [{c for _, lists in hyg for r in lists[i] for c in getattr(r, "cols", ())} for i in range(n)]
    sched = [[r for r in said if not set(r.cols) & told[i]] for i, said in enumerate(sched)]
    hyg.append(("schedule", sched))
    # all "worth a check" (Low): a lone top value (AH-29), one its row's arithmetic confirms (AH-74), a placeholder code
    # (AH-45), many repeats (AH-48), a date column of many forms (AH-76), a column pasted twice (AH-182)
    notes = [("spelling", missed), ("shifted", shifted(df, column_types, skip)), ("fraction", fractions(df, column_types, skip)),
             ("whole_number", whole_numbers(df, column_types, skip, held)), ("named_bound", named_bounds(df, column_types, skip)), ("ledger", asked),
             ("blank", spread), ("limits", lim["top_reasons"]), ("limits", lim["held_reasons"]), ("placeholder", coded),
             ("type", typ_coded), ("duplicate", repeats), ("date_form", many_forms), ("code", coded_top),
             ("repeated_column", repeated_columns(df, column_types, skip, grid)), ("format", mixed_formats(df, column_types, shown)),
             ("subtotal", under), ("number_gap", skipped_numbers(df, column_types, skip))]
    if s >= ALONE:
        notes.append(("limits", lim["alone_reasons"]))
    touched = set()  # rows a learned rule took a reason from: their fixes are kept only for the cells still named
    # AH-223: a cell inside its own group's usual limits (by_scale's label sets the column's scale) is no breach of the
    # whole column's: at strength 8 a product line priced 3x the big one had 2.25% of its honest rows flagged, the big
    # line 0.24%, by the column's limits and the cross-column score, both of which the big line sets
    if learned or normal:
        accepted, ignored, dismissed = learned or (set(), set(), set())

        def keep(kind, i, said):
            if i in dismissed:
                return said
            out = [r for r in said if not ((kind, _about(r)) in ignored or kind in ONE_CELL and (i, _about(r)) in accepted
                                           or kind in GROUP_NORMAL and (i, _about(r)) in normal)]
            if len(out) < len(said):
                touched.add(i)
            return out
        hyg = [(kind, [keep(kind, i, said) for i, said in enumerate(lists)]) for kind, lists in hyg]
        notes = [(kind, [keep(kind, i, said) for i, said in enumerate(lists)]) for kind, lists in notes]
        lim["noted_reasons"] = [keep("limits", i, said) for i, said in enumerate(lim["noted_reasons"])]
        for name, d in dets.items():  # a detector whose every reason on a row was muted no longer votes there
            if d["ran"]:
                left = [keep(DETECTOR_KINDS[name], i, said) for i, said in enumerate(d["reasons"])]
                d["votes"] = np.array([bool(v) and (bool(k) or not said) for v, k, said in zip(d["votes"], left, d["reasons"], strict=True)])
                d["reasons"] = left
    missed = [[r for _, lists in notes for r in lists[i]] for i in range(n)]
    rows = []

    typed = df.attrs.get("typed", {})

    def as_typed(said, i):
        """A percent typed as text is quoted with its own words beside the number it holds: Pulitzer's "+22%" was said
        as 0.22 and "-100%" as -1, numbers the user never typed (round 37, AH-56). The limits stay in the held units.
        Not a sum's sentence: the pane reads its total and rule back from it (fix.addUps)."""
        out = []
        for r in said:
            for c in getattr(r, "cols", ()) if " does not add up: " not in r else ():
                raw = typed.get(c, {}).get(df.index[i])
                if raw is not None and pd.notna(df[c].iat[i]):
                    v = re.escape(say(df[c].iat[i]))
                    text = re.sub(rf"((?:^|; |\b){re.escape(str(c))} |this is ){v}(?![\d.])", lambda m: f"{m[0]} ({raw} as typed)", r, count=1)
                    r = Why(text, *r.cols) if text != r else r
            out.append(r)
        return out

    def cells(said):  # the columns the row's reasons are about, in sheet order: the pane colours those cells, no other
        named = {c for r in said for c in getattr(r, "cols", ())}
        return [c for c in df.columns if c in named]

    def lone(i, v):
        """AH-198 fix round 2, weak evidence: the limits' one vote, one cell past its weird limit with no other reason on
        the row and no slip that reads it back inside its usual limits (`unexplained`): a trial's fever of 39.2 C among
        35.8-37.6 was Medium, "probably wrong". Worth a check (Low): one real extreme looks the same. On both benches
        no planted mistake and no clean row moved: each planted slip has a decimal point, a sign or a unit behind it.
        AH-396: on an accounting sheet (a ledger or a trial balance) a size alone, with no card, is always that question,
        whatever the column's spread and a Debit's or Credit's too: a QuickBooks ledger's Balance 4.99, a trial balance's
        Ending Balance 4,000,000 and a car traded for its 16,000 Credit were Medium on as-posted sheets."""
        if v != 1 or lim["likely"][i] or lim["maybe"][i] or solved[i]:
            return False
        if any(df[c].notna().sum() < SIZE_ROWS for r in lim["reasons"][i] for c in r.cols):  # AH-451: 3 or 4 numbers prove no usual size...
            return not any(slip_evidence(df, column_types, i, c) for r in lim["reasons"][i] for c in r.cols)  # ...unless the entry's other line is this amount over 10, 100 or 1000
        if accounting:
            return not any(float(df[c].iat[i]) < 0 and c not in wide and limits.get(c) and limits[c][0] is not None and limits[c][0] >= 0
                           and (df[c] == df[c].iat[i]).sum() < 2 or slip_evidence(df, column_types, i, c) for r in lim["reasons"][i] for c in r.cols)
        if len(lim["reasons"][i]) != 1 or missed[i]:
            return False
        col = lim["reasons"][i][0].cols[0]
        return bool(limits.get(col)) and unexplained(float(df[col].iat[i]), *limits[col][:4],
                                                     middle=tuple(np.nanquantile(df[col].to_numpy(dtype=float), [0.1, 0.9])))

    tot, fml, jump, bal, ledger = ([sum((r[i] for kind, r in hyg if kind == k), []) for i in range(n)]
                                   for k in ("subtotal", "formula", "series", "balance", "ledger"))  # as learned left them, every check of the kind (AH-315: a dict kept only the last "balance")
    said_total = dict(hyg)["total"]
    line = dict(notes)["subtotal"]
    typed_text = {(i, c) for i, c, _ in errors_log}  # a cell typed as text or an error is no blank: it was a value
    for i in range(n):
        # one problem, one flag: a total that is off because a row above it in the same column is already flagged says nothing more (AH-292)
        said_total[i] = [r for r in said_total[i] if not any(rows[j]["severity"] in ("Medium", "High") and r.cols[0] in rows[j].get("cells", ()) and (pd.notna(df[r.cols[0]].iat[j]) and j not in df.attrs.get("texted", {}).get(r.cols[0], ()) or (df.index[j], r.cols[0]) in typed_text) for j in range(i))]
        if skip[i] and not tot[i] and not fml[i] and not jump[i] and not bal[i] and not ledger[i] and not said_total[i] and not line[i]:  # a totals row is said only where its own formula is wrong (AH-213, AH-214) or its sheet's two sides differ (AH-287, AH-286)
            rows.append({"severity": None, "bucket": None, "magnitude": 0.0, "reason": "" if empty[i] else
                         "Parameter row (the table's formulas read it) - not checked" if params[i] else "Totals/summary row - not checked"})
            continue
        voted = [d for d in ran if d["votes"][i] and not skip[i]]
        hygiene = [r for _, lists in hyg for r in lists[i]]
        if not voted and not hygiene and not missed[i]:
            noted = as_typed(lim["noted_reasons"][i], i)
            rows.append({"severity": "Noted" if noted else None, "bucket": None,
                         "reason": "; ".join(noted), "magnitude": 0.0, "cells": cells(noted)})
            continue
        v, weird = len(voted), bool(lim["votes"][i])
        said = as_typed(list(dict.fromkeys(hygiene + missed[i] + [r for d in voted for r in d["reasons"][i]])), i)  # dedupe, keep order
        # AH-205: [kind, column] for each reason, once, in the sentence's order (the column the reason is about, first)
        kinds = list(dict.fromkeys((kind, _about(r)) for kind, r in
                                   [(kind, r) for kind, lists in hyg + notes for r in lists[i]] +
                                   [(DETECTOR_KINDS[name], r) for name, d in dets.items() if d["ran"] and d["votes"][i] for r in d["reasons"][i]]))
        named = set(cells(said)) if i in touched else None  # a learned rule took a reason: fixes only for cells still named
        only = lambda fixes, named=named: fixes if named is None else {c: x for c, x in fixes.items() if c in named}
        rows.append({  # a possible misspelling alone is "worth a check" (Low): it may be a real name
            "severity": "High" if v >= 3 else "Medium" if v == 2 or weird and not lone(i, v) or hygiene else "Low",
            "bucket": "Duplicates" if dup[i] else "Irregularities" if weird or hygiene or missed[i] else "Behavioral",
            "reason": (f"Flagged by {v} of {len(ran)}: " if v else "") + "; ".join(said),
            "cells": cells(said),
            "magnitude": float(max((d["magnitude"][i] for d in voted), default=0.0)),
            "likely": only({**lim["likely"][i], **sided_fix[i], **solved[i], **spell_fix[i], **owed_fix[i], **carry_fix[i], **drift_fix[i], **swap_fix[i]}),  # the row's own arithmetic beats a typo pattern
            "maybe": only({**lim["maybe"][i], **spell_maybe[i], **before_maybe[i], **slipped_maybe[i]}),  # misspelling, or a typo the numbers cannot prove: a guess the user confirms
            "choices": only(picked[i]),  # AH-238: two or three cells that could each be the slip, every answer for the user to pick from
            "exact": only(spell_exact[i]),  # capitals/spaces where the usual spelling is 5x as common: safe to auto-fix
            "formula": only(calc_fix[i]),  # AH-152: the column's own R1C1 formula for a cell that broke it: the card writes it back
            "kinds": [list(p) for p in kinds],
        })
    status = {k: "ran" if d["ran"] else f"sat out: {d['sit_out_reason']}" for k, d in dets.items()}
    return rows, status
