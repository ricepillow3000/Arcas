// Browser test of the pane served from a plain static host with NO engine on the PC (AH-268): run via e2e/all.sh (MODES=web).
// frontend/ is served as GitHub Pages will serve it (no headers of ours: the page's own <meta> policy is all there is), the
// built web engine (tools/web_engine.py) sits beside the worker, and nothing listens on 5055. The pane must open at once,
// scan, fix, undo, apply all, answer a question, check as you work, keep its decisions over a reload and stop a scan, all
// on its own engine, and must send nothing anywhere while it does.
import { createRequire } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";

const DIR = fileURLToPath(new URL(".", import.meta.url)), ROOT = path.join(DIR, ".."), FRONT = path.join(ROOT, "frontend");
const DIST = path.join(ROOT, "dist", "web-engine"), PY = process.env.PY || "python";
const pw = await import(process.env.PLAYWRIGHT || "playwright")
  .catch(() => import(pathToFileURL(createRequire(import.meta.url).resolve("playwright", { paths: [process.env.NODE_PATH || ""] })).href));
const { chromium } = pw.chromium ? pw : pw.default;
const T0 = Date.now();
const ok = (c, m) => { if (!c) { console.error("FAIL:", m); process.exitCode = 1; } else console.log("ok -", m, `(${Math.round((Date.now() - T0) / 1000)} s)`); };
const LONG = { timeout: 110000 }; // the first load of the engine is the slow part: 30 s of it is a slow box

const LIVE = process.env.LIVE; // the published pane instead (pages.yml, after each deploy): no build and no host of ours
const built = LIVE ? { status: 0 } : spawnSync(PY, ["tools/web_engine.py", "--out", DIST], { cwd: ROOT, encoding: "utf8" });
if (built.status !== 0) { console.error("FAIL: the web engine did not build:", (built.stderr || built.stdout).trim().split("\n").slice(-3).join(" | ")); process.exit(1); }

// the host: files of frontend/, the engine's folder where the worker looks for it, a day-less cache like Pages gives
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".json": "application/json", ".svg": "image/svg+xml",
  ".png": "image/png", ".woff2": "font/woff2", ".wasm": "application/wasm", ".zip": "application/zip", ".whl": "application/zip" };
const host = http.createServer((req, res) => {
  const u = decodeURIComponent(req.url.split("?")[0]);
  const own = u.startsWith("/engine/web-engine/") ? path.resolve(DIST, "." + u.slice("/engine/web-engine".length)) : path.resolve(FRONT, "." + u);
  const root = u.startsWith("/engine/web-engine/") ? DIST : FRONT;
  if (!own.startsWith(root + path.sep) || !fs.existsSync(own) || fs.statSync(own).isDirectory()) { res.writeHead(404); return res.end("no"); }
  res.writeHead(200, { "Content-Type": TYPES[path.extname(own)] || "application/octet-stream", "Cache-Control": "max-age=600" });
  fs.createReadStream(own).pipe(res);
});
if (!LIVE) await new Promise((go) => host.listen(0, "127.0.0.1", go));
const ORIGIN = LIVE || `http://127.0.0.1:${host.address().port}`;

// nothing is the PC's engine: its port refuses
const pcEngine = await fetch("https://127.0.0.1:5055/health", { signal: AbortSignal.timeout(3000) }).then(() => true, () => false);
ok(!pcEngine, "mode web: nothing answers on the PC's engine port 5055");

const browser = await chromium.launch({ args: ["--enable-unsafe-swiftshader"] }).catch(() => chromium.launch({ channel: "msedge", args: ["--enable-unsafe-swiftshader"] }));
const context = await browser.newContext({ viewport: { width: 360, height: 900 } });
const seen = []; // every request of every page and worker: [method, url]
context.on("request", (r) => seen.push([r.method(), r.url()]));
const errors = [], unhandled = [];
await context.exposeFunction("__unhandled", (kind, what) => unhandled.push(`${kind}: ${what}`));
await context.addInitScript(() => {
  addEventListener("unhandledrejection", (e) => __unhandled("unhandledrejection", String(e.reason?.stack || e.reason)));
  addEventListener("error", (e) => __unhandled("error", String(e.error?.stack || e.message)));
  addEventListener("securitypolicyviolation", (e) => __unhandled("csp", `${e.violatedDirective} ${e.blockedURI}`));
  // each engine the page starts, the requests it is sent and what it answers (the PC's Flask answers the same ones later)
  window.__w = { made: 0, ready: 0, log: [], last: null };
  try { localStorage.setItem("anomalyHunterPowerBi", "1"); } catch { /* none */ } // a copy for Power BI was asked for once, on some PC
  const Real = window.Worker;
  window.Worker = class extends Real {
    constructor(url, options) {
      super(url, options);
      const gen = ++__w.made, mine = new Map();
      __w.last = this;
      this.addEventListener("message", ({ data }) => {
        if ("ready" in data) __w.ready++;
        else if (mine.has(data.id)) Object.assign(mine.get(data.id), { status: data.status, answer: data.body });
      });
      this.mine = mine;
      this.gen = gen;
    }
    postMessage(m, ...rest) {
      const e = { gen: this.gen, method: m.method, path: m.path, body: m.body };
      this.mine.set(m.id, e);
      __w.log.push(e);
      return super.postMessage(m, ...rest);
    }
  };
  // the chime of Check as you work is counted, never played
  const node = () => ({ connect: (x) => x, frequency: {}, gain: { setValueAtTime() {}, exponentialRampToValueAtTime() {} }, start() {}, stop() {} });
  window.AudioContext = class { state = "running"; currentTime = 0; destination = node(); createOscillator() { return node(); } createGain() { return node(); } resume() { return Promise.resolve(); } };
});
const fake = fs.readFileSync(DIR + "fake-office.js", "utf8");
let book = ""; // what the fake workbook holds at the start, set per page
await context.route("https://appsforoffice.microsoft.com/**", (r) => r.fulfill({ contentType: "text/javascript", body: fake + book }));
await context.route("https://127.0.0.1:5055/**", (r) => r.abort());

