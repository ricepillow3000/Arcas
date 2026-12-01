import { SERVER } from "../constants/index.js";
import { ours } from "../utils/errors.js";

// AH-268: which engine answers is decided by one fact, the page's own address. Opened from the PC's engine (SERVER) the pane
// asks it, as ever. Opened from anywhere else (a web host) it asks its own copy of the engine in a worker (engine/worker.js,
// AH-267): nothing leaves the page, and there is no setting, query or stored flag to turn it either way
export const inPage = globalThis.location ? location.origin !== SERVER : false;

let worker = null, up = false, loading = null, sent = 0;
const waiting = new Map(); // id -> {message, done}: what the engine has been asked and not yet answered
export const engineUp = () => !inPage || up;

function start() {
  const w = (worker = new Worker(new URL("../engine/worker.js", import.meta.url), { type: "module" }));
  up = false;
  loading = new Promise((ok) => {
    w.onmessage = ({ data }) => {
      if ("ready" in data) return ok((up = data.ready));
      waiting.get(data.id)?.done(data);
    };
    w.onerror = () => { ok(false); [...waiting.values()].forEach((p) => p.done({ status: 0, body: "" })); };
  });
}

// "Try again" after the engine could not load: a new worker, the old one let go
export function restartEngine() {
  worker?.terminate();
  start();
}

// A scan inside the worker cannot be interrupted from outside (a page host cannot send the headers that would allow it), so
// what is stopped, or has taken too long, is given up with its worker and a new one starts. Whatever else was waiting on the
// old one is asked again once the new one is up, with its time counted from then: counted from the first ask, a short
// limit (the profile's 30 s) ran out while the new engine loaded and gave that one up too, over and over (AH-268)
function giveUp() {
  const others = [...waiting.values()];
  waiting.clear();
  restartEngine();
  others.forEach((p) => p.done(null));
}

const NOT_STARTED = "Arcas could not load its checker in this browser. Check that you are online, then press Try again.";
export const stopped = () => Object.assign(ours("Stopped. Nothing was changed."), { stopped: true });

// resolves when the engine in the page is up; a scan waits here and says so (features/scan.js). A load that failed tells the
// pane (arcas-stopped), except for the health ask the pane makes in answer to that very event: it would tell itself, for ever
export async function engineReady(stop = null, tell = true) {
  if (!inPage) return;
  if (stop?.aborted) throw stopped(); // before the engine-is-up exit: an aborted signal fires no event, so a call let through here would run to its end
  if (up) return;
  if (!worker) start();
  const gone = stop && new Promise((_, no) => stop.addEventListener("abort", () => no(stopped()), { once: true }));
  const ok = await (gone ? Promise.race([loading, gone]) : loading);
  if (!ok) {
    if (tell) document.dispatchEvent(new Event("arcas-stopped"));
    throw ours(NOT_STARTED);
  }
}

async function viaWorker(method, path, text, seconds, stop) {
  for (;;) {
    await engineReady(stop, path !== "/health");
    const timeout = AbortSignal.timeout(seconds * 1000), signal = stop ? AbortSignal.any([timeout, stop]) : timeout;
    const id = ++sent, message = { id, method, path, body: text, headers: {} };
    let cut;
    const answer = await new Promise((done, no) => {
      waiting.set(id, { done });
      // the engine answers one at a time and a call's clock starts when it is sent: only the call the engine is running (the
      // oldest waiting) gives it up when its time is out, or a Stop does. One waiting behind a long scan only gives up its own
      // wait: its health or profile ask used to end the person's scan, and the scan began again on a new engine
      cut = () => { const head = waiting.keys().next().value === id; waiting.delete(id); if (head || stop?.aborted) giveUp(); no(signal.reason); };
      signal.addEventListener("abort", cut, { once: true });
      worker.postMessage(message);
    }).catch((e) => {
      if (stop?.aborted) throw stopped();
      if (e.name === "TimeoutError") throw ours(`the checker took over ${seconds} seconds. Try again.`);
      throw e;
    }).finally(() => { signal.removeEventListener("abort", cut); waiting.delete(id); });
    if (!answer) continue; // its engine was given up for another request: asked again on the new one
    if (!answer.status) throw ours("Arcas could not finish this check in the browser. Reload the page and try again.");
    return { status: answer.status, j: (() => { try { return JSON.parse(answer.body); } catch { return {}; } })() };
  }
}

// Talking to the local back end (engine + AI client). Every error thrown here is a sentence of ours (utils/errors.js):
// the pane shows it as it is, where an Office or script error gets plain words instead (AH-110).
// An engine that takes the call and never answers (hung, or another program on the port) left the start-up check
// waiting for good, on the skeleton (AH-87): after 10 s it is "Arcas has stopped", with Try again
export async function getHealth(seconds = 10) {
  if (inPage) return (await viaWorker("GET", "/health", "", seconds)).j;
  const r = await fetch(`${SERVER}/health`, { signal: AbortSignal.timeout(seconds * 1000) });
  if (!r.ok) throw ours("engine not answering");
  return r.json();
}

// AH-228 P-28: `stop`, an AbortSignal, ends the call when the person presses Stop
export async function post(path, body, seconds = 120, stop = null) { // a stuck engine never leaves the pane waiting forever
  const { status, j } = inPage ? await viaWorker("POST", path, JSON.stringify(body), seconds, stop) : await overNetwork(path, body, seconds, stop);
  if (status === 404 && !j.error) throw ours(inPage ? "the checker is out of date. Reload the page." : "the checker is out of date. Close Excel, then run the newest Arcas.exe (from a source folder: install.bat).");
  if (status < 200 || status > 299) { // the status rides along: a refused key (400) is cleared from its box, a save that failed (503) is not
    const err = ours(typeof j.error === "string" && j.error ? j.error : "the checker returned an error.");
    err.status = status;
    err.limit = j.limit; // AH-145: Ask AI's every model used up for today ("day") or busy ("busy"), said in its notice box
    throw err;
  }
  return j;
}

async function overNetwork(path, body, seconds, stop) {
  const timeout = AbortSignal.timeout(seconds * 1000);
  const r = await fetch(SERVER + path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: stop ? AbortSignal.any([timeout, stop]) : timeout,
  }).catch((e) => {
    if (stop?.aborted) throw stopped();
    if (e.name === "TimeoutError") throw ours(`the checker took over ${seconds} seconds. Try again.`);
    // AH-228 P-24: the pane asks /health at once (app.js): still down, it says so the one way, #server-down, and tries again
    document.dispatchEvent(new Event("arcas-stopped"));
    // AH-135: as #server-down says it, in words a person with few computer skills can act on. The exe is what most people
    // have, in their Downloads folder; the pane can't tell a source folder or an invite kit from it, so it names only that.
    // "try again", not "press Try again": here it is the button they pressed (Find problems, Accept...)
    throw ours("Arcas has stopped. Wait half a minute and try again. If that doesn't work, open your Downloads folder, double-click Arcas.exe, then try again.");
  });
  return { status: r.status, j: await r.json().catch(() => ({})) };
}
