import { CAP, LAST_SCAN_KEY, POWER_BI_KEY, SEV, RANK } from "../constants/index.js";
import { state } from "../hooks/use-state.js";
import { $, only, show } from "../utils/dom.js";
import { n } from "../utils/text.js";
import { busy, counting, notice } from "../components/progress.js";
import { engineReady, engineUp, inPage, post, stopped } from "../services/api.js";
import { getLimits, readSheet, watchSelection } from "../services/excel.js";
import { shownAs } from "../utils/sheet.js";
import { formatRuns, invalidIn, local, sentOf } from "../utils/layout.js";
import { adopt, highlightWord, paint } from "./highlight.js";
import { renderResults } from "../pages/results.js";
import { onSelect } from "../pages/fix.js";
import { strength } from "../pages/strength.js";
import { autoFix, autoOn, autoUndo } from "./autofix.js";
import { applyAll, provenOn } from "./ready.js";
import { codes, decisionsFor, rowHash } from "./decisions.js";
import { KIND_WORDS, learnedFor } from "./learned.js";
import { rulesFor } from "./rules.js";
import { undosFor } from "./undo-store.js";
import { hideProfile } from "./profile.js";
import { bookNotes } from "./tabs.js";
import { showPractice } from "./practice.js";

// Keep each scan for Power BI (a plain-text copy of the sheet on this PC): off unless turned on, like auto-fix
export const powerBiOn = () => { try { return !inPage && localStorage.getItem(POWER_BI_KEY) === "1"; } catch { return false; } };
export const setPowerBi = (on) => { try { localStorage.setItem(POWER_BI_KEY, on ? "1" : "0"); } catch { /* private mode: stays off */ } };

// Agent 2 in the workflow: read the sheet, have the engine check it, deliver the results to the pane.
// ---- Find problems: read, check, list, highlight ----
// The scan skeleton (AH-94): a still copy of the results' shape in taskpane.html (#scan-skeleton) stands where they will
// land from the click until they render, shown by one attribute: no node is made per scan. A scan the Find problems
// button started keeps it at least HOLD ms, so a fast scan still reads as "checked" instead of a flicker; a slider
// re-check or the re-check after auto-fix never waits for it. An error, an empty sheet or the engine gone hide it.
const HOLD = 450;
const scanning = (on) => $("main-ui").toggleAttribute("data-scanning", on);

// AH-228 P-28: Stop, at the progress line's end while the sheet is read and checked, ends the scan there: the list or the
// empty state stays as it was, nothing written
let stopper = null;
export const stopScan = () => stopper?.abort();
const stopShown = (on) => { show("stop-scan", on); $("stop-scan").disabled = !on; };

// auto === false: the re-check right after auto-fix (never auto-fixes twice). open (AH-261): the sheet the open check reads;
// it fills the list and writes nothing to the workbook
export async function runScan(auto, held = false, open = null) {
  const t0 = Date.now();
  hideProfile(); // the scan says what it found: what it would check goes (AH-169)
  state.fix = null;
  // AH-170: Check words' lines named cells of the sheet checked before; a new check says them again only when asked
  $("odd-list").replaceChildren();
  $("rules-list").replaceChildren(); // AH-202: so are Check subject rules' lines
  if (state.view !== "results") only(state.lastScan ? "results" : "empty-state"); // no fix view left without its row
  scanning(true);
  $("main-ui").toggleAttribute("data-held", true); // the progress takes one held space till the action ends (use-action.js)
  $("main-ui").toggleAttribute("data-foot", false); // under the button again while this scan runs (AH-228 P-32)
  stopper = new AbortController();
  stopShown(true);
  try {
    await scan(auto, held, t0, stopper.signal, open);
  } finally {
    stopShown(false);
    stopper = null;
    scanning(false);
  }
}

