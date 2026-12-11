import { EXCEL_ERRORS } from "../constants/index.js";
import { state } from "../hooks/use-state.js";
import { $, show } from "../utils/dom.js";
import { cellAt, colLetter, r1c1ToA1, readAs, sameRow, typedAsFormula } from "../utils/sheet.js";
import { local, place, sentOf } from "../utils/layout.js";
import { setApplied } from "../components/fix-preview.js";
import { notice } from "../components/progress.js";
import { post } from "../services/api.js";
import { readCells, readRows, writeCells } from "../services/excel.js";
import { fillRow } from "./highlight.js";
import { doneOf, joinTwins, plainReason, shareOf } from "./scan.js";
import { codeAt, rowHash, saveDecisions } from "./decisions.js";
import { isOurs, plainError } from "../utils/errors.js";
import { forgetUndo, saveUndo } from "./undo-store.js";
import { forget, pastFix, remember } from "./memory.js";
import { afterUndo } from "./ready.js";

// Fix one row: the instant suggested fix (no AI), and Apply / Undo.
// Pure: a reason -> its parts ("Units weird limit is 0; this is -5" stays ONE part)
export function issuesOf(reason) {
  const parts = String(reason || "").replace(/^Flagged by \d+ of \d+: /, "").split("; ").filter(Boolean);
  return parts.reduce((a, p) => (/^this is /.test(p) && a.length ? (a[a.length - 1] += "; " + p) : a.push(p), a), []).map((text) => ({ text }));
}

// AH-383: "Date "31.08.2024" is written day-first where the column writes YYYY-MM-DD (read as 2024-08-31)": a day past 12 can be
// no month, so the engine's reading is the one date it can be
const dayFirstDate = (text, c, v) => /^(day|month)-first where the column writes YYYY-MM-DD \(read as (\d{4}-\d\d-\d\d)\)$/.exec(
  text.startsWith(`${c} "${v}" is written `) ? text.slice(`${c} "${v}" is written `.length) : "")?.slice(1);
// AH-437: but only a date with a four-digit year and nothing after it is that one date. "24/08/31" among 2024-08 dates was
// written 2031-08-24 where it is as likely 2024-08-31 year first, and "13/8/2024 10:30" lost its time: each is asked,
// naming its readings, with no card
const ONE_DATE = /^\d{1,2}([/.-])\d{1,2}\1\d{4}$/;
const isoOf = (y, m, d) => (m >= 1 && m <= 12 && d >= 1 && d <= new Date(Date.UTC(y, m, 0)).getUTCDate()
  ? `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}` : null);
function dateAsked(c, v, [how, on]) {
  const t = /^(\d{1,2})([/.-])(\d{1,2})\2(\d{2}|\d{4})(?:[ T]+(.+))?$/.exec(v);
  if (t?.[5]) return `${c} "${v}" is the date ${on} with a time, ${t[5]}, where the column writes dates only (YYYY-MM-DD), ` +
    "so Accept would drop the time. Retype it as your source says, the time in a column of its own if you need it.";
  const first = t?.[4].length === 2 && isoOf((+t[1] < 70 ? 2000 : 1900) + +t[1], +t[3], +t[4]); // the first part as the year
  return `${c} "${v}" ${t?.[4].length === 2 ? "writes its year in two digits" : "is no plain date"} where the column writes ` +
    `YYYY-MM-DD, so ${first ? `it reads two ways: ${on} (${how}-first) or ${first} (year first)?` : `it may be ${on} (${how}-first), ` +
    "but nothing on the sheet proves it."} Retype it as the date your source says.`;
}

// Pure: how a typo turned `fix` into `v`, in words: "extra zeros", "missing zeros", "sign flipped"
export function typoKind(v, fix) {
  if (v * fix < 0) return "sign flipped"; // the engine's fix is one slip: a sign or zeros, never both
  const k = Math.round(Math.log10(Math.abs(v / fix)));
  return `${k > 0 ? "extra" : "missing"} zeros, ${k > 0 ? "x" : "÷"}${10 ** Math.abs(k)}`;
}

