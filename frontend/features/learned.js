import { ACCEPTED_KEY, IGNORED_KEY, LEARNED_PC_KEY } from "../constants/index.js";
import { state } from "../hooks/use-state.js";
import { hash, newestSheet } from "./decisions.js";

// AH-205 (John, 2026-11-19: "learn really fast so the tool can fully help the user in one session"): a Dismiss teaches
// the sheet at once, and "Stop checking ..." mutes one kind of check in one column. Both live in the workbook (its
// document settings, like the decisions), cleared by Forget, and go with every /scan this sheet sends: Find problems and
// Check as you work build it in one place (scan.scanRequest). Nothing of it leaves the PC.
// Kept: {sheet: [[column, code of a value]]} for what a Dismiss taught, a code never the value (decisions.js's hash), and
// {sheet: [[kind, column]]} for the checks stopped, newest last, capped per sheet and SHEETS sheets.
// AH-247 (John: a new file every month, same columns): the same two books are also kept on this PC, across workbooks, in
// localStorage under one key, by a code of the sheet's column names (sigOf) instead of its name: {set: {a: codes, i: kinds}},
// the same caps a set, SHEETS sets in all.
export const PER_SHEET = 2000;
export const SHEETS = 8;
export const SENT = 500; // the engine takes at most this many of each (server.LEARNED)...
export const TEXT = 200; // ...each column and value at most this long (server.LEARNED_TEXT): a longer one is never learned
// the engine's checks of one cell's own value (pipeline.ONE_CELL): a value dismissed there is fine in that column. Never
// a sum, an order, a duplicate, a blank or a formula: the same value is wrong in the next row
export const ONE_CELL = new Set(["limits", "spelling", "type", "code", "far_date", "date_form", "lost_zero", "placeholder",
  "gene_date", "fraction", "whole_number", "named_bound", "shifted", "validation", "scale"]);
// AH-247: and what such a value causes in its own row, a jump and an odd mix: the engine mutes those only when every cell
// they name was said to be fine (pipeline.SELF_CAUSED), so a Dismiss teaches the cells those reasons name too
const TEACHES = new Set([...ONE_CELL, "series", "combination"]);
// each kind the engine names (pipeline.KINDS), in the words "Stop checking ... in Units" says it
export const KIND_WORDS = { duplicate: "duplicates", type: "text in numbers", blank: "blanks", placeholder: "placeholders",
  code: "codes for no value", far_date: "dates far off", sum: "totals", spelling: "spelling", lost_zero: "leading zeros",
  date_form: "how dates are written", formula: "formulas", order: "which value is higher", gene_date: "gene names as dates",
  date_order: "which date comes first", record: "records", balance: "balances", scale: "sizes", key: "values against their code",
  own_scale: "sizes", shifted: "values in the wrong column", fraction: "percentages", whole_number: "decimals",
  named_bound: "what the column name allows", repeated_column: "copied columns", limits: "the usual range", series: "jumps",
  combination: "unusual mixes", subtotal: "subtotals", validation: "drop-down lists",
  group: "which group a row is under", rule: "subject rules" };
const CODE = /^[0-9a-z]{1,11}$/;
const text = (x) => typeof x === "string" && x.length <= TEXT;

// Pure: whatever the workbook holds -> a clean book of pairs. A crafted workbook can carry anything here: only pairs whose
// first passes `first` and whose second is a code (codes) or a column (kinds). Null-prototype: a sheet may be "__proto__"
export function asLearned(v, first, second) {
  const book = Object.create(null);
  if (!v || typeof v !== "object" || Array.isArray(v)) return book;
  for (const [sheet, pairs] of Object.entries(v).slice(-SHEETS)) {
    if (!Array.isArray(pairs)) continue;
    const kept = pairs.slice(-PER_SHEET).filter((p) => Array.isArray(p) && p.length === 2 && first(p[0]) && second(p[1])).map((p) => [p[0], p[1]]);
    if (kept.length) book[sheet] = kept;
  }
  return book;
}
const asCodes = (v) => asLearned(v, text, (c) => typeof c === "string" && CODE.test(c));
const asKinds = (v) => asLearned(v, (k) => Object.hasOwn(KIND_WORDS, k), text);

