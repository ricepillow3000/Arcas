import { SEV } from "../constants/index.js";
import { state } from "../hooks/use-state.js";
import { $, dated, only, show } from "../utils/dom.js";
import { cellAt, shownAs } from "../utils/sheet.js";
import { place, rowAt } from "../utils/layout.js";
import { act } from "../hooks/use-action.js";
import { busy, notice } from "../components/progress.js";
import { showAccepted, showFix } from "../components/fix-preview.js";
import { doneOf, plainReason, shareOf } from "../features/scan.js";
import { recheckFix, recommendFix, suggestTypo, withPast } from "../features/fix.js";
import { fillRow } from "../features/highlight.js";
import { listRows } from "./results.js";
import { saveDecisions } from "../features/decisions.js";
import { nothing, sayStopped, stopKind, stoppable, stopWords, taught, taughtSaid, teach, unstopKind, unteach } from "../features/learned.js";
import { fadeIn, morph, turnIn } from "../components/motion.js";
import { plainError } from "../utils/errors.js";

// One row's card: what's wrong, the suggested fix (Accept / Dismiss, then Undo / Next row), and Ask AI.
export function onSelect(e) {
  if (state.working || !state.lastScan || (state.view !== "results" && state.view !== "fix-view")) return; // never yank the user out of the limits editor
  const i = rowAt(state.lastScan, e.address); // the row of the table that holds the cell (AH-212)
  // a dismissed row stays quiet when clicked in the sheet (the list still opens it); a fixed one offers Undo
  const open = (SEV[state.lastRows[i]?.severity] && !state.decided[i]) || state.undos[i];
  if (i !== null && open && !(state.fix && state.fix.i === i)) act(() => openFix(i, false))();
}

// AH-157: while a row opens (Excel reads it, the engine may look for a typo) its fix area shows still bars, not an empty
// held box (taskpane.html .fix-sk). The newest opening takes them off when it ends, however it ends
let opening = 0;
// AH-170: focus goes to the card's title when it opens from the list or Next row (the button pressed was hidden, and
// focus fell to the page); never when a cell picked in the sheet opens it, which would take the keys from Excel
export async function openFix(i, selectInSheet, from = null, focus = !!from) {
  const me = ++opening;
  try {
    await openRow(i, selectInSheet, from, focus);
  } catch (e) { // AH-165: back to the list, where Find problems is: the card hides it, and the words say to click it
    if (me === opening && state.view === "fix-view") (state.fix = null, listRows());
    throw e;
  } finally {
    if (me === opening) $("fix-view").toggleAttribute("data-opening", false);
  }
}

