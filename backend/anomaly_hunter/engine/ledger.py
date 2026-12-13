import collections
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

from anomaly_hunter.engine.detectors import OPENING, Why, say
from anomaly_hunter.engine.load import EXCEL_ERROR, _blank, numbers

RULES = [(re.compile(rf"\b{re.escape(phrase)}\b"), side) for phrase, side in json.loads(Path(__file__).with_name("account_sides.json").read_text())["rules"]]
ACCOUNT = re.compile(r"(gl |ledger )?accounts?( names?| titles?)?")
DEBIT = re.compile(r"debits?|dr")
CREDIT = re.compile(r"credits?|cr")
TOTAL = re.compile(r"\s*(grand )?totals?\b", re.I)
KNOWN_SHARE = 0.6
EQUITY = re.compile(r"capital(?! lease)|retained earnings|common stock")
NOISE = 1e-9
NORMAL = {"D": "debit", "C": "credit"}
MONEY = ("debit", "credit", "amount", "balance")
WORDS = {
    "debit": (r"debits?|dr|d[ée]bit|soll|debe", "借方|借"), "credit": (r"credits?|cr|cr[ée]dit|haben|haber", "贷方|贷"),
    "amount": (r"amount|amt|montant|betrag|importe|monto", "金额|发生额"), "balance": (r"balance|solde|saldo", "余额"),
    "date": (r"date|datum|fecha|jour", "日期|时间"), "ref": (r"ref|reference|voucher|journal|entry|transaction|trans|txn|cheque|beleg", "凭证|流水"),
    "description": (r"description|particulars|narration|details|memo|buchungstext|descripci[óo]n", "摘要"),
    "account": (r"accounts?|acct|gl|ledger|compte|konto|cuenta", "科目|账户")}
WORDS = {k: re.compile(rf"(?<![^\W\d_])(?:{latin})(?![^\W\d_])|{cjk}") for k, (latin, cjk) in WORDS.items()}
HEADER_WORDS = 2
HEADER_LONG = 6
SPREAD = 100
YEAR = re.compile(r"(?<![^\W\d_])years?(?![^\W\d_])")
MONEY_ROWS = 0.2
ENTITY = re.compile(r"compan|entit|subsidiar|ledger|business unit|organi[sz]ation|\borg\b|branch|fund|corp|\bco\b|\bbu\b|firm|client|division|plant")
LEDGER_ROWS = 100
FORM_HEADINGS = 0.05
FORM_FILL = 0.5
FORM_UNNAMED = 0.25
REPEATS = 3
LABELLED = 0.8
UNNAMED = re.compile(r"(\.\d+|column [a-z]+)?")
LETTERED = re.compile(r"column [a-z]+")


def is_ledger(df, column_types):
    """Rows that are transactions or accounts with money: a money column (a number on 1 row in 5) and two ledger words in
    the headers, one of them debit, credit, amount or balance; or 100 rows with such a column (AH-380)."""
    heads = [str(c).lower() for c in df.columns if len(re.findall(r"[^\W\d_]+", str(c))) <= HEADER_WORDS]
    money = [c for c in numbers(column_types) if (~_blank(df[c])).mean() >= MONEY_ROWS] if len(df) else []
    said = {k for k, rx in WORDS.items() if any(rx.search(h) for h in heads)}
    return bool(money) and (len(said) >= 2 and not said.isdisjoint(MONEY) or len(df) >= LEDGER_ROWS)


def reads_as_ledger(df, column_types):
    """AH-387: the headers say it is a ledger: a date (or year) and another ledger word, one of them a money word, in headers of up to HEADER_LONG
    words (a Treasury export's record_date and transaction_today_amt count), and never the row count: 100 rows of a sensor
    log or a claims table ask for the fixes a ledger never gets."""
    heads = [str(c).lower() for c in df.columns if len(re.findall(r"[^\W\d_]+", str(c))) <= HEADER_LONG]
    money = [c for c in numbers(column_types) if (~_blank(df[c])).mean() >= MONEY_ROWS] if len(df) else []
    said = {k for k, rx in WORDS.items() if any(rx.search(h) for h in heads)} | ({"date"} if any(YEAR.search(h) for h in heads) else set())
    return bool(money) and "date" in said and not said.isdisjoint(MONEY) and len(said) >= 2


