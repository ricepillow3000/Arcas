// The web engine (AH-267) must answer exactly as the PC's engine does, and must not freeze the page.
//   node tools/web_parity.mjs              builds the web engine, then answers every request through the worker in
//                                          headless Chromium and through the real Flask app in CPython, and diffs them
//   node tools/web_parity.mjs --self-test  only the comparisons, on made-up answers (they must catch what they claim to)
//   node tools/web_parity.mjs --broken     only the worker with no engine beside it: every request must be answered, plainly
// tools/check.py runs the first with --e2e, and CI's web-parity job runs it on every push.
// Requests are the pane's own bodies for every bench sheet (tools/web_parity.py), plus bad ones; the worker is spoken to
// as the pane will speak to it: {id, method, path, body, headers} -> {id, status, body}.
import assert from "node:assert";
import fs from "node:fs";
import http from "node:http";
import os from "node:os";
import path from "node:path";
import { spawnSync } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath, pathToFileURL } from "node:url";

const ROOT = path.join(path.dirname(fileURLToPath(import.meta.url)), "..");
const WORKER = path.join(ROOT, "frontend", "engine", "worker.js");
const SECONDS = 300; // the pane gives /scan this long (frontend/features/scan.js), so a request here may take as long
const STALL_MS = 1000;
// AH-267 review: the page's engine answers only what the pane's checker asks (/health, /scan, /profile, /check). AI, the
// key, saved rules and files are the PC's alone, so each of these gets the engine's own 404, and so does a near miss
const REFUSED = ["/key", "/fix", "/odd-text", "/rules", "/nope", "/taskpane.html", "/scan/", "/SCAN"];
const SHEETS = 69, ANSWERS = 283; // the 27 + 42 bench sheets, 4 requests each, plus the bad bodies

// the first place two answers differ, in words: status first, then the body at the character where it parts
export function firstDifference(want, got) {
  if (!got) return "no answer came back";
  if (want[1] !== got[1]) return `status ${want[1]} on the PC, ${got[1]} in the page`;
  const a = want[2], b = got[2];
  if (a === b) return null;
  let k = 0;
  while (k < a.length && a[k] === b[k]) k++;
  const cut = (s) => JSON.stringify(s.slice(Math.max(0, k - 40), k + 80));
  return `body differs at character ${k}: the PC says ${cut(a)}, the page says ${cut(b)}`;
}

// every answer, in order, against the PC's: [] when all alike, else "label: what differs"
export function compare(want, got) {
  const out = [];
  want.forEach((w, i) => {
    const g = got[i], d = g && g[0] !== w[0] ? `answer ${i} is for "${g[0]}"` : firstDifference(w, g);
    if (d) out.push(`${w[0]}: ${d}`);
  });
  if (got.length > want.length) out.push(`${got.length - want.length} answers nobody asked for`);
  return out;
}

// frame times (ms) between start and end of a piece of work: the longest wait for a frame, the edges counted
export function longestWait(frames, start, end) {
  const t = [start, ...frames.filter((f) => f >= start && f <= end), end];
  return Math.max(...t.slice(1).map((x, i) => x - t[i]));
}

// a page that draws no frame for longer than this is frozen to the person using it
export const stalled = (wait) => wait > STALL_MS;

// every bench sheet and every answer compared, or the check proves less than it says
export const enough = (sheets, answers) => sheets >= SHEETS && answers >= ANSWERS;

function selfTest() {
  const ok = ["a /scan", 200, '{"x":1}'];
  assert.deepEqual(compare([ok], [ok]), [], "identical answers are alike");
  assert.match(compare([ok], [["a /scan", 500, '{"x":1}']])[0], /^a \/scan: status 200 on the PC, 500 in the page/, "a status that differs fails");
  const body = compare([ok], [["a /scan", 200, '{"x":2}']])[0];
  assert.match(body, /^a \/scan: body differs at character 5:/, "a body that differs fails at its first difference");
  assert.match(compare([ok], [["a /scan", 200, '{"x":1} ']])[0], /character 7:/, "an extra character counts");
  assert.match(compare([ok], [])[0], /^a \/scan: no answer came back/, "a missing answer fails");
  assert.match(compare([ok], [["b /scan", 200, '{"x":1}']])[0], /answer 0 is for "b \/scan"/, "answers out of order fail");
  assert.match(compare([ok], [ok, ok])[0], /1 answers nobody asked for/, "an extra answer fails");
  // frames: a smooth 60 a second never stalls; the one gap of STALL_MS exactly is the limit, one ms more is a stall
  const smooth = Array.from({ length: 600 }, (_, i) => i * 16);
  assert.ok(longestWait(smooth, 0, 9600) <= 16, "smooth frames have no wait");
  assert.equal(longestWait([...smooth.filter((f) => f < 2000), ...smooth.filter((f) => f >= 3000)], 0, 9600), 1024, "a hole in the frames is the wait");
  assert.equal(longestWait([], 0, 5000), 5000, "no frame at all is the whole wait");
  assert.equal(longestWait(smooth, 0, 12000), 12000 - 9584, "a page that stops drawing at the end counts too");
  assert.equal(longestWait([100], 0, 100), 100, "a frame at the very end leaves only the wait before it");
  assert.ok(!stalled(1000) && stalled(1001), "a wait of 1000 ms is fine, one ms more is a freeze");
  // AH-267 review: a check that compared fewer sheets or answers than the benches hold would pass on less proof
  assert.ok(enough(69, 283), "all 69 bench sheets and 283 answers are enough");
  assert.ok(!enough(68, 283), "one sheet fewer is not");
  assert.ok(!enough(69, 282), "one answer fewer is not");
  console.log("web parity self-test: ok");
}