async function openRow(i, selectInSheet, from, focus) { // from: the list's button pressed, if one was
  const t = place(state.lastScan, i), { columns, rows, startRow, startCol, sheet } = t;
  const r = state.lastRows[i], u = state.undos[i]; // u: its fix was accepted - the card offers Undo
  if (r && !SEV[r.severity] && !u && state.decided[i] === "fixed") return selectFixed(i); // fixed before: nothing to undo here
  if (!r || (!SEV[r.severity] && !u)) return;
  const f = (state.fix = { i, sheet, changes: [], calc: null, stop: null }); // stop (AH-205): the check the card can stop, once its fix is known
  const at = from?.getBoundingClientRect();
  await morph(from?.querySelector(".row-head"), () => {
    $("fix-title").textContent = `Row ${startRow + i + 2}: ${SEV[r.severity]?.toLowerCase() ?? "fixed"}`;
    $("fix-reason").replaceChildren(...dated(plainReason(r.reason) || (u ? "Checked again after your fix: it looks right." : "Flagged by the checker.")));
    $("fix-intent").value = "";
    $("fix-status").textContent = "";
    $("fix-status").classList.remove("tick");
    $("fix-care").textContent = "";
    show("fix-care", false);
    show("fix-label");
    $("fix-ask").textContent = "Ask AI";
    $("ai-fold").open = false; // AH-175: Ask AI is folded under the card's fix, opened below when there is none
    $("fix-changes").innerHTML = "";
    $("fix-explanation").textContent = "";
    $("fix-mute").textContent = ""; // its line held (data-off) until the card knows which column its fix changes
    only("fix-view");
    scrollTo(0, 0); // AH-165: the card opens at the top of the pane, where the scan controls stepped aside
    busy("Opening row…"); // in the bar at the pane's foot (AH-165): said over the list, it pushed the list down as it left
    // the card turns in like a page, here and on Next row; from a row of the list, hinged at that row's height
    const view = $("fix-view");
    view.toggleAttribute("data-opening", true);
    turnIn(view, at ? at.top + at.height / 2 - view.getBoundingClientRect().top : null);
  }, () => $("fix-title"));
  if (state.fix !== f) return;
  if (focus) $("fix-title").focus({ preventScroll: true });
  await Excel.run(async (ctx) => {
    const ws = ctx.workbook.worksheets.getItem(sheet);
    const range = ws.getRangeByIndexes(startRow + 1 + i, startCol, 1, columns.length).load("formulas");
    if (selectInSheet) (ws.activate(), range.select());
    await ctx.sync();
    f.calc = range.formulas[0]; // a cell holding a formula is never typed over
  });
  if (u) return showAccepted(f, u);
  let rec = recommendFix(columns, rows, i, t.limits || state.lastLimits, r.reason, startRow, startCol, r.likely, f.calc, r.maybe, r.formula, t.o, r.choices);
  rec = withPast(rec, columns, rows[i], r.kinds, f.calc, startRow + 2 + i, startCol); // AH-219: the user's own fix of this slip
  if (state.fix === f) rec = await suggestTypo(f, r, rec).catch(() => rec); // no typo found or engine busy: the advice stays
  const label = rec.choices ? `${rec.choices.length === 3 ? "Three" : "Two"} possible fixes` : !rec.changes.length ? "What to check" : rec.past ? "Your earlier fix: check it before you accept"
    : rec.typo ? "Possible typo: check it before you accept"
    : rec.guess ? "Best guess: check it before you accept" : "Suggested fix";
  if (state.fix !== f) return;
  // AH-228 P-02: the check named under Dismiss is the one about the column the fix changes, never only the row's first
  f.stop = stoppable(r.kinds, rec.changes.map((c) => columns[cellAt(c.cell)?.col - startCol]).filter(Boolean));
  $("fix-mute").textContent = f.stop ? `Never check ${stopSaid(f.stop)}` : "";
  const fixed = !!rec.changes.length || !!rec.choices; // AH-238: two answers to pick from are a fix on offer too
  $("fix-tries").children[1].hidden = fixed && !rec.guess; // AH-235: the engine already knows this value
  $("ai-fold").open = !fixed; // no fix to offer: the way to ask for one shows
  // AH-228 P-33: with no fix on the card, Ask AI is the way to one, said as such
  $("ai-fold").querySelector("summary").textContent = fixed ? "Want a different fix? Ask AI" : "Ask AI for a fix";
  $("fix-intent-label").textContent = fixed ? "For a different fix, describe it and AI will draft one." : "Describe the fix you want and AI will draft one.";
  await showFix(f, label, rec);
}

// A row fixed before this scan that looks right now, with no Undo kept for it (Forget, an edit or a sort since, a cell
// too long to keep, or a formula's old value, which only the pane that made the fix held): the list selects it.
async function selectFixed(i) {
  const { columns, startRow, startCol, sheet } = place(state.lastScan, i);
  await Excel.run(async (ctx) => {
    const ws = ctx.workbook.worksheets.getItem(sheet);
    ws.activate();
    ws.getRangeByIndexes(startRow + 1 + i, startCol, 1, columns.length).select();
    await ctx.sync();
  });
  notice(`Row ${startRow + i + 2} was fixed and looks right now. There is nothing to undo here: its old values are no longer kept.`);
}

// AH-205: a stopped check in plain words: "the usual range in Units" (a shared header said as the sheet says it);
// "duplicates" alone: a duplicate's stop is the sheet's (AH-228 P-02)
const stopSaid = (pair) => stopWords(pair, (col) => shownAs(col, state.lastScan?.names));

// Dismiss = leave this row as it is: its highlight goes, like a dismissed Grammarly underline. Then the next row.
// Kept in the workbook under the row's code, so the row stays dismissed after a reload or a re-scan.
// AH-149: the pane answers at once: the row is Dismissed and the next card turns in while Excel takes the highlight off
// (it waited for Excel first, a beat on every Dismiss). If keeping it or taking the highlight off fails, the row is put
// back as it was, its card with it, and the card says so
// AH-205: and the sheet learns at once: each value a check of one cell named is fine in its column from the next scan
// (features/learned.js), saved with the decision. stop: the check "Stop checking ..." stops, saved the same way.
// -> true when the row was dismissed
export async function dismissFix(stop = null) {
  const f = state.fix;
  if (!f) return false;
  const was = state.decided[f.i] || null, code = state.codes[f.i];
  const learnt = { values: nothing, kinds: nothing, columns: null, stop };
  const any = (g) => g.work.length || g.pc.length;
  state.decided[f.i] = "dismissed";
  const kept = (async () => {
    const columns = learnt.columns = place(state.lastScan, f.i).columns;
    learnt.values = teach(f.sheet, taught(state.lastRows[f.i]?.kinds, columns, state.lastScan.rows[f.i]), columns);
    if (stop) learnt.kinds = stopKind(f.sheet, [stop], columns);
    saveDecisions(f.sheet, [[code, "dismissed"]]);
    await fillRow(f.i, false);
  })();
  const [saved, moved] = await Promise.allSettled([kept, nextFix()]);
  if (saved.status === "rejected") return putBack(f, was, code, saved.reason, learnt).then(() => false);
  if (moved.status === "rejected") throw moved.reason;
  // AH-171, AH-228 P-19: the foot bar says what the Dismiss taught, how many rows are done, and offers Undo
  const t = place(state.lastScan, f.i), shown = (c) => shownAs(c, state.lastScan?.names);
  const said = any(learnt.values) ? `Dismissed. ${taughtSaid(state.lastRows[f.i]?.kinds, t.columns, state.lastScan.rows[f.i], shown, learnt.values.ok)}` : `Dismissed row ${t.startRow + f.i + 2}.`;
  f.undo = undoing(f, was, code, learnt);
  f.keptOnPc = learnt.values.ok && learnt.kinds.ok;
  if (!stop) notice(`${said} ${doneOf(state.order, state.decided)}${state.fix ? "" : " Click Find problems to check the whole sheet again."}`.trim(),
    shareOf(state.order, state.decided), f.undo);
  return true;
}

