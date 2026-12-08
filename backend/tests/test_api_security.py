"""API security checks CI runs on every push: what a generic scanner (ZAP) can't know about this engine."""
import base64
import json

import pytest
from test_fix import BODY, gemini_stub
from werkzeug.serving import WSGIRequestHandler

from anomaly_hunter import server
from anomaly_hunter.ai import client
from anomaly_hunter.server import create_app

CANARY = "AIzaCANARY-not-a-real-key-123"  # if this ever shows up in a response, the key leaked
APP = create_app()
ROUTES = sorted({(r.rule.replace("<path:filename>", "taskpane.html"), m)
                 for r in APP.url_map.iter_rules() for m in r.methods - {"HEAD", "OPTIONS"}})


@pytest.mark.parametrize("path,method", ROUTES)
def test_every_route_refuses_other_websites(path, method):
    """New routes are covered automatically: the list comes from Flask, not from this file."""
    c = APP.test_client()
    for h in ({"Origin": "https://evil.example"}, {"Origin": "null"}, {"Host": "evil.example:5055"}):
        assert c.open(path, method=method, headers=h, json={}).status_code == 403, h


# shapes the fuzzer can't generate (it sends well-formed JSON): not JSON, the wrong JSON type, nested past Python's
# parser (was a 500 on every route), a number past Python's 4300-digit limit
HOSTILE = ["{bad", "[]", "null", '"x"', "[" * 100000 + "]" * 100000, '{"columns":["A"],"rows":[[' + "9" * 5000 + "]]}"]


@pytest.mark.parametrize("path", sorted({p for p, m in ROUTES if m == "POST"}))
def test_every_post_route_answers_a_hostile_body_with_a_clear_4xx(path, monkeypatch):
    """New routes are covered automatically, like the test above."""
    monkeypatch.setattr(client, "api_key_configured", lambda: True)  # AI routes check the body before the key
    c = APP.test_client()
    for raw in HOSTILE:
        r = c.post(path, data=raw, content_type="application/json")
        assert 400 <= r.status_code < 500 and r.is_json, (path, raw[:20], r.status_code)


@pytest.mark.parametrize("path", ["/../pyproject.toml", "/%2e%2e/pyproject.toml", "/..%2fpyproject.toml",
                                  "/../backend/anomaly_hunter/ai/client.py", "/C:/Windows/win.ini",
                                  "/admin", "/debug", "/console", "/login", "/users/1", "/.env", "/.git/config",
                                  "/server.log", "/gemini-key.txt", "/invite-code.txt"])
def test_no_file_outside_the_pane_is_served(path):
    r = APP.test_client().get(path)
    assert r.status_code in (400, 404) and b"dependencies" not in r.data and b"GEMINI" not in r.data


# AH-284: nothing the caller writes (a link, a cookie, a token, a forwarding header) makes it the admin or the pane
FAKE_JWT = ".".join(base64.urlsafe_b64encode(json.dumps(p).encode()).rstrip(b"=").decode()
                    for p in ({"alg": "none", "typ": "JWT"}, {"sub": "admin", "role": "admin"})) + "."
SHEET = {"columns": ["Name", "Qty"], "rows": [["a", 1], ["b", 2], ["c", 3], ["d", 2], ["e", 1], ["f", 2]]}
MAGIC = "?admin=1&debug=true&role=admin"
ADMIN_LOOKING = dict.fromkeys(["role", "is_admin", "admin", "user_id", "debug"], "admin") | {"is_admin": 1}


@pytest.mark.parametrize("path,method", ROUTES)
def test_no_magic_word_gets_another_website_in(path, method):
    c = APP.test_client()
    claims = {"Cookie": "session=admin; role=admin", "Authorization": f"Bearer {FAKE_JWT}"}
    forwarded = {"X-Forwarded-Host": "127.0.0.1:5055", "X-Forwarded-For": "127.0.0.1"}
    tries = [(path + MAGIC, {"Origin": "https://evil.example"}),
             (path, {"Origin": "https://evil.example", **claims}),
             (path, {"Origin": "https://evil.example", **forwarded}),
             (path, {"Host": "evil.example", "X-Forwarded-Host": "127.0.0.1:5055"})]
    for url, headers in tries:
        assert c.open(url, method=method, headers=headers, json=SHEET).status_code == 403, (url, headers)
    r = c.open(path, method=method, headers={"Origin": "https://evil.example"}, json={**SHEET, **ADMIN_LOOKING})
    assert r.status_code == 403, "a body that says is_admin"


@pytest.mark.parametrize("path,method", ROUTES)
def test_the_pane_gets_the_same_answer_whatever_admin_looking_extras_come_along(path, method):
    def ask(url, headers=None, extra=None):
        r = APP.test_client().open(url, method=method, headers=headers or {}, json={**SHEET, **(extra or {})})
        assert "Set-Cookie" not in r.headers, url
        return r.status_code, r.get_data()
    plain = ask(path)
    for url, headers, extra in [(path + MAGIC, None, None),
                                (path, {"Cookie": "session=admin; role=admin"}, None),
                                (path, {"Authorization": f"Bearer {FAKE_JWT}"}, None),
                                (path, {"X-HTTP-Method-Override": "DELETE", "X-Original-URL": "/admin"}, None),
                                (path, None, ADMIN_LOOKING)]:
        assert ask(url, headers, extra) == plain, (url, headers, extra)


@pytest.mark.parametrize("status", [400, 401, 403, 404, 429, 500])
def test_the_key_never_comes_back_even_when_google_echoes_it(monkeypatch, tmp_path, status):
    gemini_stub(monkeypatch, tmp_path, status=status, error=f"API key not valid: {CANARY}")
    c = create_app().test_client()
    responses = [c.post("/key", json={"key": CANARY}), c.post("/fix", json=BODY), c.get("/health"), c.post("/fix", json={})]
    client.KEY_FILE.write_text(CANARY, encoding="utf-8")  # a key that is saved, whatever Google said
    responses += [c.post("/fix", json=BODY), c.get("/health"), c.post("/key", json={"key": "bad key!"})]
    for r in responses:
        assert CANARY not in r.get_data(as_text=True) and CANARY not in str(r.headers)


def test_an_unexpected_ai_error_never_echoes_the_providers_text(monkeypatch):
    # 2026-10-15 audit: an error from the AI's own library went to the pane as-is. AH-241: the engine's last catch is
    # now the only door for a provider's text, and our own words (a limit, a refusal) still pass through unchanged
    monkeypatch.setattr(client, "api_key_configured", lambda: True)
    for err in (RuntimeError(f"proxy said {CANARY}"), KeyError(CANARY), OSError(f"upstream said {CANARY}")):
        def boom(*a, err=err, **k):
            raise err
        monkeypatch.setattr(client, "suggest_fix", boom)
        r = create_app().test_client().post("/fix", json=BODY)
        assert r.status_code == 502 and "Ask AI hit a problem" in r.get_json()["error"]
        assert CANARY not in r.get_data(as_text=True)
    monkeypatch.setattr(client, "suggest_fix", lambda *a, **k: (_ for _ in ()).throw(client.Limit("Used up for today.", "day")))
    r = create_app().test_client().post("/fix", json=BODY)
    assert r.status_code == 502 and r.get_json() == {"error": "Used up for today.", "limit": "day"}


