import http.client
import socket
import ssl
import time

from werkzeug.serving import WSGIRequestHandler

from test_server import live_engine

# AH-278: every answer closed its connection, so loading the pane's ~40 files opened ~40 TCP+TLS connections, and on the
# Windows runner Chromium got net::ERR_NO_BUFFER_SPACE on one of them about 1 run in 10: the pane never started. A
# request with no body leaves nothing to drain, so only that kind keeps its connection; everything else still closes


def secure(port):
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    return http.client.HTTPSConnection("127.0.0.1", port, timeout=10, context=ctx)


def get(conn, path="/health"):
    conn.request("GET", path)
    r = conn.getresponse()
    r.read()
    return r


def test_files_are_fetched_one_after_another_on_one_connection(tmp_path):
    srv = live_engine(tmp_path)
    try:
        conn = secure(srv.server_port)
        first = get(conn)
        sock = conn.sock
        second = get(conn, "/taskpane.html")
        assert (first.status, second.status) == (200, 200)
        assert not first.will_close and not second.will_close and conn.sock is sock
    finally:
        srv.shutdown()


def test_a_post_closes_its_connection_as_before(tmp_path):
    srv = live_engine(tmp_path)
    try:
        conn = secure(srv.server_port)
        conn.request("POST", "/scan", body="{}", headers={"Content-Type": "application/json"})
        r = conn.getresponse()
        r.read()
        assert r.will_close
    finally:
        srv.shutdown()


def test_a_get_that_carries_a_body_closes_so_the_body_is_never_read_as_the_next_request(tmp_path):
    srv = live_engine(tmp_path)
    try:
        conn = secure(srv.server_port)
        conn.request("GET", "/health", body="GET /health HTTP/1.1\r\n\r\n")
        r = conn.getresponse()
        r.read()
        assert r.will_close
    finally:
        srv.shutdown()


def test_a_client_that_asks_to_close_is_answered_with_close(tmp_path):
    srv = live_engine(tmp_path)
    try:
        conn = secure(srv.server_port)
        conn.request("GET", "/health", headers={"Connection": "close"})
        r = conn.getresponse()
        r.read()
        assert r.will_close
    finally:
        srv.shutdown()


def test_an_http_1_0_client_is_hung_up_on_after_its_answer(tmp_path):
    srv = live_engine(tmp_path)
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        with socket.create_connection(("127.0.0.1", srv.server_port), timeout=10) as raw, ctx.wrap_socket(raw) as s:
            s.sendall(b"GET /health HTTP/1.0\r\n\r\n")
            seen = b""
            while chunk := s.recv(4096):
                seen += chunk
        assert seen.startswith(b"HTTP/1.") and b'"status"' in seen
    finally:
        srv.shutdown()


def test_a_kept_connection_that_goes_quiet_is_dropped_and_never_holds_a_thread(tmp_path, monkeypatch):
    monkeypatch.setattr(WSGIRequestHandler, "timeout", 1)
    srv = live_engine(tmp_path)
    try:
        conn = secure(srv.server_port)
        get(conn)
        started = time.monotonic()
        try:
            assert conn.sock.recv(1) == b""
        except ConnectionResetError:
            pass
        assert time.monotonic() - started < 5
    finally:
        srv.shutdown()
