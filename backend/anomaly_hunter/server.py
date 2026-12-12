"""Local HTTPS server, 127.0.0.1 only. Engine API + serves frontend/ at same origin (no CORS, no build)."""
import datetime
import io
import ipaddress
import json
import logging
import math
import os
import re
import ssl
import subprocess
import sys
import threading
import traceback
import urllib.request
from collections import Counter
from pathlib import Path

import numpy as np
from flask import Flask, abort, request
from flask.json.provider import DefaultJSONProvider
from werkzeug.exceptions import HTTPException
from werkzeug.serving import WSGIRequestHandler
from werkzeug.wsgi import ClosingIterator

from anomaly_hunter import powerbi, sealed
from anomaly_hunter.agents import checker, scan_agent
from anomaly_hunter.ai import care, client
from anomaly_hunter.engine import rules
from anomaly_hunter.engine.load import load_from_records
from anomaly_hunter.engine.pipeline import KINDS, knobs
from anomaly_hunter.engine.profile import profile

# the pane, served as-is: beside the code in a checkout, inside the bundle in the one-file app (unpacked to _MEIPASS)
PANEL = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2])) / "frontend"
# Every icon name an older manifest gave Office answers with today's crest of its size. Excel keeps drawing the manifest
# it cached first across upgrades, so 1.0.8.0 installs showed 1.0.5.0's mark-*.png, deleted, as Office's grey
# placeholder (AH-154). A new logo changes CREST and adds the name it retires here; an icon URL is never retired.
CREST = "crest4"  # AH-203: John's A of tiles; crest3 never shipped
OLD_ICONS = {f"assets/{old}-{size}.png": f"assets/{CREST}-{size}.png"
             for old in ("icon", "logo", "banner", "mark", "crest", "crest2") for size in (16, 32, 64, 80)}