def test_a_key_the_provider_echoes_never_reaches_server_log_or_the_answer(monkeypatch, tmp_path, caplog, capsys):
    # AH-124: the answers were held to it, the log was not. server.log is this PC's plain text file the user may attach
    # to a support message, and a provider's error went in whole (logger.exception): "upstream said <the key>"
    import logging
    caplog.set_level(logging.DEBUG)
    gemini_stub(monkeypatch, tmp_path, status=401, error=f"API key not valid: {CANARY}")
    client.KEY_FILE.write_text(CANARY, encoding="utf-8")  # the key in use, which Google quotes back
    c = create_app().test_client()
    answers = [c.post("/fix", json=BODY), c.post("/key", json={"key": CANARY})]
    # the key stays in use: a provider's error that quotes it must be blanked in the log, whoever raised it
    for err in (RuntimeError(f"upstream said {CANARY}"), RuntimeError(f"a bug that quotes {CANARY}")):
        def boom(*a, err=err, **k):
            raise err
        monkeypatch.setattr(client, "suggest_fix", boom)
        answers.append(c.post("/fix", json=BODY))
    assert all(400 <= r.status_code < 600 for r in answers[2:])
    for r in answers:
        assert CANARY not in r.get_data(as_text=True), r.get_data(as_text=True)
    logged = caplog.text + "".join(capsys.readouterr())
    assert "upstream said" in logged and "a bug that quotes" in logged, logged  # the details are still kept
    assert CANARY not in logged, logged


@pytest.mark.parametrize("route,module,name", [("/scan", "scan_agent", "scan"), ("/check", "checker", "check")])
def test_an_engine_bug_answers_our_words_and_logs_its_traceback_without_the_key(monkeypatch, caplog, route, module, name):
    # AH-160: these routes caught every error themselves, a copy of the engine-wide 500 handler: the answer and the log
    # must be the same through that handler alone
    import logging
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(client, "secrets", lambda: [CANARY])

    def boom(*a, **k):
        raise RuntimeError(f"a bug that quotes {CANARY}")
    monkeypatch.setattr(getattr(server, module), name, boom)
    rows = [["a", 1], ["b", 2]]
    r = create_app().test_client().post(route, json={"columns": ["Name", "Amt"], "rows": rows, "row_index": 0,
                                                     "changes": [{"col": 1, "value": 3}], "column": "Amt"})
    assert r.status_code == 500 and r.get_json() == {"error": server.BROKE}
    logged = [x for x in caplog.records if x.name == create_app().logger.name and x.levelno == logging.ERROR]
    assert len(logged) == 1 and "Traceback" in logged[0].getMessage() and "a bug that quotes [the AI key]" in logged[0].getMessage()
    assert CANARY not in caplog.text


def test_invite_code_is_only_ever_sent_over_https(monkeypatch):
    client.INVITE_FILE.write_text("inv_" + "a" * 24, encoding="utf-8")
    for url, ok in [("https://anomaly-hunter-relay.example.workers.dev", True), ("http://relay.example", False),
                    ("file:///C:/x", False), ("ftp://relay.example", False), ("", False)]:
        monkeypatch.setattr(client, "RELAY_URL", url)
        assert (client.provider() == "relay") is ok, url


def test_a_scan_never_sends_anything_to_google_even_with_a_key_saved(monkeypatch):
    # PRIVACY.md: "Nothing is sent anywhere unless you turn on AI help" - and then only on a click. Until 2026-10-16
    # this held only because of how the code was laid out: every check is offline pandas, the AI is for meaning.
    client.KEY_FILE.write_text(CANARY, encoding="utf-8")
    client.INVITE_FILE.write_text("inv_" + "a" * 24, encoding="utf-8")
    monkeypatch.setattr(client, "RELAY_URL", "https://relay.example")
    calls = []
    monkeypatch.setattr(client.urllib.request, "urlopen", lambda *a, **k: calls.append(a) or 1 / 0)
    rows = [["Pen", "East", 10 + k % 3, "F" if k % 2 else "M"] for k in range(60)] + [["Pen", "Londn", 500, "M"], ["Desk", "", "12O", "F"]]
    r = APP.test_client().post("/scan", json={"columns": ["Item", "Region", "Units", "Sex"], "rows": rows, "limits": {}})
    assert r.status_code == 200 and r.get_json()["rows"] and calls == []