async function scan(auto, held, t0, stop, open) {
  busy("Step 1 of 3: reading your sheet…", 0);
  const s = await readSheet((p) => busy(`Step 1 of 3: reading your sheet… ${Math.round(p * 100)}%`, p), Infinity, open);
  if (stop.aborted) throw stopped();
  if (!s) {
    only("empty-state");
    showPractice();
    return notice("Not enough data here. Put a row of column names on top, with at least one row of data below it.");
  }
  if (!engineUp()) { // AH-268: in a page the engine may still be loading; the seconds are counted, never promised
    busy("Getting Arcas ready in this browser…");
    counting();
    await engineReady(stop);
  }
  busy(`Step 2 of 3: checking ${n(s.rows.length)} rows…`);
  counting(); // the seconds it has taken: the only true measure while the engine checks (AH-149)
  // the scan before this one, to say what a new level changed (not after auto-fix's own re-check: the level is the same)
  const before = auto !== false && state.lastRows ? { level: state.lastStrength, rows: state.lastRows, hashes: state.hashes, sheet: state.lastScan?.sheet } : null;
  const { level, hashes, keys, decided, requests } = await scanRequest(s, !open && powerBiOn());
  const body = await scanAll(s, requests, stop);
  const notes = await bookNotes(s); // AH-180: read before the results land, so nothing moves when they do
  if (stop.aborted) throw stopped();
  stopShown(false); // what follows writes the results: no stopping halfway
  if (held) await new Promise((go) => setTimeout(go, Math.max(0, HOLD - (Date.now() - t0))));
  scanning(false); // the results take the skeleton's place
  // AH-228 P-32: in the same task the list is drawn, the progress's held space goes, and from here until the next scan
  // what the pane says (step 3, a Power BI or auto-fix word, a later action's) is said in the foot bar, as over a card
  // (AH-165), so the rows land higher and never move after (fix round 1: the space stayed, an empty band over the results)
  $("main-ui").removeAttribute("data-held");
  $("main-ui").toggleAttribute("data-foot", true);
  state.lastStrength = level; // Agent 3 judges fixes at the level this scan used
  state.lastScan = s;
  state.lastRows = body.rows;
  state.lastLimits = body.limits || {};
  state.undos = undosFor(s, keys); // an accepted fix found again keeps its Undo, after a reload too (AH-118)
  Object.assign(state, { hashes, codes: keys, decided });
  $("sheet-name").textContent = s.sheet;
  if (auto !== false) state.ready.note = ""; // AH-255: what the last scan's Apply all said is past
  renderResults(body.rows, s, body.fairness);
  // AH-228 P-32: how long it took, in the summary's own line ("Done in 1 second." stood in a box over the results)
  const secs = Math.max(1, Math.round((Date.now() - t0) / 1000));
  $("summary").append(" ", Object.assign(document.createElement("span"), { className: "summary-time", textContent: checkedIn(secs) })); // a quiet fact after the finding
  $("book-notes").replaceChildren(...notes.map((line) => Object.assign(document.createElement("p"), { className: "notice", textContent: line })));
  // AH-228 P-04 (John, 2026-11-25): a scan pressed for lands where its summary is: at 200% text the first row was at
  // 1,418 px, out of sight. Once, only for Find problems (held), never a quiet re-check or a redraw after a decision
  const top = $("summary").getBoundingClientRect();
  if (held && top.bottom > innerHeight) $("summary").scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth" });
  if (auto !== false) {
    const said = levelChange(before, { level, rows: body.rows, hashes, sheet: s.sheet });
    $("level-change").textContent = said;
    show("level-change", !!said);
  }
  if (open) { // AH-261: no record, no fill, no save; the fills already in the cells are this list's
    $("clear-highlights").textContent = highlightWord(!!adopt(body.rows, s));
    await watchSelection(s.sheet, onSelect);
    return notice("Checked when this file opened. Nothing in your workbook was changed.");
  }
  // AH-157: this check's numbers, never a value or a reason, for the empty state when the file opens again. Saved only by
  // the saves a scan makes anyway (its highlights' old fills just below, the opening setting): a save of its own made
  // Excel ask to save a workbook nothing had changed (AH-150)
  const count = (sev) => body.rows.filter((r) => r.severity === sev).length;
  Office.context.document.settings.set(LAST_SCAN_KEY, { sheet: String(s.sheet).slice(0, 31), at: Date.now(), level,
    rows: body.rows.length, high: count("High"), medium: count("Medium"), low: count("Low") });
  sayLastScan();
  await paint(body.rows, s, decided); // a decided row is not highlighted again
  await watchSelection(s.sheet, onSelect);
  notice(body.power_bi_saved === false
    ? "The files for Power BI could not be saved. If latest-scan.csv is open in another program, close it, then click Find problems again." : "");
  // a checked workbook reopens with this pane open (Office autoopen; manifest TaskpaneId). Set once: written on every
  // scan it made Excel ask to save a workbook nothing had changed, and opened the pane for everyone it went to (AH-150)
  const settings = Office.context.document.settings;
  if (!settings.get("Office.AutoShowTaskpaneWithDocument")) {
    settings.set("Office.AutoShowTaskpaneWithDocument", true);
    settings.saveAsync();
  }
  if (auto !== false && provenOn()) { // AH-255: the proven fixes written right after the scan, the bar saying so
    await applyAll(true);
  }
  if (auto !== false && autoOn()) { // step 3: exact slips fixed, then the sheet checked again so the list is current
    busy("Fixing exact mistakes…");
    const fixed = await autoFix();
    if (fixed) {
      await runScan(false);
      notice(`Fixed ${n(fixed)} capitals/spaces slip${fixed === 1 ? "" : "s"} by itself, then checked again. "Undo auto-fixes" puts ${fixed === 1 ? "it" : "them"} back.`);
    }
  }
  show("undo-auto", !!autoUndo());
}