// the sales sheet of mode flow: 300 orders and planted slips (Units -5 row 11, 7777 row 22, a double entry row 51, "east " row 81, a blank row 121)
const rows = [["OrderDate", "Region", "Units", "UnitCost", "Total"]];
for (let i = 0; i < 300; i++) { const u = 40 + ((i * 7) % 23), c = 1.99 + (i % 4); rows.push([46028 + i, ["East", "West", "Central"][i % 3], u, c, +(u * c).toFixed(2)]); }
rows[10][2] = -5; rows[21][2] = 7777; rows[50] = [...rows[49]]; rows[80][1] = "east "; rows[120][2] = "";
const loader = (name, grid) => `;if (!sessionStorage.getItem("__fakeWorkbook")) __load(${JSON.stringify(name)}, ${JSON.stringify(grid)}, [0]);`;
book = loader("Sales", rows) + `;__validate("Sales", "B2:B301", ["East", "West", "Central"]);`;
if (process.argv[2] === "web2") book += loader("Empty", [["Notes"]]); // the pane opens on a tab with no table: its first look at the sheet asks nothing

const page = await context.newPage();
page.on("pageerror", (e) => errors.push(e.stack));
page.on("console", (m) => m.type() === "error" && errors.push(m.location().url ? `${m.text()} (${m.location().url})` : m.text()));
const cell = (s, a) => page.evaluate(([s, a]) => __cell(s, a), [s, a]);
// a wait that runs out says where the pane and its engines stood, so a red run names its cause
const idle = () => page.waitForFunction(() => !document.getElementById("scan").disabled && !__state.working, null, LONG).catch(async (e) => {
  throw new Error(e.message + " - " + JSON.stringify(await page.evaluate(() => ({ busy: document.getElementById("busy-text").textContent, notice: document.getElementById("notice").textContent, w: { made: __w.made, ready: __w.ready }, log: __w.log.slice(-4).map((l) => [l.gen, l.path, l.status]) }))));
});
const find = async () => { await page.click("#scan"); await idle(); await page.waitForSelector("#results", { state: "visible" }); };
const shownRows = () => page.$$eval("#flagged-list li > button", (bs) => bs.map((b) => [+(/^Row (\d+)/.exec(b.innerText) || [])[1], b.querySelector(".sev")?.textContent]));
const openRow = async (r) => { await page.click(`#flagged-list button:has-text("Row ${r} ")`); await idle(); await page.waitForFunction(() => document.getElementById("fix-changes").children.length || document.getElementById("fix-explanation").textContent); };
const back = async () => { await page.click("#fix-back"); await page.waitForSelector("#results", { state: "visible" }); };
const waitFix = (id) => page.waitForFunction((id) => !__state.working && document.getElementById(id).checkVisibility(), id, LONG);
const text = (sel) => page.textContent(sel);
const SEV = { High: "Very likely wrong", Medium: "Probably wrong", Low: "Worth a check" };
const lastScan = () => page.evaluate(() => { const l = __w.log.filter((e) => e.path === "/scan" && e.status === 200); return l.length ? JSON.parse(l.at(-1).answer) : null; });
const EXE = /Arcas\.exe|double-click|Downloads folder/;

const mode = process.argv[2] || "web"; // web: one engine, then Stop and a second; web2: a reload, Apply all, a question and a load that fails (each at most two engines, AH-260: no mode over its limit)
if (mode !== "web" && mode !== "web2") { console.error("FAIL: mode web or web2"); process.exit(1); }