def test_safe_headers_on_every_answer():
    c = APP.test_client()
    for r in (c.get("/health"), c.get("/taskpane.html"), c.get("/assets/crest4-16.png"), c.post("/scan", data="x"), c.get("/nope"),
              c.options("/scan", headers={"Origin": "https://evil.example"})):
        assert r.headers["X-Content-Type-Options"] == "nosniff"
        # AH-87 audit: a link out of the pane (Google's key page, the website) never carries the engine's address or path
        assert r.headers["Referrer-Policy"] == "no-referrer"
        # exact string: loosening it (say 'unsafe-inline' or a new host) must be a deliberate, re-tested change
        assert r.headers["Content-Security-Policy"] == (
            "default-src 'self'; script-src 'self' https://appsforoffice.microsoft.com; object-src 'none'; "
            "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
    assert WSGIRequestHandler.version_string(None) == "Arcas"  # the real server's Server header (ZAP checks it live)


def test_every_error_is_json_never_a_framework_html_page():
    """ZAP's active scan: 404/405 came back as Werkzeug's HTML page - unlike every other answer, and it names the framework."""
    c = APP.test_client()
    for r in (c.get("/WEB-INF/web.xml"), c.get("/nope.php?x=1"), c.get("/scan"), c.delete("/health"), c.put("/key")):
        assert r.status_code in (404, 405) and r.is_json and isinstance(r.get_json().get("error"), str), (r.status_code, r.data[:80])
        assert b"<html" not in r.data.lower() and b"werkzeug" not in r.data.lower()


SHEET = {"columns": ["Item", "Units"], "rows": [[f"Pen {k}", 10 + k % 5] for k in range(30)]}


def test_power_bi_csv_never_carries_a_live_formula(tmp_path):
    """OWASP CSV injection: a cell starting = + - @ (or tab/CR, or full-width forms) runs as a formula when the
    CSV is opened in Excel. Partial protection: OWASP notes the apostrophe may not survive a save and reopen."""
    out = tmp_path / "s.csv"
    rows = SHEET["rows"] + [["=cmd|' /C calc'!A0", 12], ["@SUM(1)", 11], ["＝1+1", 10], ["-5 items", 13]]
    r = create_app(scan_csv=out).test_client().post("/scan", json={**SHEET, "rows": rows, "power_bi": True})
    assert r.status_code == 200
    text = out.read_text(encoding="utf-8-sig")
    assert "'=cmd" in text and "'@SUM" in text and "'＝1+1" in text and "\n=cmd" not in text
    assert '\n2,"Pen 0",10,' in text  # numbers stay numbers (no apostrophe, no quotes); text is quoted


def test_a_semicolon_before_a_formula_never_splits_the_power_bi_csv(tmp_path):
    # 2026-10-15 audit: powerbi.inert only guards the start of a field. Excel in a ";" locale (DE, FR, NL) splits an
    # unquoted "Pen;=cmd|..." into a second cell that starts with "=" and runs. Quoted text can't be split.
    out = tmp_path / "s.csv"
    rows = SHEET["rows"] + [["Pen;=cmd|' /C calc'!A0", 12]]
    r = create_app(scan_csv=out).test_client().post("/scan", json={**SHEET, "rows": rows, "power_bi": True})
    assert r.status_code == 200
    text = out.read_text(encoding="utf-8-sig")
    assert "\"Pen;=cmd|' /C calc'!A0\"" in text and "\nPen;" not in text
    assert "\"Pen;=cmd|' /C calc'!A0\",12," in text  # numbers stay numbers


def test_an_odd_character_never_turns_a_scan_into_a_500(tmp_path):
    raw = json.dumps({**SHEET, "rows": SHEET["rows"] + [["ab\ud800", 12]], "power_bi": True})  # a lone surrogate, valid JSON
    r = create_app(scan_csv=tmp_path / "s.csv").test_client().post("/scan", data=raw, content_type="application/json")
    assert r.status_code == 200


def test_a_number_too_big_for_a_float_never_turns_a_scan_into_a_500(tmp_path):
    # a 309-digit whole number is a valid (flagged) value, but the Power BI CSV's DataFrame can't hold it as a float
    rows = SHEET["rows"] + [["Pen", 10 ** 309]]
    r = create_app(scan_csv=tmp_path / "s.csv").test_client().post("/scan", json={**SHEET, "rows": rows, "power_bi": True})
    assert r.status_code == 200


def test_a_huge_body_is_refused_before_it_is_read():
    app = create_app()
    app.config["MAX_CONTENT_LENGTH"] = 1000
    r = app.test_client().post("/scan", data=json.dumps({**SHEET, "rows": SHEET["rows"] * 5}), content_type="application/json")
    assert r.status_code == 413 and r.is_json and "error" in r.get_json()
    assert create_app().config["MAX_CONTENT_LENGTH"] == 256 * 1024 * 1024  # a 20 MB real sheet still fits


def test_a_body_right_at_the_size_cap_is_read_one_byte_over_it_is_refused_and_a_20_mb_sheet_fits():
    # AH-155: only the constant was pinned, and only a body far past a lowered cap was sent
    app = create_app()
    app.config["MAX_CONTENT_LENGTH"] = 1000
    at = lambda n: app.test_client().post("/scan", data=b" " * n, content_type="application/json").status_code
    assert at(1000) == 400 and at(1001) == 413  # read (and not JSON), then refused unread
    # the real cap: a body the size of a 2M-cell sheet (~20 MB measured) is read, never a 413
    r = APP.test_client().post("/scan", data=b" " * 20_000_000, content_type="application/json")
    assert r.status_code == 400 and "columns" in r.get_json()["error"]


def test_a_scan_of_exactly_the_most_cells_the_pane_sends_is_taken(monkeypatch):
    # AH-155: the cap was tested only one past it, so ">=" for ">" refused the pane's largest scan with every test green
    monkeypatch.setattr(server, "MAX_CELLS", 10)
    assert APP.test_client().post("/scan", json={"columns": ["a"], "rows": [[k] for k in range(10)]}).status_code == 200


def test_more_cells_than_the_pane_ever_sends_is_a_clear_400(monkeypatch):
    monkeypatch.setattr(server, "MAX_CELLS", 10)
    r = APP.test_client().post("/scan", json={"columns": ["a"], "rows": [[k] for k in range(11)]})
    assert r.status_code == 400 and "too many cells" in r.get_json()["error"]


def test_more_columns_than_excel_has_is_a_clear_400_before_any_scan():
    # AH-140 audit: with rows [] the cell cap is 0, so 500,000 column names in a 4 MB body held a thread for hours
    import time
    started = time.monotonic()
    r = APP.test_client().post("/scan", json={"columns": [f"c{k}" for k in range(16_385)], "rows": []})
    assert r.status_code == 400 and r.is_json and "too many columns" in r.get_json()["error"]
    assert time.monotonic() - started < 5
    assert "too many columns" not in (server._bad({"columns": [f"c{k}" for k in range(16_384)], "rows": []}) or "")


def test_every_workflow_action_is_pinned_to_a_commit():
    # 2026-10-15 audit: the release job (contents: write) publishes the exe every new user downloads. A tag like
    # @v8 can be moved to other code; a 40-hex commit can't. Bump one by re-resolving its tag with git ls-remote.
    import pathlib
    import re
    workflows = pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows"
    uses = [(f.name, m) for f in sorted(workflows.glob("*.yml")) for m in re.findall(r"uses:\s*(\S+)", f.read_text())]
    assert uses, "no workflow steps found"
    loose = [(name, u) for name, u in uses if not re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", u)]
    assert not loose, loose


def test_every_job_that_runs_the_website_test_itself_or_through_mutate_py_pins_the_same_node_before_it():
    import pathlib
    import re

    import yaml
    workflows = pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows"
    versions, jobs = set(), set()
    for f in sorted(workflows.glob("*.yml")):
        for job, body in yaml.safe_load(f.read_text())["jobs"].items():
            steps = body.get("steps", [])
            for at in [i for i, s in enumerate(steps) if re.search(r"test_site\.mjs|tools/mutate\.py(?![^\n]*--stale)", s.get("run", ""))]:
                jobs.add((f.name, job))
                nodes = [s for s in steps[:at] if str(s.get("uses", "")).startswith("actions/setup-node@")]
                assert nodes, f"{f.name} {job}: no setup-node before the website test"
                assert re.fullmatch(r"actions/setup-node@[0-9a-f]{40}", nodes[-1]["uses"]), (f.name, job)
                version = str(nodes[-1].get("with", {}).get("node-version"))
                assert re.fullmatch(r"\d+\.\d+\.\d+", version), (f.name, job, version)
                versions.add(version)
    assert jobs == {("pages.yml", "build"), ("security.yml", "checks"), ("security.yml", "mutation")}, jobs
    assert len(versions) == 1, versions


def test_the_web_parity_job_pins_the_same_node_as_the_website_test_before_it_runs_node():
    import pathlib
    import re

    import yaml
    workflows = pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows"
    jobs = {f.name: yaml.safe_load(f.read_text())["jobs"] for f in sorted(workflows.glob("*.yml"))}
    pinned = {
        str(s["with"]["node-version"])
        for name, job in (("pages.yml", "build"), ("security.yml", "checks"))
        for s in jobs[name][job]["steps"]
        if str(s.get("uses", "")).startswith("actions/setup-node@")
    }
    assert len(pinned) == 1, pinned
    steps = jobs["security.yml"]["web-parity"]["steps"]
    first = next(i for i, s in enumerate(steps) if re.search(r"(^|\s)node\s", s.get("run", "")))
    nodes = [s for s in steps[:first] if str(s.get("uses", "")).startswith("actions/setup-node@")]
    assert nodes, "web-parity: no setup-node before its first node step"
    assert re.fullmatch(r"actions/setup-node@[0-9a-f]{40}", nodes[-1]["uses"]), nodes[-1]["uses"]
    assert {str(nodes[-1]["with"]["node-version"])} == pinned


def test_dependabot_proposes_newer_commits_for_the_pinned_github_actions_every_week():
    import pathlib

    import yaml
    path = pathlib.Path(__file__).resolve().parents[2] / ".github" / "dependabot.yml"
    assert path.is_file(), "no .github/dependabot.yml: nothing proposes a newer commit for an action pinned by sha"
    config = yaml.safe_load(path.read_text())
    updates = [u for u in config["updates"] if u["package-ecosystem"] == "github-actions" and u["directory"] == "/"]
    assert len(updates) == 1, updates
    assert updates[0]["schedule"]["interval"] == "weekly", updates[0]


def test_a_merge_reaches_the_release_job_and_nothing_else_does():
    # AH-266: since the merge robot (GITHUB_TOKEN merges fire no push workflows) dispatches build-exe.yml itself, the
    # release job's `github.event_name == 'push'` was false on every merge, and the public download sat at the
    # 26 Nov build. The chain is checked as behaviour: the robot's event, the event the build accepts, and the
    # release job's own condition read term by term, so a loosened branch or a wrong event cannot pass.
    import ast
    import os
    import pathlib
    import re
    import subprocess
    import yaml
    flows = pathlib.Path(__file__).resolve().parents[2] / ".github" / "workflows"
    robot = (flows / "agent-automerge.yml").read_text(encoding="utf-8")
    build = yaml.safe_load((flows / "build-exe.yml").read_text(encoding="utf-8"))
    after = re.search(r'AFTER_MERGE:\s*"([^"]*)"', robot).group(1).split()
    assert "build-exe.yml" in after
    assert re.search(r'gh workflow run "\$w" --ref "\$BASE"', robot)  # on the base branch, a workflow_dispatch event
    assert "workflow_dispatch" in build[True]  # PyYAML reads the key `on` as True

    cond = build["jobs"]["release"]["if"]
    def read(expr, **names):
        # GitHub's `==` ignores case, and `&&` / `||` give back a value, not a bool: read them that way
        py = expr.replace("&&", " and ").replace("||", " or ").replace("github.", "")

        def walk(n):
            if isinstance(n, ast.BoolOp) and isinstance(n.op, (ast.And, ast.Or)):
                value = None
                for v in n.values:
                    value = walk(v)
                    if bool(value) != isinstance(n.op, ast.And):
                        break
                return value
            if isinstance(n, ast.Compare) and len(n.ops) == 1 and isinstance(n.ops[0], ast.Eq):
                return str(walk(n.left)).lower() == str(walk(n.comparators[0])).lower()
            if isinstance(n, ast.Name) and n.id in names:
                return names[n.id]
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                return n.value
            raise AssertionError(f"the rule uses something this test does not read: {ast.dump(n)}")
        return walk(ast.parse(py.strip(), mode="eval").body)

    # the publish step refuses to run off any ref but main, spelled exactly (the `if` above is case-blind)
    script = next(st["run"] for st in build["jobs"]["release"]["steps"] if st.get("name", "").startswith("Publish"))
    lines = script.splitlines()
    guard = [k for k, line in enumerate(lines) if "GITHUB_REF" in line]
    assert len(guard) == 1 and guard[0] < next(k for k, line in enumerate(lines) if "gh release create" in line)

    def publishes(event, ref):
        if not read(cond, event_name=event, ref=ref):
            return False
        kept = subprocess.run(["bash", "-c", lines[guard[0]]], env={"GITHUB_REF": ref, "PATH": os.environ["PATH"]},
                              capture_output=True)
        return kept.returncode == 0
    assert re.fullmatch(r"(?:github\.event_name|github\.ref|'[^']*'|==|&&|\|\||\(|\)|\s)+", cond), cond
    main = "refs/heads/main"
    assert publishes("push", main)
    assert publishes("workflow_dispatch", main)
    for event in ("push", "workflow_dispatch", "pull_request", "schedule"):
        for ref in ("refs/heads/claude/ah-1", "refs/heads/main2", "refs/heads/MAIN", "refs/tags/v1", "refs/pull/5/merge"):
            assert not publishes(event, ref), (event, ref)
            if ref != "refs/heads/MAIN":  # the if alone holds every other branch out too, the guard is its second lock
                assert not read(cond, event_name=event, ref=ref), (event, ref)
    assert not publishes("pull_request", main)
    assert not publishes("schedule", main)

    # AH-266: each merge now publishes, and main's runs take 8 to 14 minutes: two merges minutes apart could finish
    # out of order and the OLDER build become `--latest`. Main's runs share one group: a running one is never
    # cancelled, a waiting one gives way to a newer one. Any other ref keeps a group of its own, so pull-request
    # branches behave as before.
    lock = build["concurrency"]
    assert lock["cancel-in-progress"] is False
    expr = re.fullmatch(r"\$\{\{\s*(.*?)\s*\}\}", lock["group"]).group(1)
    assert re.fullmatch(r"(?:github\.ref|github\.run_id|'[^']*'|==|&&|\|\||\(|\)|\s)+", expr), expr
    groups = [read(expr, ref=main, run_id=n) for n in (1, 2)]
    assert groups[0] == groups[1]
    others = [read(expr, ref=ref, run_id=n) for ref, n in (("refs/heads/claude/ah-1", 3), ("refs/heads/claude/ah-1", 4),
                                                           ("refs/heads/main2", 5), ("refs/pull/5/merge", 6))]
    assert len(set(others)) == 4 and groups[0] not in others

    release = build["jobs"]["release"]
    assert set(release["needs"]) == {"exe", "new-user"}
    writers = [name for name, job in build["jobs"].items() if job.get("permissions", {}).get("contents") == "write"]
    assert writers == ["release"]


def test_every_release_is_installed_from_the_website_link_like_a_tester():
    # AH-355: the new-user job installs the build artifact, never what a stranger gets. After each release a tester job
    # reads the live site, follows its Download link, checks the file is the tag just published, installs it and
    # fixes a broken ledger in the pane, and keeps the pictures.
    import pathlib
    import yaml
    root = pathlib.Path(__file__).resolve().parents[2]
    build = yaml.safe_load((root / ".github" / "workflows" / "build-exe.yml").read_text(encoding="utf-8"))
    jobs = build["jobs"]
    assert "tester" in jobs, "no tester job: nothing proves the website's link gives today's build"
    tester, release = jobs["tester"], jobs["release"]
    assert tester["needs"] == "release" and tester["if"] == release["if"]
    assert tester["runs-on"] == "windows-latest"
    assert release["outputs"]["tag"] == "${{ steps.publish.outputs.tag }}"
    assert any(st.get("id") == "publish" for st in release["steps"])
    text = "\n".join(st.get("run", "") for st in tester["steps"])
    download = next(st["run"] for st in tester["steps"] if st.get("name", "").startswith("Download Arcas.exe"))
    assert "tester_download.py" in download and "$LASTEXITCODE" in download.split("tester_download.py")[1], \
        "the download is not proved by tools/tester_download.py, or its failure does not stop the job"
    assert any(st.get("env", {}).get("TAG") == "${{ needs.release.outputs.tag }}" for st in tester["steps"])
    assert "$latest -ne $env:TAG" in text
    assert "run.mjs ledger" in text
    steps = [st.get("name", "") for st in tester["steps"]]
    assert steps.index("No Python on this PC, like a stranger's") > [i for i, n in enumerate(steps) if n.startswith("Download Arcas.exe")][0], \
        "Python is hidden before the download script runs"
    both = [n for n, j in jobs.items() if "double-click.ps1" in "\n".join(st.get("run", "") for st in j["steps"])]
    assert sorted(both) == ["new-user", "tester"], "the double-click step lives in packaging/double-click.ps1, used by both jobs"
    uploads = [st for st in tester["steps"] if str(st.get("uses", "")).startswith("actions/upload-artifact")]
    assert [st["with"]["name"] for st in uploads] == ["tester-proof"]
    assert "ledger" in (root / "e2e" / "all.sh").read_text(encoding="utf-8")


def test_the_daily_probe_checks_the_public_website_and_the_download_link():
    # AH-124 (John's 20 before going public, "uptime"): the relay was probed every day, the website and Arcas.exe
    # never, so a broken Pages deploy or a release without its exe would have waited for a user to say so. Every
    # page the support link and the install steps point to, and the download (its redirect to GitHub's file host
    # followed), each a 2xx or the run fails; a hung host is cut off and tried once more
    import pathlib
    import re
    import yaml
    root = pathlib.Path(__file__).resolve().parents[2]
    flow = yaml.safe_load((root / ".github" / "workflows" / "relay-live.yml").read_text(encoding="utf-8"))
    assert "schedule" in flow[True]  # PyYAML reads the key `on` as True
    site = "https://ricepillow3000.github.io/Arcas/"
    urls = [site, site + "privacy.html", site + "support.html", site + "terms.html",
            "https://github.com/ricepillow3000/Arcas/releases/latest/download/Arcas.exe"]
    runs = [" ".join(str(step.get("run", "")).split()) for job in flow["jobs"].values() for step in job["steps"]]
    for url in urls:
        probe = [r for r in runs if "curl -fsSIL" in r and url in r.split()]
        assert probe, f"no daily curl -fsSIL for {url}"
        assert all(re.search(r"--max-time \d+", r) and "--retry 1" in r for r in probe), probe


def test_every_gate_tools_check_runs_also_runs_in_ci():
    # council review 2026-10-16: main's ruleset needs 0 approvals and the accuracy benches (no harmful fix, no new
    # Medium+ false alarm) ran only in tools/check.py on a PC - an agent's PR could merge fixes that overwrite good cells
    import pathlib
    import sys
    root = pathlib.Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "tools"))
    import check
    ci = " ".join(" ".join(f.read_text().split()) for f in (root / ".github" / "workflows").glob("*.yml"))
    words = {"-m pytest": "pytest", "-m ruff": "ruff", "-m pip_audit": "pip-audit"}
    missing = []
    for name, cmd in check.LAYERS:
        if name == "CI workflows parse":  # GitHub parses them itself: a broken file shows as a failed run
            continue
        step = " ".join(cmd[1:] if cmd[0] == check.PY else cmd)
        for a, b in words.items():
            step = step.replace(a, b)
        if step not in ci:
            missing.append(step)
    assert not missing, missing