// a minus after the number ("830-", "1,234.50-") is exactly the negative number, in this one shape (AH-252)
const TRAILING_MINUS = /^[$€£]?((?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)-$/;
export function numberOf(raw) {
  const t = String(raw).trim(), tail = TRAILING_MINUS.exec(t);
  if (tail) return -Number(tail[1].replace(/,/g, ""));
  const n = Number(t.replace(/[()%$€£,\s]/g, "")) * (/^\(.*\)$/.test(t) ? -1 : 1);
  return t.endsWith("%") ? +(n / 100).toPrecision(15) : n;
}
export const formatOf = (raw) => (/%\s*$/.test(raw) ? `0${/\.(\d+)\s*%/.test(raw) ? "." + "0".repeat(/\.(\d+)\s*%/.exec(raw)[1].length) : ""}%` : "General");
const TYPED_AS_TEXT = /" is (?:typed as text, so Excel's SUM and AVERAGE skip it|a number typed as text, a space beside it)/;
// AH-407: "24.49%" typed among percent points (17.49, 32.0) is 24.49 there, not 0.2449; a column of both is no proof
// AH-423: but numbers up to 100 are no rate by themselves: "10%" in a Discount column of dollars (25, 40, 30) was written 10
// where Net = Sale - Discount proves 30. AH-425: nor is Excel's own reading a proof: "81%" among exam scores of 75 and 88
// was written 0.81. A scale is proven by a header that says rate or percent (points where its other values are mostly
// over 1, a fraction where they are mostly 1 or less) or by a rate the row's own numbers use on 3+ other rows (Basis x
// Percentage / 100 = Deduction); otherwise no card, and the card asks which of the two it is.
const RATE_HEADER = /%|\bpct\b|\bpercent|\brates?\b/i;
// AH-444 fix round 2: what a column's rules are is the same for every text cell of it (a text cell is in none of them), so
// it is worked out once per sheet read and column: a new scan sends new rows, so the memo goes with them
// AH-444 round 3: and a row the pane replaces (Accept, I fixed it, Undo) goes through setRow, which drops the memo: a rule
// worked out before a typo was fixed is never read after it
const MEMO = new WeakMap();
const memo = (rows, key, make) => {
  let m = MEMO.get(rows);
  if (!m) MEMO.set(rows, (m = new Map()));
  if (!m.has(key)) m.set(key, make());
  return m.get(key);
};
export const setRow = (rows, i, row) => {
  rows[i] = row;
  MEMO.delete(rows);
};
// AH-444 round 3: a rule is looked for on at most 500 rows spread through the sheet (20,000 rows x 60 columns took 11 s)
// AH-444 round 4: and only on rows where the columns it is tried on hold numbers: a sheet whose detail lines sit on every
// 2nd row (a memo line under each) was sampled on its memo lines alone, found no rule, and let "63" stand where Qty x Price = 36
const SAMPLE = 500;
const numbers = (rows, c) => memo(rows, `numbers ${c}`, () => rows.flatMap((r, k) => (typeof r[c] === "number" ? [k] : [])));
function* heldRows(rows, [x, y, z], nz = false) {
  const base = [x, y, z].map((c) => numbers(rows, c)).sort((p, q) => p.length - q.length)[0], len = base.length, n = Math.min(len, SAMPLE);
  const held = (k) => { const r = rows[k]; return typeof r[x] === "number" && typeof r[y] === "number" && typeof r[z] === "number" && !(nz && (!r[x] || !r[y] || !r[z])); };
  const at = (s) => base[len <= SAMPLE ? s : Math.floor(s * len / SAMPLE)];
  let seen = 0;
  for (let s = 0; s < n; s++) if (held(at(s))) (seen++, yield at(s));
  if (seen < 20 && len > SAMPLE) for (let q = 0; q < len; q++) if (Math.floor(Math.ceil(q * SAMPLE / len) * len / SAMPLE) !== q && held(base[q])) yield base[q];
}
const rateUse = (rows, i, j) => rows[0].some((_, a) => a !== j && rows[0].some((_, b) => {
  if (b === a || b === j) return false;
  let held = 0;
  for (const k of heldRows(rows, [a, b, j], true)) {
    const r = rows[k];
    if (k === i) continue;
    if (Math.abs(r[a] * r[j] / 100 - r[b]) > 0.5) return false;
    held++;
  }
  return held >= 3;
}));
const usedAsRate = (rows, i, j) => (typeof rows[i][j] === "number" ? rateUse(rows, i, j) : memo(rows, `rate ${j}`, () => rateUse(rows, -1, j)));
function scaleOf(rows, i, j, columns) {
  const n = rows.flatMap((r, k) => (k !== i && typeof r[j] === "number" && r[j] !== 0 ? [Math.abs(r[j])] : []));
  const points = n.filter((v) => v > 1 && v <= 100).length, fractions = n.filter((v) => v <= 1).length;
  if (RATE_HEADER.test(String(columns[j] ?? ""))) return 2 * points > n.length ? "points" : 2 * fractions > n.length ? "fraction" : null;
  return 2 * points > n.length && usedAsRate(rows, i, j) ? "points" : null;
}
// AH-444 round 3: a plain number ("12", "0.12") reads at two scales only in a column that is a percent: its header says so
// (%, pct, percent) or Gross x Rate / 100 = Tax holds on 3+ other rows. A Rate, an Hourly Rate, an exchange rate or a
// multiplier is a number like any other. Round 4: this only picks the question's words; whether a card is written is the
// rest of the column's to say, whatever the header
const PERCENT_HEADER = /%|\bpct\b|\bpercent/i;
const percentColumn = (rows, i, j, columns) => PERCENT_HEADER.test(String(columns[j] ?? "")) || usedAsRate(rows, i, j);
// AH-423 (Orchestrator rule): a card is sure only where nothing on the sheet says otherwise. A rule two other columns
// keep on 3+ other rows (Net = Sale - Discount, Deduction = Basis x Percentage / 100) that gives this cell another value
// than the card's leaves no card: "10%" was written 0.1 where Sale 300 - Net 270 proves 30.
const RULES = [(a, b) => a + b, (a, b) => a - b, (a, b) => a * b, (a, b) => b / a, (a, b) => 100 * b / a];
// AH-444: the values those rules give this cell, so a reading can be checked against each. A row a rule cannot be worked
// on (Tax / Gross with Gross 0) is no row of it, and a value it cannot give is none (never NaN in a question)
const rulesOf = (rows, j) => memo(rows, `rules ${j}`, () => {
  const out = [], w = Math.max(...rows.map((r) => r.length));
  for (let a = 0; a < w; a++) for (let b = 0; b < w; b++) if (a !== j && b !== j && a !== b) {
    const state = RULES.map(() => ({ fails: [], held: 0 }));
    let live = RULES.length;
    for (const k of heldRows(rows, [a, b, j])) {
      const r = rows[k];
      RULES.forEach((f, q) => {
        const t = state[q], v = f(r[a], r[b]);
        if (t.fails.length >= 2 || !Number.isFinite(v)) return;
        if (Math.abs(v - r[j]) <= 0.005) t.held++;
        else if (t.fails.push(k) >= 2) live--;
      });
      if (!live) break;
    }
    RULES.forEach((f, q) => { if (state[q].fails.length < 2) out.push({ a, b, f, held: state[q].held, fails: state[q].fails }); });
  }
  return out;
});
const ruleValues = (rows, i, j) => rulesOf(rows, j).flatMap(({ a, b, f, held, fails }) => {
  const r = rows[i], own = typeof r[j] === "number" && !fails.includes(i) && [...heldRows(rows, [a, b, j])].includes(i) && typeof r[a] === "number" && typeof r[b] === "number"
    && Number.isFinite(f(r[a], r[b]));
  return fails.every((k) => k === i) && held - own >= 3 && typeof r[a] === "number" && typeof r[b] === "number"
    && Number.isFinite(f(r[a], r[b])) ? [f(r[a], r[b])] : [];
});
// AH-444 round 5: the looser set, used only to force a question (never to write): a rule two other columns keep on 3+ other
// rows and on more than twice as many as break it. The strict set drops a rule at its 2nd failure, so two other rows broken
// beside a text number let "61" be written where Qty x Price = 16. A rule failing on more than half of 10+ rows is left at once
// AH-444 round 7: the looser rules (two and three columns) also hold on 60% of the rows where all their columns hold numbers,
// and leave out the columns that look like ids, years or periods (a constant whole number, every number between 1900 and
// 2100, or a header that says year, quarter, period, month, id, no, number, ref, code, account): on the real ledgers an
// "Entry no" and a year column made rules that held by chance and asked "the row's own numbers give another value"
// about a 6100.00 that was right
const ID_HEADER = /(?:^|[^a-z])(?:year|quarter|period|month|id|no|number|ref|code|account)(?:[^a-z]|$)/i;
const idLike = (rows, c, columns) => memo(rows, `id ${c}`, () => {
  if (ID_HEADER.test(String(columns?.[c] ?? ""))) return true;
  const n = rows.flatMap((r) => (typeof r[c] === "number" ? [r[c]] : []));
  return n.length > 0 && n.every(Number.isInteger) && (n.every((x) => x === n[0]) || n.every((x) => x >= 1900 && x <= 2100));
});
const SHARE = 0.6;
// AH-444 round 9: a loose rule is found by whether the row arithmetic can close, over EVERY numeric column however far apart
// (round 8 tried only the 16 / 10 columns nearest the result: a payroll's Net Pay = Gross Pay - Total Taxes - Total Deductions
// with Gross Pay 12 columns away was written 720.56 where the row gives 620.56). On PROBE rows spread through the result
// column's numbers, the value a column would need for a form to close (c = j - a - b) is looked up in a hash of every column's
// values on that row; only a column that closes on 2+ probe rows is then tried on the whole sample, as before
const PROBES = 8;
const spreadOf = (rows, j) => memo(rows, `spread ${j}`, () => {
  const all = numbers(rows, j), len = all.length, n = Math.min(len, 200), pick = [];
  for (let s = 0; s < n; s++) pick.push(rows[all[len <= 200 ? s : Math.floor(s * len / 200)]]);
  return pick;
});
const closing = (cand, w) => {
  const maps = new Map(), vote = new Int32Array(w);
  const mapOf = (r) => {
    let m = maps.get(r);
    if (!m) {
      maps.set(r, (m = new Map()));
      for (const c of cand) if (typeof r[c] === "number" && Number.isFinite(r[c])) { const k = Math.round(r[c] * 100); (m.get(k) ?? m.set(k, []).get(k)).push(c); }
    }
    return m;
  };
  // the first PROBES rows of `pick` holding numbers in all of `has` (none where under 3: no rule holds on 3 rows)
  const probesOf = (pick, has) => {
    const probes = [];
    for (const r of pick) { if (has.every((c) => typeof r[c] === "number")) probes.push(r); if (probes.length >= PROBES) break; }
    return probes.length < 3 ? [] : probes;
  };
  // the columns that close `need(r)` on 2+ of those rows (their values lie within half a cent of it) and `keep`
  const find = (probes, need, keep) => {
    const got = [], touched = [];
    for (const r of probes) {
      const x = need(r) * 100;
      if (!(Math.abs(x) < 1e13)) continue; // no cell holds it; and past 2^53 the next whole number is the same one (the loop below never ends)
      const m = mapOf(r);
      for (let k = Math.round(x - 0.5), hi = Math.round(x + 0.5); k <= hi; k++) for (const c of m.get(k) ?? []) if (keep(c)) (vote[c]++ || touched.push(c), vote[c] === 2 && got.push(c));
    }
    for (const c of touched) vote[c] = 0;
    return got;
  };
  return { probesOf, find };
};
const CLOSE = [(a, j) => j - a, (a, j) => a - j, (a, j) => j / a, (a, j) => j * a, (a, j) => j * a / 100]; // the other column each of RULES needs
const looseOf = (rows, j, columns) => memo(rows, `loose ${j}`, () => {
  const out = [], w = Math.max(...rows.map((r) => r.length));
  const cols = [];
  for (let c = 0; c < w; c++) if (c !== j && numbers(rows, c).length >= 3 && !idLike(rows, c, columns)) cols.push(c);
  const { probesOf, find } = closing(cols, w), pick = spreadOf(rows, j);
  const tryRule = (a, b, f) => {
    let fails = 0, held = 0, all = 0;
    for (const k of heldRows(rows, [a, b, j])) {
      const r = rows[k], v = f(r[a], r[b]);
      all++;
      if (!Number.isFinite(v)) continue;
      if (Math.abs(v - r[j]) <= 0.005) held++;
      else fails++;
      if (fails >= 10 && held < 2 * fails) return;
    }
    if (held >= 3 && held > 2 * fails && held >= SHARE * all) out.push({ a, b, f });
  };
  for (const a of cols) {
    const probes = probesOf(pick, [a]);
    if (probes.length) RULES.forEach((f, q) => { for (const b of find(probes, (r) => CLOSE[q](r[a], r[j]), (c) => c !== a)) tryRule(a, b, f); });
  }
  return out;
});
const looseValues = (rows, i, j, columns) => looseOf(rows, j, columns).flatMap(({ a, b, f }) => {
  const r = rows[i], v = typeof r[a] === "number" && typeof r[b] === "number" ? f(r[a], r[b]) : NaN;
  return Number.isFinite(v) ? [v] : [];
});
// AH-444 round 6: and a rule over THREE other columns (Total = Qty x Price + Ship), on the same terms, used only to force a
// question and never to confirm a write: "35" sat in the column's range with no two-column rule to say otherwise and was
// written where the row's own numbers give 53. The same 3+ other rows, more than twice as many as break it; tried on at most
// 200 rows spread through the column's numbers and on the columns that hold numbers on 3+ of them, and a rule that has broken
// 4 rows and held none is dropped at once (20,000 x 60: 30 cards stay well under a second)
const RULES3 = [
  (a, b, c) => a + b + c, (a, b, c) => a + b - c, (a, b, c) => a - b - c, (a, b, c) => a * b + c, (a, b, c) => a * b - c, (a, b, c) => (a + b) * c,
];
const looseOf3 = (rows, j, columns) => memo(rows, `loose3 ${j}`, () => {
  const pick = spreadOf(rows, j), w = Math.max(...rows.map((r) => r.length)), cand = [];
  for (let c = 0; c < w; c++) if (c !== j && !idLike(rows, c, columns) && pick.reduce((t, r) => t + (typeof r[c] === "number" ? 1 : 0), 0) >= 3) cand.push(c);
  const out = [], { probesOf, find } = closing(cand, w);
  const tryRule = (a, b, c, f) => {
    let held = 0, fails = 0, all = 0;
    for (const r of pick) {
      const x = r[a], y = r[b], z = r[c];
      if (typeof x !== "number" || typeof y !== "number" || typeof z !== "number") continue;
      all++;
      const v = f(x, y, z);
      if (!Number.isFinite(v)) continue;
      if (Math.abs(v - r[j]) <= 0.005) held++;
      else if (++fails >= 4 && !held || fails >= 10 && held < 2 * fails) return;
    }
    if (held >= 3 && held > 2 * fails && held >= SHARE * all) out.push({ a, b, c, f });
  };
  // the third column each form needs, given the other two and the result: a+b+c, a+b-c, a*b+c, a*b-c and (a+b)*c are
  // the same for (a, b) and (b, a), so only a < b; a-b-c is not, and its b and c are the same either way round
  const needs = [
    [RULES3[0], (r, a, b) => r[j] - r[a] - r[b], (c, b) => c > b], [RULES3[1], (r, a, b) => r[a] + r[b] - r[j]], [RULES3[3], (r, a, b) => r[j] - r[a] * r[b]],
    [RULES3[4], (r, a, b) => r[a] * r[b] - r[j]], [RULES3[5], (r, a, b) => r[j] / (r[a] + r[b])],
  ];
  for (const a of cand) for (const b of cand) if (b !== a) {
    const probes = probesOf(pick, [a, b]);
    if (!probes.length) continue;
    if (b > a) for (const [f, need, extra] of needs) for (const c of find(probes, (r) => need(r, a, b), (c) => c !== a && c !== b && (!extra || extra(c, b)))) tryRule(a, b, c, f);
    for (const c of find(probes, (r) => r[a] - r[b] - r[j], (c) => c > b && c !== a)) tryRule(a, b, c, RULES3[2]);
  }
  return out;
});
const looseValues3 = (rows, i, j, columns) => looseOf3(rows, j, columns).flatMap(({ a, b, c, f }) => {
  const r = rows[i], v = typeof r[a] === "number" && typeof r[b] === "number" && typeof r[c] === "number" ? f(r[a], r[b], r[c]) : NaN;
  return Number.isFinite(v) ? [v] : [];
});
// AH-444 round 5: a totals row ("Total", "Grand total", "Subtotal" in any cell of its row) says what the numbers above it, back
// to the totals row before it, must add up to: the value a text number there would need for the sum to hold. The text row's
// own reason never names the totals row's complaint, so it is read here
const TOTAL_LABEL = /^\s*(?:grand\s+|sub-?\s*)?totals?\s*:?\s*$/i;
const totalValue = (rows, i, j) => {
  // AH-444 round 8: the rows with a "Total" label are found once per sheet read (not once per column: 30 cards on 60 columns
  // read every cell 30 times), and the column's own numbers pick the ones that end its sum
  const labelled = memo(rows, "total rows", () => rows.flatMap((r, k) => (r.some((x) => typeof x === "string" && TOTAL_LABEL.test(x)) ? [k] : [])));
  const ends = memo(rows, `totals ${j}`, () => labelled.filter((k) => typeof rows[k][j] === "number"));
  const end = ends.find((k) => k > i);
  if (end === undefined) return [];
  const from = (ends.filter((k) => k < i).pop() ?? -1) + 1;
  let sum = 0;
  for (let k = from; k < end; k++) if (k !== i) {
    const x = rows[k][j];
    if (typeof x === "number") sum += x;
    else if (typeof x === "string" && Number.isFinite(numberOf(x)) && x.trim() !== "") return []; // a second text number: the sum is no proof
  }
  return [rows[end][j] - sum];
};
// AH-444 round 5: how many of the column's other numbers are above and below 0 (a 0 is no sign)
const signsOf = (rows, j) => memo(rows, `signs ${j}`, () => rows.reduce((s, r) => (typeof r[j] === "number" && r[j] ? (r[j] > 0 ? s.pos++ : s.neg++, s) : s), { pos: 0, neg: 0 }));
// a part of the reason is a column's when it starts with the column's whole name: "Tax Rate ..." is no part of "Tax"
const partOf = (text, c, columns) => text.startsWith(`${c} `) && !columns.some((d) => d.length > c.length && d.startsWith(`${c} `) && text.startsWith(`${d} `));
// AH-444 round 7: a part of the reason that is a size doubt: "Amount weird limit is 20; this is 11", "Amount 11 is above its usual
// limit of 8, and ...", "Amount 11 is far outside the other Amount values for ...". The text is the part after the column's name
const SIZE = /^(?:weird limit is |\S+ is (?:above|below) its usual limit of |\S+ is far outside the other )/;
const ANYSIZE = /^(.+?) (?:weird limit is |\S+ is (?:above|below) its usual limit of |\S+ is far outside the other )/;
// AH-444 round 7: a part that is no reason to doubt THIS text number: another column's size limit (not one that names a (maybe X)
// for its own cell: that is another value of this row); a running-balance break on this row is none of these (it forces the question); an entry's "lines add to Debit 200 and Credit -200, off by 400" or a
// "do not add up" gap blocks only where this cell's own value could close it alone: the other reading w - (Debit - Credit)
// (the first named column) or w + (Debit - Credit) (the second) has the sign of w (or is 0). A gap another cell's sign made
// (200 against -200) is closed by no positive reading of this one
const harmless = (t, c, w, columns) => {
  const size = ANYSIZE.exec(t);
  if (size && size[1] !== c && !partOf(t, c, columns) && columns.includes(size[1])) return !/\((?:maybe|likely) /.test(t); // its own (maybe X) is another value of this row
  const gap = /^The lines of .+ add to (.+?) (-?[\d.]+) and (.+?) (-?[\d.]+), off by /.exec(t);
  if (gap) {
    const d = Number(gap[2]) - Number(gap[4]), other = c === gap[1] ? w - d : c === gap[3] ? w + d : null;
    return other === null || other * w < 0;
  }
  const add = addUps(t)[0];
  return !!add && !add.cols.includes(c);
};
// AH-429: "1.500" (a dot, then exactly three digits) in a column of thousands reads two ways: 1.5, or 1500 written with a
// dot between thousands as much of Europe writes it, so no card, and the card asks which it is
// AH-437: not only where half the column is 1000+: "1.500" among 850-1300 (3 of 8 past 1000) got a card for 1.5. It is
// 1.5 only where 1.5 lies in the column's range (half its smallest to twice its largest) and 1500 does not
// AH-442: and the mirror: "1,250" among rates of 0.6-2.5 got a card for 1250. A comma and exactly three digits is 1250
// only where 1250 lies in the column's range and 1.25 does not
// AH-444 round 3: never "0.045": no one writes 45 with a dot after a 0, so it is 0.045 and nothing else
const DOT_THOUSANDS = /^-?[$€£]?[1-9]\d{0,2}\.\d{3}$/;
const COMMA_THOUSANDS = /^-?[$€£]?\d{1,3},\d{3}$/;
const otherReading = (v) => (DOT_THOUSANDS.test(v.trim()) ? numberOf(v.replace(".", "")) : COMMA_THOUSANDS.test(v.trim()) ? numberOf(v.replace(",", ".")) : null);
// the column's range: half its smallest number to twice its largest, row i left out (worked out once where row i is text)
const rangeOf = (rows, i, j) => {
  const span = (k0) => {
    const n = rows.flatMap((r, k) => (k !== k0 && typeof r[j] === "number" && r[j] !== 0 ? [Math.abs(r[j])] : []));
    return n.length ? [Math.min(...n) / 2, Math.max(...n) * 2, n.length, Math.min(...n), Math.max(...n)] : null;
  };
  return typeof rows[i][j] === "number" ? span(i) : memo(rows, `range ${j}`, () => span(-1));
};
const inRange = (rows, i, j, x) => { const s = rangeOf(rows, i, j); return !!s && Math.abs(x) >= s[0] && Math.abs(x) <= s[1]; };
const twoWays = (rows, i, j, v) => !(inRange(rows, i, j, numberOf(v)) && !inRange(rows, i, j, otherReading(v)));
// AH-407: a header that is itself an amount (10200 over a cash budget's months) means the table's top was misread
export const amountHeader = (c) => /^-?\d[\d,]*(?:\.\d+)?$/.test(String(c).trim()) && !/^(?:19|20)\d\d$/.test(String(c).trim());

// Pure: the reason's "Total 170.43 does not add up: Units × UnitCost = -14.95" parts -> [{text, total, rule, cols}]
// AH-337: "Debit 0, Credit 56529 and Amount -52929 do not add up: Debit = Credit + Amount, off by 3600", no cell blamed
const addUps = (reason) => String(reason || "").replace(/^Flagged by \d+ of \d+: /, "").split("; ").map((s) => {
  const m = /^(.+) (\S+) does not add up: ((.+?) [×+] (.+)) = \S+$/.exec(s);
  if (m) return { text: m[0], total: `${m[1]} ${m[2]}`, rule: m[3], cols: [m[1], m[4], m[5]] };
  const d = /^.+ do not add up: ((.+?) = ((.+?) \+ (.+))), off by \S+$/.exec(s);
  return d && { text: d[0], total: d[2], rule: d[3], cols: [d[2], d[4], d[5]] };
}).filter(Boolean);

// What a card says of a row with no fix and nothing to look for: the list asks "Looks right?" for it (features/ask.js)
export const UNCLEAR = "Nothing here is clearly broken, but the values are unusual together. Check them against the source; if they're right, leave them.";
export const SURE = "Something in this row doesn't fit the rest of the sheet. Check the values under Why it was flagged against your source, and correct any that are off.";
export const wordsFor = (explanation, severity) => (explanation === UNCLEAR && (severity === "High" || severity === "Medium") ? SURE : explanation);

// Pure: instant fix for a flagged row, no AI. A cell is written only when its value is known: an obvious typo the engine
// spotted, the row's own arithmetic, the column's usual spelling. Never a median: on 40 real sheets (2026-10-16) the
// median card filled 17,000 cells that were blank on purpose and overwrote real values (169 delegates -> 39); 3 of
// ~24 bench medians happened to land near the truth. A blank or an unexplained extreme value gets advice only.
// limits = {col: [baseLo, baseHi, weirdLo, weirdHi]}.
// calc = this row's formulas: a cell holding a formula is never overwritten - its inputs are what's wrong.
// formula = {column: R1C1}: the column's own formula for a cell that broke it (AH-152), written back ahead of anything else.
export function recommendFix(columns, rows, i, limits, reason, startRow, startCol, likely, calc, maybe, formula, o = 0, choices = null, n = undefined) {
  const row = startRow + 2 + i;
  const changes = [], typos = [], slips = [], shorts = [], calcCells = [], seen = new Set(); // seen: columns already explained
  let words = 0; // AH-228 P-39: the capitals/spaces fixes: the column's own word, no receipt to check it against
  let guessed = false; // a misspelling's fix is a guess too
  const unsure = []; // the cells whose value is a guess
  const asked = []; // AH-425: a percent typed as text in a column whose scale nothing proves
  // AH-444 round 4: a text number is read against its own table: asSheet joins a sheet's tables into one rows array (the
  // rows of the tables beside it are no part of its column's range or rules)
  const tab = n === undefined || (o === 0 && n === rows.length) ? rows : memo(rows, `table ${o} ${n}`, () => rows.slice(o, o + n)), at = i - (tab === rows ? 0 : o);
  reason = reason || "";
  if (likely) likely = Object.fromEntries(Object.entries(likely).filter(([c]) => !amountHeader(c)));
  if (maybe) maybe = Object.fromEntries(Object.entries(maybe).filter(([c]) => !amountHeader(c)));
  const sums = addUps(reason), solved = new Set(); // solved: columns the row's own arithmetic fixed
  columns.forEach((c, j) => {
    const v = rows[i][j], cell = `${colLetter(startCol + j)}${row}`;
    if (typeof formula?.[c] === "string") { // known from the column, so it beats the "does not add up" number (AH-152)
      seen.add(c), solved.add(c);
      return void changes.push({ cell, new: r1c1ToA1(formula[c], row, startCol + j), r1c1: formula[c] });
    }
    const lim = limits && limits[c], lo = lim && lim[2], hi = lim && lim[3];
    const typed = typeof v === "string" && Number.isFinite(numberOf(v)) && v.trim() !== ""
      && issuesOf(reason).some(({ text: t }) => t.startsWith(`${c} "`) && TYPED_AS_TEXT.test(t));
    const dotted = typed && otherReading(v) !== null && twoWays(tab, at, j, v);
    // AH-444 round 4 (a card needs a confirmation): Accept types a text number only where the sheet confirms the value it
    // would write, in every column whatever its header, in every form ("12", "0.12", "12%" read at the column's scale): the
    // row's own rule gives exactly that value, or no rule applies and it lies in the range (half its smallest to twice its
    // largest) of 3+ other numbers of the column in its own table, and the engine's reason names no other value ("12 (maybe
    // 0.12)"). Otherwise the card asks with no value: text its row's own rules break (Amount "63" where Qty x Price = 36), a
    // number outside its column, or a percent column's "12 or 0.12?". A 0 is no scale; under 3 other numbers and no rule the
    // number is typed as it is, a percent column still asking which scale
    const pct = typed && !dotted && /%\s*$/.test(v), plain = typed && !dotted && !pct, n0 = typed ? numberOf(v) : NaN;
    const scale = pct ? scaleOf(tab, at, j, columns) : null;
    const w = plain ? n0 : scale ? (scale === "points" ? +(n0 * 100).toPrecision(15) : n0) : null;
    const loose = w === null ? [] : [...looseValues(tab, at, j, columns), ...looseValues3(tab, at, j, columns), ...totalValue(tab, at, j)].filter((g) => !(Math.abs(g - w) <= 0.005));
    const given = w === null ? [] : ruleValues(tab, at, j), other = [...given.filter((g) => !(Math.abs(g - w) <= 0.005)), ...loose];
    const broken = other.length > 0;
    // AH-444 round 5: the engine's "(maybe X)" or "(likely X)" for this column (its whole name: "Tax Rate" is no "Tax") with X
    // another value; a rule most rows keep (the looser set) that gives another value; a sign no other number of the column has
    // AH-444 round 7: and the engine's size doubt for THIS column ("weird limit is L; this is W", "W is above its usual limit")
    // replaces the pane's own range check, which asked 200.00 among 500-81360 (a money column has no such narrow range). Any
    // other part of the row's reason forces a question, but not another column's size limit, and not an entry or total gap
    // this cell could not close alone (the gap came from another cell's sign)
    const parts = issuesOf(reason), mine = ({ text: t }) => partOf(t, c, columns);
    const named = w === null ? [] : parts.filter(mine)
      .flatMap(({ text: t }) => [...t.matchAll(/\((?:maybe|likely) (-?[\d.]+)\)/g)].map((m) => Number(m[1]))).filter((x) => Math.abs(x - w) > 1e-9 * Math.max(1, Math.abs(w)));
    const sized = w !== null && parts.some((p) => mine(p) && SIZE.test(p.text.slice(c.length + 1)));
    const elsewhere = w !== null && parts.some((p) => !(p.text.startsWith(`${c} "`) && TYPED_AS_TEXT.test(p.text)) && !(mine(p) && SIZE.test(p.text.slice(c.length + 1))) && !harmless(p.text, c, w, columns));
    const sg = w !== null && w !== 0 ? signsOf(tab, j) : null, odd = !!sg && (w > 0 ? sg.neg >= 3 && !sg.pos : sg.pos >= 3 && !sg.neg);
    const free = w !== null && !broken && !given.length && w !== 0, span = free ? rangeOf(tab, at, j) : null;
    const enough = !!span && span[2] >= 3, strange = enough && !inRange(tab, at, j, w);
    const two = free && plain && Math.abs(n0) <= 100 && percentColumn(tab, at, j, columns);
    const alt = named.length ? named[0] : +(Math.abs(n0) < 1 ? n0 * 100 : n0 / 100).toPrecision(15);
    const asPoints = pct && scale === "points"; // the engine read "12%" as 0.12: its size part is no doubt of the 12 written, so the column's range says
    // AH-444 round 8: and a plain number in a percent column that lies outside the column's own range (half its smallest to twice
    // its largest of 3+ other numbers, its own table): "0.04" or "0.4" among 5, 4, 6 reads two ways, however silent the engine
    const crossed = two && strange;
    const unclear = free && ((sized && !asPoints) || (asPoints && strange) || named.length > 0 || (two && (!enough || crossed)));
    const doubt = !unclear && !broken && w !== null && (named.length > 0 || elsewhere || odd);
    const text = typed && !dotted && !broken && !unclear && !doubt && w !== null;
    if (unclear && (two || (named.length && !strange)))
      asked.push(`${c} "${v.trim()}" is text, so Excel's SUM and AVERAGE skip it, and it reads two ways: ${w} or ${alt}? ` +
        "Retype it as the one your source says.");
    else if (unclear)
      asked.push(`${c} "${v.trim()}" is text, so Excel's SUM and AVERAGE skip it, and it reads ${w}, but ` +
        `${strange ? `the rest of the column is ${span[3]} to ${span[4]}` : "that is past what is usual for this column"}: retype it as your source says.`);
    else if (broken)
      asked.push(`${c} "${v.trim()}" is text, so Excel's SUM and AVERAGE skip it, and the row's own numbers give it another value ` +
        `(${[...new Set(other.map((g) => +g.toPrecision(15)))].join(" or ")}): which is it? Retype it as the one your source says.`);
    else if (dotted)
      asked.push(`${c} "${v.trim()}" is text, so Excel's SUM and AVERAGE skip it, and it reads two ways: ${numberOf(v)} or ` +
        `${otherReading(v)}? Retype it as the one your source says.`);
    else if (doubt) { // AH-444 round 5: the row, the engine or the column says something else: the person says which
      const theirs = [...named, ...[likely?.[c], maybe?.[c]].filter((x) => typeof x === "number")].filter((x) => Math.abs(x - w) > 1e-9 * Math.max(1, Math.abs(w)));
      asked.push(`${c} "${v.trim()}" is text, so Excel's SUM and AVERAGE skip it, and ` + (theirs.length
        ? `it reads two ways: ${w} or ${theirs[0]}? Retype it as the one your source says.`
        : `it reads ${w}, but ${odd ? `every other number in this column is ${w > 0 ? "negative" : "positive"}` : "the rest of this row does not agree with it"}: retype it as your source says.`));
    } else if (pct && scale === null) // AH-425: which number it means is the person's to say
      asked.push(`${c} "${v.trim()}" is text, so Excel's SUM and AVERAGE skip it, and nothing on the sheet says which number ` +
        `it means: ${+(numberOf(v) * 100).toPrecision(15)} or ${numberOf(v)}? Retype it as the one your source says.`);
    const past = (a, b) => typeof v === "number" && ((a != null && v < a) || (b != null && v > b));
    // AH-160: never a spelling Excel would read as a formula (a full-width ＝ is =): the engine once offered one
    const variant = likely && typeof likely[c] === "string" && typeof v === "string" && !typedAsFormula(likely[c]); // "sales" where the column says "Sales"
    const miss = !variant && maybe && typeof maybe[c] === "string" && typeof v === "string" && !typedAsFormula(maybe[c]); // "Pencl" where it says "Pencil"
    // a typo the numbers cannot prove (a value too small, a tenth among small whole numbers): offered only where the
    // engine's own limit sentence says "(maybe 2)", as a guess the user confirms, never "likely" (AH-21)
    const weak = typeof v === "number" && maybe && typeof maybe[c] === "number"
      && issuesOf(reason).some(({ text }) => text.startsWith(`${c} weird limit is`) && text.includes(" (maybe "));
    const carried = typeof v === "number" && likely && typeof likely[c] === "number"
      && issuesOf(reason).some(({ text }) => text.startsWith(`${c} `) && (text.includes(" does not follow the row above: ") && text.includes(", and the row below starts from ")
        || text.includes(" does not follow the row below: ") && text.includes(", and the row above starts from ")
        // AH-414: never a group's end, where one step breaks and its amount could be the slip: only the next row in the group proves it
        || text.includes(" does not follow the row above in its group: ") && text.includes(", and the row below it in the group starts from ")
        || text.includes(" does not follow the row below in its group: ") && text.includes(", and the row above it in the group starts from ")));
    // AH-365: the engine's own proof that two digits swapped in this cell make its row's arithmetic hold: written as it says
    const swapped = typeof v === "number" && likely && typeof likely[c] === "number"
      && issuesOf(reason).some(({ text }) => text.startsWith(`${c} ${v} looks like ${likely[c]} with two digits swapped: `));
    const signed = typeof v === "number" && likely && likely[c] === -v
      && issuesOf(reason).some(({ text }) => text.startsWith(`${c} ${v} has a minus sign: `));
    const sided = typeof v === "number" && likely && likely[c] === -v
      && issuesOf(reason).some(({ text }) => text === `${c} ${v} has a minus sign, but this ${c} column writes every other amount as a positive number`);
    const exchanged = typeof v === "number" && likely && typeof likely[c] === "number"
      && issuesOf(reason).some(({ text }) => text.includes(" are in each other's column: ") && (text.startsWith(`${c} ${v} and `) || text.includes(` and ${c} ${v} are in each other's column: `)));
    const owned = typeof v === "number" && likely && typeof likely[c] === "number"
      && issuesOf(reason).some(({ text }) => text.startsWith(`${c} ${v} does not follow the row above (`) && text.includes(", so it starts from "));
    const read = typeof v === "string" && issuesOf(reason).map(({ text }) => dayFirstDate(text, c, v)).find(Boolean);
    const dated = read && ONE_DATE.test(v) ? read : null;
    if (read && !dated) asked.push(dateAsked(c, v, read));
    const entry = typeof v === "number" && likely && typeof likely[c] === "number"
      && issuesOf(reason).some(({ text }) => text.startsWith(`${c} ${v} leaves `) && text.endsWith(` (likely ${likely[c]})`));
    const blank = !!lim && (v === "" || v === null) && reason.includes(`Blank cell in column ${c},`);
    // only a value the engine flagged: it never votes on a regular repeated value (a 5.76 toll), so neither do we
    // or past the usual limit with the engine's exact typo behind it: a lone x10 in a skewed column (wide weird limit)
    const outside = !!lim && reason.includes(`${c} weird limit is`) && (past(lo, hi) || (likely && likely[c] != null && past(lim[0], lim[1])));
    // the engine solved this cell from a total that doesn't add up (Total ÷ UnitCost): exact, not a median. A sign flip
    // is the engine's typo, kept over the arithmetic where the rule holds with it within its rounding: "the row's own
    // numbers say 3314.28" was untrue beside Clicks × CPC = 3314.7 (AH-128)
    const sum = typeof v === "number" && likely && likely[c] != null && likely[c] !== -v ? sums.find((s) => s.cols.includes(c)) : null;
    if (!(variant || miss || weak || blank || outside || sum || text || carried || swapped || signed || sided || exchanged || owned || dated || entry)) return;
    seen.add(c);
    if (calc && String(calc[j]).startsWith("=")) return void calcCells.push(cell); // never type over a formula
    if (text) {
      const points = pct && scale === "points";
      const n = w, f = points ? "General" : formatOf(v);
      changes.push({ cell, new: String(n), format: f });
      words++;
      return void typos.push(`${c} "${v.trim()}" is text, so Excel's SUM and AVERAGE skip it. Accept types the number ${n} ` +
        `and sets the cell's format to ${f}, since a number typed into a Text cell stays text`);
    }
    if (variant) {
      changes.push({ cell, new: likely[c] });
      words++;
      return void typos.push(`${c} says "${v}" where the rest of the column says "${likely[c]}": same word, different capitals/spaces`);
    }
    if (miss) {
      changes.push({ cell, new: maybe[c] });
      guessed = true, unsure.push(cell); // unsure: a past fix of this cell goes ahead of it (AH-219)
      const short = issuesOf(reason).some((p) => p.text.startsWith(`${c} "${v}" looks like a short form of`)); // this column's own part: "Old Plan" is not "Plan"
      if (short) shorts.push({ change: changes.at(-1), old: v, kind: "short", why: `${c} said "${v}", a short form of "${maybe[c]}".` });
      const said = swapSaid(reason, c) ? `maybe day and month the wrong way round: "${maybe[c]}" is the date that fits`
        : short ? `probably a short form of "${maybe[c]}"`
        : reason.includes(`${c} "${v}" has a lookalike letter`) ? `has a lookalike letter: "${maybe[c]}" is the code the column holds`
        : reason.includes(`"${v}" is lowercase where`) ? `lowercase where the column's other labels are capitalised ("${maybe[c]}")`
          : `probably a misspelling of "${maybe[c]}", one letter off`;
      return void typos.push(`${c} says "${v}", ${said}`);
    }
    if (weak) {
      changes.push({ cell, new: String(maybe[c]) });
      guessed = true, unsure.push(cell);
      return void typos.push(`${c} is ${v}; it may be a typo for ${maybe[c]} (${typoKind(v, maybe[c])}), but a real value can look the same`);
    }
    const typo = likely && likely[c];
    if (carried) {
      changes.push({ cell, new: String(typo) });
      return void typos.push(`${c} is ${v}, but the row above and the row below both carry on from ${typo}`);
    }
    if (swapped) {
      changes.push({ cell, new: String(typo) });
      return void typos.push(`${c} is ${v}, but with two digits swapped (${typo}) the row's own numbers hold`);
    }
    if (signed) {
      changes.push({ cell, new: String(typo) });
      return void typos.push(`${c} is ${v}, but with the minus sign dropped (${typo}) the row's own numbers hold`);
    }
    if (sided) {
      changes.push({ cell, new: String(typo) });
      return void typos.push(`${c} is ${v}, but every other amount in this ${c} column is written as a positive number, the column saying the side: ${typo} without the minus sign`);
    }
    if (exchanged) {
      changes.push({ cell, new: String(typo) });
      return void typos.push(`${c} is ${v}, but typed in the wrong column: with this cell and the other swapped (${typo} here) the row's own numbers hold`);
    }
    if (owned) {
      changes.push({ cell, new: String(typo) });
      return void typos.push(`${c} is ${v}, but the row's own numbers start from ${typo}, where the row above left off`);
    }
    if (dated) {
      changes.push({ cell, new: dated[1] });
      return void typos.push(`${c} "${v}" is the date ${dated[1]}, written ${dated[0]}-first with a day past 12 where the column writes YYYY-MM-DD`);
    }
    if (entry) {
      changes.push({ cell, new: String(typo) });
      return void typos.push(`${c} is ${v}, but only with ${typo} do the lines of its entry add up (debits equal credits)`);
    }
    if (sum) {
      changes.push({ cell, new: String(typo) });
      solved.add(c);
      return void typos.push(`${c} is ${v}, but the row's own numbers say ${typo} (${sum.total} = ${sum.rule})`);
    }
    if (typo != null && outside) { // engine spotted an obvious typo: extra/missing zeros or a flipped sign
      changes.push({ cell, new: String(typo) });
      if (sums.some((s) => s.cols.includes(c))) solved.add(c); // the flip is what makes the row add up
      slips.push({ c, kind: typoKind(v, typo), old: v, change: changes[changes.length - 1], text: `${c} is ${v}, which looks like a typo for ${typo} (${typoKind(v, typo)})` });
      return void typos.push(slips[slips.length - 1].text);
    }
    seen.delete(c); // no value known (a blank, an extreme value): the advice below says what to check
  });
  // one slip changes one cell: 2+ typed cells of a row off by the same factor say the row is real or in other units
  // (California's fruit, all three columns "likely /1000", added up exactly - real sheet, 2026-10-16)
  for (const kind of new Set(slips.map((s) => s.kind))) {
    const same = slips.filter((s) => s.kind === kind);
    if (same.length < 2) continue;
    same.forEach((s) => (changes.splice(changes.indexOf(s.change), 1), typos.splice(typos.indexOf(s.text), 1)));
    typos.push(`${same.map((s) => s.c).join(", ")} are all off by the same step (${kind}). One typing slip changes one cell, ` +
      "so this row is probably real or entered in other units");
  }
  const notes = [...asked];
  if (calcCells.length) notes.push(`${calcCells.join(", ")} ${calcCells.length > 1 ? "are" : "is"} calculated by a formula. ` +
    "Fix the cells it uses rather than typing over it.");
  // P-39, fix round 1: a capitals/spaces fix says "same word, different capitals/spaces" already: nothing after it
  if (typos.length) notes.push(`${typos.join("; ")}.${words === typos.length ? "" : " Check it against the original receipt, invoice or report before you click Accept."}`);
  const dup = /Duplicate of row (\d+)/.exec(reason); // engine counts from a header in row 1 (o: AH-212, a table's offset in the sheet's rows)
  // which copy is the stray one the sheet's order says, not the engine: 5 of 14 blind pairs had the copy first
  if (dup) notes.push(`This row repeats row ${+dup[1] + startRow + o} in every column. If one of them is a double entry, delete ` +
    "the one that's out of place in the sheet's order: right-click its row number > Delete.");
  for (const [, raw, kind, col] of reason.matchAll(/Text "([^"]*)" in (number|date) column ([^;]+)/g))
    notes.push(`${col} holds the text "${raw}" where a ${kind} belongs. Retype it as a ${kind}.`);
  for (const [, raw, col] of reason.matchAll(/Placeholder "([^"]*)" in column ([^;]+)/g))
    // "ERROR" is a status or a log level as often as a stand-in (AH-45 review: a log's rare ERROR level was called "a
    // stand-in for a missing value"), so its card says both
    notes.push(/^error$/i.test(raw.trim()) ? `${col} says "${raw}": a value of the column's own (a status, a log level) or a stand-in ` +
      "for a missing one. If it stands in, fill in the real value or leave the cell empty; if it is a real status, leave it."
      : `${col} says "${raw}", a stand-in for a missing value. Fill in the real value, or leave the cell empty.`);
  // a limit crossed in a cell typed as text ("$1,000,000.00"): explained, never overwritten
  for (const { text } of issuesOf(reason)) { // anything the loop above didn't explain (text cells, no limits)
    const m = /^(.+?) weird limit is (\S+); this is (\S+)/.exec(text), b = /^Blank cell in column (.+?), which/.exec(text);
    if (m && !seen.has(m[1])) notes.push(`${m[1]} is ${m[3]}, past its limit of ${m[2]}. Check it against the source; if it's right, leave it.`);
    // a long-format sheet's blank is judged inside its group (AH-16): "the rest of the column" would be untrue there
    const g = / otherwise filled for (.+)$/.exec(text);
    if (b && !seen.has(b[1])) notes.push(`${b[1]} is blank where the rest of ${g ? g[1] : "the column"} is filled. Fill it in from the source.`);
  }
  for (const [, err, col] of reason.matchAll(/Excel error (#\S+) in ([^;]+)/g))
    notes.push(`${col} shows ${err}: ${EXCEL_ERRORS[err] || "its formula failed"}. Fix the formula or its inputs ` +
      `(or wrap it in IFERROR(...)) rather than typing a number over it.`);
  // AH-238, AH-243: two or three cells that could each be the slip, offered as buttons that each write one cell. Only where no fix is
  // known, both cells are numbers the card may write over (no formula) and the sum names both
  const named = columns.map((c, j) => ({ c, j })).filter(({ c }) => typeof choices?.[c] === "number");
  const offered = !changes.length && named.length >= 2 && named.every(({ j }) => !String(calc?.[j]).startsWith("="))
    && sums.some((s) => named.every(({ c }) => s.cols.includes(c)))
    ? named.map(({ c, j }) => ({ cell: `${colLetter(startCol + j)}${row}`, new: String(choices[c]), col: c })) : undefined;
  for (const s of sums.filter((s) => !s.cols.some((c) => solved.has(c))))
    notes.push(offered && offered.every(({ col }) => s.cols.includes(col))
      ? `${s.text}. Either ${offered.slice(0, -1).map((o) => `${o.col} should be ${o.new}`).join(", ")} or ${offered.at(-1).col} should be ${offered.at(-1).new}. Check your source to see which, then pick it.`
      : `${s.text}, so one of these numbers is wrong. Check them against the source.`);
  for (const text of joinTwins(issuesOf(reason).map((p) => p.text))) // worth-a-check reasons with no value to write: say what to look for
    for (const [rx, hint] of HINTS) {
      const m = rx.exec(text); // a hint may quote what the reason names: the word to filter the column for (AH-45 review)
      const many = / are (?:above|below) their usual limit of /.test(text); // AH-242: two cells named, the advice said once
      if (m) notes.push(`${text.replace(/\.$/, "")}: ${typeof hint === "function" ? hint(m, many) : hint}. Check ${many ? "them" : "it"} against the source.`);
    }
  if (!notes.length) notes.push(UNCLEAR);
  // AH-255: the fixes the "Apply all" bar may write (AH-254: 0 wrong on 161 planted sheets, 0 changes on 86 real tables): extra
  // zeros (x10, x100 and larger), a sign flip, a short form the column spells out. A missing zero, a misspelling, a "maybe",
  // the row's own arithmetic and a column's formula stay cards the person reads
  const proven = [...slips.filter((x) => changes.includes(x.change) && (x.kind === "sign flipped" || x.kind.startsWith("extra zeros"))).map((x) => {
    const sign = x.kind === "sign flipped", one = x.kind.endsWith("x10");
    return { change: x.change, old: x.old, kind: sign ? "sign" : "slip",
      why: `${x.c} said ${x.old}, ${sign ? "and its sign looks flipped" : `with ${one ? "an extra zero" : "extra zeros"}`}. It should be ${x.change.new}.` };
  }), ...shorts.filter((x) => changes.includes(x.change))].map(({ change, ...p }) => ({ cell: change.cell, old: p.old, new: change.new, kind: p.kind, why: p.why }));
  return { explanation: notes.join(" "), changes, guess: guessed, unsure, choices: offered, proven }; // guess = a misspelling's fix, or a typo the numbers cannot prove
}

// a far-off date got "Nothing here is clearly broken" (12 of 12 on 40 real sheets, 2026-10-16)
const HINTS = [
  [/ is far outside the column's (?:dates|years) /, "a mistyped year (2084 for 2024) is the usual cause"],
  // AH-178: one column at most another on every other row; which of the two cells is wrong is unknown, so no value is written
  [/ is above .+, where .+ is at most .+ on \d+ of \d+ rows$/, "two values typed in each other's place (a Low and its High, " +
    "a 10th and a 90th percentile) or one mistyped value is the usual cause; check both cells against the source"],
  [/ is all 9s: often a stand-in for no value/, 'a code like 99999 often stands for "missing": put the real value or leave the cell empty'],
  // AH-425: a schedule's equation that breaks on this row: which of its cells is the slip is unknown, so no value is written
  [/ does not match .+, which is \S+$/, "one of the cells it names was mistyped, here or on the row it reads from, and the " +
    "sheet cannot tell which, so nothing is written"],
  [/ is above 100%: /, "it may be a whole percent typed where a fraction belongs (85 for 0.85)"],
  [/ looks like an? .+ value$/, "it may have been typed into the wrong column"],
  [/ is not a whole number: /, "check the decimal point"],
  // AH-152: a typed value or another formula among a column's formulas; the card never says "fix the cells it uses"
  [/ is (?:a typed number|typed text) where the column's other rows use a formula$/, "a value typed over the column's formula " +
    "stays the same when its inputs change; Accept puts the column's formula back in this cell"],
  [/ uses a different formula from the other rows of its column$/, "a formula that differs from its neighbours often points " +
    "at the wrong row or cell; Accept puts the column's own formula in its place"],
  [/ adds up to a (?:debit|credit) balance of \S+ but an account like it normally has a (?:debit|credit) balance$/,
    "an amount typed in the wrong column (Debit for Credit) is the usual cause"],
  [/^\S.* \S+ on the .+ row, but the accounts above add up to \S+$/, "a total typed by hand, or a SUM that misses a row, is the usual cause"],
  [/^\S.* adds up to \S+ but .+ adds up to \S+ \(off by \S+\): a trial balance needs both the same$/,
    "an amount in the wrong column or one mistyped amount is the usual cause"],
  // AH-55: a Birth month of 13 and a share of 200 got "the values are just unusual together", the cross-column check's words
  [/ is outside what .+ can be \(-?[\d.]+ to -?[\d.]+\)$/, "its column's name allows no such value, so a typing slip is the usual cause"],
  [/ is over 100, and every other .+ is a share between 0 and 100$/, "a share of a whole over 100 is usually a slip (an extra digit, " +
    "a doubled value); if it is a real figure over 100, leave it"],
  // AH-29: a top value far above the rest got "the values are just unusual together", the cross-column check's words
  [/ stands alone above the rest of the column, whose next highest is /, "an extra zero or a slipped decimal point is the usual " +
    "cause, but one real record above all the others looks the same"],
  // AH-28: many blanks spread through a column, one note for them all
  [/ is blank in \d+ of \d+ rows, spread through the sheet$/, "blanks this many and this spread out are usually values not known or " +
    "not needed, not slips; if the column must always be filled, filter it for blanks and fill them in"],
  // AH-45 review: the cells hold the word, not blanks ("filter it for blanks" found none of R's NA or 300 "Unknown")
  [/ is "([^"]+)" \(no value\) in \d+ of \d+ rows$/, (m) => `a word written this often and this spread out is usually how the ` +
    `source says a value is not known, not a slip; if the column must always hold a value, filter it for "${m[1]}" and fill those in`],
  // AH-48: many identical rows through a sheet with no ID, one note for them all
  [/ rows repeat an earlier row exactly, all through the sheet: /, "this many, spread out, are usually separate real records " +
    "that happen to match (nothing like an ID tells them apart); if every row must be unique, check them, then use Data > Remove Duplicates"],
  // AH-56: an unfinished record, a survey's skipped question, and many blanks where a layout would fill the column
  [/ usually filled cells in this row are blank: an unfinished record/, "the rest of this record was never entered; fill it in " +
    "from the source, or delete the row if it is not a real record"],
  [/ is unanswered in \d+ of \d+ rows: a survey question a respondent may skip$/, "a blank answer is usually a question the " +
    "respondent chose to skip, not a slip; leave it blank unless the answer is known"],
  // AH-62: a negative code the column writes for "no value" (a survey's -1, a turbine table's -9999), one note for them all
  [/ (-\d+) is written \d+ times: the column's code for no value$/, (m) => `${m[1]} is how this sheet writes "no value" in this ` +
    `column, not a slip: these cells mean the value is not known; leave them as they are, or turn them into blanks if you like`],
  [/ is blank in \d+ of \d+ rows where .+ would fill it, spread through the sheet$/, "blanks this many and this spread out are " +
    "usually values the source does not have, not slips; if the column must always be filled there, filter it for blanks and fill them in"],
  // AH-74: a value past its limit in a row whose own arithmetic holds - no single slip leaves a sum or a product right
  [/, but the row adds up \(.+\): worth a check$/, (_, many) => `the row's own numbers agree with ${many ? "these values" : "this value"}, so a typing slip is ` +
    "unlikely (one slip changes one cell and breaks the sum); it may be a real record or another unit. If the total is a formula of " +
    `these cells it follows any slip and proves nothing, so check ${many ? "these values at their source; if they are" : "this value at its source; if it is"} right, leave ${many ? "them" : "it"}`],
  // AH-76: a date typed in another form, a column of many forms, a number in a column of dates
  [/ is written .+ where .+ \(read as \d{4}-\d\d-\d\d\)$|: it could be \d{4}-\d\d-\d\d or \d{4}-\d\d-\d\d$/, "a date typed in " +
    "another form is read by guessing its day and month, and sorts and filters apart from the column's real dates; check " +
    "which day it is against the source, then type it as a real date"],
  [/ writes its dates in \d+ forms: /, "dates written several ways are read by guessing each one's day and month; check the " +
    "ones whose day and month could swap (03/04) against the source, then type them all as real dates"],
  [/ is a number in a column of dates \(an Excel date serial for (\d{4}-\d\d-\d\d)\?\)$/, (m) => `a date cell formatted as a ` +
    `number shows its serial; if ${m[1]} is the right day, format the cell as a date (Home > Number Format > Short Date)`],
  // AH-75: a digit code shorter than its column's width ("2134" among ZIPs "02134"): flagged, never padded for the user
  [/ is \d+ digits? where the column writes \d+: did it lose its leading zeros?\?$/, "a cell formatted as a number drops a " +
    "code's leading zeros; format the column as Text and retype the code as the source writes it"],
  // AH-46: a sort puts blank cells last - the block at the end is where the sort put them, not where they went missing
  [/ is blank in \d+ of \d+ rows, all at the end of the table, which is sorted by /, "sorting puts blank cells last, so these rows " +
    "have no value here; if the column must always be filled, fill them in from the source"],
  // AH-182: one number column pasted twice, and a gene name Excel turned into a date: said, nothing written
  [/ is the same [\d,]+ numbers as .+, row for row: was one column pasted twice\?$/, "two columns that match row for row are " +
    "usually one series pasted where another belongs; check both against the source, and if the source repeats them, leave both"],
  [/ a date among gene names: /, "find the gene's name in the source (2-Sep was SEPT2, 1-Mar was MARCH1; both are now renamed " +
    "SEPTIN2 and MARCHF1) and type it back, then format the column as Text so Excel keeps it as typed"],
  // AH-213: a subtotal that leaves out a row of its group or counts rows twice, one typed over, a value outside its list
  [/^The (?:subtotal|average) in .+ adds \d+ of the \d+ rows of its group and leaves out /, "a range that stops a row short " +
    "or starts a row late is the usual cause; widen the formula's range to every row of its group"],
  [/^The total in .+ adds \d+ subtotals? and the \d+ rows (?:they|it) already adds?, so those rows count twice/, "add the " +
    "subtotals alone, or use SUBTOTAL(9, ...) over the whole column, which leaves out the SUBTOTALs inside it"],
  [/ is typed where its other subtotals are formulas, and the rows of its group add up to /, "a subtotal typed over stays " +
    "the same when its rows change; put back the formula the other subtotals use"],
  [/ is not one of the choices its drop-down list allows$/, "pick one of the list's choices; Data > Data Validation shows " +
    "them, and Data > Data Validation > Circle Invalid Data marks every cell outside them"],
  // AH-296: a final total with no double underline, a double underline under a number that is no total
  [/'s final total has no double underline under it$/, "select the total's cell, then Home > Borders > Bottom Double Border"],
  [/ has a double underline under it, but only a final total gets one$/, "a double underline closes a schedule's final total; " +
    "change this cell's bottom border to a single line or none, or leave it if it ends a total of its own"],
  // AH-214: a formula that breaks its row's or column's siblings, a row under the wrong group: said, nothing written
  [/ is worked out differently from the \d+ other (?:cells of its row|rows of its column)/, "a formula copied from the " +
    "wrong cell or edited by hand is the usual cause; compare it with the cells beside it and point it at the same rows " +
    "and columns they read"],
  // AH-217: a row against a subject rule the sheet kept: which of its cells is wrong is unknown, so no value is written
  [/: a rule the AI read from your headers, true on \d+ of \d+ rows\.$/, "one mistyped cell is the usual cause; if this " +
    "row is a real exception to the rule, Dismiss it, or Never check keeps the rule quiet in this column"],
  [/ starts like the rows under .+ \(".*"\), not like the other \d+ under /, "a row pasted into the wrong block is the " +
    "usual cause; move it under the group its code belongs to, or correct its code"],
];

// AH-219 (John, 2026-11-25: "promote repeated manual fixes to high-confidence 1-click fixes", never applied by itself):
// a fix the user accepted before for this same slip (memory.pastFix: its column, its kind, its old value) is offered
// first on the card, with a line that says so, and written only by Accept, as any card's fix. A value the engine proves
// for that cell (the column's formula, the row's own arithmetic, a typo the numbers prove, the usual capitals) keeps the
// engine's card as it is; a guess (a misspelling, a "maybe") gives way to it. The line stands in for the engine's advice (the reasons above still name every cell), so
// the card fits the fix area it holds while it opens: with both, Accept dropped 48 px at 320 px (fix round 1). Only a
// fix of another cell keeps the engine's words, which say why. kinds: the row's [kind, column]; calc: its formulas
export function withPast(rec, columns, row, kinds, calc, rowNum, startCol) {
  const past = [];
  for (const [kind, col] of Array.isArray(kinds) ? kinds : []) {
    const j = columns.indexOf(col), cell = `${colLetter(startCol + j)}${rowNum}`;
    if (j < 0 || String(calc?.[j] ?? "").startsWith("=") || past.some((p) => p.cell === cell)) continue;
    const e = pastFix(col, kind, row[j]), now = rec.changes.find((c) => c.cell === cell);
    if (e && (!now || rec.unsure?.includes(cell))) past.push({ cell, col, old: e.o, new: e.n });
  }
  if (!past.length) return rec;
  const cells = new Set(past.map((p) => p.cell)), others = rec.changes.filter((c) => !cells.has(c.cell));
  const said = `You fixed this the same way before: ${past.map((p) => `${p.col} ${p.old} became ${p.new}`).join(", ")}.`;
  return { ...rec, past: true, changes: [...past.map((p) => ({ cell: p.cell, new: p.new })), ...others],
    explanation: others.length ? `${said} ${rec.explanation}` : said };
}

const swapSaid = (text, col) => text.includes(`read with day and month swapped, ${col} is `);

// Pure: the guesses an Undo kept in the workbook put back, read from the engine's sentence about the old values (the file keeps no
// verdict): a misspelling or short form of the fix's own value, a "(maybe 2)". {column: guess}, as a scan row's `maybe`
export const guessesOf = (reason, changes, columns, startCol) => Object.fromEntries(changes.flatMap((c) => {
  const col = columns[cellAt(c.cell).col - startCol];
  const said = col ? issuesOf(reason).map((p) => p.text) : [];
  if (said.some((t) => t.startsWith(`${col} weird limit is`) && t.includes(`(maybe ${c.new})`))) return [[col, Number(c.new)]];
  if (said.some((t) => swapSaid(t, col))) return [[col, c.new]];
  const own = (t) => t.startsWith(`${col} "`) && (t.endsWith(` of "${c.new}"`) || (t.includes('" is lowercase where') && t.slice(col.length + 2, t.indexOf('" is lowercase')) === String(c.new).toLowerCase()));
  return said.some(own) ? [[col, c.new]] : [];
}));

export const typed = (v) => (typeof v === "string" && v.trim() !== "" && Number.isFinite(+v) ? +v : v); // "90" lands in Excel as 90

// Pure: a row as it should look after a fix: the scanned row with the fix's cells (those in sheet row rowNum) typed in.
// Undo auto-fixes compares the sheet to this, so after a sort it never writes the old value into a different record.
export const afterFix = (row, changes, startCol, rowNum) => changes.reduce((r, c) => {
  const at = cellAt(c.cell);
  if (at.row === rowNum) r[at.col - startCol] = typed(c.new);
  return r;
}, [...row]);

// Agent 3 (in the engine): would these changes make row f.i look right? The engine scans the whole table again with
// the first scan's limits. -> {clean, severity, reason}, or null when it can't be judged yet (a formula, a cell off the row).
export async function checkFix(f, changes) {
  const t = place(state.lastScan, f.i), { columns, startRow, startCol } = t;
  const at = changes.map((c) => ({ ...cellAt(c.cell), value: typed(c.new) }));
  const off = (a) => a.row !== startRow + 2 + f.i || a.col < startCol || a.col >= startCol + columns.length || String(a.value).startsWith("=");
  if (!at.length || at.some(off)) return null;
  return post("/check", { columns, rows: sentOf(local(t)).rows, limits: t.limits || state.lastLimits, strength: state.lastStrength, row_index: f.i - (t.o || 0),
    changes: at.map((a) => ({ col: a.col - startCol, value: a.value })) }, 300); // a full re-scan: as long as /scan gets
}

// AH-228 P-08: "I fixed it": the row read again from the sheet, each cell that changed since the scan checked as a fix
// would be. -> true when the row looks right now (kept as Fixed, like an Accept, its highlight off); else the card says why
export async function recheckFix(f) {
  const { startRow, startCol, columns, dates } = place(state.lastScan, f.i), rowNum = startRow + 2 + f.i;
  const status = (t) => { if (state.fix === f) $("fix-status").textContent = t; };
  status("Reading the row again…");
  const [now] = await readRows(f.sheet, [{ row: rowNum - 1, col: startCol, width: columns.length }]);
  const row = readAs(now.values, dates), was = state.lastScan.rows[f.i];
  const changes = columns.flatMap((_, j) => (String(row[j] ?? "") === String(was[j] ?? "") ? [] : [{ cell: `${colLetter(startCol + j)}${rowNum}`, new: row[j] ?? "" }]));
  if (!changes.length) return void status(`Row ${rowNum} has not changed since the scan. Fix it in the sheet, then press I fixed it.`);
  status("Checking the row again…");
  const v = await checkFix(f, changes);
  if (!v) return void status(`Row ${rowNum} changed. A formula is checked when you click Find problems again.`);
  setRow(state.lastScan.rows, f.i, row); // later checks and fixes see the row as it is now
  state.lastRows[f.i] = { ...state.lastRows[f.i], severity: v.severity, reason: v.reason };
  if (!v.clean) return void status(`Row ${rowNum} still looks wrong: ${plainReason(v.reason, undefined, "; ")}.`);
  const code = codeAt(state.hashes, f.i, rowHash(row));
  state.decided[f.i] = "fixed";
  saveDecisions(f.sheet, [[state.codes[f.i], null], [code, "fixed"]]);
  state.codes[f.i] = code;
  state.hashes[f.i] = code.slice(0, code.lastIndexOf("."));
  await fillRow(f.i, false);
  return true;
}

// Pure: each cell an accepted fix wrote, as Ask AI's memory keeps it (AH-143): [header, old value, new value]
const remembered = (u, columns, startCol) => u.changes.map((c, k) => [columns[cellAt(c.cell).col - startCol], u.writes[k].value, c.new])
  .filter(([h]) => String(h ?? "").trim());

// AH-149 review: a failed Accept or Undo is said once, in the card's notice box (a hairline box and a square). It was
// said on the status line and, thrown on to act(), again in #notice; act() still puts the buttons back. The next try
// clears only this failure, never a helpline message (AH-125) that sits beside an Undo
function failed(f, e, lead) {
  const words = plainError(e, lead);
  if (state.fix !== f) return words;
  $("fix-status").textContent = "";
  $("fix-care").textContent = f.failed = words;
  show("fix-care");
  return words;
}
const tryAgain = (f) => $("fix-care").textContent === f.failed && show("fix-care", false);

export async function applyFix(f, changes, sheet) { // the fix, its changes and sheet as they were when Accept was clicked
  if (state.undos[f.i]) return;
  tryAgain(f);
  if (state.fix === f) $("fix-apply").disabled = true;
  const status = (t, ok = false) => { if (state.fix === f) ($("fix-status").textContent = t), $("fix-status").classList.toggle("tick", ok); };
  // AH-149: said on the card at once, in the same frame as the press; what follows says what the sheet really holds
  status("Writing to your sheet…");
  try {
    // the scan's addresses are only right while the rows are where the scan saw them: never write into a moved row
    const { startRow, startCol, columns, rows, dates } = place(state.lastScan, f.i);
    const ks = [...new Set(changes.map((c) => cellAt(c.cell).row - startRow - 2))].filter((k) => rows[k]);
    const now = await readRows(sheet, ks.map((k) => ({ row: startRow + 1 + k, col: startCol, width: columns.length })));
    const moved = ks.find((k, m) => !sameRow(now[m].values, rows[k], now[m].calc));
    if (moved !== undefined) // an answer, not a failure: say so on the card, write nothing
      return status(`Nothing written: row ${startRow + moved + 2} changed since the scan (edited, sorted or rows added). Click Find problems, then try again.`);
    const cells = changes.map((c) => c.cell);
    const olds = await readCells(sheet, cells), formats = await readCells(sheet, cells, "numberFormat");
    await writeCells(sheet, changes.map((c) => ({ cell: c.cell, value: c.new, r1c1: c.r1c1, format: c.format })));
    const after = await readCells(sheet, cells); // exactly what Excel made of it ("12%" -> 0.12): Undo checks against this
    // the row as the next scan will read it: its code is what "fixed" is kept under in the workbook
    const [fixed] = await readRows(sheet, [{ row: startRow + 1 + f.i, col: startCol, width: columns.length }]);
    const code = codeAt(state.hashes, f.i, rowHash(readAs(fixed.values, dates)));
    // all read before any write; the cells (with their number formats), the row and its verdict as they were, for Undo
    state.undos[f.i] = { sheet, changes, after, writes: cells.map((cell, k) => ({ cell, value: olds[k], format: formats[k] })),
      row: state.lastScan.rows[f.i], verdict: state.lastRows[f.i], was: state.decided[f.i], code, before: state.codes[f.i] }; // dismissed: stays so
    saveUndo(state.undos[f.i]); // kept in the workbook too: a reload no longer loses the old values (AH-118)
    const parts = issuesOf(state.lastRows[f.i]?.reason).map((p) => p.text);
    const kinds = state.lastRows[f.i]?.kinds || []; // AH-219: the check each cell's fix answered, so the same slip finds it
    for (const [h, old, nw] of remembered(state.undos[f.i], columns, startCol))
      remember(h, parts.find((t) => t.includes(String(h))) || "fix", old, nw, kinds.find(([, c]) => c === h)?.[0]);
    state.decided[f.i] = "fixed";
    saveDecisions(sheet, [[state.codes[f.i], null], [code, "fixed"]]); // an Accept after a Dismiss replaces it
    if (state.fix === f) setApplied(true);
    notice(doneOf(state.order, state.decided), shareOf(state.order, state.decided)); // AH-171: the finish line, in the foot bar (nothing on the card moves)
  } catch (e) {
    if (state.fix === f) $("fix-apply").disabled = false;
    return failed(f, e, "Accept failed");
  }
  status("Accepted. Checking the row again…");
  let v;
  try {
    v = await checkFix(f, changes);
  } catch (e) {
    const why = isOurs(e) ? ` (${e.message})` : (console.error(e), ""); // never a script's own words on the card (AH-110)
    return status(`Accepted. Couldn't check it again${why}. Click Find problems to check the sheet.`);
  }
  if (!v) return status("Accepted. A formula is checked when you click Find problems again.");
  const { startRow, startCol } = place(state.lastScan, f.i), row = [...state.lastScan.rows[f.i]];
  changes.forEach((c) => (row[cellAt(c.cell).col - startCol] = typed(c.new)));
  setRow(state.lastScan.rows, f.i, row); // later checks and fixes see the fixed row
  state.lastRows[f.i] = { ...state.lastRows[f.i], severity: v.severity, reason: v.reason };
  await fillRow(f.i, !v.clean); // fixed: highlight off. Still odd: recolored by its new severity
  status(v.clean ? `Accepted and checked again: row ${startRow + f.i + 2} looks right now.`
    : `Accepted, but the checker still sees a problem: ${plainReason(v.reason, undefined, "; ")}. Undo it, or describe a better fix to AI.`, v.clean);
}

// -> nothing when the old values are back, else why not, in words. foot: the foot bar says how many rows are done (AH-218:
// "Changes Arcas made" says its outcome in its own held line instead: a notice in the list's flow moved the fold 57 px)
export async function undoFix(f, foot = true) {
  const u = state.undos[f.i];
  if (!u) return;
  if (state.fix === f) $("fix-status").classList.remove("tick");
  // AH-157: said on the card in the frame of the press, as Accept's "Writing to your sheet…"; what follows says what the
  // sheet really holds
  if (state.fix === f) $("fix-status").textContent = "Putting the old values back…";
  tryAgain(f);
  try {
    // Undo only types into the same record it fixed: the row's other cells must still be what the scan read (a sort or
    // an inserted row moves another record under these addresses), and each fixed cell must still hold exactly what
    // Excel made of the fix - a cell edited by hand since is the user's now
    const { startRow, startCol, columns } = place(state.lastScan, f.i), rowNum = startRow + 2 + f.i;
    const [row] = await readRows(u.sheet, [{ row: rowNum - 1, col: startCol, width: columns.length }]);
    const now = await readCells(u.sheet, u.writes.map((w) => w.cell));
    const edited = u.writes.filter((w, k) => now[k] !== u.after[k]).map((w) => w.cell);
    const say = (t) => (state.fix === f && ($("fix-status").textContent = t), t); // an answer, not a failure
    const fixedHere = row.calc.map((calc, j) => calc || u.changes.some((c) => cellAt(c.cell).row === rowNum && cellAt(c.cell).col === startCol + j));
    if (!sameRow(row.values, u.row, fixedHere))
      return say(`Undo left the sheet alone: row ${rowNum} changed after the fix (edited, sorted or rows added).`);
    if (edited.length) return say(`${edited.join(", ")} changed after the fix, so Undo left the row alone.`);
    await writeCells(u.sheet, u.writes); // back on the sheet it was applied to
    await afterUndo(u); // AH-255: a cell Apply all coloured gets its own fill back, and its receipt row says Undone
    delete state.undos[f.i];
    forgetUndo(u.sheet, u.code);
    for (const [h, old, nw] of remembered(u, columns, startCol)) forget(h, old, nw);
    // an Undo kept in the workbook (AH-118) carries no verdict (the engine's sentence about the old values stays out of
    // the file): the row as it is again is checked once more, the way an Accept is
    const v = u.verdict ? null : await checkFix(f, u.writes.map((w) => ({ cell: w.cell, new: w.value }))).catch(() => null);
    setRow(state.lastScan.rows, f.i, u.row);
    state.lastRows[f.i] = u.verdict || (v ? { ...state.lastRows[f.i], severity: v.severity, reason: v.reason, maybe: guessesOf(v.reason, u.changes, columns, startCol) }
      : { ...state.lastRows[f.i], severity: "Low", reason: "Undo put the old values back. Click Find problems to check this row again" });
    if (u.was) state.decided[f.i] = u.was;
    else delete state.decided[f.i];
    const before = u.before || state.codes[f.i]; // after a re-scan the list knows this row by its fixed code
    saveDecisions(u.sheet, [[u.code, null], [before, u.was || null]]); // the fix's decision goes; a Dismiss before it comes back
    state.codes[f.i] = before;
    state.hashes[f.i] = before.slice(0, before.lastIndexOf("."));
    await fillRow(f.i, !u.was); // flagged again - unless it had been dismissed, then it stays unhighlighted
    if (foot) notice(doneOf(state.order, state.decided), shareOf(state.order, state.decided));
    if (state.fix === f) {
      setApplied(false);
      $("fix-status").textContent = "Undone. The cells are back to what they were.";
    }
  } catch (e) {
    return failed(f, e, "Undo failed");
  }
}
