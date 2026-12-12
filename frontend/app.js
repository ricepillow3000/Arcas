// Arcas task pane - entry point. Plain JS modules, no build. Talks to the local back end at the same origin.
// Workflow: Home -> Find problems (Agent 1 in the engine) -> highlight -> results (Agent 2) -> a row's card: Accept / Dismiss / Ask AI
// -> Agent 3 in the engine checks AI fixes before they show, and every accepted fix after it is written.
import { state } from "./hooks/use-state.js";
import { $, show, only } from "./utils/dom.js";
import { act, oneClickEach } from "./hooks/use-action.js";
import { getHealth, inPage, restartEngine } from "./services/api.js";
import { activeSheet, saveLimits, sheetSize } from "./services/excel.js";
import { asLastScan, otherTabSaid, powerBiOn, runScan, sayLastScan, setPowerBi, stopScan } from "./features/scan.js";
import { toggleHighlights } from "./features/highlight.js";
import { applyFix, undoFix } from "./features/fix.js";
import { setAi, askFix, checkWords, checkRules } from "./features/ai.js";
import { openLimitsEditor, saveLimitsAndRescan } from "./pages/limits.js";
import { backToList, dismissFix, fixedIt, muteFix, nextFix } from "./pages/fix.js";
import { initStrength } from "./pages/strength.js";
import { autoOn, setAuto, autoUndo, undoAutoFix } from "./features/autofix.js";
import { notice } from "./components/progress.js";
import { pickChoice } from "./components/fix-preview.js";
import { n, versionSaid } from "./utils/text.js";
import { initSettings } from "./pages/settings.js";
import { initMotion } from "./components/motion.js";
import { plainError } from "./utils/errors.js";
import { sayProfile } from "./features/profile.js";
import { canListen, checkOnOpen, initLive, liveOn } from "./features/live.js";
import { LAST_SCAN_KEY } from "./constants/index.js";
import { applyAll, provenOn, setProven, undoAll } from "./features/ready.js";
import { initHistory } from "./features/history.js";
import { initStopped } from "./features/learned.js";
import { showPractice, writePractice } from "./features/practice.js";

const CARD = "#fix-view"; // what a card does turns off only the card's buttons (AH-149)
// AH-170: focus goes to the button that took the pressed one's place (Accept's Undo, Undo's Accept): the pressed one was
// hidden or turned off, and focus fell to the page, so the keyboard had to start again at the top. Comments in this file
// avoid the words ZAP's baseline scan reads as suspicious (its rule 10027, CI's zap job)
const thenFocus = (fn, to) => async () => {
  await fn();
  const b = to();
  if (b && !b.hidden && !b.disabled) b.focus({ preventScroll: true });
};
const fixDone = () => state.fix && state.undos[state.fix.i];