// the worker with no web-engine/ beside it (as in the repo): it must say so to every request, in words, and not wait for ever
async function broken() {
  const sent = [];
  globalThis.self = globalThis;
  globalThis.postMessage = (m) => sent.push(m);
  const quiet = console.error;
  console.error = () => {}; // the load failure it reports is the one planted
  await import(pathToFileURL(WORKER).href);
  const asked = { id: 7, method: "POST", path: "/scan", body: "{}" };
  await globalThis.onmessage({ data: asked });
  console.error = quiet;
  assert.deepEqual(sent[0], { ready: false }, "a worker that could not load says so");
  const answer = sent.find((m) => m.id === 7);
  assert.ok(answer, "every request is answered");
  assert.equal(answer.status, 503, "a load failure is a 503");
  assert.match(JSON.parse(answer.body).error, /^Arcas could not start its checker in this browser\./, "in a plain sentence");
  console.log("web parity broken-worker check: ok");
}

function fail(msg) {
  console.error(`FAIL web engine parity: ${msg}`);
  process.exit(1);
}

const TYPES = { ".mjs": "text/javascript", ".js": "text/javascript", ".wasm": "application/wasm", ".json": "application/json",
  ".html": "text/html", ".zip": "application/zip", ".whl": "application/zip", ".py": "text/plain" };
// the page's own script is a file, not inline: the pane's policy allows no inline script (default-src 'self')
const PAGE_HTML = `<!doctype html><meta charset=utf-8><title>web engine parity</title><script type=module src=/page.js></script>`;
const PAGE_JS = `
let frames = []; (function tick(t) { frames.push(t); requestAnimationFrame(tick); })(0);
const worker = new Worker("/engine/worker.js", { type: "module" }); let n = 0, wait = new Map();
const t0 = performance.now(); window.ready = new Promise((ok) => { window.readyMessage = ok; });
worker.onmessage = ({ data }) => { if ("ready" in data) return window.readyMessage({ ready: data.ready, ms: performance.now() - t0 }); const w = wait.get(data.id); wait.delete(data.id); w && w(data); };
worker.onerror = (e) => { for (const w of wait.values()) w({ status: 0, body: "worker error: " + e.message }); wait.clear(); };
const ask = (r, seconds) => new Promise((ok) => { const id = ++n; const timer = setTimeout(() => { wait.delete(id); ok({ status: 0, body: "no answer in " + seconds + " s" }); }, seconds * 1000);
  wait.set(id, (a) => { clearTimeout(timer); ok(a); }); worker.postMessage({ id, method: r.method || "POST", path: r.path, body: r.body, headers: r.headers }); });
window.answers = async (reqs, seconds) => { const out = []; for (const r of reqs) { const a = await ask(r, seconds); out.push([r.label, a.status, a.body]); } return out; };
window.one = async (r) => { const a = await ask(r, 60); return [a.status, a.body]; };
window.odd = async () => { const a = await ask({ path: "/scan", body: 5, headers: {} }, 60); return [a.status, a.body]; };
window.watched = async (r, seconds) => { const start = performance.now(); const a = await ask(r, seconds); return { status: a.status, start, end: performance.now(), frames: frames.slice() }; };
// the control: the same counter beside work that does hold the page's thread, which it must see as a freeze
const drawn = (k) => new Promise((ok) => { const from = frames.length; (function look() { frames.length >= from + k ? ok() : requestAnimationFrame(look); })(); });
window.frozen = async () => { await drawn(5); const start = performance.now(); while (performance.now() - start < 2000); await drawn(5); return { start, end: performance.now(), frames: frames.slice() }; };
`;
const PAGES = new Map([["/", { type: "text/html", body: PAGE_HTML }], ["/page.js", { type: "text/javascript", body: PAGE_JS }]]);

function serve(dist, ref) {
  return new Promise((ok) => {
    const server = http.createServer((req, res) => {
      const u = decodeURIComponent(req.url.split("?")[0]);
      const own = u.startsWith("/engine/web-engine/") ? path.resolve(dist, "." + u.slice("/engine/web-engine".length)) : null;
      const file = u === "/ref.json" ? ref : u === "/engine/worker.js" ? WORKER : own && own.startsWith(dist + path.sep) ? own : "";
      // the pane's policy (default-src 'self' plus wasm): a worker that needs eval, blob: or another origin fails here, not for a user
      res.setHeader("Content-Security-Policy", "default-src 'self' 'wasm-unsafe-eval'");
      const page = PAGES.get(u);
      if (page) { res.writeHead(200, { "Content-Type": page.type }); return res.end(page.body); }
      if (!file || !fs.existsSync(file) || fs.statSync(file).isDirectory()) { res.writeHead(404); return res.end("no"); }
      res.writeHead(200, { "Content-Type": TYPES[path.extname(file)] || "application/octet-stream", "Cache-Control": "no-store" });
      fs.createReadStream(file).pipe(res);
    }).listen(0, "127.0.0.1", () => ok(server));
  });
}

