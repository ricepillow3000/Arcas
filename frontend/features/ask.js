import { SEV } from "../constants/index.js";
import { state } from "../hooks/use-state.js";
import { $ } from "../utils/dom.js";
import { cellAt, shownAs } from "../utils/sheet.js";
import { place } from "../utils/layout.js";
import { act } from "../hooks/use-action.js";
import { notice } from "../components/progress.js";
import { applyFix, recommendFix, UNCLEAR, withPast } from "./fix.js";
import { RECEIPT, record } from "./ready.js";
import { dismissFix, openFix } from "../pages/fix.js";
import { listRows } from "../pages/results.js";

// AH-256 (John, 2026-11-30: "asks one-tap questions only for the unsure ones"): the rows still open after the proven fixes
// are questions in the list. A guessed fix asks Change old to new in its column (Yes writes it as Accept does, No is Dismiss);
// a row that is only unusual asks Looks right? (Yes is the card's Looks right, Show me opens the card). Every other row stays
// a card: a fix to read, a value to find by hand. The proven fixes stay in the Apply all bar, never asked.
export const ASK_RIGHT = "Looks right?";
// a guess's own sentence: a row that says it is a card (an Undo after a reload keeps the sentence, not the guess)
const GUESSED = /looks like a (?:misspelling|short form) of|is lowercase where/;

// Pure: row i's question, or null -> {i, kind: "change", ask, changes, lines} | {i, kind: "right", ask}
export function questionOf(s, rows, i, decided, undos, limits) {
  const r = rows[i];
  if (s.sheet === RECEIPT || !SEV[r?.severity] || decided[i] || undos[i]) return null;
  const t = place(s, i), rec = recommendFix(t.columns, t.rows, i, t.limits || limits, r.reason, t.startRow, t.startCol, r.likely, t.calc?.[i], r.maybe, r.formula, t.o, r.choices, t.n);
  // a slip, a formula or two answers to pick from give no guess; only a guess and a row that is merely unusual are asked
  if (rec.choices || rec.proven.length || withPast(rec, t.columns, t.rows[i], r.kinds, t.calc?.[i], t.startRow + 2 + i, t.startCol).past) return null; // the card offers your earlier fix first
  if (!rec.changes.length) return rec.explanation === UNCLEAR && !GUESSED.test(r.reason) ? { i, kind: "right", ask: ASK_RIGHT } : null;
  if (!rec.guess || rec.changes.length !== 1) return null;
  const [c] = rec.changes, j = cellAt(c.cell).col - t.startCol, old = t.rows[i][j], col = shownAs(t.columns[j], s.names);
  const say = (v) => (typeof old === "number" ? v : `"${v}"`);
  return { i, kind: "change", col, ask: `Change ${say(old)} to ${say(c.new)} in ${col}?`, changes: rec.changes,
    lines: [{ cell: c.cell, old, new: c.new, kind: "guess", why: `${col} said ${say(old)}, probably ${say(c.new)}. You said yes.` }] };
}

// Yes on a change: written by Accept's own path (its Undo, decision and Power BI Status), then gold on the cell and a receipt row
async function change(q) {
  const sheet = state.lastScan.sheet, said = await applyFix({ i: q.i, sheet }, q.changes, sheet); // words when Excel refused; nothing when the row moved
  if (!state.undos[q.i]) return notice(said || `Row ${place(state.lastScan, q.i).startRow + q.i + 2} changed since the scan. Click Find problems, then try again.`);
  const trouble = await record(sheet, [{ i: q.i, lines: q.lines }]);
  if (trouble.length) notice(`Fixed, but ${trouble.join(" and ")} Undo puts the old value back.`);
  listRows();
}

// The answered row's line (now its done look), or this one again when Excel refused: focus stays where the press was
const stay = (i) => [...$("flagged-list").children].find((li) => li.dataset.i === String(i))?.querySelector("button")?.focus({ preventScroll: true });

// One question under its row's own button (the row still opens its card): the question, then its buttons
export function askItem(q, li, row) {
  li.classList.add("ask");
  const ask = Object.assign(document.createElement("p"), { className: "ask-q", textContent: q.ask }), btns = document.createElement("div");
  btns.className = "ask-btns";
  const button = (text, label, run) => {
    const b = Object.assign(document.createElement("button"), { textContent: text, className: "secondary" });
    b.setAttribute("aria-label", label);
    b.addEventListener("click", act(async () => { await run(); stay(q.i); }));
    return b;
  };
  const gone = () => dismissFix(null, { i: q.i, sheet: state.lastScan.sheet }, async () => listRows());
  if (q.kind === "change") {
    btns.append(button("Yes", `Yes, ${q.ask[0].toLowerCase()}${q.ask.slice(1, -1)}, row ${row}`, () => change(q)), button("No", `No, leave ${q.col} as it is, row ${row}`, gone));
  } else {
    btns.append(button("Yes", `Yes, row ${row} looks right`, gone), button("Show me", `Show me row ${row}`, () => openFix(q.i, true, li)));
  }
  li.append(ask, btns);
  return li;
}