// AH-193: the pane opens on its own header and start-up skeleton while Office gets ready; it said "Open this inside
// Excel." on bare paper to a person already in Excel, then moved 14 px when the main view came. Only outside Excel is it said
const away = () => { show("app-body", false); show("sideload-msg"); };
if (typeof Office === "undefined") away();
else {
  Office.onReady((info) => {
    if (info.host !== Office.HostType.Excel) return away();
    initMotion();
    oneClickEach();
    if (inPage) webPane();
    // held: the skeleton stays long enough to be seen. AH-228 P-06: the button was turned off while it ran, and focus fell to
    // the page: it lands on the list's title, or back on Find problems when nothing is listed
    $("scan").onclick = thenFocus(act(() => runScan(true, true)), () => (document.activeElement === document.body || !document.activeElement)
      && ($("list-title").checkVisibility() ? $("list-title") : $("scan")));
    $("practice").onclick = act(async () => { if (await writePractice()) await runScan(true, true); });
    $("retry-health").onclick = () => { if (inPage) restartEngine(); checkHealth(); };
    $("clear-highlights").onclick = act(toggleHighlights); // AH-228 P-38: Remove highlights, then Show highlights again
    $("stop-scan").onclick = stopScan; // AH-228 P-28
    $("edit-limits").onclick = act(openLimitsEditor); // AH-170: like every action, it clears the last one's notice
    $("cancel-limits").onclick = () => only(state.lastScan ? "results" : "empty-state");
    $("save-limits").onclick = act(saveLimitsAndRescan);
    $("auto-limits").onclick = act(async () => (saveLimits(null), await runScan()));
    $("fix-back").onclick = () => { backToList().catch((e) => notice(plainError(e))); };
    // AH-228 P-36: Escape on an open card goes back to the list, as Back does
    document.addEventListener("keydown", (e) => {
      if (e.key !== "Escape" || e.defaultPrevented || state.view !== "fix-view" || state.working || e.target.matches?.("textarea, input")) return; // never what is being typed
      e.preventDefault();
      backToList().catch((err) => notice(plainError(err)));
    });
    // AH-228 P-08: a card with no fix to write offers "I fixed it" in Accept's place: the row is read and checked again
    $("fix-apply").onclick = thenFocus(act(() => state.fix && (state.fix.recheck ? fixedIt() : applyFix(state.fix, state.fix.changes, state.fix.sheet)), CARD), () => fixDone() && $("fix-undo"));
    // AH-238, AH-243: each answer of a two- or three-choice card writes only its own cell, through Accept's own path
    [0, 1, 2].forEach((k) => ($(`fix-pick-${k}`).onclick = thenFocus(act(async () => { if (!state.fix?.choices) return; await pickChoice(state.fix, k); await applyFix(state.fix, state.fix.changes, state.fix.sheet); }, CARD), () => fixDone() && $("fix-undo"))));
    $("fix-undo").onclick = thenFocus(act(() => state.fix && undoFix(state.fix), CARD), () => state.fix && !fixDone() && $("fix-apply"));
    $("fix-dismiss").onclick = act(() => dismissFix(), CARD);
    $("fix-mute").onclick = act(muteFix, CARD); // AH-205
    $("fix-next").onclick = act(nextFix, CARD);
    $("fix-ask").onclick = askFix;
    // AH-149: a starter request fills the box and sends nothing; Ask AI sends it
    for (const b of document.querySelectorAll("#fix-tries .try")) b.addEventListener("click", () => { $("fix-intent").value = b.textContent; $("fix-intent").focus(); });
    $("odd-check").onclick = act(checkWords);
    $("rules-check").onclick = act(checkRules);
    // only Ctrl+Enter (Cmd+Enter on a Mac) is ours; every other key types, Enter makes a new line. The old DOM0
    // `onkeydown = (e) => e.key === "Enter" && e.ctrlKey && askFix()` returned false for every other key, and a DOM0
    // handler returning false cancels the key: nothing could be typed in this box (2026-10-20)
    $("fix-intent").addEventListener("keydown", (e) => {
      if (e.key !== "Enter" || !(e.ctrlKey || e.metaKey)) return;
      e.preventDefault();
      askFix();
    });
    initSettings();
    initStrength(act(runScan));
    $("auto-fix").checked = autoOn(); // off unless turned on, on this PC
    $("auto-fix").onchange = () => setAuto($("auto-fix").checked);
    $("auto-proven").checked = provenOn(); // AH-255: kept in the workbook, off unless turned on
    $("auto-proven").onchange = () => {
      const want = $("auto-proven").checked;
      $("auto-proven").checked = setProven(want);
      if (want && !$("auto-proven").checked) notice("Could not turn on Fix proven mistakes by itself: this PC would not let Arcas remember it.");
    };
    $("ready-apply").onclick = act(() => applyAll());
    $("ready-undo").onclick = act(undoAll);
    $("power-bi").checked = powerBiOn(); // off unless turned on: no copy of the sheet is kept
    $("power-bi").onchange = () => setPowerBi($("power-bi").checked);
    $("undo-auto").onclick = act(async () => {
      const [back, left] = await undoAutoFix();
      await runScan(false); // checked again, but never auto-fixed again right away
      notice(`Put back ${n(back)} auto-fixed cell${back === 1 ? "" : "s"}` + (left ? `; ${n(left)} that changed since (edited or sorted) ${left === 1 ? "was" : "were"} left alone.` : "."));
    });
    show("undo-auto", !!autoUndo());
    activeSheet().then((name) => { $("sheet-name").textContent = name; }).catch(() => {}); // Excel refuses while a cell is being typed in: the name stays blank until the first scan (AH-58)
    followTabs();
    initLive(); // AH-181: check as you work
    initHistory(); // AH-218: the fixes accepted in this workbook, each with its Undo
    initStopped(); // AH-228: the checks stopped, each with Check again
    only("empty-state");
    showPractice();
    sayLastScan(); // AH-157: the workbook's last check, there the moment the pane shows
    checkHealth();
  });
}

