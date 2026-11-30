// The web engine (AH-267) must answer exactly as the PC's engine does, and must not freeze the page.
//   node tools/web_parity.mjs              builds the web engine, then answers every request through the worker in
//                                          headless Chromium and through the real Flask app in CPython, and diffs them
//   node tools/web_parity.mjs --self-test  only the comparisons, on made-up answers (they must catch what they claim to)
// tools/check.py runs the first with --e2e, under `flock /tmp/ah-browser.lock` like the other browser layers.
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
const STALL_MS = 1000; // a page that draws no frame for this long is frozen to the person using it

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
  assert.ok(longestWait([0, STALL_MS], 0, STALL_MS) <= STALL_MS && longestWait([0, STALL_MS + 1], 0, STALL_MS + 1) > STALL_MS, "the limit is exact");
  console.log("web parity self-test: ok");
}

function fail(msg) {
  console.error(`FAIL web engine parity: ${msg}`);
  process.exit(1);
}

const TYPES = { ".mjs": "text/javascript", ".js": "text/javascript", ".wasm": "application/wasm", ".json": "application/json",
  ".html": "text/html", ".zip": "application/zip", ".whl": "application/zip", ".py": "text/plain" };
const PAGE = `<!doctype html><meta charset=utf-8><title>web engine parity</title><script type=module>
let frames = [], run = false; (function tick(t) { frames.push(t); requestAnimationFrame(tick); })(0);
const worker = new Worker("/engine/worker.js", { type: "module" }); let n = 0, wait = new Map();
worker.onmessage = ({ data }) => { const w = wait.get(data.id); wait.delete(data.id); w && w(data); };
worker.onerror = (e) => { for (const w of wait.values()) w({ status: 0, body: "worker error: " + e.message }); wait.clear(); };
const ask = (r, seconds) => new Promise((ok) => { const id = ++n; const timer = setTimeout(() => { wait.delete(id); ok({ status: 0, body: "no answer in " + seconds + " s" }); }, seconds * 1000);
  wait.set(id, (a) => { clearTimeout(timer); ok(a); }); worker.postMessage({ id, method: "POST", path: r.path, body: r.body, headers: r.headers }); });
window.answers = async (reqs, seconds) => { const out = []; for (const r of reqs) { const a = await ask(r, seconds); out.push([r.label, a.status, a.body]); } return out; };
window.watched = async (r, seconds) => { const start = performance.now(); const a = await ask(r, seconds); return { status: a.status, start, end: performance.now(), frames: frames.slice() }; };
// the control: the same counter beside work that does hold the page's thread, which it must see as a freeze
const drawn = (k) => new Promise((ok) => { const from = frames.length; (function look() { frames.length >= from + k ? ok() : requestAnimationFrame(look); })(); });
window.frozen = async () => { await drawn(5); const start = performance.now(); while (performance.now() - start < 2000); await drawn(5); return { start, end: performance.now(), frames: frames.slice() }; };
</script>`;

function serve(dist, ref) {
  return new Promise((ok) => {
    const server = http.createServer((req, res) => {
      const u = decodeURIComponent(req.url.split("?")[0]);
      const own = u.startsWith("/engine/web-engine/") ? path.resolve(dist, "." + u.slice("/engine/web-engine".length)) : null;
      const file = u === "/ref.json" ? ref : u === "/engine/worker.js" ? WORKER : own && own.startsWith(dist + path.sep) ? own : "";
      if (u === "/") { res.writeHead(200, { "Content-Type": "text/html" }); return res.end(PAGE); }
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
  const { requests, answers: want, big } = JSON.parse(fs.readFileSync(ref, "utf8"));
  const server = await serve(dist, ref);
  const req = createRequire(import.meta.url);
  const pw = await import(process.env.PLAYWRIGHT || "playwright").catch(() => import(pathToFileURL(req.resolve("playwright", { paths: [process.env.NODE_PATH || ""] })).href));
  const browser = await (pw.default || pw).chromium.launch({ args: ["--enable-unsafe-swiftshader"] });
  let problems = [];
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(0);
    await page.goto(`http://127.0.0.1:${server.address().port}/`);
    const got = await page.evaluate(([r, s]) => window.answers(r, s), [requests, SECONDS]);
    problems = compare(want, got);
    const frozen = await page.evaluate(() => window.frozen());
    if (longestWait(frozen.frames, frozen.start, frozen.end) <= STALL_MS) problems.push("the frame counter did not see a page held for 2 s: it can't see a freeze");
    const scan = await page.evaluate(([r, s]) => window.watched(r, s), [{ path: "/scan", body: big, headers: {} }, SECONDS]);
    const wait = longestWait(scan.frames, scan.start, scan.end);
    if (scan.status !== 200) problems.push(`the 50,000-row scan answered ${scan.status}`);
    if (wait > STALL_MS) problems.push(`the page drew no frame for ${Math.round(wait)} ms during a 50,000-row scan (limit ${STALL_MS} ms)`);
    console.log(`${want.length} answers compared; 50,000-row scan took ${Math.round(scan.end - scan.start)} ms, longest wait for a frame ${Math.round(wait)} ms`);
  } finally {
    await browser.close();
    server.close();
    fs.rmSync(tmp, { recursive: true, force: true });
  }
  if (problems.length) fail(`${problems.length} difference${problems.length === 1 ? "" : "s"}. First: ${problems[0]}`);
  console.log("web engine parity: ok");
}

if (process.argv.includes("--self-test")) selfTest();
else await main();
