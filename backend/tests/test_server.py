import ipaddress
import re
import socket
import ssl
import threading
import time
import tracemalloc
from pathlib import Path

import numpy as np
import pytest
from flask import Flask, Response
from cryptography import x509
from cryptography.x509 import DNSName, IPAddress
from cryptography.x509.verification import PolicyBuilder, Store, VerificationError
from werkzeug.serving import WSGIRequestHandler, make_server
from werkzeug.test import EnvironBuilder

from anomaly_hunter.server import BROKE, _already_running, _JSON, create_app, make_cert, tls_context, version


def test_cert_chain_only_vouches_for_localhost(tmp_path):
    assert make_cert(tmp_path) is True  # new -> installer must trust ca.pem
    assert make_cert(tmp_path) is False  # still valid -> no new trust prompt
    assert sorted(p.name for p in tmp_path.iterdir()) == ["ca.pem", "cert.pem", "key.pem"]  # CA key never saved
    ca = x509.load_pem_x509_certificate((tmp_path / "ca.pem").read_bytes())
    leaf = x509.load_pem_x509_certificate((tmp_path / "cert.pem").read_bytes())
    verifier = lambda name: PolicyBuilder().store(Store([ca])).build_server_verifier(name).verify(leaf, [])
    verifier(DNSName("localhost"))
    verifier(IPAddress(ipaddress.ip_address("127.0.0.1")))
    with pytest.raises(VerificationError):
        verifier(DNSName("example.com"))
    nc = ca.extensions.get_extension_for_class(x509.NameConstraints)
    assert nc.critical and len(nc.value.permitted_subtrees) == 2  # CA can't vouch for any other site

    (tmp_path / "cert.pem").write_text("garbage")  # corrupt -> self-heals instead of blocking install
    assert make_cert(tmp_path) is True
    assert make_cert(tmp_path / "x", days=30) is True and make_cert(tmp_path / "x") is True  # < 60 days -> renew


def test_the_certificate_and_its_ca_use_p384_keys(tmp_path):
    """AH-467: Semgrep's insufficient-ec-key-size rule calls P-256 too small; both keys are P-384, exactly."""
    make_cert(tmp_path)
    for name in ("ca.pem", "cert.pem"):
        assert x509.load_pem_x509_certificate((tmp_path / name).read_bytes()).public_key().curve.name == "secp384r1", name


