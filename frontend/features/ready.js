import { APPLIED, PROVEN_CODES_KEY, PROVEN_KEY, SEV } from "../constants/index.js";
import { state } from "../hooks/use-state.js";
import { $, show } from "../utils/dom.js";
import { n } from "../utils/text.js";
import { place } from "../utils/layout.js";
import { typedAsFormula } from "../utils/sheet.js";
import { busy, notice } from "../components/progress.js";
import { plainError } from "../utils/errors.js";
import { appendRows, markRows, paintCells, unpaintCells } from "../services/excel.js";
import { applyFix, recommendFix, typed, undoFix } from "./fix.js";
import { listRows } from "../pages/results.js";

// AH-255 (John, 2026-11-30: "results handed to them, not a tool"): after a scan the pane says how many fixes are ready and
// one Apply all writes them. Only the fixes the engine proves (fix.js `proven`): the rest stay cards the person reads.
// Each goes through applyFix, so its decision, Undo and Power BI Status are the card's own.
export const RECEIPT = "What Arcas changed";
export const RECEIPT_HEAD = ["When", "Sheet", "Cell", "Was", "Now", "Why"];
const LINES = 6; // the bar previews this many changes, then says how many more

export const readySaid = (k) => `${n(k)} fix${k === 1 ? "" : "es"} ready`;
export const madeSaid = (k) => `${n(k)} fix${k === 1 ? "" : "es"} made`;

// "Fix proven mistakes by itself": kept in the workbook with the pane's other settings, off unless turned on.
// AH-462: the workbook holds a random code made for IT alone, and this PC remembers the codes it made (localStorage), so a file
// someone else turned it on for arrives off (Nothing written before Accept). One code per workbook, never one id per PC: two of a
// person's files must not be linkable to one PC by what they hold (Lesson 323: a new stored value is new personal data).
const settings = () => Office.context.document.settings;
const KEEP_CODES = 200;
const codes = () => { try { const l = JSON.parse(localStorage.getItem(PROVEN_CODES_KEY)); return Array.isArray(l) ? l.filter((c) => typeof c === "string" && c) : []; } catch { return []; } }; // broken or no storage: empty: off
const keepCodes = (l) => { try { localStorage.setItem(PROVEN_CODES_KEY, JSON.stringify(l.slice(-KEEP_CODES))); return true; } catch { return false; } };
export const provenOn = () => { const c = settings().get(PROVEN_KEY); return typeof c === "string" && codes().includes(c); };
export function setProven(on) {
  const had = settings().get(PROVEN_KEY);
  if (typeof had === "string") keepCodes(codes().filter((c) => c !== had)); // turning off (or on again) retires this workbook's old code
  if (on) {
    const code = crypto.randomUUID();
    if (keepCodes([...codes(), code])) settings().set(PROVEN_KEY, code);
    else settings().remove(PROVEN_KEY); // no storage: it cannot be remembered here, so it stays off
  } else settings().remove(PROVEN_KEY);
  settings().saveAsync();
  return provenOn(); // what it is now: on can fail (no storage), and the box must say so (PR 254 review)
}

// Pure: the rows the bar takes: flagged, not decided, not fixed, and every cell the card would write proven (a row with a
// guess beside its slip stays a card). {i, changes, lines: [{cell, old, new, kind, why}]}, in sheet order
export function readyFixes(s, rows, decided, undos, limits, held = new Set(), codes = []) {
  const out = [];
  if (s.sheet === RECEIPT) return out; // the receipt is Arcas's own writing, never a sheet to fix
  rows.forEach((r, i) => {
    if (held.has(codes[i])) return; // Undone this session: not put back by the next scan
    // a slip needs the engine's "likely", a short form its own words: most rows of a big sheet are neither, and skip the work
    if (!SEV[r?.severity] || decided[i] || undos[i] || !(Object.keys(r.likely || {}).length || String(r.reason).includes("short form of"))) return;
    const t = place(s, i), rec = recommendFix(t.columns, t.rows, i, t.limits || limits, r.reason, t.startRow, t.startCol, r.likely, t.calc?.[i], r.maybe, r.formula, t.o, r.choices, t.n);
    if (rec.proven.length && rec.proven.length === rec.changes.length) out.push({ i, changes: rec.changes, lines: rec.proven });
  });
  return out;
}

