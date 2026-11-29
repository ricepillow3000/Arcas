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
// localStorage under one key, by the sheet's column names (sigOf) instead of its name: {a: codes, i: kinds}, the same caps.
export const PER_SHEET = 2000;
export const SHEETS = 8;
export const SENT = 500; // the engine takes at most this many of each (server.LEARNED)...
export const TEXT = 200; // ...each column and value at most this long (server.LEARNED_TEXT): a longer one is never learned
// the engine's checks of one cell's own value (pipeline.ONE_CELL): a value dismissed there is fine in that column. Never
// a sum, an order, a duplicate, a blank or a formula: the same value is wrong in the next row
export const ONE_CELL = new Set(["limits", "spelling", "type", "code", "far_date", "date_form", "lost_zero", "placeholder",
  "gene_date", "fraction", "whole_number", "named_bound", "shifted", "validation", "scale"]);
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
    if (!ONE_CELL.has(kind) || j < 0 || !text(col) || v === "" || v === null || v === undefined || !text(String(v))) continue;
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
export function taughtSaid(kinds, columns, row, shown = (c) => c) {
  const said = taught(kinds, columns, row).map(([col]) => `${shown(col)} ${row[columns.indexOf(col)]}`);
  return said.length ? `${said.join(" and ")} ${said.length === 1 ? "is" : "are"} fine from now on, here and in files with the same columns.` : "";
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

// AH-247: the column names of a sheet, trimmed, lower case, sorted, once each: a new file with the same columns is the same set
export const sigOf = (columns) => JSON.stringify([...new Set(columns.map((c) => String(c ?? "").trim().toLowerCase()))].sort());
const norm = (c) => String(c ?? "").trim().toLowerCase();
const empty = () => ({ a: Object.create(null), i: Object.create(null) });
// localStorage can be off (private mode) or hold anything another page wrote: nothing kept, never a failed Dismiss
function pc() {
  try { const v = JSON.parse(localStorage.getItem(LEARNED_PC_KEY) || "null"); return { a: asCodes(v?.a), i: asKinds(v?.i) }; } catch { return empty(); }
}
function savePc(book) {
  try { localStorage.setItem(LEARNED_PC_KEY, JSON.stringify(book)); } catch { /* not kept */ }
}
// which: "a" the codes of dismissed values, "i" the checks stopped
export const pcRead = (which, columns) => pc()[which][sigOf(columns)] || [];
export function pcKeep(which, columns, pairs, drop = false) {
  const book = pc();
  book[which] = learnIn(book[which], sigOf(columns), pairs, drop);
  savePc(book);
}
// Check again knows the sheet, not which file's columns taught it: out of every column set
export function pcDrop(which, pair) {
  const book = pc(), key = JSON.stringify(pair);
  for (const [sig, pairs] of Object.entries(book[which])) book[which] = learnIn(book[which], sig, pairs.filter((p) => JSON.stringify(p) === key), true);
  savePc(book);
}
// Forget: all of it -> whether there was any
export function pcClear() {
  try { const had = localStorage.getItem(LEARNED_PC_KEY) !== null; localStorage.removeItem(LEARNED_PC_KEY); return had; } catch { return false; }
}
// Pure: what the workbook holds for this sheet and what the PC holds for its columns, once each, at most PER_SHEET. The PC's
// column (at: its place in the pair) is named as this sheet spells it, as the sets match without case or spacing
export function merged(own, pcs, at, columns) {
  const real = new Map(columns.map((c) => [norm(c), c]));
  const moved = (pcs || []).map((p) => { const q = [...p]; q[at] = real.get(norm(p[at])) ?? p[at]; return q; });
  return [...new Map([...(own || []), ...moved].map((p) => [JSON.stringify(p), p])).values()].slice(-PER_SHEET);
}

const settings = () => Office.context.document.settings;

// This sheet's learned values and stopped checks, as the workbook holds them now and this PC holds them for a sheet with these
// columns -> the /scan's `learned`
export const learnedFor = (s) => learnedOf(s, merged(asCodes(settings().get(ACCEPTED_KEY))[s.sheet], pcRead("a", s.columns), 0, s.columns),
  merged(asKinds(settings().get(IGNORED_KEY))[s.sheet], pcRead("i", s.columns), 1, s.columns));

// Set, never saved here: the Dismiss that learns saves the workbook's settings once, with its decision. -> the pairs that
// were new, so a Dismiss put back takes out only what it taught, never what an earlier one did. Each key set by its own
// name: selfcheck holds every key the pane sets to Forget's list
function learn(book, sheet, pairs, drop, set, which, columns) {
  const had = new Set((book[sheet] || []).map((p) => JSON.stringify(p)));
  const fresh = drop ? pairs : pairs.filter((p) => !had.has(JSON.stringify(p)));
  if (fresh.length) set(learnIn(book, sheet, fresh, drop));
  if (columns && pairs.length) pcKeep(which, columns, pairs, drop); // AH-247: and on this PC, for a file with these columns
  return fresh;
}
export const teach = (sheet, pairs, columns, drop = false) =>
  learn(asCodes(settings().get(ACCEPTED_KEY)), sheet, pairs, drop, (book) => settings().set(ACCEPTED_KEY, book), "a", columns);
export const stopKind = (sheet, pairs, columns, drop = false) =>
  learn(asKinds(settings().get(IGNORED_KEY)), sheet, pairs, drop, (book) => settings().set(IGNORED_KEY, book), "i", columns);
// AH-228 P-01: each check stopped in this workbook, under "Saved in this workbook", with Check again: a stop reached the
// whole sheet from one press under Accept, and only Forget took it back. AH-247: and each one this PC holds for the columns
// of the sheets last checked, so a stop that came from last month's file is listed and can be taken back too
export function sayStopped() {
  const list = document.getElementById("stopped-list"), seen = new Set(), last = state.lastScan;
  const onPc = (last?.tables || (last ? [last] : [])).flatMap((t) => pcRead("i", t.columns).map((pair) => ({ sheet: t.sheet, pair, said: `${cap(stopWords(pair))} on ${t.sheet}` })));
  list.replaceChildren(...[...stoppedOf(asKinds(settings().get(IGNORED_KEY))), ...onPc].filter(({ sheet, pair }) => !seen.has(sheet + JSON.stringify(pair)) && seen.add(sheet + JSON.stringify(pair))).map(({ sheet, pair, said }) => {
    const li = Object.assign(document.createElement("li"), { textContent: said });
    const b = Object.assign(document.createElement("button"), { className: "secondary", textContent: "Check again" });
    b.addEventListener("click", () => {
      stopKind(sheet, [pair], null, true);
      pcDrop("i", pair);
      settings().saveAsync();
      sayStopped();
      document.getElementById("forget-state").textContent = `Arcas checks ${stopWords(pair)} on ${sheet} again from the next scan.`;
    });
    li.append(b);
    return li;
  }));
}

// listed when the fold opens, and again after Forget (its line says what went)
export function initStopped() {
  const list = document.getElementById("stopped-list");
  list.closest("details").addEventListener("toggle", (e) => e.target.open && sayStopped());
  new MutationObserver(sayStopped).observe(document.getElementById("forget-state"), { childList: true });
}