HOME = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local") / "AnomalyHunter"  # cert, key, log
# where server.log is, in the words a user can paste into File Explorer: "details in server.log" sent people looking
# for a file they had never seen (AH-124)
LOG_AT = "%LOCALAPPDATA%\\AnomalyHunter\\server.log"
BROKE = f"The checker hit a problem it didn't expect. Try again, and if it happens again, the details are in {LOG_AT}."
CERT_NAME = "Anomaly Hunter local CA"  # install.bat finds the trusted CA by this name
PORT = 5055
LOCAL = {"127.0.0.1", "localhost"}
# None = not a browser (tests, curl). Only the address the manifest loads the pane from: https://localhost was let in
# too, though no manifest, page or install ever used it (AH-155: one origin fewer to trust)
ORIGINS = {None, f"https://127.0.0.1:{PORT}"}
# Only our own files plus Microsoft's office.js may run in the pane, so injected markup can't run script.
# Measured in real Excel 2026-10-11: those are the only loads; the pane is top-level (never framed).
CSP = ("default-src 'self'; script-src 'self' https://appsforoffice.microsoft.com; object-src 'none'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
# http.server writes its own "Server: Werkzeug/x Python/y" before any app header: no versions to look up CVEs for
WSGIRequestHandler.version_string = lambda self: "Arcas"
# Werkzeug logged every request line in full, refused or not: a 60 KB URL wrote 60 KB, about 600 MB a minute at flood
# rate until a restart (stress test 2026-10-16). Its warnings and errors stay; the engine's own errors go to app.logger
logging.getLogger("werkzeug").setLevel(logging.WARNING)
WSGIRequestHandler.timeout = 60
_run_wsgi, _send_header = WSGIRequestHandler.run_wsgi, WSGIRequestHandler.send_header


def _keep_file_loads_open(self):
    """AH-348: Werkzeug ends every answer with Connection: close, so a pane load made 46 TLS connections for its 46
    files and Windows ran out of socket buffers on one. Only a GET or HEAD with no body keeps its connection: a body
    the app never read would be taken for the next request. After each answer Werkzeug drains what the client sent
    next, which on a kept connection is Chromium's next request, so that request reads an empty stream instead."""
    self.keep = self.command in ("GET", "HEAD") and not self.close_connection \
        and "Content-Length" not in self.headers and "Transfer-Encoding" not in self.headers
    if not self.keep:
        return _run_wsgi(self)
    rfile, self.rfile = self.rfile, io.BytesIO()
    try:
        return _run_wsgi(self)
    finally:
        self.rfile, self.keep = rfile, False
        self.close_connection = self.close_connection or self.environ.get("arcas.broken", False)


def _no_close_when_kept(self, key, value):
    if not (getattr(self, "keep", False) and (key, value) == ("Connection", "close")):
        _send_header(self, key, value)


WSGIRequestHandler.run_wsgi, WSGIRequestHandler.send_header = _keep_file_loads_open, _no_close_when_kept


def _hang_up_on_a_broken_answer(wsgi_app):
    """AH-348 review: an answer that breaks after its headers is short of the bytes they promised, and on a kept
    connection the next answer was read as the rest of it, so the request whose answer broke closes its connection."""
    def run(environ, start_response):
        answer = wsgi_app(environ, start_response)

        def chunks():
            try:
                for chunk in answer:
                    yield chunk
            except Exception:
                environ["arcas.broken"] = True
                raise
        return ClosingIterator(chunks(), getattr(answer, "close", None))
    return run
MAX_CELLS = 2_000_000  # same as the pane's maxCells (frontend/utils/sheet.js): it never sends more in one scan
EXCEL_ROWS = 1_048_576  # a sheet's rows: the header can't sit lower
EXCEL_FORMULA = 8_192  # Excel's longest formula: a cell's formula sent with /scan is at most this long (AH-152)
LEARNED = 500  # AH-205: what a sheet learned, sent with each scan: at most this many accepted values and stopped checks
LEARNED_TEXT = 200  # ...each column and value at most this long (the pane learns nothing longer)
FORMAT_RUNS = 5000  # AH-295: [format, rows] runs of a table's columns, sent with a scan: at most this many in all
EXCEL_FORMAT = 255  # Excel's longest number format
INVALID = 1000  # AH-213: cells Excel says break their drop-down list, sent with a scan: at most this many a table
EXCEL_COLUMNS = 16_384  # a sheet's columns. AH-140: rows [] made the cell cap 0, and 500,000 names held a thread for hours
# an invite code to John's relay, the shape relay/new-invite.mjs writes: one check for a pasted code (/key) and for an
# invite kit's own invite-code.txt (app.keep_invite, AH-185), so the two can never drift apart
INVITE_CODE = re.compile(r"inv_[A-Za-z0-9_\-]{20,64}")
# two workbooks scanning at once shared one temp file: a replace found it gone and a file could mix both (2026-10-16)
_CSV_LOCK = threading.Lock()


def _learned(v):
    """AH-205: {accept: [[column, value]], ignore: [[kind, column]]}, each list at most LEARNED pairs of text of at most
    LEARNED_TEXT characters, a kind one of the engine's own (pipeline.KINDS), nothing else -> True. A kind outside the
    list mutes nothing, and a body of a million pairs would be read a cell at a time: both refused before any work."""
    text = lambda x: type(x) is str and len(x) <= LEARNED_TEXT
    pairs = lambda xs, first: isinstance(xs, list) and len(xs) <= LEARNED and all(
        isinstance(p, list) and len(p) == 2 and first(p[0]) and text(p[1]) for p in xs)
    return isinstance(v, dict) and set(v) <= {"accept", "ignore"} and pairs(v.get("accept", []), text) and pairs(
        v.get("ignore", []), lambda k: type(k) is str and k in KINDS)


def _borders(v, rows, cols):
    """AH-296: {money: [column], double: [[row, column]]}: the money columns that hold a total, and the cells under which
    the sheet has a double border, inside the table, at most INVALID of them -> True. Refused before any work."""
    cell = lambda p: isinstance(p, list) and len(p) == 2 and type(p[0]) is int and type(p[1]) is int and 0 <= p[0] < rows and 0 <= p[1] < cols
    return (isinstance(v, dict) and set(v) == {"money", "double"} and isinstance(v["money"], list) and len(v["money"]) <= cols
            and all(type(c) is int and 0 <= c < cols for c in v["money"])
            and isinstance(v["double"], list) and len(v["double"]) <= INVALID and all(cell(p) for p in v["double"]))


def _rules(v):
    """AH-217: the subject rules a sheet kept from Check subject rules, sent back with each scan: at most MAX_RULES of
    {kind, and the headers it names}, a kind one of rules.KINDS, each header text of at most rules.HEADER characters, a
    list of at most SENT (no rule names more headers than /rules sent), nothing else (never a cell, never the AI's why)
    -> True. Checked before any work: a body of a million rules would be judged on every row."""
    head = lambda h: type(h) is str and len(h) <= rules.HEADER
    one = lambda r: isinstance(r, dict) and set(r) <= {"kind", *rules.NAMES, *rules.LISTS} and type(r.get("kind")) is str and (
        r["kind"] in rules.KINDS) and all(r.get(k) is None or head(r[k]) for k in rules.NAMES) and all(
        isinstance(r.get(k, []), list) and len(r.get(k, [])) <= client.SENT and all(map(head, r.get(k, []))) for k in rules.LISTS)
    return isinstance(v, list) and len(v) <= client.MAX_RULES and all(map(one, v))


def _cell(v):
    """A cell is text, a number, true/false or blank. NaN/Infinity parse as JSON in Python, not in Excel; a 400-digit
    whole number is just a (flagged) value."""
    return v is None or isinstance(v, (str, bool, int)) or isinstance(v, float) and math.isfinite(v)


def _bad(body):
    """Trust boundary: {columns, rows (same width; cells are text, numbers, true/false or blank), limits?, order_by?}
    -> error text or None. Anything else is a clear 400, never a crash deep in pandas."""
    if not isinstance(body, dict) or not isinstance(body.get("columns"), list) or not body["columns"]:
        return "'columns' must be a non-empty list"
    if len(body["columns"]) > EXCEL_COLUMNS:
        return f"That's too many columns for one scan. Select at most {EXCEL_COLUMNS:,} columns and try again."
    rows = body.get("rows")
    if not isinstance(rows, list) or any(not isinstance(r, list) or len(r) != len(body["columns"]) for r in rows):
        return "'rows' must be a list of lists, each as long as 'columns'"
    if len(rows) * len(body["columns"]) > MAX_CELLS:
        return f"That's too many cells for one scan. Select at most {MAX_CELLS:,} cells and try again."
    if not all(isinstance(c, (str, int, float)) and not isinstance(c, bool) for c in body["columns"]):
        return "column names must be text or numbers"
    if not all(_cell(v) for r in rows for v in r):
        return "cells must be text, numbers, true/false or blank"
    limits = body.get("limits")
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and -1e300 < v < 1e300  # NaN fails too
    if limits is not None and not (isinstance(limits, dict) and all(
            isinstance(b, list) and len(b) == 4 and all(v is None or number(v) for v in b) for b in limits.values())):
        return "'limits' must give each column [base low, base high, weird low, weird high] as numbers or blanks"
    for col, b in (limits or {}).items():
        if any(lo is not None and hi is not None and lo > hi for lo, hi in (b[:2], b[2:])):
            return f"Limits for {col}: the low value is above the high value. Fix it in Edit limits."
    if body.get("order_by") is not None and str(body["order_by"]) not in map(str, body["columns"]):
        return "'order_by' must be one of the columns"
    if body.get("strength") is not None and not (type(body["strength"]) is int and 0 <= body["strength"] <= 10):
        return "'strength' must be a whole number from 0 to 10"
    if body.get("power_bi") is not None and type(body["power_bi"]) is not bool:
        return "'power_bi' must be true or false"
    return None


def _sheet():
    """The request's body, once _bad passes it; else the 400 json_error answers with _bad's words."""
    body = request.get_json(silent=True)
    if err := _bad(body):
        abort(400, description=err)
    return body


class _NoKeys(logging.Filter):
    """server.log never holds a key or an invite code: a provider's error can quote the key it was sent ("upstream said
    AIza..."), and the log went in whole, traceback and all, to a plain file a user may attach to a support message
    (AH-124). The message and its traceback are written out here, with every secret this PC may send blanked."""

    def filter(self, record):
        try:
            hide = client.secrets()
        except OSError:  # a key file this account can't read: nothing of it can be in the record either
            hide = []
        text = record.getMessage()
        if record.exc_info:
            text += "\n" + "".join(traceback.format_exception(*record.exc_info)).rstrip()
        for secret in hide:
            text = text.replace(secret, "[the AI key]")
        record.msg, record.args, record.exc_info, record.exc_text = text, None, None, None
        return True


_NO_KEYS = _NoKeys()


_ESCAPES = re.compile(r"\\.", re.DOTALL)
_STRINGS = re.compile(r'"[^"]*(?:"|\Z)')
_NOT_BRACKETS = re.compile(r"[^\[\]{}]+")
MAX_DEPTH = 32
_SLICE = 1 << 20


def _too_deep(text):
    """Counts levels a slice of the body at a time, so the count needs memory by the slice, not by the body (AH-312)."""
    depth, inside, carry = 0, False, ""
    for start in range(0, len(text), _SLICE):
        part = carry + text[start:start + _SLICE]
        carry = "\\" if (len(part) - len(part.rstrip("\\"))) % 2 else ""
        part = _ESCAPES.sub("", part[:len(part) - len(carry)])
        if inside:
            part = '"' + part
        inside = part.count('"') % 2 == 1
        shape = np.frombuffer(_NOT_BRACKETS.sub("", _STRINGS.sub("", part)).encode(), np.uint8)
        if shape.size:
            levels = np.cumsum((shape & 2).astype(np.int8) - 1, dtype=np.int32) + depth
            if levels.max() > MAX_DEPTH:
                return True
            depth = int(levels[-1])
    return False


class _JSON(DefaultJSONProvider):
    def loads(self, s, **kw):
        """A body nested past MAX_DEPTH is a bad body (400). Counted here, not caught from the parser: Python's parser
        overflows at a depth that follows the stack under it, and Pyodide's JS stack died at 10,000 levels with a 500 (AH-312)."""
        if isinstance(s, (bytes, bytearray)):
            s = s.decode(json.detect_encoding(s), "surrogatepass")
        if _too_deep(s):
            raise ValueError("JSON nested too deeply")
        return super().loads(s, **kw)


def _strength(body):
    """The slider's 0-10 (checked by _bad); none sent = 5, the tuned default. (Not `or 5`: 0 is a real choice.)"""
    return 5 if body.get("strength") is None else body["strength"]


def create_app(scan_csv=None):
    """scan_csv: the Power BI file latest-scan.csv (latest-flags.csv goes beside it; the .pbids files open them). A
    scan writes both only when the pane says power_bi (off unless the user turns it on) and removes them otherwise.
    None = no file at all (tests)."""
    app = Flask(__name__, static_folder=str(PANEL), static_url_path="")
    serve = app.view_functions["static"]  # the same file serving and cache headers, no new route (OLD_ICONS)
    app.view_functions["static"] = lambda filename: serve(filename=OLD_ICONS.get(filename, filename))
    # Flask takes DEBUG from FLASK_DEBUG when it builds the app: one variable on the user's PC put Werkzeug's debugger
    # and HTML tracebacks in place of our JSON errors (AH-87 audit). No debug switch, the environment's included (G1)
    app.debug = False
    app.wsgi_app = _hang_up_on_a_broken_answer(app.wsgi_app)
    app.json = _JSON(app)
    app.logger.addFilter(_NO_KEYS)  # one instance: every app shares this logger (its name), and addFilter skips a repeat
    # Werkzeug reads a body into memory only safely with a cap; 256 MB is far above a 2M-cell sheet (~20 MB measured)
    app.config["MAX_CONTENT_LENGTH"] = 256 * 1024 * 1024

    @app.before_request
    def own_panel_only():
        # other websites in the user's browser can't drive the engine (cross-site POST, DNS rebinding)
        if request.host.split(":")[0] not in LOCAL or request.headers.get("Origin") not in ORIGINS:
            return {"error": "Only the Arcas pane on this PC can use the checker."}, 403

    @app.after_request
    def no_cache(resp):
        # panel files have no content hash; stale JS hid a bug once. Icons are the
        # exception: Office drops ribbon icons served with no-store/no-cache.
        cacheable = request.path.startswith("/assets/")
        resp.headers["Cache-Control"] = "public, max-age=86400" if cacheable else "no-store"
        resp.headers["X-Content-Type-Options"] = "nosniff"  # a file is only ever run as the type we say it is
        resp.headers["Content-Security-Policy"] = CSP
        # a link out of the pane (Google's key page, the website) never carries the engine's address or path (AH-87)
        resp.headers["Referrer-Policy"] = "no-referrer"
        return resp

    @app.errorhandler(HTTPException)
    def json_error(e):  # 404, 405, 413...: JSON like every other answer, not Werkzeug's HTML page (ZAP active scan)
        if e.code == 500:  # a bug anywhere: our words, not Werkzeug's (Flask has already logged it to server.log)
            return {"error": BROKE}, 500
        return {"error": e.description}, e.code

    built = version()

    @app.get("/health")
    def health():
        return {"status": "ok", "version": built, "ai_available": client.api_key_configured(), "ai_provider": client.provider()}

    @app.post("/scan")
    def scan():
        body = _sheet()
        cols, rows, limits = [str(c) for c in body["columns"]], body["rows"], body.get("limits")  # a year header 2024 is "2024"
        order_by = None if body.get("order_by") is None else str(body["order_by"])
        # where the table sits, for the Power BI copy's "Excel Row" (the pane's "Row N") and "Sheet"
        start_row, sheet = body.get("start_row"), body.get("sheet")
        if not ((start_row is None or type(start_row) is int and -1 <= start_row < EXCEL_ROWS)
                and (sheet is None or isinstance(sheet, str) and len(sheet) <= 31)):  # Excel's longest sheet name
            return {"error": "'start_row' must be a row inside the sheet, and 'sheet' a sheet name"}, 400
        # each row's Fixed / Dismissed, kept in the workbook by the pane, for the Power BI copy's Status. Only ever our
        # own words go into the file (type(d) is str first: `[] in dict` would raise, a 500)
        decisions = body.get("decisions")
        if decisions is not None and not (isinstance(decisions, list) and len(decisions) == len(rows) and all(
                d is None or type(d) is str and d in powerbi.DECISIONS for d in decisions)):
            return {"error": "'decisions' must give each row null, \"fixed\" or \"dismissed\""}, 400
        # AH-152: each cell's formula (Excel's R1C1 text) or null, shaped like rows, so a typed number among a column's
        # formulas is seen
        formulas = body.get("formulas")
        if formulas is not None and not (isinstance(formulas, list) and len(formulas) == len(rows) and all(
                isinstance(r, list) and len(r) == len(cols) and all(
                    f is None or type(f) is str and f.startswith("=") and len(f) <= EXCEL_FORMULA for f in r) for r in formulas)):
            return {"error": f"'formulas' must be shaped like 'rows', each cell null or its formula (\"=...\", at most "
                             f"{EXCEL_FORMULA:,} characters)"}, 400
        # AH-205: what this sheet learned: values the user dismissed, kept in their column, and the checks they stopped
        learned = body.get("learned")
        if learned is not None and not _learned(learned):
            return {"error": f"'learned' must be {{\"accept\": [[column, value]], \"ignore\": [[kind, column]]}}, at most "
                             f"{LEARNED} of each, text of at most {LEARNED_TEXT} characters, each kind one of the engine's"}, 400
        # AH-213: [row, column] of each cell Excel says breaks its drop-down list, inside the table, before any work
        invalid = body.get("off_list")
        if invalid is not None and not (isinstance(invalid, list) and len(invalid) <= INVALID and all(
                isinstance(p, list) and len(p) == 2 and type(p[0]) is int and type(p[1]) is int
                and 0 <= p[0] < len(rows) and 0 <= p[1] < len(cols) for p in invalid)):
            return {"error": f"'off_list' must be at most {INVALID:,} [row, column] cells of the table"}, 400
        # AH-295: each column's number formats top to bottom as [format, rows] runs covering every row, before any work
        shown = body.get("formats")
        if shown is not None and not (isinstance(shown, list) and len(shown) == len(cols) and all(isinstance(c, list) for c in shown)
                                      and sum(map(len, shown)) <= FORMAT_RUNS and all(
                                          isinstance(p, list) and len(p) == 2 and type(p[0]) is str and len(p[0]) <= EXCEL_FORMAT
                                          and type(p[1]) is int and p[1] > 0 for c in shown for p in c)
                                      and all(sum(p[1] for p in c) == len(rows) for c in shown)):
            return {"error": f"'formats' must give each column its number formats top to bottom as [format, rows] runs "
                             f"(at most {FORMAT_RUNS:,} in all, each format at most {EXCEL_FORMAT} characters) covering every row"}, 400
        # AH-296: the money columns that hold a total and the cells with a double border under them, before any work
        borders = body.get("borders")
        if borders is not None and not _borders(borders, len(rows), len(cols)):
            return {"error": f"'borders' must be {{\"money\": [column], \"double\": [[row, column]]}}, at most {INVALID:,} "
                             f"double cells, all inside the table"}, 400
        # AH-217: the subject rules this sheet kept from Check subject rules, judged again here with no AI
        kept = body.get("rules")
        if kept is not None and not _rules(kept):
            return {"error": f"'rules' must be at most {client.MAX_RULES} rules, each a kind ({', '.join(rules.KINDS)}) and the "
                             f"headers it names, each at most {rules.HEADER} characters"}, 400
        # Agent 1, one scan, no stop. A bug in the engine is json_error's 500: our words, the traceback to server.log
        df, out, suggested, used, status, fair = scan_agent.scan(cols, rows, limits, order_by, _strength(body), formulas=formulas,
                                                                 learned=learned, decisions=decisions, invalid=invalid, kept=kept,
                                                                 start_row=start_row, shown=shown, borders=borders)
        saved = None  # Power BI copy: None = off, True = written, False = it failed (the pane says so)
        if scan_csv and body.get("power_bi") is not True:  # opt-in (2026-10-16): no plain-text copy of the sheet unasked
            with _CSV_LOCK:
                powerbi.remove(scan_csv)
        elif scan_csv:  # Power BI reads these files: no HTTPS/cert in its way, survives engine restarts
            try:  # text is always quoted: Excel in a ";" locale splits an unquoted "Pen;=cmd|..." into a live formula
                with _CSV_LOCK:
                    powerbi.write(scan_csv, list(df.columns), rows, out, start_row or 0, sheet or "", decisions)
                saved = True
            except Exception:  # file open in Power BI, disk full, a bug: the scan still answers; an old copy is removed
                app.logger.exception("could not write %s", scan_csv)
                saved = False
        return {"rows": out, "suggested_limits": suggested, "limits": used, "fairness": fair, "power_bi_saved": saved, "summary": {
            "severity_counts": Counter(r["severity"] for r in out if r["severity"]),
            "bucket_counts": Counter(r["bucket"] for r in out if r["bucket"]),
            "detectors": status, "k": knobs(_strength(body))[1]}}

    @app.post("/profile")
    def profile_route():
        """AH-169: what the sheet looks like and what a scan will check, said before it, on this PC only: no AI, no
        file, nothing kept. The pane sends the header and the first 500 rows; the body is checked as /scan's is."""
        body = _sheet()
        return profile(body["columns"], body["rows"])

    def ai(call):
        """Run an AI call (Gemini or the relay); map its failures to HTTP errors the panel shows as-is."""
        if not client.api_key_configured():
            return {"error": "No AI key yet. Paste a free Google AI key under Options > AI help."}, 503
        try:
            return call()
        except ValueError as e:  # AH-145: limit "day" or "busy" = the pane's notice says it in its own words
            return {"error": str(e), **({"limit": e.limit} if isinstance(e, client.Limit) else {})}, 502
        except Exception:  # anything new still answers in our words, never Werkzeug's or the provider's (2026-10-16)
            app.logger.exception("AI call failed")
            return {"error": f"Ask AI hit a problem it didn't expect. Try again, and if it happens again, the details are in {LOG_AT}."}, 502

    @app.post("/key")
    def key_route():
        """Save (or with "" remove) the free Gemini key in %LOCALAPPDATA%/AnomalyHunter - this PC only."""
        body = request.get_json(silent=True)
        key = body.get("key") if isinstance(body, dict) else None
        # classic keys "AIza..."; newer service-account-bound keys "AQ.Ab8..." contain dots
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.\-]{0,200}", key.strip()):
            return {"error": "That doesn't look like an API key. Copy it again from Google Cloud (APIs & Services > Credentials)."}, 400
        try:
            return save_key(key.strip())
        except OSError:  # a full disk, a locked file (AH-13 sweep): our words, and the details go to server.log
            app.logger.exception("could not save or remove the AI key")
            return {"error": f"Couldn't save that on this PC. The disk may be full or the file in use: close other programs and try again. The details are in {LOG_AT}."}, 503

    def save_key(key):
        client.KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
        if not key:  # Remove key: an own key and an invite code alike
            client.KEY_FILE.unlink(missing_ok=True)
            client.INVITE_FILE.unlink(missing_ok=True)
            return {"ai_available": client.api_key_configured(), "ai_provider": client.provider()}
        if key.startswith("inv_"):  # an invite code to John's relay: kept here, checked by the relay on use
            if not INVITE_CODE.fullmatch(key):
                return {"error": "That doesn't look like a whole invite code. Copy it again."}, 400
            sealed.save(client.INVITE_FILE, key)
            on = client.provider() == "relay"
            return {"ai_available": client.api_key_configured(), "ai_provider": client.provider(),
                    "message": "Invite code saved. AI help is on." if on else "Invite code saved, but the shared AI isn't switched on yet."}
        ok, words = client.check_key(key)  # tested now, not at the first Ask AI
        if ok is False:
            return {"error": words}, 400  # a rejected key is not kept
        sealed.save(client.KEY_FILE, key)
        return {"ai_available": client.api_key_configured(), "ai_provider": client.provider(), "message": words}

    @app.post("/fix")
    def fix_route():
        body = _sheet()
        nat = lambda k, hi=None, lo=0: type(body.get(k)) is int and lo <= body[k] and (hi is None or body[k] < hi)
        # Excel's last column is XFD (16384): further right is no sheet address
        # start_row is bounded like /scan's (AH-185: it had no upper bound here, so any whole number went through)
        if not (nat("row_index", len(body["rows"])) and nat("start_row", EXCEL_ROWS, -1) and nat("start_col", 16384 - len(body["columns"]) + 1)):
            return {"error": "'row_index', 'start_row', 'start_col' must be whole numbers inside the sheet"}, 400
        intent = body.get("intent") or ""
        if not isinstance(intent, str) or len(intent) > 2000:
            return {"error": "'intent' must be text, at most 2000 characters"}, 400
        # each column's name is looked for in the reason (AH-160: it had no cap); the engine's own are under 400
        reason = body.get("reason") or ""
        if not isinstance(reason, str) or len(reason) > 10_000:
            return {"error": "'reason' must be text, at most 10,000 characters"}, 400
        # the flagged row's formulas, so the AI fixes inputs instead of overwriting them: Excel's formulas of the row, a
        # cell's formula or, where it has none, the cell itself (AH-160: any item and any length went through)
        formulas = body.get("formulas")
        if formulas is not None and not (isinstance(formulas, list) and len(formulas) == len(body["columns"]) and all(
                _cell(f) and not (isinstance(f, str) and f.startswith("=") and len(f) > EXCEL_FORMULA) for f in formulas)):
            return {"error": f"'formulas' must be a list as long as 'columns', each cell's formula (at most "
                             f"{EXCEL_FORMULA:,} characters) or the cell"}, 400
        memory = body.get("memory")  # AH-143: fixes the user accepted before in this column, kept by the pane on this PC
        # AH-153: as {h, k, o, n}, so the engine can rank them; the old list of texts is refused (pane and engine ship together)
        if memory is not None and not (isinstance(memory, list) and len(memory) <= 20 and all(
                isinstance(m, dict) and set(m) == {"h", "k", "o", "n"} and all(isinstance(v, str) and len(v) <= 60 for v in m.values())
                for m in memory)):
            return {"error": "'memory' must be a list of at most 20 past fixes, each {h, k, o, n} texts of at most 60 characters"}, 400
        if care.distress(intent):  # AH-125: helpline numbers from the engine itself, before any key check or AI call
            return {"explanation": care.MESSAGE, "changes": [], "care": True}
        def verified():
            # AH-231: the guards in suggest_fix only say a change is SAFE; an AI can still offer a wrong value with a
            # confident explanation. The engine's own checks judge the value in the row first (no AI); one they still
            # flag is left out, said the way suggest_fix says every other cell it leaves out
            fix = client.suggest_fix(body["columns"], body["rows"], body["row_index"], body["start_row"],
                                     body["start_col"], reason, intent, formulas, memory=memory)
            bad = checker.unfixed([str(c) for c in body["columns"]], body["rows"], body["row_index"], body["start_row"],
                                  body["start_col"], formulas, fix["changes"], _strength(body))
            if bad:
                fix = {**fix, "changes": [c for c in fix["changes"] if c["cell"] not in bad],
                       "explanation": fix["explanation"] + f" (Left out {', '.join(bad)}: Arcas checked this value "
                                      "and the row still does not look right, so it is not sure. Please fix it by hand.)"}
            return fix
        return ai(verified)

    @app.post("/odd-text")
    def odd_text_route():
        """Optional AI text check: values a different KIND of thing from their column ("London" among products).
        Only category-like text columns (2-50 distinct values) go, as their distinct values - never rows or numbers."""
        body = _sheet()
        df, types, _ = load_from_records(body["columns"], body["rows"])
        cells = {c: df[c].astype(str).str.strip() for c, t in types.items() if t == "text"}
        values = {c: sorted(set(s[(s != "") & ~s.str[:1].isin(list("=+-@"))])) for c, s in cells.items()}
        values = {c: v for c, v in values.items() if 2 <= len(v) <= 50}
        if not values:
            return {"odd": [], "partial": False}

        def found():  # partial: Google gave out before the last batch - asking again sends only what is left
            hits, partial = client.odd_text(values)
            return {"odd": [{"row": int(i), "col": list(df.columns).index(h["column"]), **h}
                            for h in hits for i in df.index[cells[h["column"]] == h["value"]]], "partial": partial}
        return ai(found)

    @app.post("/rules")
    def rules_route():
        """AH-202: optional AI subject rules. Only the sheet's own headers and each column's kind (number, date, text,
        id) go to the AI, never a cell; every rule it names is checked here on every row (engine/rules.py)."""
        body = _sheet()
        df, types, _ = load_from_records(body["columns"], body["rows"])
        heads = rules.headers(body["columns"])
        if not heads:
            return {"rules": [], "rows": [], "sent": 0, "headers": 0}

        def found():
            asked, sent = client.subject_rules([(h, types[df.columns[j]]) for h, j in heads.items()])
            checked, rows = rules.check(df, types, heads, asked)
            return {"rules": checked, "rows": rows, "sent": sent, "headers": len(heads)}
        return ai(found)

    @app.post("/check")
    def check_route():
        """Agent 3: does this fix make the row look right? A full re-scan with the limits the first scan used."""
        body = _sheet()
        i, changes, width = body.get("row_index"), body.get("changes"), len(body["columns"])
        if not (type(i) is int and 0 <= i < len(body["rows"]) and isinstance(changes, list) and 0 < len(changes) <= width and all(
                isinstance(c, dict) and type(c.get("col")) is int and 0 <= c["col"] < width and "value" in c and _cell(c["value"])
                for c in changes)):  # a blank cell is "value": null, never a missing key (that crashed the checker)
            return {"error": "'row_index' and 'changes' [{col, value}] must point inside the table"}, 400
        return checker.check([str(c) for c in body["columns"]], body["rows"], body.get("limits"), i, changes, _strength(body))

    return app