def lists_accounts(df, column_types):
    """AH-396: the headers say a trial balance: no date, an account column whose labels are each different (8 in 10 filled,
    as `account_amounts` reads them) and a number column named for debit, credit, amount or balance (a QuickBooks trial
    balance's Beginning and Ending Balance). A sheet with no date never `reads_as_ledger`, so its honest 4,000,000 among
    accounts of 3,000,000 was Medium."""
    if "date" in column_types.values():
        return False
    named = [c for c, t in column_types.items() if t in ("text", "id") and WORDS["account"].search(str(c).lower())
             and (f := ~_blank(df[c])).mean() >= LABELLED and df[c][f].nunique() >= LABELLED * f.sum()]
    return bool(named) and any(WORDS[k].search(str(c).lower()) for c in numbers(column_types) for k in MONEY)


def broad(df, column_types):
    """AH-387: the number columns of a ledger whose usual amounts span SPREAD times or more (the 95th percentile of the sizes over
    the 5th: a general ledger's Amount 15 to 26,419): each row is the size of its own account, so a limit built from the
    other rows is no limit for it. A bench's amounts span 2 to 4 times; the columns it keeps are judged as before."""
    out = []
    for c in numbers(column_types):
        v = pd.to_numeric(df[c], errors="coerce").abs()
        v = v[v > 0]
        if len(v) >= 5 and np.percentile(v, 95) >= SPREAD * np.percentile(v, 5):
            out.append(c)
    return out


NOT_MONEY = re.compile(r"(^|[^a-z])(year|yr|fy|quarter|qtr|month|day|id|nbr|no|num|number|cd|code|seq|sequence|period)([^a-z]|$)", re.I)
MONEY_WORD = re.compile(r"amount|amt|bal|debit|credit|total|price|cost|sum|rate", re.I)


def labels(df, column_types):
    """AH-387: on a ledger (the caller asks `reads_as_ledger`), the whole-number columns named for a line number, an id, a year, a quarter, a month or a code
    label rows and are no money (src_line_nbr 77 + record_fiscal_quarter = 78 was "a running balance", record_fiscal_year
    1 a "sign slip"): read as ids, they take no part in a balance, a row's arithmetic or a limit. Never a column named for money."""
    return {c: "id" if t == "number" and NOT_MONEY.search(str(c)) and not MONEY_WORD.search(str(c))
            and (v := pd.to_numeric(df[c], errors="coerce").dropna()).eq(v.round()).all() else t for c, t in column_types.items()}


def layout_rows(df, column_types, errors_log):
    """AH-387: the rows a QuickBooks-style export lays out itself, on a ledger: an account's heading (one text cell, the
    others blank) and a "Beginning Balance" written where a date goes. Their blanks and that text are the layout, never a
    value left out or a date mistyped. AH-397: so is a section heading of a Treasury cash book (FY 2026, its own id, every
    amount blank, a number named for a code like its sequence_number_cd 1.1 may be filled): its parent id is blank and
    other rows name its id as theirs. -> bool per row."""
    cols = [c for c in df.columns if c != "source_file"]
    filled = ~df[cols].apply(_blank)
    heading = (filled.sum(axis=1) == 1).to_numpy() & ~filled[[c for c in cols if column_types.get(c) in ("number", "id")]].any(axis=1).to_numpy()
    ids = [c for c in cols if column_types.get(c) == "id"]
    parent = np.zeros(len(df), bool)
    for p in ids:
        named = pd.to_numeric(df[p], errors="coerce").dropna()
        for c in ids:
            if c != p:
                parent |= _blank(df[p]).to_numpy() & pd.to_numeric(df[c], errors="coerce").isin(named).to_numpy()
    money = [c for c in numbers(column_types) if c in cols and (MONEY_WORD.search(str(c)) or not NOT_MONEY.search(str(c)))]
    section = parent & bool(money) & ~filled[money].any(axis=1).to_numpy()
    opening = [i for i, _, t in errors_log if OPENING.match(str(t))]
    return heading | section | np.isin(np.arange(len(df)), opening)


