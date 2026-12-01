// The Arcas engine inside the page (AH-267): a module worker that runs the real Flask app (anomaly_hunter.server.create_app)
// in Pyodide and answers each request through its test client, so every guard in server.py is the one the PC's engine has.
// In:  {id, method, path, body, headers?}   Out: {id, status, body} (body is text), and once {ready: true|false} at the end of loading.
// Every address is read from this file's own place (web-engine/ beside it, built by tools/web_engine.py), never from the site
// root, so it works under any sub-path; nothing comes from another origin, and nothing is evaluated from a string.
const FILES = new URL("./web-engine/", import.meta.url).href;

// the app, built once. The cert code is never run here (no TLS in a page), so nothing of cryptography is needed. Only the
// routes the pane's checker calls are answered: AI, the key, saved rules and files are the PC's alone, so anything else
// gets the engine's own 404 (AH-267 review)
const START = `
import json
from werkzeug.exceptions import NotFound
from anomaly_hunter.server import create_app
app = create_app()
client = app.test_client()
ROUTES = {"/health", "/scan", "/profile", "/check"}

def answer(method, path, body, headers):
    if path not in ROUTES:
        with app.test_request_context():
            r = app.make_response(app.handle_http_exception(NotFound()))
        return [r.status_code, r.get_data(as_text=True)]
    h = json.loads(headers)
    kind = h.pop("Content-Type", None) or h.pop("content-type", None) or "application/json"
    r = client.open(path, method=method, data=body, content_type=kind, headers=h)
    return [r.status_code, r.get_data(as_text=True)]
`;

const bytes = async (name) => {
  const r = await fetch(FILES + name);
  if (!r.ok) throw new Error(`${name}: ${r.status}`);
  return r.arrayBuffer();
};

async function load() {
  const { loadPyodide } = await import(FILES + "pyodide.mjs");
  const manifest = await (await fetch(FILES + "engine.json")).json();
  const py = await loadPyodide({ indexURL: FILES });
  await py.loadPackage(manifest.pyodide);
  for (const w of manifest.wheels) py.unpackArchive(await bytes(w), "wheel");
  py.unpackArchive(await bytes(manifest.zip), "zip");
  py.runPython(START);
  return py.globals.get("answer");
}

const loaded = load().then((answer) => { postMessage({ ready: true }); return answer; },
  (e) => { console.error(e); postMessage({ ready: false }); return null; }); // the reason stays in the console; the person gets a sentence

const say = (status, error) => ({ status, body: JSON.stringify({ error }) });

self.onmessage = async ({ data }) => {
  const { id, method, path, body, headers } = data || {};
  const answer = await loaded;
  let out;
  if (!answer) out = say(503, "Arcas could not start its checker in this browser. Reload the page and try again.");
  else {
    try {
      const r = answer(String(method || "POST"), path, body, JSON.stringify(headers || {}));
      const [status, text] = r.toJs();
      r.destroy();
      out = { status, body: text };
    } catch {
      out = say(500, "The checker ran into a problem and stopped this check. Try again.");
    }
  }
  postMessage({ id, ...out });
};