// The /scan request for a sheet as read, the same for Find problems and for checking as you work (AH-181): the slider's
// level, the limits the user saved, the rows fixed or dismissed before, each cell's formula. power_bi: only Find problems
// keeps a copy for Power BI. AH-205: and what this sheet learned (values dismissed, checks stopped), so both use it.
// AH-212: one request per table on the sheet, its rows as the engine reads them (merged labels filled down, subtotal and
// notes rows blank: utils/layout.js), so the engine never compares two tables' columns. Power BI keeps one copy a scan:
// the biggest table's. AH-213: and the cells of each table Excel says break their drop-down list. AH-295: and each column's number formats as runs. AH-217: and the subject
// rules this sheet kept, to every table (the engine skips a rule naming a header the table does not have)
export async function scanRequest(s, powerBi) {
  const level = strength(), limits = await getLimits(); // getLimits re-reads the workbook's settings first
  // the rows fixed or dismissed before, in any session: found again by their codes, wherever a sort moved them
  const hashes = s.rows.map(rowHash), keys = codes(hashes), kept = decisionsFor(s.sheet), decided = {};
  keys.forEach((k, i) => kept[k] && (decided[i] = kept[k]));
  const parts = s.tables || [s], tabs = parts.map(local), saved = rulesFor(s.sheet);
  const big = tabs.reduce((b, t, k) => (t.rows.length > tabs[b].rows.length ? k : b), 0);
  const requests = tabs.map((t, k) => {
    const o = parts[k].o || 0, sent = sentOf(t), invalid = invalidIn(t, s.invalid);
    // start_row and sheet: where the table sits, so the Power BI copy's "Excel Row" is the row number shown here;
    // decisions: its Status (Open, Fixed, Dismissed)
    return { columns: t.columns, rows: sent.rows, limits, order_by: null, strength: level,
      power_bi: powerBi && k === big, start_row: t.startRow, sheet: String(s.sheet).slice(0, 31),
      decisions: t.rows.some((_, i) => decided[o + i]) ? t.rows.map((_, i) => decided[o + i] || null) : null,
      formulas: sent.calc?.some((r) => r.some(Boolean)) ? sent.calc : null, // AH-152: each cell's formula, only if any
      learned: learnedFor(t), off_list: invalid.length ? invalid : null, formats: formatRuns(t), borders: t.borders || null, rules: saved.length ? saved : null };
  });
  return { level, hashes, keys, decided, requests };
}