if (mode === "web") {
// ---- B: the pane is up at once; the engine loads behind it ----
await page.goto(ORIGIN + "/taskpane.html");
await page.waitForSelector("#main-ui", { state: "visible" });
const early = await page.evaluate(() => ({ made: __w.made, ready: __w.ready, down: !document.getElementById("server-down").hidden }));
ok(early.made === 1 && early.ready === 0 && !early.down, "AH-268: the pane opens on its main view while its engine is still loading - " + JSON.stringify(early));
ok(!EXE.test(await page.evaluate(() => document.body.innerText)), "AH-268: the web pane never tells anyone to find or open Arcas.exe");

// a scan pressed before the engine is up waits for it and says so, with the seconds counted
await page.click("#scan");
await page.waitForFunction(() => document.getElementById("busy-text").textContent.startsWith("Getting Arcas ready in this browser"), null, LONG);
const waitWords = await page.evaluate(() => ({ text: document.getElementById("busy-text").textContent, ready: __w.ready, stop: !document.getElementById("stop-scan").hidden }));
ok(waitWords.ready === 0 && waitWords.stop, "AH-268: a scan pressed before the engine is up says it is getting ready, and Stop is there - " + JSON.stringify(waitWords));
await page.waitForFunction(() => /^ \d+ s$/.test(document.getElementById("busy-secs").textContent), null, LONG);
await idle(); await page.waitForSelector("#results", { state: "visible" });
const first = await shownRows(), reply = await lastScan(), want = new Map(reply.rows.flatMap((r, i) => (SEV[r.severity] ? [[i + 2, SEV[r.severity]]] : [])));
ok([11, 22, 51, 81, 121].every((r) => want.has(r)) && first.length === want.size && first.every(([r, s]) => want.get(r) === s),
  "AH-268: the list is exactly what its engine flagged, the five planted slips among it - " + JSON.stringify(first));

const offList = await page.evaluate(() => __w.log.filter((e) => e.path === "/scan" && e.body.startsWith("{")).map((e) => JSON.parse(e.body).off_list));
ok(offList.some((l) => l && l.length), "AH-282: Find problems sends the cell Excel says is outside its drop-down list (the way Excel gives it: range.dataValidation) - " + JSON.stringify(offList));

// ---- E: AI help and Power BI are not offered here, said in plain words, nothing dead to click ----
const gone = (ids) => page.evaluate((ids) => ids.filter((id) => document.getElementById(id).checkVisibility()), ids);
const offered = await gone(["ai-checks", "odd-box", "odd-check", "rules-box", "rules-check", "own-key", "ai-state", "ai-key", "save-key", "remove-key", "power-bi-box", "power-bi", "ai-fold", "fix-ask"]);
ok(offered.length === 0 && (await text("#web-note")) === "AI help and Power BI are only in the Windows app.", "AH-268: no AI or Power BI control is on offer, and the options say so - " + JSON.stringify(offered));
// ---- F2: the page's own policy is there and holds: an inline script is refused and told ----
await page.evaluate(() => { const s = document.createElement("script"); s.textContent = "window.__inline = 1"; document.head.append(s); });
ok(!(await page.evaluate(() => window.__inline)) && unhandled.some((u) => /^csp: script-src/.test(u)), "AH-268: the page's policy refuses an inline script - " + JSON.stringify(unhandled));
unhandled.length = 0;
errors.splice(0, Infinity, ...errors.filter((e) => !/inline script.*Content Security Policy/.test(e)));

// ---- D: accept and undo, dismiss, check as you work ----
await openRow(11);
const cardOffered = await gone(["ai-fold", "fix-ask", "fix-intent"]);
ok(cardOffered.length === 0 && (await text("#ai-off")) === "AI help is not in this version of Arcas." && (await page.isVisible("#ai-off")), "AH-268: on a card the Ask AI box is gone and one line says why - " + JSON.stringify(cardOffered));
await page.click("#fix-apply"); await waitFix("fix-undo");
ok((await cell("Sales", "C11")).v !== -5, "AH-268: Accept writes the fix");
await page.click("#fix-undo"); await waitFix("fix-apply");
ok((await cell("Sales", "C11")).v === -5, "AH-268: Undo puts the old value back");
await back();
await page.evaluate(() => __edit("Sales", "C30", 77777));
await page.waitForFunction(() => document.getElementById("live-note").checkVisibility() && document.getElementById("live-note").textContent.includes("You changed C30 on Sales."), null, LONG);
ok(true, "AH-268: Check as you work answers a wild value typed in the sheet");
await page.click("#live-close");
await page.evaluate(() => __edit("Sales", "C30", 40));

// ---- C: Stop ends the scan at once and the next one answers on a fresh engine ----
const sent = await page.evaluate(() => __w.log.length);
await page.click("#scan");
await page.waitForFunction((n) => __w.log.length > n && __w.log.at(-1).path === "/scan" && __w.log.at(-1).status === undefined, sent, LONG);
// a second ask waits behind the scan in the same engine; when the scan is stopped it is asked again on the new one
await page.evaluate(async () => {
  const { post } = await import("./services/api.js");
  window.__later = post("/profile", { columns: ["A", "B"], rows: [[1, 2], [3, 4]] }, 100).then((r) => (Array.isArray(r.lines) ? "answered" : "no lines"), (e) => e.message);
});
await page.click("#stop-scan");
await page.waitForFunction(() => document.getElementById("notice").textContent === "Stopped. Nothing was changed.", null, LONG);
await idle();
const later = await page.evaluate(() => Promise.race([window.__later, new Promise((go) => setTimeout(() => go("no answer in 100 s"), 100000))]));
const profiles = await page.evaluate(() => __w.log.filter((e) => e.path === "/profile" && e.status === 200).at(-1)?.gen);
ok(later === "answered" && profiles === 2, "AH-268: a request waiting behind the stopped scan is asked again on the new engine and answered - " + JSON.stringify([later, profiles]));
const stopped = await page.evaluate(() => ({ made: __w.made, left: __w.log.filter((e) => e.gen === 1 && e.path === "/scan" && e.status === undefined).length }));
ok(stopped.made === 2 && stopped.left >= 1, "AH-268: Stop gives the engine up (a scan inside it cannot be interrupted), so nothing queues behind it - " + JSON.stringify(stopped));
await find();
const after = await page.evaluate(() => __w.log.filter((e) => e.path === "/scan" && e.status === 200).at(-1).gen);
ok(after === 2, "AH-268: the next scan is answered by the new engine - gen " + after);
// a Stop that landed before the call is made never reaches the engine, even with the engine up
const never = await page.evaluate(async () => {
  const { post } = await import("./services/api.js");
  const ctl = new AbortController(), before = __w.log.length, made = __w.made;
  ctl.abort();
  const e = await post("/scan", { columns: ["A"], rows: [[1]] }, 30, ctl.signal).then(() => null, (err) => err);
  return { stopped: e?.stopped === true, sent: __w.log.length - before, restarted: __w.made - made };
});
ok(never.stopped && never.sent === 0 && never.restarted === 0, "AH-268: a call made after Stop was pressed is never sent to the engine, and the engine it never used is kept - " + JSON.stringify(never));
// a call that was answered leaves nothing behind that a later Stop could act on
const spare = await page.evaluate(async () => {
  const { post } = await import("./services/api.js");
  const ctl = new AbortController();
  await post("/profile", { columns: ["A", "B"], rows: [[1, 2], [3, 4]] }, 30, ctl.signal);
  const made = __w.made;
  ctl.abort();
  return { restarted: __w.made - made };
});
ok(spare.restarted === 0, "AH-268: Stop pressed after a call was answered gives nothing up - " + JSON.stringify(spare));
// the engine answers one call at a time, and a call's time runs from when it is sent: one waiting behind a long scan that runs
// out of time gives up only its own wait, never the engine running the scan
const waited = await page.evaluate(async () => {
  const { post } = await import("./services/api.js");
  const big = { columns: ["A", "B"], rows: Array.from({ length: 20000 }, (_, i) => [i, i * 2]) }, made = __w.made;
  const scan = post("/scan", big, 120).then(() => "answered", (e) => e.message);
  const ask = post("/profile", { columns: ["A", "B"], rows: [[1, 2]] }, 0.2).then(() => "answered", (e) => e.message);
  return { ask: await ask, scan: await scan, restarted: __w.made - made };
});
ok(waited.scan === "answered" && waited.restarted === 0 && /took over 0\.2 seconds/.test(waited.ask), "AH-268: a short ask that waits behind a long scan runs out alone and the scan is answered by the same engine - " + JSON.stringify(waited));
// and the call the engine is running, out of time, does give it up: the next call is answered by a new one
const head = await page.evaluate(async () => {
  const { post } = await import("./services/api.js");
  const big = { columns: ["A", "B"], rows: Array.from({ length: 20000 }, (_, i) => [i, i * 2]) }, made = __w.made;
  const msg = await post("/scan", big, 0.2).then(() => "answered", (e) => e.message);
  const next = await post("/profile", { columns: ["A", "B"], rows: [[1, 2]] }, 100).then((r) => (Array.isArray(r.lines) ? "answered" : "no lines"), (e) => e.message);
  return { msg, next, restarted: __w.made - made };
});
ok(/took over 0\.2 seconds/.test(head.msg) && head.next === "answered" && head.restarted === 1, "AH-268: a scan that runs out of time gives its engine up and the next call is answered by a new one - " + JSON.stringify(head));

// ---- F3: the engine's own refusals, word for word, through the pane's seam and straight to the worker ----
const refused = await page.evaluate(async () => {
  const { post } = await import("./services/api.js");
  const said = async (body) => post("/scan", body).then(() => null, (e) => [e.status, e.message]);
  const cells = await said({ columns: Array.from({ length: 1000 }, (_, i) => "c" + i), rows: Array.from({ length: 2001 }, () => Array(1000).fill(0)) });
  const fields = await said({ columns: "abc", rows: 5, strength: "high" });
  const w = __w.last, got = new Promise((go) => w.addEventListener("message", ({ data }) => data.id === 9e9 && go(data)));
  w.postMessage({ id: 9e9, method: "POST", path: "/scan", body: "this is { not json", headers: {} }); // the pane only ever sends JSON: only the worker can be sent this
  const json = await got;
  return { cells, fields, json: [json.status, JSON.parse(json.body).error] };
});
ok(refused.cells?.[0] === 400 && /^That's too many cells for one scan\./.test(refused.cells[1]), "AH-268: too many cells is refused with the engine's words - " + JSON.stringify(refused.cells));
ok(refused.fields?.[0] === 400 && /must be a non-empty list|must be a list/.test(refused.fields[1]), "AH-268: wrong field types are refused with the engine's words - " + JSON.stringify(refused.fields));
ok(refused.json[0] === 400 && typeof refused.json[1] === "string", "AH-268: a body that is not JSON is refused by the engine - " + JSON.stringify(refused.json));

// ---- the PC's engine answers every one of those requests alike ----
const scanBodies = await page.evaluate(() => __w.log.filter((e) => e.path === "/scan" && e.body.length < 1e6 && e.body.startsWith("{")).map((e) => JSON.parse(e.body).power_bi));
ok(scanBodies.some((v) => v === false) && scanBodies.every((v) => v !== true), "AH-268: no scan asks for a Power BI copy, even from a browser that once said yes - " + JSON.stringify(scanBodies));
const asked = await page.evaluate(() => [...new Set(__w.log.map((e) => e.path))].sort());
ok(asked.every((p) => ["/check", "/health", "/profile", "/scan"].includes(p)), "AH-268: the pane asked its engine only for checks, never for a key, an AI answer or a file - " + JSON.stringify(asked));
// the page's engine answers only the pane's four routes: the rest (AI, the key, saved rules, files) get the engine's own 404, as a route that is not there
const noRoute = await page.evaluate(async () => {
  const { post } = await import("./services/api.js");
  const said = (path) => post(path, {}).then(() => null, (e) => [e.status, e.message]);
  return { none: await said("/no-such-route"), routes: await Promise.all(["/key", "/fix", "/odd-text", "/rules", "/scan/", "/SCAN"].map(said)) };
});
ok(noRoute.none?.[0] === 404 && noRoute.routes.every((r) => JSON.stringify(r) === JSON.stringify(noRoute.none)), "AH-268: a route the pane never calls (the key, an AI answer, saved rules) gets the engine's own 404 through the seam - " + JSON.stringify(noRoute));
const log = await page.evaluate(() => __w.log.filter((e) => e.body.length < 20_000_000 && ["/scan", "/profile", "/check"].includes(e.path)));
const file = path.join(os.tmpdir(), `web-answers-${process.pid}.json`);
fs.writeFileSync(file, JSON.stringify(log));
const replay = spawnSync(PY, ["-I", path.join(DIR, "replay.py"), file], { cwd: ROOT, encoding: "utf8", env: { ...process.env, PYTHONPATH: path.join(ROOT, "backend") }, maxBuffer: 1 << 28 });
fs.rmSync(file, { force: true });
ok(replay.status === 0 && +replay.stdout >= 8, "AH-268: the PC's engine says the same, word for word, to all " + (replay.stdout || replay.stderr).trim().slice(0, 300));

// ---- F4: what the page stored, read before its tab is closed (one engine in memory at a time) ----
const stored = await page.evaluate(async () => ({ keys: Object.keys(localStorage), cookie: document.cookie, idb: (await indexedDB.databases()).map((d) => d.name), caches: await caches.keys() }));
const known = await page.evaluate(async () => { const K = await import("./constants/index.js"); return [K.AUTO_KEY, K.POWER_BI_KEY, K.MEMORY_KEY, K.LIVE_KEY, K.SOUND_KEY]; });
ok(stored.keys.every((k) => known.includes(k)) && stored.cookie === "" && stored.idb.length === 0 && stored.caches.length === 0, "AH-268: nothing new is stored: no cookie, no database, no cache, only the pane's own keys - " + JSON.stringify(stored));
}

if (mode === "web2") {
// ---- the pane opens, scans, and a row is dismissed ----
await page.goto(ORIGIN + "/taskpane.html");
await page.waitForSelector("#main-ui", { state: "visible" });
await page.evaluate(() => __activate("Sales"));
// Stop while the engine is still loading ends the scan and leaves the engine loading
await page.click("#scan");
await page.waitForFunction(() => document.getElementById("busy-text").textContent.startsWith("Getting Arcas ready in this browser"), null, LONG);
await page.click("#stop-scan");
await page.waitForFunction(() => document.getElementById("notice").textContent === "Stopped. Nothing was changed.", null, LONG);
await idle();
const early = await page.evaluate(() => ({ made: __w.made, sent: __w.log.length }));
ok(early.made === 1 && early.sent === 0, "AH-268: Stop before the engine is up ends the scan and does not restart the engine - " + JSON.stringify(early));
await find();
const first = await page.evaluate(() => __w.log.filter((e) => e.path === "/scan" && e.status === 200).at(-1).gen);
ok(first === 1, "AH-268: the next scan is answered by the engine that was loading - gen " + first);
// the engine answers the health ask while that scan runs: nothing about "Before you scan" is asked of it behind the scan
const behind = await page.evaluate(() => { const at = __w.log.findIndex((e) => e.path === "/scan"); return __w.log.slice(at).filter((e) => e.path === "/profile").length; });
ok(behind === 0, "AH-268: no /profile is asked of the engine behind a running scan - " + behind);
await openRow(81);
await page.click("#fix-dismiss"); await idle();
if (await page.isVisible("#fix-view")) await back(); // Dismiss moves on to the next row's card
// ---- D: a reload keeps what the person decided ----
await page.reload();
await page.waitForSelector("#main-ui", { state: "visible" });
await page.waitForFunction(() => document.getElementById("notice").textContent === "Checked when this file opened. Nothing in your workbook was changed.", null, LONG);
const opened = await page.evaluate(() => ({ made: __w.made, ready: __w.ready, paths: __w.log.map((e) => e.path), wrote: __log.filter((l) => l[0] === "write").length, rows: [...document.querySelectorAll("#flagged-list li > button")].length }));
ok(opened.made === 1 && opened.ready === 1 && opened.paths.filter((p) => p === "/scan").length === 1 && opened.paths.indexOf("/health") < opened.paths.indexOf("/scan") && opened.wrote === 0 && opened.rows > 0,
  "AH-261: a reopened checked workbook gets exactly one scan, after the page's engine answered, with its list ready and no cell written - " + JSON.stringify(opened));
// ---- AH-297: a practice sheet on an empty tab only: the button shows there, never on a tab with data, and never writes over data typed in since ----
const practice = page.locator("#practice");
await page.evaluate(() => __activate("Empty"));
await page.click("#scan"); await idle();
await page.evaluate(() => { __load("Blank", []); __activate("Blank"); });
await practice.waitFor({ state: "visible" });
ok((await practice.textContent()) === "Try it on a practice sheet", "AH-297: an empty tab offers the practice sheet button - " + (await practice.textContent()));
await page.evaluate(() => __activate("Sales"));
await practice.waitFor({ state: "hidden" });
ok(!(await practice.isVisible()), "AH-297: a tab with data never offers it");
await page.evaluate(() => __activate("Blank"));
await practice.waitFor({ state: "visible" });
await page.evaluate(() => __edit("Blank", "A1", "typed since"));
const before = await page.evaluate(() => __log.length);
await practice.click(); await idle();
ok((await page.evaluate((n) => __log.slice(n).length, before)) === 0 && ((await cell("Blank", "B1")).v ?? "") === "" && (await cell("Blank", "A1")).v === "typed since" && !(await practice.isVisible()),
  "AH-297: data typed in since the tab was read is never written over, and the button goes");
const settle = () => page.evaluate(async () => (await import("./features/practice.js")).showPractice());
await page.evaluate(() => { __load("Race", []); __activate("Race"); });
await practice.waitFor({ state: "visible" });
const sales = await page.evaluate(() => ({ writes: __log.filter((w) => w[0] === "write" && w[1] === "Sales").length, a1: __cell("Sales", "A1").v }));
await page.evaluate(() => __onSync(() => __switchTo("Sales")));
await practice.click(); await idle();
const raced = await page.evaluate(() => ({ writes: __log.filter((w) => w[0] === "write" && (w[1] === "Sales" || w[1] === "Race")).length, a1: __cell("Sales", "A1").v, race: __cell("Race", "A1").v ?? "" }));
ok(raced.writes === sales.writes && raced.a1 === sales.a1 && raced.race === "" && !(await practice.isVisible()),
  "AH-297: a tab switched between the tap and the write is never written to, nor is the tab the button was shown for - " + JSON.stringify({ sales, raced }));
await page.evaluate(() => { __load("Styled", []); __fill("Styled", "B2", "#FF0000"); __activate("Styled"); });
await settle();
ok(!(await practice.isVisible()), "AH-297: a tab with only formatting is not empty: no button");
await page.evaluate(() => { __load("Late", []); __activate("Late"); });
await practice.waitFor({ state: "visible" });
const late = await page.evaluate(async () => {
  const { showPractice } = await import("./features/practice.js");
  let release;
  const held = new Promise((go) => (release = go));
  __onSync(() => held);
  const first = showPractice();
  __switchTo("Sales");
  await showPractice();
  release();
  await first;
  return !document.getElementById("practice").hidden;
});
ok(late === false, "AH-297: an answer that comes late, about a tab left since, never changes the button");
await page.evaluate(() => { __load("Practice", []); __activate("Practice"); });
await practice.waitFor({ state: "visible" });
const sets0 = await page.evaluate(() => __valueWrites || 0);
await practice.click(); await idle(); await page.waitForSelector("#results", { state: "visible" });
const made = await page.evaluate(() => ({ head: __cell("Practice", "C1").v, totals: __cell("Practice", "A12").v, last: __cell("Practice", "A13").v ?? "", writes: __log.filter((w) => w[0] === "write" && w[1] === "Practice").length }));
const sets = (await page.evaluate(() => __valueWrites)) - sets0;
ok(made.head === "Credit" && made.totals === "Totals" && made.last === "" && made.writes === 36 && sets === 1, "AH-297: tapping it fills the empty tab with the 10-account trial balance and its Totals row, 36 cells in one write call - " + JSON.stringify({ ...made, sets }));
const said = await page.$$eval("#flagged-list li", (ls) => ls.map((l) => l.innerText.replace(/\s+/g, " ")));
ok(!(await practice.isVisible()) && (await text("#summary")).length > 0 && JSON.stringify((await shownRows()).map((r) => r[0]).sort((a, b) => a - b)) === "[9,12]", "AH-297: the same scan as Find problems runs and lists the Totals row and the Rent Expense row - " + JSON.stringify(await shownRows()));
ok(said.some((t) => t.includes('Debit 22250 on the Totals row, but the accounts above add up to 23450 Debit adds up to 23450 but Credit adds up to 22850 (off by 600): a trial balance needs both the same')), "AH-297: the Totals row says the books are 600 off in the engine's own words - " + JSON.stringify(said));
ok(said.some((t) => t.includes(`Debit "1200 " is a number typed as text, a space beside it: Excel's SUM and averages leave it out`)), "AH-297: the Rent Expense amount typed as text is named - " + JSON.stringify(said));
await openRow(9);
ok(await page.isVisible("#fix-apply"), "AH-297: the number typed as text has a fix card to accept");
await back();
await page.evaluate(() => __activate("Sales"));
await find();
ok((await shownRows()).some(([r, s]) => r === 81 && s === "Dismissed"), "AH-268: after a reload, row 81 is still dismissed");

// ---- what Arcas keeps can be seen and removed here: an accepted fix is remembered, and Forget takes it out ----
await openRow(11);
await page.click("#fix-apply"); await waitFix("fix-undo");
const kept = () => page.evaluate(() => JSON.parse(localStorage.getItem("anomalyHunterAiMemory") || "[]").length);
ok((await kept()) === 1, "AH-268: an accepted fix is remembered in this browser - " + (await kept()));
await back();
await page.click("#settings > summary");
ok((await text("#settings > summary")) === "What Arcas remembers" && (await page.isVisible("#forget-ai")) && !(await page.isVisible("#ai-key")) && !(await page.isVisible("#ai-state")), "AH-268: the section that lists it has no AI key, only what is remembered");
ok((await page.locator('#settings a[href="privacy.html"]').isVisible()), "AH-268: the privacy link is reachable in the web pane");
await page.click("#forget-ai");
ok((await kept()) === 0 && (await text("#forget-ai-state")) === "Done. Arcas no longer knows any fix you accepted before.", "AH-268: Forget removes what was remembered");

// ---- D: Apply all, and a question answered with one tap ----
const grid = Array.from({ length: 60 }, (_, i) => [46028 + i, ["East", "West", "Central"][i % 3], 40 + ((i * 7) % 23), 10 + ((i * 3) % 9)]);
grid[10][2] = -grid[10][2]; grid[20][2] *= 10; grid[30][1] = "Wset";
await page.evaluate((g) => __load("Ready", g, [0]), [["OrderDate", "Region", "Units", "Items"], ...grid]);
await find();
ok((await text("#ready-title")) === "2 fixes ready", "AH-268: the bar offers the 2 proven fixes - " + (await text("#ready-title")));
await page.click("#ready-apply"); await idle();
ok((await cell("Ready", "C12")).v === 41 && (await cell("Ready", "C22")).v === 42 && (await page.evaluate(() => __sheets().includes("What Arcas changed"))), "AH-268: Apply all writes them and the What Arcas changed sheet");
await page.click("#ready-undo"); await idle();
ok((await cell("Ready", "C12")).v === -41, "AH-268: Undo all puts them back");
const prices = [3.49, 5.99, 7.99, 8.75, 12.5, 24, 6.25, 2.99], shop = [["Order", "Qty", "Unit Price", "Total"]];
for (let i = 0; i < 80; i++) { const q = 1 + ((i * 5) % 12), p = prices[(i * 3) % 8]; shop.push([`SO-${1000 + i}`, q, p, +(q * p).toFixed(2)]); }
shop[12] = ["SO-1012", 10, 7.99, 7.99];
await page.evaluate((g) => __load("Shop", g), shop);
await find();
await openRow(13);
await page.click("#fix-pick-1"); await waitFix("fix-undo");
ok((await cell("Shop", "D13")).v === 79.9 && (await cell("Shop", "B13")).v === 10, "AH-268: one tap on a question writes only its answer");

await back();
await page.evaluate(() => __load("Bare", [[10], [11], [12], [110]]));
await find();
const bare = await page.evaluate(() => { const l = __w.log.filter((e) => e.path === "/scan" && e.body.startsWith("{")).at(-1); return { sent: JSON.parse(l.body), notice: document.getElementById("notice").textContent, summary: document.getElementById("summary").textContent }; });
ok(!/Something went wrong/.test(bare.notice) && bare.sent.columns.join() === "Column A" && bare.sent.rows.length === 4 && bare.sent.start_row === -1 && bare.summary.startsWith("1 of 4 rows look wrong"),
  "AH-298: a sheet of numbers with no header row scans on the page's engine and flags 110 - " + JSON.stringify([bare.sent.columns, bare.sent.rows.length, bare.sent.start_row, bare.notice, bare.summary]));

// ---- F4: what the page stored, read before its tab is closed (one engine in memory at a time) ----
const stored = await page.evaluate(async () => ({ keys: Object.keys(localStorage), cookie: document.cookie, idb: (await indexedDB.databases()).map((d) => d.name), caches: await caches.keys() }));
const known = await page.evaluate(async () => { const K = await import("./constants/index.js"); return [K.AUTO_KEY, K.POWER_BI_KEY, K.MEMORY_KEY, K.LIVE_KEY, K.SOUND_KEY]; });
ok(stored.keys.every((k) => known.includes(k)) && stored.cookie === "" && stored.idb.length === 0 && stored.caches.length === 0, "AH-268: nothing new is stored: no cookie, no database, no cache, only the pane's own keys - " + JSON.stringify(stored));
await page.close();
// ---- the engine cannot load: said in the web's words, with Try again, and recovered ----
{
  const bad = await context.newPage();
  const lost = [];
  bad.on("console", (m) => m.type() === "error" && lost.push(m.text()));
  await bad.route("**/engine/web-engine/engine.json", (r) => r.abort());
  await bad.goto(ORIGIN + "/taskpane.html");
  await bad.waitForSelector("#server-down", { state: "visible", timeout: 110000 });
  const down = await bad.evaluate(() => ({ text: document.getElementById("server-down").innerText.replace(/\s+/g, " ").trim(), main: !document.getElementById("main-ui").hidden, retrying: !document.getElementById("retrying").hidden }));
  ok(!EXE.test(down.text) && /Arcas could not start\./.test(down.text) && /Try again/.test(down.text) && /in this browser/.test(down.text) && !down.main && !down.retrying, "AH-268: an engine that cannot load is said in the web's words, with Try again - " + JSON.stringify(down));
  await bad.click("#retry-health");
  await bad.waitForFunction(() => __w.made === 2 && !document.getElementById("server-down").hidden, null, LONG);
  await bad.unroute("**/engine/web-engine/engine.json");
  await bad.click("#retry-health");
  await bad.waitForFunction(() => __w.made === 3 && !document.getElementById("main-ui").hidden, null, LONG);
  ok(true, "AH-268: with the file back, Try again starts the engine again and the pane's main view returns");
  ok(lost.length > 0 && lost.every((e) => /engine\.json|ERR_FAILED|^TypeError: Failed to fetch\n    at load \(.*worker\.js/.test(e)), "AH-268: the failed page's only console lines are the file the test refused - " + JSON.stringify(lost.slice(0, 3)));
  await bad.close();
}

// ---- the pane's Privacy and Support pages (AH-269): each carries its own policy and draws its crest, style and font under it ----
for (const name of ["privacy", "support"]) {
  const legal = await context.newPage();
  const lost = [];
  legal.on("console", (m) => m.type() === "error" && lost.push(m.text()));
  await legal.goto(`${ORIGIN}/${name}.html`, { waitUntil: "load" });
  const r = await legal.evaluate(async () => { await document.fonts.ready; const img = document.querySelector("img.mark, .mark img, img"); return { csp: document.querySelector('meta[http-equiv="Content-Security-Policy"]')?.content || "", crest: !!img && img.complete && img.naturalWidth > 0, font: document.fonts.check("16px 'Plus Jakarta Sans'"), styled: getComputedStyle(document.body).fontFamily.includes("Plus Jakarta Sans") }; });
  ok(r.csp.startsWith("default-src 'none'") && r.crest && r.font && r.styled && lost.length === 0, `AH-269: ${name}.html has its own policy and still shows its crest, style and font - ` + JSON.stringify({ ...r, lost }));
  await legal.close();
}
}

// ---- F: what the page did, from the first request to the last ----
const own = new URL(ORIGIN).origin, office = "https://appsforoffice.microsoft.com";
const sentOut = seen.filter(([m, u]) => !(u.startsWith("data:") || u.startsWith("blob:")) && !["GET", "HEAD", "OPTIONS"].includes(m));
ok(sentOut.length === 0, "AH-268: the page and its engine made no POST or PUT in the whole walk - " + JSON.stringify(sentOut.slice(0, 3)));
const away = seen.filter(([, u]) => !(u.startsWith("data:") || u.startsWith("blob:")) && new URL(u).origin !== own && new URL(u).origin !== office);
ok(away.length === 0 && seen.length > 20, "AH-268: every request went to the page's own host or to office.js - " + seen.length + " requests " + JSON.stringify(away.slice(0, 3)));
ok(errors.length === 0, "AH-268: no console error in the whole walk - " + JSON.stringify(errors.slice(0, 3)));
ok(unhandled.length === 0, "AH-268: no unhandled error or policy violation - " + JSON.stringify(unhandled.slice(0, 3)));

await browser.close();
host.close();
