import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

from anomaly_hunter.engine.detectors import Why, say

RULES = [(re.compile(rf"\b{re.escape(phrase)}\b"), side) for phrase, side in json.loads(Path(__file__).with_name("account_sides.json").read_text())["rules"]]
ACCOUNT = re.compile(r"(gl |ledger )?accounts?( names?| titles?)?")
DEBIT = re.compile(r"debits?|dr")
CREDIT = re.compile(r"credits?|cr")
TOTAL = re.compile(r"\s*(grand )?totals?\b", re.I)
KNOWN_SHARE = 0.6
EQUITY = re.compile(r"capital(?! lease)|retained earnings|common stock")
NOISE = 1e-9
NORMAL = {"D": "debit", "C": "credit"}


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
            flip = negative and col == cr and pd.notna(typed)
            if pd.notna(typed) and abs((abs(float(typed)) if flip else float(typed)) - real) > NOISE * scale:
                out[i].append(Why(f"{col} {say(typed)} on the {label.iat[i]} row, but the accounts above add up to {say(-real if flip else real)}", col))
    if abs(debit - credit) > NOISE * scale:
        amounts = np.flatnonzero(data & (df[dr].notna() | df[cr].notna()).to_numpy())
        where = next(iter(np.flatnonzero(total)), amounts[-1] if len(amounts) else None)
        if where is not None:
            out[where].append(Why(f"{dr} adds up to {say(debit)} but {cr} adds up to {say(credit)} "
                                  f"(off by {say(abs(debit - credit))}): a trial balance needs both the same", dr, cr))
    return out