def test_every_installed_package_is_pinned_by_constraints_txt(tmp_path, monkeypatch):
    # council review 2026-10-16: ~45 indirect packages were unpinned - scikit-learn 1.9.1, pulled in by pyod, broke every
    # Windows install (2026-10-11), and any new release (or a hijacked one) would ship to every user unreviewed
    import pathlib
    import shutil
    import sys
    root = pathlib.Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(root / "tools"))
    import pinned
    assert pinned.problems() == []
    shutil.copy(root / "pyproject.toml", tmp_path)
    (tmp_path / "constraints.txt").write_text("\n".join(line for line in (root / "constraints.txt").read_text().splitlines()
                                                         if not line.startswith("numpy==")))
    monkeypatch.setattr(pinned, "ROOT", tmp_path)
    assert any(p.startswith("numpy ") and "not pinned" in p for p in pinned.problems())


@pytest.mark.parametrize("key", ["AIzaGOODkey123", "inv_" + "a" * 24, ""])
def test_a_key_that_cannot_be_saved_gets_our_own_words_never_a_500(monkeypatch, tmp_path, key):
    # AH-13 sweep: a full disk, a locked file or a folder where the key file goes made /key a 500 in Werkzeug's words
    monkeypatch.setattr(client, "check_key", lambda k: (True, "Key works."))
    (tmp_path / "blocked").mkdir()
    monkeypatch.setattr(client, "KEY_FILE", tmp_path / "blocked")  # a folder: every write or unlink of it fails
    monkeypatch.setattr(client, "INVITE_FILE", tmp_path / "blocked")
    r = create_app().test_client().post("/key", json={"key": key})
    assert r.status_code == 503 and "this PC" in r.get_json()["error"] and "internal error" not in r.get_json()["error"]