// Pure: the book with these pairs added (once each, newest last) or, with `drop`, taken out; capped
export function learnIn(book, sheet, pairs, drop = false) {
  const key = (p) => JSON.stringify(p), gone = new Set(pairs.map(key));
  const added = drop ? [] : [...new Map(pairs.map((p) => [key(p), p])).values()];
  const rows = [...(book[sheet] || []).filter((p) => !gone.has(key(p))), ...added].slice(-PER_SHEET);
  return newestSheet(book, sheet, rows.length ? rows : null, SHEETS);
}

// Pure: what a Dismiss of this row teaches: [column, code] for each one-cell check of its value (kinds: the engine's
// [kind, column] pairs), the cell as the scan read it. A blank, a too-long text or a column the sheet no longer has: nothing
export function taught(kinds, columns, row) {
  const out = [];
  for (const [kind, col] of Array.isArray(kinds) ? kinds : []) {
    const j = columns.indexOf(col), v = row[j];
    if (!TEACHES.has(kind) || j < 0 || !text(col) || v === "" || v === null || v === undefined || !text(String(v))) continue;
    const pair = [col, hash(String(v))];
    if (!out.some((p) => p[0] === pair[0] && p[1] === pair[1])) out.push(pair);
  }
  return out;
}

// Pure: the row's check the card can stop: [kind, column], or null. AH-228 P-02: the one about a column the card's fix
// changes (`changed`), else the row's first: a fix to Units offered "Stop checking totals in Total"
export function stoppable(kinds, changed = []) {
  const can = (Array.isArray(kinds) ? kinds : []).filter(([k, c]) => Object.hasOwn(KIND_WORDS, k) && text(c));
  return can.find(([, c]) => changed.includes(c)) || can[0] || null;
}

// Pure (AH-228 P-01, P-02): a stopped check in words, "totals in Amount". A duplicate is the whole row: the engine keys
// it on the row's first column (pipeline.duplicates), so its stop is the sheet's, never "duplicates in OrderDate"
export const stopWords = ([kind, col], shown = (c) => c) => (kind === "duplicate" ? KIND_WORDS.duplicate : `${KIND_WORDS[kind]} in ${shown(col)}`);
const cap = (t) => t.charAt(0).toUpperCase() + t.slice(1);

// Pure (AH-228 P-19): what a Dismiss of this row teaches, in words ("Units 7777 is fine from now on, here and in files with the same columns."), or ""
export function taughtSaid(kinds, columns, row, shown = (c) => c, everywhere = true) {
  const said = taught(kinds, columns, row).map(([col]) => `${shown(col)} ${row[columns.indexOf(col)]}`);
  return said.length ? `${said.join(" and ")} ${said.length === 1 ? "is" : "are"} fine ${everywhere ? "from now on, here and in files with the same columns." : "on this sheet from now on."}` : "";
}

// Pure (AH-228 P-01): every check stopped in this workbook, by sheet, to check again: [{sheet, pair, said}]
export const stoppedOf = (book) => Object.entries(book || {}).flatMap(([sheet, pairs]) =>
  (Array.isArray(pairs) ? pairs : []).map((pair) => ({ sheet, pair, said: `${cap(stopWords(pair))} on ${sheet}` })));

// Pure: a sheet as read and what it learned -> the /scan's `learned`, or null: each accepted code turned back into the
// [column, value] it was made from by hashing that column's values (only a value still in the sheet can match), at most
// SENT of each
export function learnedOf(s, codes = [], kinds = []) {
  const accept = [], want = new Map();
  for (const [col, code] of codes) want.set(col, (want.get(col) || new Set()).add(code));
  for (const [col, wanted] of want) {
    const j = s.columns.indexOf(col);
    if (j < 0) continue;
    const seen = new Set();
    for (const row of s.rows) {
      const v = row[j], t = v === null || v === undefined ? "" : String(v);
      if (t === "" || seen.has(t) || !text(t)) continue;
      seen.add(t);
      if (wanted.has(hash(t))) accept.push([col, t]);
    }
  }
  const ignore = kinds.filter(([, col]) => s.columns.includes(col));
  return accept.length || ignore.length ? { accept: accept.slice(-SENT), ignore: ignore.slice(-SENT) } : null;
}