def is_report(df, column_types, skip=None, errors=()):
    """A statement, schedule, form or contents page laid out on a sheet, not a table of records (AH-380): not a ledger,
    and it has rows that are headings with no number (2 or more, 5%: not a totals row, an Excel error or a placeholder the column repeats 3 times; a word typed in a number column is a heading even in a totals row), most of its cells empty,
    a quarter of its headers (and two) blank (not the pane's Column A, B... for every column of a sheet with no header row, AH-395), or the headers Sheet and Contents. Data tables are filled to the edge: no bench or census table has any of them."""
    cols = [c for c in df.columns if c != "source_file"]
    if not len(df) or is_ledger(df, column_types) or reads_as_ledger(df, column_types):
        return False
    filled = ~df[cols].apply(_blank)
    # AH-415: a column blank top to bottom under no header is a spacer between a table's columns, neither a blank header nor
    # empty cells: IRS Pub 946's Year, blank, Basis, Percentage, blank, Deduction read as a report, so its copied row went unsaid
    cols = [c for c in cols if filled[c].any() or not UNNAMED.fullmatch(str(c).strip().lower())]
    if not cols:
        return False
    filled = filled[cols]
    nums = [c for c, t in column_types.items() if t in ("number", "id") and c in cols]
    heads = [str(c).strip().lower() for c in cols]
    unnamed = 0 if all(LETTERED.fullmatch(h) for h in heads) else sum(bool(UNNAMED.fullmatch(h)) for h in heads)
    skip = np.zeros(len(df), bool) if skip is None else np.asarray(skip)
    seen = collections.Counter((c, str(t)) for _, c, t in errors)
    words = [i for i, c, t in errors if seen[(c, str(t))] < REPEATS]  # an Excel error row is out through `broken`
    broken = [i for i, c, t in errors if EXCEL_ERROR.match(str(t).strip()) or seen[(c, str(t))] >= REPEATS]
    headings = ~filled[nums].any(axis=1).to_numpy() & ~np.isin(range(len(df)), broken) & (~skip | np.isin(range(len(df)), words))
    return bool(nums and headings.sum() >= 2 and headings.mean() >= FORM_HEADINGS or filled.to_numpy().mean() < FORM_FILL
                or unnamed >= max(2, FORM_UNNAMED * len(cols)) or "sheet" in heads and "contents" in heads)


def account_amounts(df, column_types):
    """AH-380: the debit and credit columns of a sheet with a row for each account (no date, every account or description once), the opening,
    movement and closing pairs of a trial balance: accounts differ by orders of magnitude, so one account's size is no limit
    for another's (Sales 62,376,000 beside Other income 180,000 was "maybe 62376"). AH-386: the account column may have no header (a
    textbook's trial balance) and may repeat a name or hold a note line: 8 in 10 of its labels filled and different."""
    labels = [c for c, t in column_types.items() if t == "text" and (~_blank(df[c])).mean() >= LABELLED and df[c][~_blank(df[c])].nunique() >= LABELLED * (~_blank(df[c])).sum()
              and (UNNAMED.fullmatch(str(c).strip().lower()) or any(WORDS[k].search(str(c).lower()) for k in ("account", "description")))]
    if "date" in column_types.values() or not labels:
        return listed_balances(df, column_types)
    return [c for c in numbers(column_types) if any(WORDS[k].search(str(c).lower()) for k in ("debit", "credit"))]