def test_an_unexpected_engine_error_answers_in_our_own_words(monkeypatch):
    # a bug anywhere still answers like the rest of the engine, never Werkzeug's "The server encountered an internal error"
    monkeypatch.setattr(client, "provider", lambda: 1 / 0)
    r = create_app().test_client().get("/health")
    assert r.status_code == 500 and r.get_json() == {"error": server.BROKE}


def test_the_workbook_repointer_never_writes_over_its_source_even_with_asserts_off(tmp_path):
    # AH-13 sweep: its only guard was an assert, which python -O removes: the same path in and out truncated the
    # workbook while it was being read
    import subprocess
    import sys
    import zipfile
    from pathlib import Path
    book = tmp_path / "Book.xlsx"
    with zipfile.ZipFile(book, "w") as z:
        z.writestr("xl/webextensions/webextension1.xml", b"C:\\excel-anomaly-hunter\\panel")
    before = book.read_bytes()
    tool = Path(__file__).resolve().parents[2] / "tools" / "repoint_workbook.py"
    for same in (str(book), str(book).upper()):
        r = subprocess.run([sys.executable, "-O", str(tool), str(book), same], capture_output=True, text=True, timeout=60)
        assert r.returncode != 0 and "copy" in (r.stdout + r.stderr) and book.read_bytes() == before, same