async function main() {
  const arg = (k, d) => (process.argv.includes(k) ? process.argv[process.argv.indexOf(k) + 1] : d);
  const dist = path.resolve(ROOT, arg("--out", "dist/web-engine"));
  const py = process.env.PYTHON || "python";
  // no worker, no web engine: say so before the minutes the PC's half takes
  if (!fs.existsSync(WORKER)) fail("no worker: frontend/engine/worker.js does not exist, so there is no engine to run in the page");
  const build = spawnSync(py, ["tools/web_engine.py", "--out", dist], { cwd: ROOT, encoding: "utf8" });
  if (build.status !== 0) fail(`the web engine did not build: ${(build.stderr || build.stdout || "no tools/web_engine.py").trim().split("\n").slice(-3).join(" | ")}`);
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "web-parity-"));
  const ref = path.join(tmp, "ref.json");
  const pc = spawnSync(py, ["tools/web_parity.py", ref], { cwd: ROOT, encoding: "utf8", maxBuffer: 1 << 28 });
  if (pc.status !== 0) fail(`the PC's engine could not answer: ${pc.stderr.trim().split("\n").slice(-3).join(" | ")}`);
  const { requests, answers: want, big, sheets, not_found: notFound } = JSON.parse(fs.readFileSync(ref, "utf8"));
  if (!enough(sheets, want.length)) fail(`the PC's half made ${sheets} sheets and ${want.length} answers, under ${SHEETS} and ${ANSWERS}`);
  const server = await serve(dist, ref);
  const req = createRequire(import.meta.url);
  const pw = await import(process.env.PLAYWRIGHT || "playwright").catch(() => import(pathToFileURL(req.resolve("playwright", { paths: [process.env.NODE_PATH || ""] })).href));
  const browser = await (pw.default || pw).chromium.launch({ args: ["--enable-unsafe-swiftshader"] });
  let problems = [];
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(0);
    page.on("console", (m) => m.type() === "error" && console.error("page:", m.text()));
    page.on("pageerror", (e) => console.error("page:", e.message));
    await page.goto(`http://127.0.0.1:${server.address().port}/`);
    const ready = await page.evaluate(() => window.ready);
    if (!ready.ready) fail("the worker could not load the web engine (see the browser console above)");
    console.log(`worker ready in ${Math.round(ready.ms)} ms, cold`);
    const got = await page.evaluate(([r, s]) => window.answers(r, s), [requests, SECONDS]);
    problems = compare(want, got);
    const [oddStatus, oddBody] = await page.evaluate(() => window.odd()); // a body that is no text breaks inside the app: an answer, not a hang
    if (oddStatus !== 500 || !JSON.parse(oddBody).error) problems.push(`a message whose body is no text answered ${oddStatus}: ${oddBody.slice(0, 80)}`);
    for (const p of REFUSED) {
      const [s, b] = await page.evaluate((r) => window.one(r), { path: p, body: "{}", headers: {} });
      if (s !== 404 || b !== notFound) problems.push(`${p} answered ${s} in the page, not the engine's 404: ${b.slice(0, 80)}`);
    }
    const [health] = await page.evaluate(() => window.one({ method: "GET", path: "/health", body: "", headers: {} }));
    if (health !== 200) problems.push(`/health answered ${health} in the page`);
    const frozen = await page.evaluate(() => window.frozen());
    if (!stalled(longestWait(frozen.frames, frozen.start, frozen.end))) problems.push("the frame counter did not see a page held for 2 s: it can't see a freeze");
    const scan = await page.evaluate(([r, s]) => window.watched(r, s), [{ path: "/scan", body: big, headers: {} }, SECONDS]);
    const wait = longestWait(scan.frames, scan.start, scan.end);
    if (scan.status !== 200) problems.push(`the 50,000-row scan answered ${scan.status}`);
    if (stalled(wait)) problems.push(`the page drew no frame for ${Math.round(wait)} ms during a 50,000-row scan (limit ${STALL_MS} ms)`);
    console.log(`${want.length} answers compared; 50,000-row scan took ${Math.round(scan.end - scan.start)} ms, longest wait for a frame ${Math.round(wait)} ms`);
  } finally {
    await browser.close();
    server.close();
    fs.rmSync(tmp, { recursive: true, force: true });
  }
  if (problems.length) fail(`${problems.length} difference${problems.length === 1 ? "" : "s"}. First: ${problems[0]}`);
  console.log("web engine parity: ok");
}

const only = ["--self-test", "--broken"].filter((f) => process.argv.includes(f));
if (only.includes("--self-test")) selfTest();
if (only.includes("--broken")) await broken();
if (!only.length) await main();