def listed_balances(df, column_types):
    """AH-381: the money columns of a list of balances, one row per account in each company or entity and one period (monthly
    GL extracts: Amount 6,767,090 was "weird limit is 46000" beside a p90 of 433,000, 61 alarms): each account is its own size,
    so the column is no one population of amounts, which dates that differ or an account on two rows of a company would make."""
    if any(t == "date" and df[c].nunique() > 1 for c, t in column_types.items()):
        return []
    ids = [c for c, t in column_types.items() if t in ("text", "id") and WORDS["account"].search(str(c).lower())]
    groups = [c for c, t in column_types.items() if t == "text" and df[c].nunique() < len(df) and ENTITY.search(str(c).lower())]
    if not any(not df.duplicated([a, g]).any() for a in ids for g in groups if g != a):
        return []
    return [c for c in numbers(column_types) if any(WORDS[k].search(str(c).lower()) for k in MONEY)]


def side(name):
    text = re.sub(r"[^a-z]+", " ", str(name).lower().replace("'", ""))
    return next((s for rule, s in RULES if rule.search(text)), "")


def header(df, column_types, pattern, kind):
    cols = [c for c in df.columns if pattern.fullmatch(re.sub(r"[\s_]+", " ", str(c).strip().lower())) and column_types.get(c) == kind]
    return cols[0] if len(cols) == 1 else None


def read(df, column_types, skip):
    name, dr, cr = (header(df, column_types, p, k) for p, k in ((ACCOUNT, "text"), (DEBIT, "number"), (CREDIT, "number")))
    if not (name and dr and cr) or any(t in ("date", "number") for c, t in column_types.items() if c not in (dr, cr)):
        return None
    label = df[name].astype(str).str.strip()
    total = label.str.match(TOTAL).to_numpy()
    data = ~skip & ~total & (label != "").to_numpy() & (label != "nan").to_numpy()
    sides = label.map(side)
    if not data.any() or (sides[data] != "").mean() < KNOWN_SHARE:
        return None
    known = label[data & (sides != "").to_numpy()].str.lower()
    equity = label[data & (sides != "").to_numpy()].str.lower().str.contains(EQUITY)
    return (dr, cr, label, total, data, sides) if known.is_unique and equity.any() else None


def trial_balance_amounts(df, column_types, skip):
    found = read(df, column_types, skip)
    return [found[0], found[1]] if found else []


def accounts(df, column_types, skip):
    out = [[] for _ in range(len(df))]
    found = read(df, column_types, skip)
    if not found:
        return out
    dr, cr, label, total, data, sides = found
    credit = pd.to_numeric(df[cr], errors="coerce").fillna(0)
    negative = (credit <= 0).all()
    x = pd.DataFrame({"d": pd.to_numeric(df[dr], errors="coerce").fillna(0), "c": credit.abs() if negative else credit})
    scale = max(x.d[data].abs().sum(), x.c[data].abs().sum())
    for i in np.flatnonzero(data):
        normal, got = sides.iat[i], x.d.iat[i] - x.c.iat[i]
        if normal and abs(got) > NOISE * scale and (got > 0) != (normal == "D"):
            out[i].append(Why(f"{label.iat[i]} adds up to a {NORMAL['D' if got > 0 else 'C']} balance of {say(abs(got))} "
                              f"but an account like it normally has a {NORMAL[normal]} balance", dr, cr))
    debit, credit = x.d[data].sum(), x.c[data].sum()
    for i in np.flatnonzero(total):
        for col, typed, real in ((dr, df[dr].iat[i], debit), (cr, df[cr].iat[i], credit)):
            if pd.notna(typed) and abs(float(typed) - real) > NOISE * scale:
                out[i].append(Why(f"{col} {say(typed)} on the {label.iat[i]} row, but the accounts above add up to {say(real)}", col))
    if abs(debit - credit) > NOISE * scale:
        amounts = np.flatnonzero(data & (df[dr].notna() | df[cr].notna()).to_numpy())
        where = next(iter(np.flatnonzero(total)), amounts[-1] if len(amounts) else None)
        if where is not None:
            out[where].append(Why(f"{dr} adds up to {say(debit)} but {cr} adds up to {say(credit)} "
                                  f"(off by {say(abs(debit - credit))}): a trial balance needs both the same", dr, cr))
    return out