def test_the_workbook_repointer_never_writes_over_its_source_through_a_hard_link(tmp_path):
    # AH-13 reconvene 1 (Agent 2's review): a hard link, or a Windows 8.3 short name, is the same file under another
    # name, so comparing paths let it through and python -O truncated the source (BadZipFile). Asked of the file system now.
    import os
    import subprocess
    import sys
    import zipfile
    from pathlib import Path
    book = tmp_path / "Book.xlsx"
    with zipfile.ZipFile(book, "w") as z:
        z.writestr("xl/webextensions/webextension1.xml", b"C:\\excel-anomaly-hunter\\panel")
    before = book.read_bytes()
    link = tmp_path / "link.xlsx"
    os.link(book, link)
    tool = Path(__file__).resolve().parents[2] / "tools" / "repoint_workbook.py"
    r = subprocess.run([sys.executable, "-O", str(tool), str(book), str(link)], capture_output=True, text=True, timeout=60)
    assert r.returncode != 0 and "copy" in (r.stdout + r.stderr) and book.read_bytes() == before
    zipfile.ZipFile(book).testzip()  # still a whole workbook
    copy = tmp_path / "Copy.xlsx"  # a real copy (a new file) still works
    r = subprocess.run([sys.executable, "-O", str(tool), str(book), str(copy)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0 and b"excel-anomaly-hunter\\frontend" in zipfile.ZipFile(copy).read("xl/webextensions/webextension1.xml")


def test_an_environment_variable_can_never_turn_on_the_debugger(monkeypatch, tmp_path):
    # AH-87 audit: Flask reads FLASK_DEBUG when it builds the app and again in app.run(), and a .env beside the engine
    # too, so one variable on the user's PC turned on Werkzeug's debugger and reloader: a debug switch (G1), and HTML
    # tracebacks in place of our JSON
    import werkzeug.serving
    monkeypatch.setenv("FLASK_DEBUG", "1")
    monkeypatch.setenv("FLASK_ENV", "development")
    monkeypatch.setenv("FLASK_SKIP_DOTENV", "0")
    app = create_app()
    assert app.debug is False
    monkeypatch.setattr(client, "provider", lambda: 1 / 0)  # a bug: our JSON words, never the debugger's page
    r = app.test_client().get("/health")
    assert r.status_code == 500 and r.get_json() == {"error": server.BROKE}
    server.make_cert(tmp_path)
    monkeypatch.setattr(server, "HOME", tmp_path)
    monkeypatch.setattr(server, "_already_running", lambda: False)
    monkeypatch.setattr(server.sys, "argv", ["serve"])
    started = []
    monkeypatch.setattr(werkzeug.serving, "run_simple", lambda host, port, wsgi, **kw: started.append((host, port, wsgi, kw)))
    server.main()
    [(host, port, wsgi, kw)] = started  # nothing listens: the stub is the server
    assert port == server.PORT
    assert host == "127.0.0.1" and wsgi.debug is False
    assert kw["use_debugger"] is False and kw["use_reloader"] is False and kw["threaded"] is True


def test_a_cross_site_preflight_is_refused_on_every_route():
    # AH-87 audit: OPTIONS was left out of ROUTES, so nothing proved a browser's CORS preflight from another website
    # is turned away: a 403 with no Access-Control-Allow-Origin, so the browser never sends the real request
    c = APP.test_client()
    paths = sorted({p for p, _ in ROUTES})
    assert "/scan" in paths
    for path in paths:
        for origin in ("https://evil.example", "null"):
            r = c.options(path, headers={"Origin": origin, "Access-Control-Request-Method": "POST",
                                         "Access-Control-Request-Headers": "content-type"})
            assert r.status_code == 403, (path, origin, r.status_code)
            assert not any(h.lower().startswith("access-control-allow") for h, _ in r.headers), (path, r.headers)


def _planted_sheet(n=200):
    rows = [[f"Pen {k % 7}", ["East", "West", "North"][k % 3], 10 + k % 5, round(2.5 + (k % 4) * 0.25, 2), "F" if k % 2 else "M"]
            for k in range(n)]
    rows[40][2] = 1000        # a x100 slip
    rows[90][1] = "Wset"      # a misspelling
    rows[120][2] = "12O"      # text in a number column
    rows[150] = list(rows[149])  # a duplicate row
    return {"columns": ["Item", "Region", "Units", "Price", "Sex"], "rows": rows}


def test_a_scan_never_opens_a_connection_off_this_pc(monkeypatch):
    # the website, README and pane say a scan never leaves your PC: until AH-87 only Google's client was stubbed
    # (test above), so a new library reaching the internet (a telemetry ping, a model download) would pass unseen.
    # Every way out of the process - a socket's connect, a ready-made connection, urllib - fails the scan here
    import socket
    import urllib.request
    tried = []

    def refuse(*a, **k):
        tried.append(a[1:2] or a[:1])
        raise OSError("a scan tried to open a connection")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    c = APP.test_client()
    assert c.get("/health").status_code == 200
    for strength in (5, 10):
        r = c.post("/scan", json={**_planted_sheet(), "strength": strength, "limits": {}})
        assert r.status_code == 200, r.get_json()
        flagged = {i for i, row in enumerate(r.get_json()["rows"]) if row["severity"]}
        assert {40, 90, 120} <= flagged, (strength, sorted(flagged))
        assert r.get_json()["fairness"], strength  # the people sheet's report ran too, offline
    assert tried == []


@pytest.mark.skipif(__import__("os").name == "nt", reason="Windows: %LOCALAPPDATA%'s own ACL is the user's alone")
def test_the_ai_key_the_invite_code_and_the_tls_key_are_readable_only_by_their_owner(monkeypatch, tmp_path):
    # AH-87 audit: on Linux and a Mac (`serve`) they were written with the default umask, 0644: any other account on
    # the machine could read the Google key, spend the invite's share, or pretend to be the engine
    import os
    old = os.umask(0o022)
    try:
        monkeypatch.setattr(client, "check_key", lambda k: (True, "Key works."))
        c = create_app().test_client()
        assert c.post("/key", json={"key": "AIzaMadeUpTestKey123"}).status_code == 200  # gitleaks:allow - made-up
        assert c.post("/key", json={"key": "inv_" + "b" * 24}).status_code == 200
        server.make_cert(tmp_path / "tls")
        for f in (client.KEY_FILE, client.INVITE_FILE, tmp_path / "tls" / "key.pem"):
            assert f.stat().st_mode & 0o077 == 0, (f.name, oct(f.stat().st_mode))
        # rewriting a file that was already 0644 tightens it too (an install from before this fix)
        client.KEY_FILE.chmod(0o644)
        assert c.post("/key", json={"key": "AIzaMadeUpTestKey456"}).status_code == 200  # gitleaks:allow - made-up
        assert client.KEY_FILE.stat().st_mode & 0o077 == 0
    finally:
        os.umask(old)


@pytest.mark.skipif(__import__("os").name == "nt", reason="Windows: %LOCALAPPDATA%'s own ACL is the user's alone")
def test_the_engines_data_folder_is_open_only_to_its_owner(monkeypatch, tmp_path):
    # AH-140 audit: off Windows the folder took the default umask, so latest-scan.csv (the whole sheet), the AI answer
    # cache and server.log were readable by every account on the machine; an older 0755 folder is tightened at start
    import os
    home = tmp_path / "AnomalyHunter"
    monkeypatch.setattr(server, "HOME", home)
    monkeypatch.setattr(server, "_already_running", lambda *a, **k: False)
    monkeypatch.setattr(server.sys, "argv", ["serve"])
    old = os.umask(0o022)
    try:
        for _ in range(2):
            with pytest.raises(SystemExit):  # no cert here: main() stops before it serves
                server.main()
            assert home.stat().st_mode & 0o077 == 0, oct(home.stat().st_mode)
            home.chmod(0o755)
    finally:
        os.umask(old)


def test_a_secret_file_is_born_readable_only_by_its_owner_never_open_for_a_moment(monkeypatch, tmp_path):
    # AH-155: the fchmod after the create hid a create mode of 0644, so the end state above was the same while the key
    # sat readable by every account from its creation to that fchmod
    import os
    from anomaly_hunter import sealed
    modes, real = [], os.open
    monkeypatch.setattr(os, "open", lambda path, flags, mode=0o777: modes.append(mode) or real(path, flags, mode))
    sealed.write_private(tmp_path / "gemini-key.txt", "AIzaMadeUpTestKey789")  # gitleaks:allow - made-up
    assert modes == [0o600]


def _fake_dpapi(monkeypatch):
    """Windows' DPAPI as a test can run it anywhere: sealing ties the bytes to this account, and a blob from another
    account (or a damaged one) is refused, the way CryptUnprotectData refuses it."""
    from anomaly_hunter import sealed

    def protect(data):
        return b"this-account:" + data[::-1]

    def unprotect(blob):
        if not blob.startswith(b"this-account:"):
            raise OSError("DPAPI refused the blob")
        return blob.removeprefix(b"this-account:")[::-1]
    monkeypatch.setattr(sealed, "SEAL", (protect, unprotect))
    return sealed


def test_on_windows_the_saved_key_and_invite_code_are_sealed_and_never_plain_text(monkeypatch):
    # AH-104: gemini-key.txt and invite-code.txt were plain text: a backup, a synced folder or another program that
    # copied the file carried a working key. Sealed with DPAPI, the bytes work only for this Windows account.
    sealed = _fake_dpapi(monkeypatch)
    monkeypatch.setattr(client, "check_key", lambda k: (True, "Key works."))
    monkeypatch.setattr(client, "RELAY_URL", "https://relay.example")
    c = create_app().test_client()
    invite, key = "inv_" + "c" * 24, "AIzaMadeUpSealedKey789"  # gitleaks:allow - made-up
    assert c.post("/key", json={"key": invite}).get_json()["ai_provider"] == "relay"
    assert c.post("/key", json={"key": key}).get_json()["ai_provider"] == "gemini"
    for f, plain in ((client.INVITE_FILE, invite), (client.KEY_FILE, key)):
        raw = f.read_bytes()
        assert raw.startswith(sealed.PREFIX) and plain.encode() not in raw and plain[::-1].encode() not in raw, f.name
    assert client.invite_code() == invite and client.gemini_key() == key


def test_a_key_an_older_version_saved_in_plain_text_still_works_and_is_sealed_at_its_first_read(monkeypatch):
    # AH-104: an update must keep the user's key: install.bat and every release before this one wrote plain text
    sealed = _fake_dpapi(monkeypatch)
    monkeypatch.setattr(client, "RELAY_URL", "https://relay.example")
    client.INVITE_FILE.write_text("inv_" + "d" * 24 + "\r\n", encoding="utf-8")
    assert client.provider() == "relay" and client.invite_code() == "inv_" + "d" * 24
    raw = client.INVITE_FILE.read_bytes()
    assert raw.startswith(sealed.PREFIX) and b"dddd" not in raw
    assert client.invite_code() == "inv_" + "d" * 24  # and read back sealed


def test_a_sealed_key_this_account_cannot_open_reads_as_no_key_never_an_engine_error(monkeypatch):
    # a file copied from another account or PC, or a damaged one: no key and no invite (AI help is the free tier,
    # AH-151), and the pane can save a new key
    sealed = _fake_dpapi(monkeypatch)
    monkeypatch.setattr(client, "RELAY_URL", "https://relay.example")
    for junk in (b"other-account:yek", b"not base64 at all \xff", b"", b"\x00" * 9):
        client.KEY_FILE.write_bytes(sealed.PREFIX + junk)
        client.INVITE_FILE.write_bytes(sealed.PREFIX + junk)
        r = create_app().test_client().get("/health")
        assert r.status_code == 200 and r.get_json()["ai_provider"] == "free", junk
    assert client.KEY_FILE.read_bytes() == sealed.PREFIX + b"\x00" * 9  # never rewritten: it may be the user's to recover


def test_a_plain_text_key_that_cannot_be_sealed_again_is_still_read(monkeypatch, tmp_path):
    # the migration is best effort: a read-only file or a full disk must never cost the user their key
    sealed = _fake_dpapi(monkeypatch)
    client.KEY_FILE.write_text("AIzaReadOnlyMadeUp", encoding="utf-8")  # gitleaks:allow - made-up

    def full_disk(path, data):
        raise OSError("no space left")
    monkeypatch.setattr(sealed, "write_private", full_disk)
    assert client.gemini_key() == "AIzaReadOnlyMadeUp"


def test_the_installer_seals_the_invite_kits_code_and_leaves_the_kit_as_it_was(monkeypatch, tmp_path):
    # app.py copied the kit's invite-code.txt as it was (shutil.copy2): plain text in %LOCALAPPDATA% at every install
    from anomaly_hunter import app
    sealed = _fake_dpapi(monkeypatch)
    kit, home = tmp_path / "kit", tmp_path / "home"
    kit.mkdir()
    home.mkdir()
    (kit / "invite-code.txt").write_text("inv_" + "e" * 24 + "\n", encoding="utf-8")
    app.keep_invite(kit / "Arcas.exe", home)
    assert (kit / "invite-code.txt").read_text(encoding="utf-8") == "inv_" + "e" * 24 + "\n"  # the kit is John's
    assert (home / "invite-code.txt").read_bytes().startswith(sealed.PREFIX)
    assert sealed.read(home / "invite-code.txt") == "inv_" + "e" * 24
    app.keep_invite(tmp_path / "no-kit" / "Arcas.exe", home)  # no kit: the code saved before stays
    assert sealed.read(home / "invite-code.txt") == "inv_" + "e" * 24


def test_an_invite_kit_leaves_out_the_docs_and_the_agent_skills_and_keeps_everything_install_bat_runs():
    # relay/new-invite.mjs zips HEAD with git archive: a kit was 5.15 MB, 4.4 MB of it docs/ and .claude/ (AH-131),
    # none of which install.bat, pip install -e . or the engine reads
    import io
    import pathlib
    import shutil
    import subprocess
    import tarfile
    root = pathlib.Path(__file__).resolve().parents[2]
    if not shutil.which("git") or not (root / ".git").exists():
        pytest.skip("not a git checkout")
    git = ["git", "-C", str(root)]
    tracked = subprocess.run(git + ["ls-tree", "-r", "--name-only", "HEAD"], capture_output=True, text=True, check=True).stdout.split()
    kit = subprocess.run(git + ["archive", "--worktree-attributes", "--format=tar", "HEAD"], capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(kit)) as tar:
        names = tar.getnames()
    assert not [n for n in names if n.startswith((".claude", "docs"))]
    assert {f for f in tracked if not f.startswith((".claude/", "docs/"))} <= set(names)


def test_the_kit_installer_seals_the_invite_code_the_way_the_app_does_and_never_copies_it_plain(monkeypatch, tmp_path):
    # AH-130: install.bat copied a kit's invite-code.txt into %LOCALAPPDATA%\AnomalyHunter as it was, plain text, while
    # the privacy pages said it was sealed; it was sealed only at the engine's first read of it, which never came with
    # an own Google key. It now runs app.keep_invite, the exe's own rule; this runs the very line install.bat runs
    import re
    import sys
    from pathlib import Path
    bat = (Path(__file__).resolve().parents[2] / "install.bat").read_text(encoding="utf-8")
    lines = [line for line in bat.splitlines() if "invite-code.txt" in line and not line.lstrip().lower().startswith("rem")]
    assert [line for line in lines if re.search(r"\bcopy\b", line, re.IGNORECASE)] == [], lines
    (line,) = lines
    m = re.fullmatch(r'if exist "%~dp0invite-code\.txt" "%PY%" -c "([^"]+)" "%~f0" "%AH%" && echo .+', line)
    assert m, line
    sealed = _fake_dpapi(monkeypatch)
    kit, home = tmp_path / "kit", tmp_path / "home"
    kit.mkdir()
    home.mkdir()
    # newline="": write_text would translate this \n to \r\n on Windows, leaving \r\r\n in the kit
    (kit / "invite-code.txt").write_text("inv_" + "f" * 24 + "\r\n", encoding="utf-8", newline="")
    monkeypatch.setattr(sys, "argv", ["-c", str(kit / "install.bat"), str(home)])  # what python -c sees: %~f0, %AH%
    # nosemgrep: exec-detected - install.bat's own line, read from the repo file above, never from input
    exec(m[1], {})  # noqa: S102 - install.bat's own line, read from the file above
    raw = (home / "invite-code.txt").read_bytes()
    assert raw.startswith(sealed.PREFIX) and b"ffff" not in raw and sealed.read(home / "invite-code.txt") == "inv_" + "f" * 24
    assert (kit / "invite-code.txt").read_bytes() == b"inv_" + b"f" * 24 + b"\r\n"  # the kit stays as John made it


def test_off_windows_the_key_stays_plain_text_for_the_serve_command(monkeypatch):
    # Linux and a Mac have no DPAPI: the file stays readable by its owner alone (the test above this one's 0600)
    from anomaly_hunter import sealed
    monkeypatch.setattr(sealed, "SEAL", None)
    sealed.save(client.KEY_FILE, "AIzaPlainMadeUp")  # gitleaks:allow - made-up
    assert client.KEY_FILE.read_text(encoding="utf-8") == "AIzaPlainMadeUp" and client.gemini_key() == "AIzaPlainMadeUp"
    client.KEY_FILE.write_bytes(b"DPAPI1:c2VhbGVk")  # sealed on Windows, then copied here: no key, no crash
    assert client.gemini_key() == ""


@pytest.mark.skipif(__import__("os").name != "nt", reason="Windows' own DPAPI (CI proves it in build-exe.yml)")
def test_windows_dpapi_seals_and_opens_a_key_for_this_account(tmp_path):
    from anomaly_hunter import sealed
    assert sealed.SEAL is not None
    sealed.save(tmp_path / "k.txt", "AIzaRealDpapiMadeUp")  # gitleaks:allow - made-up
    raw = (tmp_path / "k.txt").read_bytes()
    assert raw.startswith(sealed.PREFIX) and b"AIzaRealDpapiMadeUp" not in raw
    assert sealed.read(tmp_path / "k.txt") == "AIzaRealDpapiMadeUp"


def test_the_add_in_asks_excel_for_no_more_than_writing_this_workbook():
    # AH-105: ReadWriteDocument is the least that lets the pane write cells, highlights and its settings. A wider one
    # (ReadWriteMailbox, ReadAllDocument) would be granted silently at the next install, so it may never slip in.
    import re
    from pathlib import Path
    manifest = (Path(__file__).resolve().parents[2] / "frontend" / "manifest.xml").read_text(encoding="utf-8")
    assert re.findall(r"<Permissions>\s*(.*?)\s*</Permissions>", manifest, re.DOTALL) == ["ReadWriteDocument"]


def test_the_pin_audit_fails_on_a_package_pypi_has_never_heard_of():
    # AH-105, measured: without --strict pip-audit prints "Dependency not found on PyPI" for a mistyped or made-up name
    # in constraints.txt and still exits 0, so a pin that audits nothing looked green
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    for f in ("tools/check.py", ".github/workflows/security.yml"):
        audits = [line for line in (root / f).read_text(encoding="utf-8").splitlines() if "constraints.txt" in line and "pip_audit" in line.replace("-", "_")]
        assert audits and all("--strict" in line for line in audits), (f, audits)


def test_every_package_the_app_imports_is_declared_and_every_declared_one_is_used():
    # AH-87 audit: ai/client.py imported pydantic, which only anthropic declared (an anthropic release that drops it
    # breaks Ask AI with no pin of ours moving), and Pillow sat in the exe extra imported by nothing: one more download
    # and one more package for pip-audit, bundled into the exe because openpyxl picks it up when it is there
    import ast
    import importlib.metadata as md
    import pathlib
    import re
    import tomllib
    root = pathlib.Path(__file__).resolve().parents[2]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    name = lambda r: re.sub(r"[-_.]+", "-", re.match(r"[A-Za-z0-9_.-]+", r).group()).lower()
    declared = {name(r) for r in project["dependencies"]}
    tools = {"pyinstaller", "pyinstaller-hooks-contrib"}  # the exe extra builds the app: tools, never imported
    imported = set()
    for f in (root / "backend" / "anomaly_hunter").rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported.add(node.module.split(".")[0])
    dists = md.packages_distributions()
    used = {name(d) for m in imported for d in dists.get(m, [])} - {"anomaly-hunter"}
    assert used - declared == set(), "imported but not in pyproject.toml's dependencies"
    assert declared - used == set(), "declared but imported nowhere"
    exe = {name(r) for r in project["optional-dependencies"]["exe"]}
    assert exe <= tools, exe - tools
def test_a_mutant_that_plants_nothing_is_an_error_never_a_survivor():
    """AH-189: mutations.json holds \n and a Windows working tree holds \r\n, so every multi-line mutant planted
    nothing there and the run printed SURVIVED - a mutation run inventing the one answer it exists to find."""
    import pathlib
    import sys
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "tools"))
    import mutate

    windows = "def f():\r\n    if not x.size:\r\n        return 6\r\n    return 7\r\n"
    linux = windows.replace("\r\n", "\n")
    guard = "    if not x.size:\n        return 6\n"
    # the one mutant, written with \n as mutations.json writes it, plants on both checkouts
    assert mutate.plant(windows, guard, "", "id") == "def f():\r\n    return 7\r\n"
    assert mutate.plant(linux, guard, "", "id") == "def f():\n    return 7\n"
    # and a mutant whose text is not in the file is loud, never a quiet survivor
    with pytest.raises(RuntimeError, match="nothing was planted"):
        mutate.plant(windows, "    if not y.size:\n", "", "decimals-empty-loosen")