def _ku(**on):
    from cryptography import x509  # here and in make_cert, not at the top: the engine in a page has no cryptography (AH-267)
    names = ("digital_signature", "content_commitment", "key_encipherment", "data_encipherment",
             "key_agreement", "key_cert_sign", "crl_sign", "encipher_only", "decipher_only")
    return x509.KeyUsage(**{n: n in on for n in names})


class _HandshakeInThread(ssl.SSLContext):
    """Werkzeug wraps the LISTENING socket, so each TLS handshake ran in its one accept loop: a single connection that
    never said hello (a port scan, a stuck probe) froze every scan until it hung up. Handshake lazily instead: on the
    first read, in that request's own thread, bounded by WSGIRequestHandler.timeout."""

    def wrap_socket(self, sock, server_side=False, do_handshake_on_connect=True, *args, **kwargs):
        return super().wrap_socket(sock, server_side, False, *args, **kwargs)


def tls_context(crt, key):
    ctx = _HandshakeInThread(ssl.PROTOCOL_TLS_SERVER)
    # TLS 1.2+ said here, not left to this Python's and this OpenSSL's defaults, which nothing held (AH-155)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(crt, key)
    return ctx


def make_cert(folder=HOME, days=5 * 365):
    """HTTPS chain good for 127.0.0.1/localhost ONLY:
    ca.pem   = throwaway CA (Windows trusts this one), name-constrained to localhost/127.0.0.1.
               Its key is never saved, so nothing can ever sign another cert with it.
    cert.pem + key.pem = server cert it signed. Stolen key -> can only pretend to be localhost.
    -> True if a new chain was written (installer must trust ca.pem), False if current one has > 60 days left."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    now = datetime.datetime.now(datetime.timezone.utc)
    try:
        if (folder / "ca.pem").exists() and (folder / "key.pem").exists() and x509.load_pem_x509_certificate(
                (folder / "cert.pem").read_bytes()).not_valid_after_utc > now + datetime.timedelta(days=60):
            return False
    except Exception:  # noqa: S110 - any failure means "make a new one"
        pass  # missing or corrupt -> make a fresh chain
    # P-384, not P-256: Semgrep's insufficient-ec-key-size rule (new in its live packs, 2026-12-12) failed CI on P-256
    ca_key, key = ec.generate_private_key(ec.SECP384R1()), ec.generate_private_key(ec.SECP384R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, CERT_NAME)])
    here = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]

    def build(subject, public_key, *exts):
        b = (x509.CertificateBuilder().subject_name(subject).issuer_name(ca_name).public_key(public_key)
             .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
             .not_valid_after(now + datetime.timedelta(days=days))
             .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False)
             .add_extension(x509.SubjectKeyIdentifier.from_public_key(public_key), False))
        for ext, critical in exts:
            b = b.add_extension(ext, critical)
        return b.sign(ca_key, hashes.SHA256())

    ca = build(ca_name, ca_key.public_key(),
               (x509.BasicConstraints(ca=True, path_length=0), True), (_ku(key_cert_sign=1, crl_sign=1), True),
               (x509.NameConstraints(permitted_subtrees=[x509.DNSName("localhost"),
                                                         x509.IPAddress(ipaddress.ip_network("127.0.0.1/32"))],
                                     excluded_subtrees=None), True))
    leaf = build(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")]), key.public_key(),
                 (x509.SubjectAlternativeName(here), False), (x509.BasicConstraints(ca=False, path_length=None), True),
                 (_ku(digital_signature=1), True), (x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False))
    folder.mkdir(parents=True, exist_ok=True)
    pem = serialization.Encoding.PEM
    (folder / "cert.pem").unlink(missing_ok=True)  # cert.pem = "done" marker: crash mid-write -> regenerated next run
    # key.pem stays a plain PEM file (never sealed like the AI key): Python's ssl loads a key only from a file, and a
    # stolen copy can only pretend to be localhost, since the CA that signed it is name-constrained to it
    sealed.write_private(folder / "key.pem", key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    (folder / "ca.pem").write_bytes(ca.public_bytes(pem))
    (folder / "cert.pem").write_bytes(leaf.public_bytes(pem))
    return True


def version(panel=PANEL):
    """Which engine answers, shown in the pane: 2026-10-15 a laptop still ran a 3-day-old engine, scored a credit sheet
    2 of 279 rows, and nothing on screen said it was old. The exe build writes frontend/version.txt; a checkout asks git."""
    try:
        return (panel / "version.txt").read_text(encoding="utf-8").strip()
    except OSError:
        pass
    try:  # no console flashing up from the hidden (pythonw) engine
        out = subprocess.run(["git", "-C", str(panel.parent), "log", "-1", "--format=%h (%cs)"],  # noqa: S603, S607
                             capture_output=True, text=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return "dev"
    return f"dev {out.stdout.strip()}" if out.returncode == 0 and out.stdout.strip() else "dev"


def _already_running(folder=HOME, port=PORT):
    """Is OUR engine on the port? Only a server holding a cert our CA signed passes - a stranger can't fake it."""
    try:
        ctx = ssl.create_default_context(cafile=str(folder / "ca.pem"))
        # nosemgrep: dynamic-urllib-use-detected - fixed https://127.0.0.1 address, our own CA pinned
        with urllib.request.urlopen(f"https://127.0.0.1:{port}/health", context=ctx, timeout=2) as r:
            return json.load(r).get("status") == "ok"
    except Exception:
        return False