// AH-212: each table's /scan, one after another, as one answer: the rows in the sheet's order, each table's limits kept on
// it (a card judges a row by its own table's), the fairness report of the biggest table
export async function scanAll(s, requests, stop = null) {
  const bodies = [];
  for (const r of requests) bodies.push(await post("/scan", r, 300, stop));
  if (bodies.length === 1) return bodies[0];
  s.tables.forEach((t, k) => (t.limits = bodies[k].limits || {}));
  const big = requests.reduce((b, r, k) => (r.rows.length > requests[b].rows.length ? k : b), 0);
  return { rows: bodies.flatMap((b) => b.rows), limits: {}, fairness: bodies[big].fairness, power_bi_saved: bodies[big].power_bi_saved };
}

// Pure: the rows worth a look - surest first, then biggest - each with its data-row index ("Noted" = fine)
export const flaggedRows = (rows) => rows.map((r, i) => ({ ...r, i })).filter((r) => SEV[r.severity])
  .sort((a, b) => RANK[a.severity] - RANK[b.severity] || b.magnitude - a.magnitude);

// Pure: the list's rows: the flagged ones worst first, then rows decided before that are no longer flagged (a fixed
// row looks right now: it is listed as Fixed instead of vanishing), in sheet order
export const listOrder = (rows, decided = {}) => [...flaggedRows(rows).map((r) => r.i),
  ...Object.keys(decided).map(Number).filter((i) => rows[i] && !SEV[rows[i].severity]).sort((a, b) => a - b)];

// Pure: whatever the workbook holds -> the last check's numbers, or null. A crafted .xlsx can carry anything here: only a
// sheet's name and whole numbers
export function asLastScan(v) {
  const whole = (x) => Number.isInteger(x) && x >= 0;
  if (!v || typeof v !== "object" || typeof v.sheet !== "string" || !whole(v.at) || ![v.level, v.rows, v.high, v.medium, v.low].every(whole)) return null;
  return { sheet: v.sheet.slice(0, 31), at: v.at, level: v.level, rows: v.rows, high: v.high, medium: v.medium, low: v.low };
}

// Pure: the last check in words, as the summary says a scan ("Last check on Sales, 9 Nov: 12 of 300 rows looked wrong")
export function lastScanSaid(r, now = Date.now()) {
  if (!r) return "";
  const when = new Date(r.at), year = when.getFullYear() !== new Date(now).getFullYear();
  const day = when.toLocaleDateString("en-GB", { day: "numeric", month: "short", ...(year ? { year: "numeric" } : {}) });
  const sure = r.high + r.medium, of = `of ${n(r.rows)} row${r.rows === 1 ? "" : "s"}`, were = (k) => (k === 1 ? "was" : "were");
  const found = sure ? `${n(sure)} ${of} looked wrong${r.low ? ` and ${n(r.low)} more ${were(r.low)} worth a quick check` : ""}`
    : r.low ? `${n(r.low)} ${of} ${were(r.low)} worth a quick check` : `no problems found in ${n(r.rows)} row${r.rows === 1 ? "" : "s"}`;
  return `Last check on ${r.sheet}, ${day}: ${found}.`;
}

// The empty state says the workbook's last check, at once when the pane opens, until a scan's list takes its place (AH-261)
export function sayLastScan() {
  const said = lastScanSaid(asLastScan(Office.context.document.settings.get(LAST_SCAN_KEY)));
  $("last-scan").textContent = said;
  show("last-scan", !!said);
}