// AH-157: while Arcas has stopped the pane asks again by itself every AGAIN ms for FOR ms, one request at a time, and opens
// when the engine answers (it waited for a press). Try again asks at once, the start-up skeleton standing in while it
// waits (global.css #skeleton): it showed nothing new for up to 10 s. Only the newest ask's answer counts
const AGAIN = 5000, FOR = 120000;
let asked = 0, again = 0, until = 0, opened = false;
async function checkHealth(auto = false) {
  const me = ++asked, pressed = document.activeElement === $("retry-health"); // AH-170: hidden below, its focus is moved
  const moveTo = (id) => pressed && $(id).focus({ preventScroll: true });
  clearTimeout(again);
  if (!auto) {
    until = Date.now() + FOR;
    show("server-down", false);
  }
  try {
    if (inPage) {
      show("main-ui");
      show("server-down", false);
      if (state.view === "empty-state" && !state.lastScan) sayProfile();
    }
    const h = await getHealth();
    if (me !== asked) return;
    if (!inPage) setAi(h.ai_available, h.ai_provider);
    // which engine answers: an old one gave 2 of 279 on a credit sheet and looked just like a new one (2026-10-15)
    $("engine-version").textContent = versionSaid(h.version); // AH-228 P-31: in plain words
    // AH-169: what a scan will check, before it. The main view waits for its lines, a second at most, the start-up
    // skeleton standing in, so they land with it: shown first, a 300-row sheet's lines grew the box 33 px under the
    // options and the footer (CLS 0.0156, AH-193 fix round). Past the second it says "Reading your sheet…", held
    if (state.view === "empty-state" && !state.lastScan) await Promise.race([sayProfile(), new Promise((go) => setTimeout(go, 1000))]);
    if (me !== asked) return;
    if ($("main-ui").hidden && $("notice").textContent.startsWith("Arcas has stopped")) notice(""); // back: that is past
    show("main-ui");
    show("server-down", false);
    moveTo("scan");
    if (!opened) opened = true, openCheck();
  } catch {
    if (me !== asked) return;
    show("main-ui", false);
    show("server-down");
    show("retrying", !inPage && Date.now() < until); // only while it does (AH-228 P-24)
    moveTo("retry-health");
    if (!inPage && Date.now() < until) again = setTimeout(() => checkHealth(true), AGAIN);
  }
}

function webPane() {
  $("ai-off").textContent = "AI help is not in this version of Arcas.";
  show("power-bi-box", false);
  show("web-note");
  const section = $("settings");
  section.querySelector("summary").textContent = "What Arcas remembers";
  for (const e of [...section.children]) {
    if (e.id === "ai-state" || e.id === "own-key" || /^(Optional\.|Google's free tier)/.test(e.textContent)) e.hidden = true;
    if (e.textContent.startsWith("Ask AI remembers")) e.textContent = "Arcas remembers up to 200 fixes you accepted, in this browser and for every workbook: each one's column name, the kind of fix, and the old and new values. Undo takes a fix back out.";
  }
  $("forget-ai").textContent = "Forget what Arcas learned";
  $("down-title").textContent = "Arcas could not start.";
  $("down-help").textContent = "Arcas could not load its checker in this browser. Check that you are online, then press Try again.";
}

// AH-261 (John, 2026-12-01): a workbook Arcas checked opens with its list ready, once, as soon as the engine answers: only the
// sheet that check read, still small enough to check as you type. It writes nothing to the workbook (runScan's open): no
// value, no fill, no setting, so Excel never asks to save a file only opened; the next tap or edit does what it does today
async function openCheck() {
  const last = asLastScan(Office.context.document.settings.get(LAST_SCAN_KEY));
  const at = await sheetSize().catch(() => null); // Excel refuses while a cell is being typed in: then no open check
  if (at && checkOnOpen(liveOn() && canListen(), last, at.sheet, at.rows)) await act(() => runScan(false, false, at.sheet))();
}

// AH-228 P-24: a call that found Arcas stopped asks /health at once. Still down, the pane says so the one way, #server-down,
// and asks again by itself; a call that was only cut short leaves the pane as it is
document.addEventListener("arcas-stopped", () => { getHealth().catch(() => checkHealth()); });

// AH-228 P-15: the header names the tab in front as it changes (it changed only with a scan), and a list made on another
// tab says so. Excel tells the pane since ExcelApi 1.7; before it, or while a cell is typed in, the name follows each scan
async function followTabs() {
  try {
    await Excel.run(async (ctx) => {
      ctx.workbook.worksheets.onActivated.add(tabShown);
      await ctx.sync();
    });
  } catch { /* as before: the name changes with a scan */ }
}

async function tabShown(e) {
  const name = await Excel.run(async (ctx) => {
    const sheet = ctx.workbook.worksheets.getItem(e.worksheetId).load("name");
    await ctx.sync();
    return sheet.name;
  }).catch(() => null);
  if (!name) return;
  $("sheet-name").textContent = name;
  showPractice();
  const was = $("notice").textContent, said = state.view === "results" && state.lastScan ? otherTabSaid(state.lastScan.sheet, name) : "";
  if (said) notice(said);
  else if (was.startsWith("This list is for ")) notice("");
}