def open_log(folder):
    """A fresh server.log for this run, the run before kept as server.log.1 (AH-106): opened with "w" alone, a crash's
    log was gone at the next logon, before anyone could read it. One older log only, so the folder never grows."""
    try:
        os.replace(folder / "server.log", folder / "server.log.1")
    except OSError:
        pass  # no log yet, or one still held (an engine stopping, a .1 open in an editor): start all the same
    return open(folder / "server.log", "w", encoding="utf-8", errors="replace", buffering=1)


def main():
    if "--cert" in sys.argv:  # installer: exit 3 = new chain written, trust ca.pem
        sys.exit(3 if make_cert() else 0)
    if _already_running():
        print("Arcas engine already running.")
        return
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt":  # AH-140: off Windows the umask left latest-scan.csv, ai-cache and server.log open to every account
        HOME.chmod(0o700)
    if sys.stderr is None:  # pythonw (autostart) has no console: fresh log file each start
        sys.stdout = sys.stderr = open_log(HOME)
    crt, key = HOME / "cert.pem", HOME / "key.pem"
    if not (crt.exists() and key.exists()):
        sys.exit(f"No HTTPS cert in {HOME}. Run install.bat.")
    # every switch Flask would read from the environment or a .env is set here: FLASK_DEBUG=1 on the user's PC turned
    # on the debugger and reloader (AH-87 audit); the engine has no debug mode at all (G1)
    create_app(HOME / "latest-scan.csv").run(host="127.0.0.1", port=PORT, ssl_context=tls_context(crt, key), debug=False,
                                            use_debugger=False, use_reloader=False, load_dotenv=False, threaded=True)


if __name__ == "__main__":
    main()