// Pure: what a new slider level changed, counted from the two scans' own rows (AH-15: John moved 5 to 10 and saw the
// same list, so he read the slider as just for show). Said only when the same sheet, unchanged, was checked at another
// level: an edit between the scans would be counted as the level's doing. The rows that look wrong (High, Medium) and
// those worth a check (Low) are counted apart: the slider mostly moves the second. When 50+ rows look wrong, the new
// rows worth a check sit past the list's first 50, under "+ N more": the line says so (4,000 sales lines: 69 rows look
// wrong at 5 and at 10, and the 48 rows 10 adds were all out of sight).
export function levelChange(before, after) {
  if (!before || !after || before.level === after.level || before.sheet !== after.sheet) return "";
  if (!Array.isArray(before.rows) || before.rows.length !== after.rows.length || before.hashes?.length !== after.hashes?.length
    || before.hashes.some((h, i) => h !== after.hashes[i])) return "";
  const sure = (r) => r.severity === "High" || r.severity === "Medium", low = (r) => r.severity === "Low";
  const ids = (rows, f) => new Set(rows.flatMap((r, i) => (f(r) ? [i] : [])));
  const [s0, s1, l0, l1] = [ids(before.rows, sure), ids(after.rows, sure), ids(before.rows, low), ids(after.rows, low)];
  const gone = (a, b) => [...a].filter((i) => !b.has(i)).length;
  const some = (k, word) => `${n(k)} ${word} row${k === 1 ? "" : "s"}`; // "3 more rows", "1 fewer row"
  const head = `Slider moved from ${before.level} to ${after.level}:`;
  if (!gone(s0, s1) && !gone(s1, s0) && !gone(l0, l1) && !gone(l1, l0))
    return `${head} the same rows as at ${before.level}. Nothing on this sheet falls between the two levels.`;
  const parts = [], d = l1.size - l0.size;
  if (d) parts.push(`${some(Math.abs(d), d > 0 ? "more" : "fewer")} worth a check${d > 0 && after.level > before.level ? " (values close to the edge of usual)" : ""}`);
  else if (gone(l0, l1)) parts.push(`${some(gone(l0, l1), "other")} worth a check`);
  const up = gone(s1, s0), down = gone(s0, s1), look = (k) => (k === 1 ? "looks" : "look");
  parts.push(!up && !down ? "the rows that look wrong are the same"
    : [up && `${some(up, "more")} ${look(up)} wrong`, down && `${some(down, "fewer")} ${look(down)} wrong`].filter(Boolean).join(", "));
  // the list puts every row that looks wrong before the ones worth a check: with CAP or more of those, a new row worth a
  // check is past the first CAP, out of sight
  const hidden = s1.size >= CAP && d > 0
    ? ` The list shows the ${CAP} surest rows first, so the new ones are in the "+ more" line at its end. Your sheet colours them all.` : "";
  return `${head} ${parts.join("; ")}.${hidden}`;
}

// Pure (AH-228 P-32): how long a scan took, said after the summary
export const checkedIn = (secs) => `Checked in ${n(secs)} second${secs === 1 ? "" : "s"}.`;

// Pure (AH-228 P-15): the list was made on another tab than the one in front ("" when it is the same)
export const otherTabSaid = (list, shown) => (list === shown ? "" : `This list is for ${list}. Find problems checks ${shown}.`);

// Pure: the summary sentence
// Pure (AH-242): a row the user dismissed said it looks right: the summary and the legend count it as clean (a Dismissed
// row stayed in "8 of 120 rows look wrong" after a reload and a re-scan)
export const undismissed = (rows, decided) => rows.map((r, i) => (decided[i] === "dismissed" ? { ...r, severity: null } : r));

// Pure (AH-242): two or more cells of a row past the same limit the same way, each with the same "the row adds up" clause,
// are one line naming every cell ("A -9 and B -9 are below their usual limit of 0, ..."), so the card says it once
const ADDS_UP = /^(.+?) (\S+) is (above|below) its usual limit of (\S+), (but the row adds up \(.+\): worth a check)$/;
export function joinTwins(lines) {
  const out = [], at = new Map();
  for (const line of lines) {
    const m = ADDS_UP.exec(line);
    if (!m) { out.push(line); continue; }
    const key = m.slice(3).join("|");
    if (at.has(key)) out[at.get(key)].cells.push(`${m[1]} ${m[2]}`);
    else (at.set(key, out.length), out.push({ cells: [`${m[1]} ${m[2]}`], line, m }));
  }
  return out.map((o) => (typeof o === "string" || o.cells.length < 2 ? o.line ?? o : `${o.cells.slice(0, -1).join(", ")} and ${o.cells.at(-1)} are ${o.m[3]} their usual limit of ${o.m[4]}, ${o.m[5]}`));
}

// Pure (AH-166): the legend's [severity, count] pairs, worst first, only when 2+ severities are listed: one alone repeated
// the summary ("5 of 300 rows look wrong." over "Probably wrong: 5")
export function legendOf(rows, decided = {}) {
  const counts = flaggedRows(undismissed(rows, decided)).reduce((c, r) => ((c[r.severity] = (c[r.severity] || 0) + 1), c), {});
  const kinds = Object.keys(SEV).filter((k) => counts[k]);
  return kinds.length > 1 ? kinds.map((k) => [k, counts[k]]) : [];
}