def test_a_test_red_before_any_mutant_says_whether_it_failed_or_ran_out_of_time(tmp_path, monkeypatch):
    """AH-353: PR #239's mutation job twice said only 'node tools/test_site.mjs --browser' was red before any mutant.
    The browser test takes 868 s of the 900 s a test may take, and the run threw its output away, so a failure and a
    time-out read the same."""
    import os
    import pathlib
    import sys
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "tools"))
    import mutate

    monkeypatch.setattr(mutate, "WAIT", 2)
    failing = "node -e console.log('the-fade-'+'is-not-even');process.exit(3)"
    slow = "node -e setTimeout(()=>{},20000)"
    with pytest.raises(SystemExit) as red:
        mutate.baseline([{"tests": [failing, slow]}], tmp_path, dict(os.environ))
    said = str(red.value)
    assert "the-fade-is-not-even" in said.split(slow)[0], said
    assert f"{slow}: ran out of time (2 s)" in said, said


def test_the_pane_page_under_the_pcs_header_is_never_looser_than_the_header():
    """AH-268: taskpane.html carries its own policy for a static host that sends none. The PC's engine still sends its
    header, and a page under two policies obeys both: so the meta must not name a place, scheme or keyword the header does
    not allow (a wasm keyword in it once did nothing but loosen the page: a worker takes its policy from its own response)."""
    import re
    from pathlib import Path
    meta = re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]*)">',
                     (Path(__file__).resolve().parents[2] / "frontend" / "taskpane.html").read_text(encoding="utf-8")).group(1)
    header = APP.test_client().get("/taskpane.html").headers["Content-Security-Policy"]

    def parts(policy):
        return {d.split()[0]: set(d.split()[1:]) for d in policy.split("; ")}
    h, m = parts(header), parts(meta)
    assert "unsafe" not in header and "unsafe" not in meta, "neither policy lets in inline script, eval or wasm"
    for name, sources in m.items():
        allowed = h.get(name) or h.get("default-src", set())
        assert sources <= allowed or name in ("worker-src", "connect-src"), (name, sources, allowed)
    assert m["worker-src"] == m["connect-src"] == {"'self'"} == h["default-src"]
    assert not any(w in meta for w in ("'unsafe-inline'", "'unsafe-eval'", "*", "data:", "blob:", "http:"))