// AH-228 P-01, P-19: the foot bar's Undo of a Dismiss (and of a Never check): the row back on the list as it was, and what
// it taught taken out, the stopped check checked again
const undoing = (f, was, code, learnt) => act(async () => {
  await restore(f, was, code, learnt);
  if (learnt.kinds.work.length) sayStopped();
  if (state.view === "results") listRows();
  notice(`Row ${place(state.lastScan, f.i).startRow + f.i + 2} is back on your list${learnt.kinds.work.length ? `, and Arcas checks ${stopSaid(learnt.stop)} again` : ""}.`);
});

// AH-205: "Stop checking spelling in Glass": that check stops in that column on this sheet and in files with the same columns, the row is dismissed, and the
// foot bar says what was learned
export async function muteFix() {
  const f = state.fix, stop = f?.stop;
  if (!stop || !(await dismissFix(stop))) return;
  sayStopped(); // AH-228 P-01: listed under "Saved in this workbook", with Check again
  notice(`Arcas will not check ${stopSaid(stop)} again${f.keptOnPc ? ", here or in files with the same columns" : " on this sheet"}. ${doneOf(state.order, state.decided)}`.trim(), shareOf(state.order, state.decided), f.undo);
}

// A Dismiss taken back: its decision, what it taught and the check it stopped; the row's highlight back on
async function restore(f, was, code, learnt) {
  if (was) state.decided[f.i] = was;
  else delete state.decided[f.i];
  unteach(f.sheet, learnt.values, learnt.columns); // what this Dismiss taught goes with it
  unstopKind(f.sheet, learnt.kinds, learnt.columns);
  saveDecisions(f.sheet, [[code, was]]);
  await fillRow(f.i, true).catch(() => {}); // whatever came off goes back on
}

async function putBack(f, was, code, e, learnt) {
  await restore(f, was, code, learnt);
  await openFix(f.i, false);
  $("fix-status").textContent = `Row ${place(state.lastScan, f.i).startRow + f.i + 2} was not dismissed, so it is back on your list. ${plainError(e)}`;
}

// Back to the list: the card's title flies home to its row (AH-149), or the list fades in where that can't be
export async function backToList() {
  const i = state.fix?.i;
  state.fix = null;
  const row = () => [...$("flagged-list").children].find((li) => li.dataset.i === String(i))?.querySelector("button");
  await morph($("fix-title"), () => { listRows(); fadeIn($("results")); }, () => row()?.querySelector(".row-head"));
  (row() || $("list-title")).focus({ preventScroll: true }); // AH-170: back on the row it came from (or the list, row gone)
}

// The next row in the list (worst first) nobody accepted or dismissed yet - selected in the sheet, card open.
export async function nextFix() {
  const order = state.order, at = order.indexOf(state.fix?.i);
  const next = [...order.slice(at + 1), ...order.slice(0, at + 1)].find((i) => !state.decided[i]);
  if (next !== undefined) return openFix(next, true, null, true);
  state.fix = null;
  listRows();
  $("list-title").focus({ preventScroll: true });
  notice(`${doneOf(order, state.decided)} Click Find problems to check the whole sheet again.`.trim(), shareOf(order, state.decided));
}

// AH-228 P-08: "I fixed it" on a card with no fix to offer: the row read again from the sheet and checked again. Looking
// right, it is Fixed and the next row opens; still wrong, the card says why
export async function fixedIt() {
  const f = state.fix;
  if (!f || !(await recheckFix(f))) return;
  const row = place(state.lastScan, f.i).startRow + f.i + 2;
  await nextFix();
  if (state.fix) notice(`Row ${row} looks right now. ${doneOf(state.order, state.decided)}`.trim(), shareOf(state.order, state.decided));
}