// Pure (AH-228 P-21): the kinds of check behind the list's rows, [kind, rows], most rows first, a row counted once a kind;
// [] when fewer than two kinds, or fewer than KIND_MIN rows listed: a short list needs no filter, and 7 buttons over 5 rows
// put the first row about 470 px lower (fix round 1). rows: the engine's, each with its [kind, column] pairs
export const KIND_MIN = 11;
export function kindsOf(order, rows) {
  if (order.length < KIND_MIN) return [];
  const count = new Map();
  for (const i of order) for (const k of new Set((rows[i]?.kinds || []).map(([k]) => k))) if (Object.hasOwn(KIND_WORDS, k)) count.set(k, (count.get(k) || 0) + 1);
  const out = [...count].sort((a, b) => b[1] - a[1]);
  return out.length > 1 ? out : [];
}
// Pure: a kind as its filter button says it ("Totals", "Usual range")
export const kindLabel = (k) => { const t = KIND_WORDS[k].replace(/^the /, ""); return t.charAt(0).toUpperCase() + t.slice(1); };
// Pure: the list's rows of one kind (null: all)
export const listed = (order, rows, kind) => (kind ? order.filter((i) => rows[i]?.kinds?.some(([k]) => k === kind)) : order);
// Pure (AH-228 P-20): how many rows the list draws: CAP, then MORE a press of "Show the next 20", never past SHOWN_MAX
// (AH-204: 6,134 rows drawn at once froze the pane)
export const MORE = 20, SHOWN_MAX = 250;
export const shownCount = (total, presses) => Math.min(total, CAP + MORE * presses, SHOWN_MAX);

// Pure (AH-171): the finish line said in the foot bar after each Accept, Dismiss or Undo: how many of the list's rows are
// fixed or dismissed (the rows "Rows to check (1 of 5 done)" counts; flaggedRows alone drops a fixed row once its re-check
// is clean). Silent while none is, and once all are: the summary says All clear then (AH-248)
export function doneOf(order, decided) {
  const done = order.filter((i) => decided[i]).length, of = order.length;
  if (!done) return "";
  return done < of ? `${n(done)} of ${n(of)} rows done.` : "";
}

// Pure (AH-248): the finish said with real counts only, "All clear: 9 fixed, 3 kept as they are." Empty until every row is done
export function allClear(order, decided) {
  const fixed = order.filter((i) => decided[i] === "fixed").length, kept = order.filter((i) => decided[i] === "dismissed").length;
  if (!order.length || fixed + kept < order.length) return "";
  return `All clear: ${[fixed && `${n(fixed)} fixed`, kept && `${n(kept)} kept as ${kept === 1 ? "it is" : "they are"}`].filter(Boolean).join(", ")}.`;
}

// Pure (AH-184): the same finish line drawn, as the share of those rows done (0 to 1)
export const shareOf = (order, decided) => (order.length ? order.filter((i) => decided[i]).length / order.length : 0);

export function summaryOf(rows, decided = {}) {
  rows = undismissed(rows, decided);
  const sure = rows.filter((r) => r.severity === "High" || r.severity === "Medium").length;
  const maybe = rows.filter((r) => r.severity === "Low").length;
  const more = maybe ? ` ${n(maybe)}${sure ? " more" : ""} ${maybe === 1 ? "is" : "are"} worth a quick check.` : "";
  const of = `${n(rows.length)} row${rows.length === 1 ? "" : "s"}`; // AH-170: "in 1 rows" was said of a one-row sheet
  if (!sure && !maybe) return `No problems found in ${of}.`;
  return (sure ? `${n(sure)} of ${of} ${rows.length === 1 ? "looks" : "look"} wrong.` : `Nothing clearly wrong in ${of}.`) + more;
}