// AH-247: the column names of a sheet, trimmed, lower case, sorted (a name twice stays twice: "Units" and "units" are two
// columns), as one short code: a new file with the same columns is the same set, and the key never grows with the names
export const sigOf = (columns) => hash(JSON.stringify(columns.map((c) => String(c ?? "").trim().toLowerCase()).sort()));
const norm = (c) => String(c ?? "").trim().toLowerCase();
// {code of the column set: {a: codes, i: kinds}}, at most SHEETS sets in all, the oldest cut. localStorage can be off
// (private mode) or hold anything another page wrote: nothing kept, never a failed Dismiss
function pc() {
  const book = Object.create(null);
  try {
    const v = JSON.parse(localStorage.getItem(LEARNED_PC_KEY) || "null");
    if (v && typeof v === "object" && !Array.isArray(v)) for (const [sig, w] of Object.entries(v).slice(-SHEETS)) {
      const a = asCodes({ x: w?.a }).x || [], i = asKinds({ x: w?.i }).x || [];
      if (a.length || i.length) book[sig] = { a, i };
    }
  } catch { /* nothing kept */ }
  return book;
}
// -> whether it was kept
function savePc(book) {
  try { localStorage.setItem(LEARNED_PC_KEY, JSON.stringify(book)); return true; } catch { return false; }
}
// which: "a" the codes of dismissed values, "i" the checks stopped
export const pcRead = (which, columns) => pc()[sigOf(columns)]?.[which] || [];
// -> {fresh: the pairs new to this PC's copy (an Undo takes out only those), ok: whether it was kept}
export function pcKeep(which, columns, pairs, drop = false) {
  const book = pc(), sig = sigOf(columns), cur = book[sig] || { a: [], i: [] };
  const had = new Set(cur[which].map((p) => JSON.stringify(p)));
  const fresh = drop ? pairs : pairs.filter((p) => !had.has(JSON.stringify(p)));
  if (!fresh.length) return { fresh, ok: true };
  const mine = learnIn({ x: cur[which] }, "x", fresh, drop).x || [], next = { ...cur, [which]: mine };
  return { fresh, ok: savePc(newestSheet(book, sig, next.a.length || next.i.length ? next : null, SHEETS)) };
}
// Check again knows the sheet, not which file's columns taught it: out of every column set
export function pcDrop(which, pair) {
  const book = pc(), at = which === "a" ? 0 : 1, same = (p) => p[1 - at] === pair[1 - at] && norm(p[at]) === norm(pair[at]);
  for (const [sig, w] of Object.entries(book)) {
    w[which] = w[which].filter((p) => !same(p));
    if (!w.a.length && !w.i.length) delete book[sig];
  }
  savePc(book);
}
// Forget: all of it -> whether there was any
export function pcClear() {
  try { const had = localStorage.getItem(LEARNED_PC_KEY) !== null; localStorage.removeItem(LEARNED_PC_KEY); return had; } catch { return false; }
}
// Pure: what this PC holds for the sheet's columns and what the workbook holds for it, once each, at most PER_SHEET (the
// PC's first, so the cap cuts the older copy). The PC's column (at: its place in the pair) is named as this sheet spells it
// when exactly one of its columns reads so, as the sets match without case or spacing
export function merged(own, pcs, at, columns) {
  const real = new Map();
  for (const c of columns) real.set(norm(c), [...(real.get(norm(c)) || []), c]);
  const moved = (pcs || []).map((p) => { const q = [...p], m = real.get(norm(p[at])); if (m?.length === 1) q[at] = m[0]; return q; });
  return [...new Map([...moved, ...(own || [])].map((p) => [JSON.stringify(p), p])).values()].slice(-PER_SHEET);
}

const settings = () => Office.context.document.settings;

// This sheet's learned values and stopped checks, as the workbook holds them now and this PC holds them for a sheet with these
// columns -> the /scan's `learned`
export const learnedFor = (s) => learnedOf(s, merged(asCodes(settings().get(ACCEPTED_KEY))[s.sheet], pcRead("a", s.columns), 0, s.columns),
  merged(asKinds(settings().get(IGNORED_KEY))[s.sheet], pcRead("i", s.columns), 1, s.columns));