// Pure: the receipt's rows, values only: a number is a number, any text is written as text (services/excel.js formatsOf) and,
// should Excel read a Text cell's "=..." as a formula anyway, one that could be is given a leading apostrophe too
const plain = (v) => (typeof v === "string" && typedAsFormula(v) ? `'${v}` : v);
export const receiptRows = (lines, sheet, when) => lines.map((l) => [when, plain(sheet), l.cell, plain(typed(l.old)), plain(typed(l.new)), plain(l.why)]);
const bare = (v) => String(v).replace(/^'/, "");

// Pure: the receipt row (newest first) that wrote this change and is not marked Undone yet, or -1
export function receiptRowOf(values, sheet, cell, was, now) {
  for (let r = values.length - 1; r > 0; r--) {
    const [, s, c, w, nw, why] = values[r];
    if (bare(s) === bare(sheet) && c === cell && bare(w) === bare(was) && bare(nw) === bare(now) && !String(why).startsWith("Undone")) return r;
  }
  return -1;
}

const stamp = (d = new Date()) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")} ${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;

// What Apply all made that still stands (its Undo is kept): the row now, found by its code after a new scan
const madeNow = () => state.ready.made.flatMap((m) => {
  const at = state.undos[m.i]?.code === m.code ? m.i : state.codes.indexOf(m.code);
  return at >= 0 && state.undos[at]?.code === m.code && state.lastScan?.sheet === m.sheet ? [{ ...m, i: at }] : [];
});

const line = (l) => {
  const li = document.createElement("li");
  li.append(Object.assign(document.createElement("b"), { textContent: l.cell }), ": ", Object.assign(document.createElement("span"), { className: "old", textContent: String(l.old) }),
    " → ", Object.assign(document.createElement("span"), { className: "new", textContent: String(l.new) }), " ", Object.assign(document.createElement("span"), { className: "why", textContent: l.why }));
  return li;
};

// The bar at the top of the results: the fixes ready, or (none ready) the fixes made, each as cell, old to new, and why
export function drawReady() {
  const todo = state.lastScan && state.lastRows ? readyFixes(state.lastScan, state.lastRows, state.decided, state.undos, state.lastLimits) : [];
  const made = madeNow(), lines = (todo.length ? todo : made).flatMap((x) => x.lines);
  show("ready-bar", lines.length > 0);
  $("ready-title").textContent = lines.length ? (todo.length ? readySaid : madeSaid)(lines.length) : "";
  const more = lines.length - LINES;
  $("ready-list").replaceChildren(...lines.slice(0, LINES).map(line), ...(more > 0 ? [Object.assign(document.createElement("li"), { className: "more-rows", textContent: `and ${n(more)} more` })] : []));
  const before = state.ready.note || (made.length ? `${madeSaid(made.length)} before. Undo all puts them back.` : "");
  $("ready-note").textContent = todo.length ? [before, `Nothing ${before ? "more " : ""}in your sheet changes until you press Apply all.`].filter(Boolean).join(" ") : state.ready.note;
  show("ready-apply", todo.length > 0);
  show("ready-undo", made.length > 0);
}

// What was just written (made: {i, lines}, each with its Undo kept): remembered for Undo all, the cells gold, the receipt rows
// appended. -> what could not be done, in words (the values are written already, so Undo all still puts them back)
export async function record(sheet, made) {
  const lines = made.flatMap((x) => x.lines), cells = lines.map((l) => l.cell), trouble = [];
  state.ready.made.push(...made.map((x) => ({ i: x.i, code: state.undos[x.i].code, sheet, lines: x.lines })));
  if (lines.length) {
    try {
      const was = await paintCells(sheet, cells, APPLIED);
      cells.forEach((c, k) => (state.ready.fills[`${sheet}!${c}`] = was[k]));
    } catch (e) {
      trouble.push(`the cells could not be coloured: ${plainError(e)}`);
    }
    try {
      await appendRows(RECEIPT, RECEIPT_HEAD, receiptRows(lines, sheet, stamp()));
    } catch (e) {
      trouble.push(`the sheet ${RECEIPT} could not be written: ${plainError(e)}`);
    }
  }
  return trouble;
}

// Apply all (by: it ran by itself right after a scan) -> how many fixes were written. A fix Excel refuses is said as that; a
// receipt or fill that fails after the cells were written still leaves them Undo all, and says so
export async function applyAll(by = false) {
  const todo = readyFixes(state.lastScan, state.lastRows, state.decided, state.undos, state.lastLimits, by ? state.ready.undone : undefined, state.codes);
  const sheet = state.lastScan.sheet, made = [], refused = [];
  for (const [k, x] of todo.entries()) {
    busy(`Applying fix ${n(k + 1)} of ${n(todo.length)}…`, k / todo.length);
    const said = await applyFix({ i: x.i, sheet }, x.changes, sheet); // words when Excel refused; nothing when the row moved since the scan
    if (state.undos[x.i]) made.push(x);
    else refused.push(said);
  }
  const trouble = await record(sheet, made), lines = made.flatMap((x) => x.lines);
  const left = refused.length, why = refused.find(Boolean) || "changed since the scan. Click Find problems, then try again.";
  state.ready.note = (lines.length ? (trouble.length ? `Fixed, but ${trouble.join(" and ")} Undo all puts the old values back.` : `${by ? `Fixed ${n(lines.length)} proven mistake${lines.length === 1 ? "" : "s"} by itself.` : "Done."} Each change is written on the sheet ${RECEIPT}. Undo all puts them back.`) : "")
    + (left ? ` ${n(left)} ${left === 1 ? "row was" : "rows were"} left alone: ${why}` : "");
  if (state.view === "results") listRows();
  return lines.length;
}

// Undo all: each fix made, through the card's own Undo (it checks the cells still hold the fix) -> what could not be put back
export async function undoAll() {
  const refused = [];
  for (const m of madeNow()) {
    const why = await undoFix({ i: m.i }, false);
    if (why) refused.push(why);
  }
  state.ready.made = state.ready.made.filter((m) => madeNow().some((x) => x.code === m.code));
  state.ready.note = "";
  if (state.view === "results") listRows();
  notice(refused.length ? refused[0] : "Put the old values back. The sheet " + RECEIPT + " marks them Undone.");
}

// After any Undo of a fix the pane wrote: the cell's own fill back, and its receipt row marked Undone (the row stays). `u` is
// the pane's Undo record. The values are back already: a failure here is said in the console, never as a failed Undo
export async function afterUndo(u) {
  if (u.before) state.ready.undone.add(u.before);
  try {
    const cells = u.writes.map((w) => w.cell), key = (c) => `${u.sheet}!${c}`;
    await unpaintCells(u.sheet, cells, APPLIED, Object.fromEntries(cells.map((c) => [c, state.ready.fills[key(c)]])));
    cells.forEach((c) => delete state.ready.fills[key(c)]);
    const done = u.writes.map((w, k) => [w.cell, w.value, typed(u.changes[k].new)]);
    await markRows(RECEIPT, 5, (values) => {
      const seen = values.map((r) => [...r]);
      return done.flatMap(([cell, was, now]) => {
        const r = receiptRowOf(seen, u.sheet, cell, was, now);
        if (r < 0) return [];
        seen[r][5] = `Undone. ${seen[r][5]}`;
        return [[r, seen[r][5]]];
      });
    });
  } catch (e) {
    console.error("could not mark the receipt", e);
  }
}