// Pure: the fairness line under the summary (engine/fairness.py) - which columns are protected, and the biggest real
// gaps (a census sheet has 15: the line names 3, the full list sits under "All fairness checks"), then the engine's
// measured public context for those gaps, each sentence once (ai/bias_rules.json): a real gap is not a data error
export function fairnessNote(fair) {
  const cols = Object.keys(fair?.protected || {});
  if (!cols.length) return "";
  const gaps = fairnessTests(fair).filter((t) => t.verdict === "gap");
  const named = cols.length > 1 ? `${cols.slice(0, -1).join(", ")} or ${cols.at(-1)}` : cols[0];
  const kept = `To be fair to people, Arcas never uses ${named} to pick which rows look wrong.`;
  const more = gaps.length > 3 ? `, and ${gaps.length - 3} more under "All fairness checks"` : "";
  const context = [...new Set(gaps.slice(0, 3).map((t) => t.context).filter((c) => typeof c === "string" && c))];
  if (gaps.length) return `${kept} Groups that differ: ${gaps.slice(0, 3).map((t) => t.text).join("; ")}${more}.${context.map((c) => ` ${c}`).join("")}`;
  // no gap: name only the checks that ran ("Flags, blanks and outcomes are even" was said on a sheet that ran one
  // flag-rate check, AH-17), then the ones too few rows could prove, never "even" for them
  const tests = fair.tests || [], ran = ["flag", "missing", "outcome", "amount"].filter((m) => tests.some((t) => t.verdict === "even" && t.measure === m));
  const unclear = tests.filter((t) => t.verdict === "unclear").slice(0, 3).map((t) => t.text);
  const kinds = ran.map((m) => ({ flag: "flagged rows", missing: "blank cells", outcome: "yes/no answers", amount: "amounts" })[m]);
  const list = kinds.length > 1 ? `${kinds.slice(0, -1).join(", ")} and ${kinds.at(-1)}` : kinds[0] || "";
  const said = (list ? ` ${list[0].toUpperCase()}${list.slice(1)} come out about the same in each group.` : "") +
    (unclear.length ? ` Not enough rows to tell: ${unclear.join("; ")}.` : "");
  return `${kept}${said || " Nothing to compare: no group of 20 rows or more has flagged rows, blank cells or yes/no answers."}`;
}

// Pure: every fairness test, gaps first, the widest gap (in rate points) first
export function fairnessTests(fair) {
  // a rate's width in points; an amount's (AH-49: medians, in the column's own units) as a share of its largest median
  const width = (t) => { const r = Object.values(t.groups || {}).map((g) => g[1]); const w = r.length ? Math.max(...r) - Math.min(...r) : 0;
    return t.measure === "amount" ? (Math.max(...r) > 0 ? w / Math.max(...r) : 0) : w; };
  return [...(fair?.tests || [])].sort((a, b) => (b.verdict === "gap") - (a.verdict === "gap") || width(b) - width(a));
}

// Pure: the engine's reason in plain words, for the list and the fix view (names: tableFromGrid's, a repeated header).
// Each reason on its own line (AH-149: joined by " · " they read as one long sentence); sep "; " inside a sentence
export function plainReason(reason, names = state.lastScan?.names, sep = "\n", shift = 0) {
  return shownAs(joinTwins(String(reason || "")
    .replace(/Duplicate of row (\d+)/g, (_, r) => `Duplicate of row ${+r + shift}`)
    .replace(/^Flagged by \d+ of \d+: /, "")
    .replace(/(\S[^;]*?) weird limit is ([^;\s]+); this is ([^;\s]+)/g, (_, c, lim, v) => `${c} is ${v}, ${+v < +lim ? "below" : "above"} its usual limit of ${lim}`)
    .replace(/Unusual combination of values, mainly (.+?)(?=;|$)/g, "Unusual mix of values, mostly in $1")
    .replace(/ is unusual relative to its local trend near/g, " breaks its usual pattern near")
    .replace(/ 00:00:00/g, "")
    .split("; ").filter((line, _, all) => { // AH-228 P-11: one jump said once, in its plainer words
      const m = / breaks its usual pattern near (.+)$/.exec(line);
      return !m || !all.includes(`${line.slice(0, m.index)} jumped sharply near ${m[1]}`);
    })).join(sep), names);
}