// Set, never saved here: the Dismiss that learns saves the workbook's settings once, with its decision. -> {work: the
// pairs that were new to the workbook, pc: the ones new to this PC's copy, ok: whether the PC kept them}, so a Dismiss put
// back takes out only what it taught each, never what an earlier one did. Each key set by its own name: selfcheck holds
// every key the pane sets to Forget's list
const setAccepted = (book) => settings().set(ACCEPTED_KEY, book);
const setIgnored = (book) => settings().set(IGNORED_KEY, book);
function learn(book, sheet, pairs, set, which, columns) {
  const had = new Set((book[sheet] || []).map((p) => JSON.stringify(p)));
  const work = pairs.filter((p) => !had.has(JSON.stringify(p)));
  if (work.length) set(learnIn(book, sheet, work));
  const kept = columns && pairs.length ? pcKeep(which, columns, pairs) : { fresh: [], ok: true }; // AH-247: and on this PC
  return { work, pc: kept.fresh, ok: kept.ok };
}
function unlearn(book, sheet, got, set, which, columns) {
  if (got.work.length) set(learnIn(book, sheet, got.work, true));
  if (columns && got.pc.length) pcKeep(which, columns, got.pc, true);
}
export const nothing = { work: [], pc: [], ok: true };
export const teach = (sheet, pairs, columns) => learn(asCodes(settings().get(ACCEPTED_KEY)), sheet, pairs, setAccepted, "a", columns);
export const unteach = (sheet, got, columns) => unlearn(asCodes(settings().get(ACCEPTED_KEY)), sheet, got, setAccepted, "a", columns);
export const stopKind = (sheet, pairs, columns) => learn(asKinds(settings().get(IGNORED_KEY)), sheet, pairs, setIgnored, "i", columns);
export const unstopKind = (sheet, got, columns) => unlearn(asKinds(settings().get(IGNORED_KEY)), sheet, got, setIgnored, "i", columns);
// Check again, from the list: out of the workbook's sheet and every column set of this PC
function takeBack(which, sheet, pair) {
  (which === "a" ? unteach : unstopKind)(sheet, { work: [pair], pc: [] }, null);
  pcDrop(which, pair);
}

// AH-228 P-01: each check stopped in this workbook, under "Saved in this workbook", with Check again: a stop reached the
// whole sheet from one press under Accept, and only Forget took it back. AH-247: and each one this PC holds for the columns
// of the sheets last checked, so a stop that came from last month's file is listed and can be taken back too, and each value
// said to be fine that the sheet holds now (found by hashing its column, as the scan does), at most SAID_VALUES
export const SAID_VALUES = 20;
export function sayStopped() {
  const list = document.getElementById("stopped-list"), seen = new Set(), last = state.lastScan, book = asKinds(settings().get(IGNORED_KEY));
  const tables = last?.tables || (last ? [last] : []), codes = asCodes(settings().get(ACCEPTED_KEY));
  const onPc = tables.flatMap((t) => pcRead("i", t.columns).map((pair) => ({ which: "i", sheet: t.sheet, pair, said: `${cap(stopWords(pair))} on ${t.sheet}` })));
  const values = tables.flatMap((t) => (learnedOf(t, merged(codes[t.sheet], pcRead("a", t.columns), 0, t.columns), [])?.accept || [])
    .map(([col, v]) => ({ which: "a", sheet: t.sheet, pair: [col, hash(v)], said: `${col} ${v} is fine on ${t.sheet}` })));
  const all = [...stoppedOf(book).map((x) => ({ ...x, which: "i" })), ...onPc, ...values]
    .filter(({ sheet, pair, which }) => !seen.has(which + sheet + JSON.stringify(pair)) && seen.add(which + sheet + JSON.stringify(pair)));
  const shown = all.filter((x) => x.which === "i").concat(all.filter((x) => x.which === "a").slice(0, SAID_VALUES));
  list.replaceChildren(...shown.map(({ sheet, which, pair, said }) => {
    const li = Object.assign(document.createElement("li"), { textContent: said });
    const b = Object.assign(document.createElement("button"), { className: "secondary", textContent: "Check again" });
    b.addEventListener("click", () => {
      takeBack(which, sheet, pair);
      settings().saveAsync();
      sayStopped();
      document.getElementById("forget-state").textContent = which === "i" ? `Arcas checks ${stopWords(pair)} on ${sheet} again from the next scan.`
        : `Arcas checks ${said.replace(" is fine on ", " on ")} again from the next scan.`;
    });
    li.append(b);
    return li;
  }), ...(all.filter((x) => x.which === "a").length > SAID_VALUES ? [Object.assign(document.createElement("li"),
    { textContent: `and ${all.filter((x) => x.which === "a").length - SAID_VALUES} more values are fine` })] : []));
}

// listed when the fold opens, and again after Forget (its line says what went)
export function initStopped() {
  const list = document.getElementById("stopped-list");
  list.closest("details").addEventListener("toggle", (e) => e.target.open && sayStopped());
  new MutationObserver(sayStopped).observe(document.getElementById("forget-state"), { childList: true });
}