def live_engine(folder):
    """A real HTTPS engine on a free port, built like main() runs it: threaded, our TLS context. Use this, not a bare
    make_server (single-threaded by default: one stuck client then blocks it whatever the TLS code does)."""
    make_cert(folder)
    srv = make_server("127.0.0.1", 0, create_app(), threaded=True, ssl_context=tls_context(folder / "cert.pem", folder / "key.pem"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_already_running_trusts_only_our_engine(tmp_path):
    srv = live_engine(tmp_path)
    try:
        assert _already_running(tmp_path, srv.server_port)  # real TLS handshake against our CA
        make_cert(tmp_path / "other")
        assert not _already_running(tmp_path / "other", srv.server_port)  # different CA = not us
    finally:
        srv.shutdown()


def test_one_silent_connection_does_not_freeze_the_engine(tmp_path):
    # TLS handshakes ran in Werkzeug's one accept loop: a client that connected and never said hello (a port scan,
    # a stuck probe) hung every scan until it hung up
    srv = live_engine(tmp_path)
    silent = socket.create_connection(("127.0.0.1", srv.server_port))
    try:
        assert _already_running(tmp_path, srv.server_port)  # answers within its 2 s timeout
    finally:
        silent.close()
        srv.shutdown()


def asks(port, folder, *requests):
    """Sends raw requests on one TLS connection and returns the answers' status lines and Connection headers, stopping
    where the engine hung up; an engine that goes quiet for 5 s raises instead. Each next request goes out once the last answer's headers are in and keep the connection,
    while Werkzeug still drains the connection after that answer: Chromium's next request met that drain and was eaten,
    but a client that waited for the whole answer (40 ms of delayed ACK behind it) never did."""
    ctx = ssl.create_default_context(cafile=str(folder / "ca.pem"))
    got = []
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw, ctx.wrap_socket(raw, server_hostname="127.0.0.1") as s:
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        f = s.makefile("rb")
        s.sendall(requests[0])
        for now, after in zip(requests, [*requests[1:], None]):
            try:
                status = f.readline().decode().strip()
                if not status:
                    break
                head = {}
                for line in iter(f.readline, b"\r\n"):
                    if not line:
                        break
                    k, _, v = line.decode().partition(":")
                    head[k.strip().lower()] = v.strip()
                got.append((status, head.get("connection")))
                if after and head.get("connection") != "close":
                    s.sendall(after)
                if not now.startswith(b"HEAD"):
                    f.read(int(head.get("content-length", 0)))
            except TimeoutError:
                raise
            except OSError:
                break
    return got


def test_a_pane_load_asks_for_file_after_file_on_one_connection(tmp_path):
    """AH-348: Werkzeug closed every connection, so one pane load opened 46 new TLS connections for its 46 files and
    reused none, and CI's Windows new-user job hit net::ERR_NO_BUFFER_SPACE loading one of them."""
    srv = live_engine(tmp_path)
    try:
        get = b"GET %s HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
        got = asks(srv.server_port, tmp_path, *[get % path for path in (b"/taskpane.html", b"/app.js", b"/health") * 10], b"HEAD /app.js HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n", get % b"/health")
    finally:
        srv.shutdown()
    assert [status for status, _ in got] == ["HTTP/1.1 200 OK"] * 32, got
    assert all(connection != "close" for _, connection in got), got


def test_a_request_with_a_body_still_closes_its_connection_so_a_body_is_never_read_as_the_next_request(tmp_path):
    """AH-348: a body the app never reads would be read as the next request line on a kept connection, so only a
    GET or HEAD with no body keeps it: a POST, with a body or none, a GET carrying a body that hides a second request
    (behind a second Content-Length too), a client that asked to close, and a broken request after a kept one all close."""
    srv = live_engine(tmp_path)
    hidden = b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
    try:
        posted = asks(srv.server_port, tmp_path, b"POST /health HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 2\r\n\r\n{}", hidden)
        bare = asks(srv.server_port, tmp_path, b"POST /health HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n", hidden)
        doubled = asks(srv.server_port, tmp_path,
                       b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: 0\r\nContent-Length: %d\r\n\r\n" % len(hidden) + hidden)
        asked = asks(srv.server_port, tmp_path, b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n", hidden)
        broken = asks(srv.server_port, tmp_path, hidden, b"GET /health HTTP/1.1\r\n" + b"X: y\r\n" * 101 + b"\r\n")
        smuggled = asks(srv.server_port, tmp_path,
                        b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nContent-Length: %d\r\n\r\n" % len(hidden) + hidden)
        chunked = asks(srv.server_port, tmp_path,
                       b"GET /health HTTP/1.1\r\nHost: 127.0.0.1\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n", hidden)
    finally:
        srv.shutdown()
    for got in (posted, bare, smuggled, chunked, doubled, asked):
        assert len(got) == 1 and got[0][1] == "close", got
    assert [connection for _, connection in broken] == [None, "close"], broken


def test_an_answer_that_breaks_after_its_headers_closes_its_connection_at_once(tmp_path):
    """AH-348 review: Connection: close used to end an answer that broke part way, and a kept connection would leave
    the pane waiting 60 s for bytes that never come, so the engine hangs up the moment an answer breaks."""
    def broken():
        yield b"x" * 10
        raise OSError("the file went away")

    app = create_app()
    app.add_url_rule("/broken", "broken", lambda: Response(broken(), headers={"Content-Length": "100"}))
    make_cert(tmp_path)
    srv = make_server("127.0.0.1", 0, app, threaded=True, ssl_context=tls_context(tmp_path / "cert.pem", tmp_path / "key.pem"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        get = b"GET %s HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n"
        got = asks(srv.server_port, tmp_path, get % b"/broken", get % b"/health")
    finally:
        srv.shutdown()
    assert got == [("HTTP/1.1 200 OK", None)], got


def test_an_answer_cut_short_by_the_pane_is_closed_once(tmp_path):
    """AH-348 review round 2: the broken-answer wrapper closed an answer twice when the pane stopped reading part way,
    so each cleanup an answer asks for on close would have run twice."""
    closed = []
    app = create_app()

    def stream():
        answer = Response(iter([b"a", b"b"]))
        answer.call_on_close(lambda: closed.append(1))
        return answer
    app.add_url_rule("/stream", "stream", stream)
    chunks = app(EnvironBuilder(path="/stream").get_environ(), lambda *_: None)
    next(iter(chunks))
    chunks.close()
    assert closed == [1]


def handshake(port, folder, lowest, highest):
    """The TLS version a client offering only lowest..highest agrees with the engine, or None when refused. The client
    allows the old ciphers (SECLEVEL 0), so a refusal of TLS 1.1 is the engine's, not this test's OpenSSL."""
    ctx = ssl.create_default_context(cafile=str(folder / "ca.pem"))
    ctx.minimum_version, ctx.maximum_version = lowest, highest
    ctx.set_ciphers("DEFAULT:@SECLEVEL=0")
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=5) as raw, ctx.wrap_socket(raw, server_hostname="127.0.0.1") as s:
            return s.version()
    except (ssl.SSLError, OSError):
        return None


@pytest.mark.filterwarnings("ignore:ssl.TLSVersion.TLSv1:DeprecationWarning")
def test_the_engine_speaks_tls_1_2_and_1_3_and_never_anything_older(tmp_path):
    # AH-155: "TLS 1.2+" rested on Python's default for PROTOCOL_TLS_SERVER (1.2 since 3.10) and the system's OpenSSL
    # policy; nothing in the engine said it, and no test offered an older version
    assert tls_context(*_cert(tmp_path)).minimum_version == ssl.TLSVersion.TLSv1_2
    srv = live_engine(tmp_path)
    try:
        v = ssl.TLSVersion
        assert handshake(srv.server_port, tmp_path, v.TLSv1_2, v.TLSv1_2) == "TLSv1.2"
        assert handshake(srv.server_port, tmp_path, v.TLSv1_3, v.TLSv1_3) == "TLSv1.3"
        assert handshake(srv.server_port, tmp_path, v.TLSv1, v.TLSv1_1) is None
    finally:
        srv.shutdown()


def test_a_connection_that_goes_quiet_is_dropped_and_never_holds_a_thread(tmp_path, monkeypatch):
    # AH-155: the 60 s idle limit was held by no test. It is the engine's setting, and it reaches the lazy handshake
    # (the timeout is shortened here, so the test takes 1 s, not 60)
    assert WSGIRequestHandler.timeout == 60
    monkeypatch.setattr(WSGIRequestHandler, "timeout", 1)
    srv = live_engine(tmp_path)
    try:
        with socket.create_connection(("127.0.0.1", srv.server_port), timeout=10) as quiet:
            started = time.monotonic()
            try:
                assert quiet.recv(1) == b""  # the engine hung up
            except ConnectionResetError:
                pass
            assert time.monotonic() - started < 5
    finally:
        srv.shutdown()


def _cert(folder):
    make_cert(folder)
    return folder / "cert.pem", folder / "key.pem"


def test_other_websites_cannot_drive_engine():
    c = client()
    assert c.get("/health", headers={"Origin": "https://evil.example"}).status_code == 403
    assert c.get("/health", headers={"Host": "evil.example:5055"}).status_code == 403  # DNS rebinding
    assert c.get("/health", headers={"Origin": "https://127.0.0.1:5055"}).status_code == 200


def test_the_pane_is_let_in_only_from_the_address_its_manifest_loads_it_from():
    # AH-155: https://localhost:5055 was allowed, but the manifest, the pane and the install use only 127.0.0.1
    c = client()
    assert c.get("/health", headers={"Origin": "https://localhost:5055"}).status_code == 403
    assert c.get("/health", headers={"Origin": "https://127.0.0.1:5055"}).status_code == 200


def make_clean_payload(n=40, seed=0):
    rng = np.random.RandomState(seed)
    columns = ["order", "Amount", "Price"]
    rows = [
        [i + 1, round(float(a), 2), round(float(p), 2)]
        for i, (a, p) in enumerate(zip(rng.normal(100, 5, n), rng.normal(50, 2, n)))
    ]
    return columns, rows


def client():
    return create_app().test_client()


def test_ribbon_icons_are_cacheable_but_panel_code_is_not():
    # Office drops ribbon icons served with no-store/no-cache, so icons must be
    # cacheable while the panel's HTML/JS and API stay no-store (stale-JS guard).
    c = client()
    icon = c.get("/assets/crest4-32.png")
    assert icon.status_code == 200
    assert "no-store" not in icon.headers["Cache-Control"]
    assert "no-cache" not in icon.headers["Cache-Control"]
    assert c.get("/taskpane.html").headers["Cache-Control"] == "no-store"
    assert c.get("/health").headers["Cache-Control"] == "no-store"


# Every icon name a shipped manifest gave Office before today's (1.0.1.0 to 1.0.8.0). Excel keeps drawing the manifest
# it cached first across upgrades: a 1.0.8.0 install showed 1.0.5.0's "Anomaly Hunter" with Office's grey placeholder,
# because mark-*.png was deleted (AH-154). Typed here, never read from git: CI clones shallow. crest2 is 1.0.8.0's (AH-203).
RETIRED_ICONS = ["icon", "logo", "banner", "mark", "crest", "crest2"]


def test_every_ribbon_icon_an_old_cached_manifest_names_is_still_our_crest():
    frontend = Path(__file__).resolve().parents[2] / "frontend"
    manifest = (frontend / "manifest.xml").read_text(encoding="utf-8")
    now = {int(size): path for path, size in re.findall(r'"https://127\.0\.0\.1:5055/(assets/[\w-]+-(\d+)\.png)"', manifest)}
    assert sorted(now) == [16, 32, 64, 80]
    asked = [(f"assets/{old}-{size}.png", size) for old in RETIRED_ICONS for size in now]
    asked += re.findall(r'"https://127\.0\.0\.1:5055/(assets/[^"]*-(\d+)\.png)"', manifest)
    c = client()
    for path, size in asked:
        r = c.get("/" + path)
        assert (r.status_code, r.mimetype) == (200, "image/png"), path
        assert r.data == (frontend / now[int(size)]).read_bytes(), path
        assert r.headers["Cache-Control"] == "public, max-age=86400", path


def office_cache_name(url):
    """The file name Excel gives an image it saved in Wef\\Resources: base64 of the MD5 of the URL in UTF-16LE, '/' as '_'."""
    import base64
    import hashlib
    return base64.b64encode(hashlib.md5(url.encode("utf-16-le"), usedforsecurity=False).digest()).decode().replace("/", "_")


def test_install_writes_todays_crest_over_the_old_icons_excel_already_saved_and_nothing_else(tmp_path, monkeypatch):
    # AH-477: an upgraded ribbon kept the crest2 logo; Excel never fetches an image it saved by URL again, so the server's
    # OLD_ICONS never reached it. Writing today's crest over the saved file did, on a real PC (2026-12-14).
    import inspect
    from anomaly_hunter import app
    assert "refresh_cached_icons()" in inspect.getsource(app.install)
    assert "\\" not in inspect.getsource(app.refresh_cached_icons)  # a backslash path is one odd folder on CI's Linux
    assert office_cache_name("https://127.0.0.1:5055/assets/crest4-32.png") == "5QilBGMamB1Mzf3coUQw6A=="
    assert office_cache_name("https://127.0.0.1:5055/assets/crest4-16.png") == "s_oLv4Kttf2YYcSeKmtUQg=="
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    app.refresh_cached_icons()  # no Wef folder yet: nothing made, nothing raised
    assert list(tmp_path.iterdir()) == []
    res = tmp_path / "Microsoft" / "Office" / "16.0" / "Wef" / "Resources"
    res.mkdir(parents=True)
    stale = res / office_cache_name("https://127.0.0.1:5055/assets/crest2-32.png")
    stale.write_bytes(b"old crest")
    (res / "someone-else.png").write_bytes(b"theirs")
    app.refresh_cached_icons()
    crest = (Path(__file__).resolve().parents[2] / "frontend" / "assets" / "crest4-32.png").read_bytes()
    assert stale.read_bytes() == crest
    assert (res / "someone-else.png").read_bytes() == b"theirs"
    assert sorted(p.name for p in res.iterdir()) == sorted([stale.name, "someone-else.png"])


def test_the_manifest_keeps_the_panes_page_running_for_the_life_of_the_workbook_and_asks_no_excel_for_it():
    # AH-220: Check as you work goes on with the pane closed only in one shared runtime, the pane's own page, kept as long
    # as the workbook. A SharedRuntime requirement would keep Arcas off every Excel without it, where it still checks while
    # the pane is open; a new Version makes Excel read the new manifest (it caches one per Version)
    manifest = (Path(__file__).resolve().parents[2] / "frontend" / "manifest.xml").read_text(encoding="utf-8")
    assert re.findall(r"<Runtime\b[^>]*>", manifest) == ['<Runtime resid="Taskpane.Url" lifetime="long"/>']
    assert re.findall(r'<FunctionFile resid="([^"]+)"/>', manifest) == ["Taskpane.Url"]
    assert "<Requirements>" not in manifest and "SharedRuntime" not in re.sub(r"<!--.*?-->", "", manifest, flags=re.DOTALL)
    assert re.findall(r"<Version>([\d.]+)</Version>", manifest) == ["1.0.12.0"]


def test_the_ribbon_says_what_arcas_gives_you_and_never_calls_it_a_tool():
    manifest = (Path(__file__).resolve().parents[2] / "frontend" / "manifest.xml").read_text(encoding="utf-8")
    assert re.findall(r'<Description DefaultValue="([^"]+)"/>', manifest) == ["Finds mistakes in your sheet and suggests a fix for each. Never deletes data."]
    assert 'id="Tip" DefaultValue="See what Arcas found in this sheet."' in manifest


def test_health():
    resp = client().get("/health")
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["status"] == "ok"
    assert body["ai_available"] is False  # no key, and the relay is off in the test environment


def test_health_names_the_engine_version_and_its_date(tmp_path):
    """2026-10-15: a laptop still ran a 3-day-old engine and scored a credit sheet 2 of 279 rows; nothing showed it."""
    assert re.fullmatch(r"dev [0-9a-f]{7,} \(\d{4}-\d\d-\d\d\)", client().get("/health").get_json()["version"])
    (tmp_path / "version.txt").write_text("v0.1.30 (2026-10-15)\n")  # the exe build writes the release tag
    assert version(tmp_path) == "v0.1.30 (2026-10-15)"
    assert version(tmp_path / "nowhere") == "dev"  # no git, no version file: still answers


def test_scan_clean_data_no_anomalies():
    columns, rows = make_clean_payload()
    resp = client().post("/scan", json={"columns": columns, "rows": rows, "limits": None, "order_by": None})
    assert resp.status_code == 200
    body = resp.get_json()
    assert len(body["rows"]) == len(rows)
    assert body["suggested_limits"] is not None
    assert set(body["suggested_limits"]) == {"Amount", "Price"}  # "order" 1..n is an identifier, not a measurement


def test_scan_flags_planted_outlier():
    columns, rows = make_clean_payload(n=40)
    rows.append([999, 999999, 50])
    resp = client().post("/scan", json={
        "columns": columns,
        "rows": rows,
        "limits": {"Amount": [80, 120, 0, 10000]},
        "order_by": None,
    })
    assert resp.status_code == 200
    body = resp.get_json()
    assert body["limits"]["Amount"] == [80, 120, 0, 10000]  # the saved limit wins over the suggestion
    last = body["rows"][-1]
    assert last["severity"] in ("Medium", "High")
    assert last["bucket"] == "Irregularities"


def test_scan_handles_duplicate_and_blank_column_headers():
    # Regression: a real user's spreadsheet had repeated/blank header cells.
    # load_from_records built the DataFrame with duplicate column labels, so
    # df[name] returned a DataFrame instead of a Series and any Series-only
    # call (.str, .isna() chains) crashed with "'DataFrame' object has no
    # attribute 'str'". Found against a real user's own file, not synthetic data.
    columns = ["Notes", "Amount", "Notes", ""]
    rows = [["a", 10, "x", ""], ["b", 11, "y", ""], ["c", 9, "z", ""]]
    resp = client().post("/scan", json={"columns": columns, "rows": rows, "limits": None, "order_by": None})
    assert resp.status_code == 200
    assert len(resp.get_json()["rows"]) == len(rows)


def test_scan_flags_duplicate_row_via_in_memory_path():
    # Regression: hygiene.duplicates() used to assume a source_file column,
    # which load_from_records (the server's in-memory path) never adds —
    # caught live via a real Excel click-through, not by any prior test here.
    columns, rows = make_clean_payload(n=40)
    rows.append(list(rows[4]))  # exact duplicate of row index 4
    resp = client().post("/scan", json={"columns": columns, "rows": rows, "limits": None, "order_by": None})
    assert resp.status_code == 200
    last = resp.get_json()["rows"][-1]
    assert last["bucket"] == "Duplicates"
    assert "Duplicate of row" in last["reason"]


def test_scan_rejects_malformed_body():
    resp = client().post("/scan", json={"columns": ["a", "b"], "rows": [[1]]})
    assert resp.status_code == 400
    assert "error" in resp.get_json()


def test_scan_rejects_non_json_body():
    resp = client().post("/scan", data="not json", content_type="text/plain")
    assert resp.status_code == 400


def test_every_link_and_file_the_pane_pages_use_is_served():
    # the pane's Privacy and Support links, and every file its pages load, must open from the engine (a missing one
    # is a blank page in Excel's pane with nothing on screen to say why); same-page anchors must exist too
    from pathlib import Path
    pane = Path(__file__).resolve().parents[2] / "frontend"
    c = client()
    for page in ("taskpane.html", "privacy.html", "support.html"):
        html = (pane / page).read_text(encoding="utf-8")
        r = c.get(f"/{page}")
        assert r.status_code == 200 and "text/html" in r.content_type and r.headers["Content-Security-Policy"], page
        links = re.findall(r'(?:href|src)="([^"]+)"', html) + [s.split()[0] for s in re.findall(r'srcset="([^"]+)"', html)]
        for link in {u for u in links if not re.match(r"https?://|tel:|mailto:", u)}:  # tel: and mailto: (John's phone, AH-125, and email, AH-134) are no file
            target, _, anchor = link.partition("#")
            if target:
                assert c.get(f"/{target}").status_code == 200, (page, link)
            if anchor:
                assert f'id="{anchor}"' in (pane / (target or page)).read_text(encoding="utf-8"), (page, link)
    assert {"privacy.html", "support.html"} <= set(re.findall(r'href="([a-z]+\.html)"', (pane / "taskpane.html").read_text(encoding="utf-8")))


def test_each_scan_overwrites_the_power_bi_csv(tmp_path):
    import pandas as pd
    out = tmp_path / "latest-scan.csv"
    c = create_app(out).test_client()
    columns, rows = make_clean_payload(n=40)
    for n in (40, 30):  # second scan replaces the first, never appends
        assert c.post("/scan", json={"columns": columns, "rows": rows[:n], "power_bi": True}).status_code == 200
        got = pd.read_csv(out, encoding="utf-8-sig")
        assert len(got) == n and list(got.columns) == ["Excel Row", *columns, "Severity", "Bucket", "Reason",
                                                       "Suggested Fix", "Magnitude", "Status"]  # powerbi/README.md's schema
    assert not (tmp_path / "latest-scan.csv.tmp").exists()
    # the user's own "Severity" column is kept; ours gets a clear name instead of overwriting it
    rows = [[f"T{i}", 10 + i % 5, "Open"] for i in range(40)]
    assert c.post("/scan", json={"columns": ["Ticket", "Amount", "Severity"], "rows": rows, "power_bi": True}).status_code == 200
    got = pd.read_csv(out, encoding="utf-8-sig")
    assert (got["Severity"] == "Open").all() and "Anomaly Hunter Severity" in got.columns


def test_numbers_spanning_huge_ranges_still_scan():
    rows = [[f"r{i}", 1e-100 if i < 10 else 1e99] for i in range(21)]
    assert scan({"columns": ["Name", "Amt"], "rows": rows}).status_code == 200


# ---- Batch 1: bad input gets a clear 400, never a crash; odd values never crash a scan ----

GOOD = [[f"n{i}", 50 + i % 7] for i in range(40)]


def scan(body, raw=None):
    c = create_app().test_client()
    return c.post("/scan", data=raw, content_type="application/json") if raw else c.post("/scan", json=body)


@pytest.mark.parametrize("raw", [
    '{"columns":["A"],"rows":[[NaN]]}', '{"columns":["A"],"rows":[[Infinity]]}', '{"columns":["A"],"rows":[[{"x":1}]]}',
    '{"columns":["A"],"rows":[[[1,2]]]}', '{"columns":["A","B"],"rows":[["a",1]],"limits":"x"}',
    '{"columns":["A","B"],"rows":[["a",1]],"limits":[1,2]}', '{"columns":["A","B"],"rows":[["a",1]],"limits":{"B":[1,2,3]}}',
    '{"columns":["A","B"],"rows":[["a",1]],"limits":{"B":["1",2,3,4]}}', '{"columns":["A","B"],"rows":[["a",1]],"order_by":"Nope"}',
    '{"columns":["A","B"],"rows":[["a",1]],"order_by":["A"]}', '{"columns":["A","B"],"rows":[["a",1]],"limits":{"B":[150,50,200,20]}}'])
def test_bad_input_is_a_clear_400(raw):
    r = scan(None, raw)
    assert r.status_code == 400 and r.get_json()["error"] and "pandas" not in r.get_json()["error"]


def test_a_body_nested_too_deep_is_a_clear_400():
    deep = "[" * 33 + "]" * 33
    for raw in (deep, '{"columns":["A"],"rows":' + deep + "}", "[" * 100000 + "]" * 100000):
        r = scan(None, raw)
        assert r.status_code == 400 and r.get_json()["error"]
    with pytest.raises(ValueError):
        _JSON(Flask("x")).loads(deep.encode())


def test_the_depth_count_takes_time_linear_in_the_body_even_for_a_crafted_one():
    parse = _JSON(Flask("x")).loads
    for raw in ('"' + '\\"' * 50_000, "[]" * 2_000_000, "[" * 2_000_000):
        start = time.perf_counter()
        with pytest.raises(ValueError):
            parse(raw)
        assert time.perf_counter() - start < 2, raw[:4]


def test_a_body_nested_past_the_limit_across_slices_is_refused():
    parse = _JSON(Flask("x")).loads
    for raw in ("[" * 20 + " " * 2_000_000 + "[" * 13, '{"a":[' + "[" * 20 + "x" * 1_500_000 + "[" * 12 + "]" * 33 + "}"):
        with pytest.raises(ValueError, match="nested too deeply"):
            parse(raw)


def test_the_app_itself_refuses_a_body_nested_past_the_limit():
    with pytest.raises(ValueError):
        create_app().json.loads("[" * 33 + "]" * 33)


@pytest.mark.parametrize("make", [
    lambda: '{"columns":["A"],"rows":[["' + '\\"' * 4_000_000 + '"]]}', lambda: "[" * 8_000_000, lambda: "[]" * 4_000_000,
    lambda: '{"a":"' + 'a\\"' * 2_700_000 + '"}'], ids=["escaped quotes", "openers", "pairs", "gaps between escapes"])
def test_the_depth_count_needs_memory_by_the_slice_not_by_the_body(make):
    parse, body = _JSON(Flask("x")).loads, make()
    tracemalloc.start()
    before = tracemalloc.get_traced_memory()[0]
    tracemalloc.reset_peak()
    try:
        parse(body)
    except ValueError:
        pass
    extra = tracemalloc.get_traced_memory()[1] - before
    tracemalloc.stop()
    assert extra < 24 * 2**20, f"{extra:,} extra bytes for a {len(body):,}-byte body"


def test_a_body_nested_exactly_to_the_limit_is_still_read_and_brackets_in_text_are_not_levels():
    parse = _JSON(Flask("x")).loads
    assert parse("[" * 32 + "]" * 32)
    assert parse('{"a":"' + "[" * 100 + '\\"' + "{" * 100 + '"}') == {"a": "[" * 100 + '"' + "{" * 100}
    assert parse(('{"k":' * 32 + "1" + "}" * 32).encode("utf-16"))


def test_brackets_in_a_text_are_not_levels_when_a_slice_ends_inside_the_text_or_between_a_backslash_and_its_quote():
    parse, inner = _JSON(Flask("x")).loads, "[" * 100 + "{" * 100
    long_text = '{"a":"' + "x" * 2_100_000 + inner + '"}'
    split_escape = '{"a":"' + "x" * ((1 << 20) - 7) + '\\"' + inner + '"}'
    assert parse(long_text)["a"].endswith(inner)
    open_tail = '{"a":"' + "x" * ((1 << 20) - 200) + "[" * 100 + "y" * 300 + '"}'
    assert parse(open_tail)["a"].endswith("y")
    assert parse(split_escape)["a"].endswith('"' + inner)


@pytest.mark.parametrize("cols,rows", [
    (["Name"], [["a"], ["b"], ["c"]]),  # no number column at all
    (["Name", "Amt"], GOOD[:39] + [["x", "inf"]]), (["Name", "Amt"], GOOD[:39] + [["x", "-Infinity"]]),
    (["Name", "Amt"], GOOD[:39] + [["x", 1e160]]),
    (["Dept", "Dept", "Dept.1", "Amt"], [["a", "b", "c", 50 + i % 7] for i in range(40)])])  # names collide after de-dup
def test_odd_sheets_scan_without_crashing(cols, rows):
    r = scan({"columns": cols, "rows": rows, "limits": None, "order_by": None})
    assert r.status_code == 200, r.get_json()
    import json
    json.loads(r.get_data(as_text=True), parse_constant=lambda c: pytest.fail(f"bare {c} in JSON"))  # Power BI needs strict JSON


def test_a_huge_or_infinite_value_is_flagged_as_unusable():
    for bad in ("inf", 1e160):
        rows = scan({"columns": ["Name", "Amt"], "rows": GOOD[:39] + [["x", bad]]}).get_json()["rows"]
        assert rows[39]["severity"] and "Amt" in rows[39]["reason"], rows[39]


def test_duplicate_headers_stay_distinct_after_dedup():
    from anomaly_hunter.engine.load import load_from_records
    df, _, _ = load_from_records(["Dept", "Dept", "Dept.1"], [["a", "b", "c"]])
    assert list(df.columns) == ["Dept", "Dept.1", "Dept.1.1"]  # same rule as the panel's tableFromGrid


def test_an_engine_bug_is_logged_not_leaked(monkeypatch):
    import anomaly_hunter.agents.scan_agent as srv  # the scan moved into Agent 1
    monkeypatch.setattr(srv, "score", lambda *a: (_ for _ in ()).throw(RuntimeError("pandas internal detail")))
    r = scan({"columns": ["Name", "Amt"], "rows": GOOD})
    assert r.status_code == 500 and r.get_json() == {"error": BROKE}


def test_a_huge_whole_number_is_a_value_not_a_crash():
    r = scan({"columns": ["Name", "Amt"], "rows": GOOD[:39] + [["x", int("9" * 400)]]})
    assert r.status_code == 200 and r.get_json()["rows"][39]["severity"]
    r = scan({"columns": ["Name", "Amt"], "rows": GOOD, "limits": {"Amt": [int("9" * 400), None, None, None]}})
    assert r.status_code == 400


def test_column_names_must_be_text_or_numbers_and_numeric_headers_work():
    assert scan({"columns": [{"x": 1}, "b"], "rows": [[1, 2], [2, 1]]}).status_code == 400
    rows = [[f"2024-01-{1 + i % 28:02d}", 50 + i % 7] for i in range(40)]
    r = scan({"columns": [2024, "b"], "rows": rows, "order_by": 2024})  # a year as a header, used to sort
    assert r.status_code == 200, r.get_json()


def test_first_scan_uses_suggested_limits_at_once_and_saved_limits_win():
    # no stop at a limits table: the first scan already flags past the suggested limits
    c = client()
    rows = [[f"n{i}", 50 + i % 7] for i in range(60)] + [["typo", 5000]]
    body = c.post("/scan", json={"columns": ["Name", "Amt"], "rows": rows, "limits": None}).get_json()
    assert body["rows"][60]["severity"] in ("Medium", "High") and "Amt weird limit" in body["rows"][60]["reason"]
    assert body["limits"]["Amt"] == body["suggested_limits"]["Amt"]
    body = c.post("/scan", json={"columns": ["Name", "Amt"], "rows": rows, "limits": {"Amt": [None, None, None, 9999]}}).get_json()
    assert body["limits"]["Amt"] == [None, None, None, 9999] and "weird limit" not in body["rows"][60]["reason"]


def test_a_flood_of_long_urls_leaves_the_log_small_but_engine_errors_still_reach_it(tmp_path, caplog):
    # stress test 2026-10-16: Werkzeug logged every request line in full, a refused one too - a 60 KB URL wrote 60 KB to
    # server.log (about 600 MB a minute at flood rate, until a restart). A web page's <img> GET carries no Origin, so it
    # isn't refused either. Only errors are kept: the log is the engine's own error log (PRIVACY.md)
    import logging
    import ssl as _ssl
    import urllib.request
    srv = live_engine(tmp_path)
    ctx = _ssl.create_default_context(cafile=str(tmp_path / "ca.pem"))
    caplog.set_level(logging.DEBUG)
    try:
        for origin in (None, "https://evil.example"):
            for _ in range(5):
                req = urllib.request.Request(f"https://127.0.0.1:{srv.server_port}/health?" + "a" * 60000,
                                             headers={"Origin": origin} if origin else {})
                try:
                    urllib.request.urlopen(req, context=ctx, timeout=5).read()  # noqa: S310 - our own test engine
                except urllib.error.HTTPError:
                    pass
    finally:
        srv.shutdown()
    assert sum(len(r.getMessage()) for r in caplog.records if r.name == "werkzeug") < 2000
    app = create_app()
    app.logger.error("an engine error")  # the app's own errors are untouched
    assert any(r.getMessage() == "an engine error" for r in caplog.records)


def test_two_scans_at_once_publish_one_whole_power_bi_file_never_an_error(tmp_path, monkeypatch, caplog):
    # stress test 2026-10-16: two workbooks scanning together shared one temp file: one replace found it gone
    # ("could not write") and a file could mix both sheets. One write at a time
    import time
    import pandas as pd
    real = pd.DataFrame.to_csv

    def slow(self, *a, **k):
        out = real(self, *a, **k)
        time.sleep(0.3)  # both scans sit between writing the temp file and replacing the real one
        return out
    monkeypatch.setattr(pd.DataFrame, "to_csv", slow)
    csv_path = tmp_path / "latest-scan.csv"
    app = create_app(csv_path)
    sheets = [make_clean_payload(n=40, seed=s) for s in (1, 2)]
    threads = [threading.Thread(target=lambda c=c, r=r: app.test_client().post("/scan", json={"columns": c, "rows": r, "power_bi": True}))
               for c, r in sheets]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not any("could not write" in r.getMessage() for r in caplog.records)
    body = csv_path.read_text(encoding="utf-8-sig")
    assert body.count("\n") == 41 and not list(tmp_path.glob("*.tmp"))


def test_the_power_bi_copy_is_kept_only_when_turned_on_and_removed_when_turned_off(tmp_path):
    # John, 2026-10-16: the plain-text copy of the whole sheet was written on every scan, Power BI or not. Opt-in now:
    # the pane's "Save each scan for Power BI" (off unless turned on) sends power_bi; off removes an old copy too
    out = tmp_path / "latest-scan.csv"
    out.write_text("an old copy of a sheet", encoding="utf-8")
    c = create_app(out).test_client()
    columns, rows = make_clean_payload(n=40)
    assert c.post("/scan", json={"columns": columns, "rows": rows}).status_code == 200
    assert not out.exists()
    assert c.post("/scan", json={"columns": columns, "rows": rows, "power_bi": True}).status_code == 200 and out.exists()
    assert c.post("/scan", json={"columns": columns, "rows": rows, "power_bi": False}).status_code == 200 and not out.exists()
    assert c.post("/scan", json={"columns": columns, "rows": rows, "power_bi": "yes"}).status_code == 400


def test_a_new_engine_start_keeps_the_last_runs_log_as_server_log_1(tmp_path):
    # AH-106: each start opened server.log with "w", so the log of a crash was gone at the next logon, before anyone
    # could read it. The run before is kept as server.log.1 (one only: the folder never grows).
    from anomaly_hunter.server import open_log
    log = open_log(tmp_path)
    log.write("first run\n")
    log.close()
    log = open_log(tmp_path)
    log.write("second run\n")
    log.close()
    assert (tmp_path / "server.log.1").read_text(encoding="utf-8") == "first run\n"
    assert (tmp_path / "server.log").read_text(encoding="utf-8") == "second run\n"
    open_log(tmp_path).close()  # a third start replaces the older .1
    assert (tmp_path / "server.log.1").read_text(encoding="utf-8") == "second run\n"
    assert (tmp_path / "server.log").read_text(encoding="utf-8") == ""


def test_a_log_that_cannot_be_moved_aside_still_lets_the_engine_start(tmp_path, monkeypatch):
    # a log still held by a stopped engine's last moment, or a .1 the user opened: the engine starts all the same
    import os

    from anomaly_hunter.server import open_log
    (tmp_path / "server.log").write_text("kept\n", encoding="utf-8")

    def held(*a):
        raise PermissionError("in use")
    monkeypatch.setattr(os, "replace", held)
    log = open_log(tmp_path)
    log.write("new run\n")
    log.close()
    assert (tmp_path / "server.log").read_text(encoding="utf-8") == "new run\n"


def test_eight_people_scanning_the_same_sheet_at_once_all_get_the_same_whole_answer(tmp_path, caplog):
    # AH-124 (John's 20 before going public, "simultaneous users"): the engine is one per PC, but several workbooks or
    # a double-click can post /scan together, and pandas, the detectors and the fairness report share module state.
    # Eight at once, through the real threaded HTTPS engine: each a 200, each the very rows one scan alone gives, and
    # not one exception in the log
    import json
    import logging
    import ssl as _ssl
    import urllib.request
    from concurrent.futures import ThreadPoolExecutor
    columns, rows = make_clean_payload(200)
    rows[50][1] = 1000.0  # one x10 slip, so the rows carry a reason to compare
    alone = client().post("/scan", json={"columns": columns, "rows": rows}).get_json()["rows"]
    assert any(r["severity"] for r in alone)
    srv = live_engine(tmp_path)
    ctx = _ssl.create_default_context(cafile=str(tmp_path / "ca.pem"))
    caplog.set_level(logging.DEBUG)
    start = threading.Barrier(8)
    data = json.dumps({"columns": columns, "rows": rows}).encode()

    def one(_):
        req = urllib.request.Request(f"https://127.0.0.1:{srv.server_port}/scan", data, {"Content-Type": "application/json"})
        start.wait(timeout=30)  # all eight leave together
        with urllib.request.urlopen(req, context=ctx, timeout=120) as r:  # noqa: S310 - our own test engine
            return r.status, json.load(r)["rows"]

    try:
        with ThreadPoolExecutor(8) as pool:
            answers = list(pool.map(one, range(8)))
    finally:
        srv.shutdown()
    assert [status for status, _ in answers] == [200] * 8
    assert all(got == alone for _, got in answers)
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR or r.exc_info], caplog.text
