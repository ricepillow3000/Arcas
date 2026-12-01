"""AH-267: the engine runs in the pane's page (tools/web_engine.py builds it, frontend/engine/worker.js runs it). What it
downloads is named by exact version and sha256 in tools/web_engine.lock.json, and a file with other bytes must stop the
build. tools/web_parity.mjs proves the answers are the PC's; these hold the build."""
import hashlib
import io
import json
import re
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import web_engine  # noqa: E402


def norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def constraint_pins():
    return {norm(a): b.split()[0] for a, b in (line.strip().split("==", 1) for line in (ROOT / "constraints.txt").read_text().splitlines() if "==" in line)}


def test_every_locked_file_is_named_by_exact_version_and_sha256_on_a_host_we_allow():
    lock = web_engine.load_lock()
    assert lock["packages"], "an empty lock builds an engine with nothing in it"
    for p in lock["packages"]:
        assert re.fullmatch(r"[0-9a-f]{64}", p["sha256"]) and p["version"][0].isdigit(), p["name"]
        assert p["version"] in p["file"], f"{p['name']}: the file is not the locked version"
        host = web_engine.urllib.parse.urlsplit(p["url"])
        assert host.scheme == "https" and host.hostname in web_engine.HOSTS, p["url"]
    assert re.fullmatch(r"[0-9a-f]{64}", lock["pyodide"]["tarball"]["sha256"])
    assert set(lock["pyodide"]["files"]) == set(web_engine.RUNTIME)


def test_a_version_that_differs_from_the_repos_pin_is_written_in_the_lock_and_is_true():
    """Pyodide ships its own builds; the lock says which pin each one stands in for, and the parity check proves it does not matter."""
    pins = constraint_pins()
    for p in web_engine.load_lock()["packages"]:
        assert p["pin"] == pins.get(norm(p["name"])), f"{p['name']}: the lock's pin {p['pin']} is not constraints.txt's"
        if p["source"] == "pypi":
            assert p["version"] == p["pin"], f"{p['name']}: a wheel we pick ourselves is the repo's pin"


def test_the_web_engine_holds_every_package_the_app_imports_and_no_cryptography():
    """cryptography is only for the PC's certificate: Pyodide's 47.0.0 carries advisories and the page never makes a cert."""
    declared = {norm(re.split(r"[=<>\[]", d)[0]) for d in __import__("tomllib").loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]}
    locked = {p["name"] for p in web_engine.load_lock()["packages"]}
    assert declared - {"cryptography"} <= locked, declared - {"cryptography"} - locked
    assert "cryptography" not in locked and "cffi" not in locked


def test_the_engine_starts_without_cryptography():
    code = "import sys; sys.modules['cryptography'] = None; from anomaly_hunter.server import create_app; create_app()"
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "backend")})  # noqa: S603
    assert r.returncode == 0, r.stderr[-800:]


def test_bytes_other_than_the_locked_ones_are_refused_and_the_right_ones_pass():
    good = b"the file"
    assert web_engine.checked("f", good, hashlib.sha256(good).hexdigest()) == good
    with pytest.raises(web_engine.Bad, match="sha256 is .* the lock says"):
        web_engine.checked("f", good + b"!", hashlib.sha256(good).hexdigest())


def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("went to the network")
    monkeypatch.setattr(web_engine.urllib.request, "urlopen", refuse)


def test_a_cached_file_needs_no_network_but_a_changed_one_is_refused(tmp_path, monkeypatch):
    no_network(monkeypatch)
    data = b"cached"
    want = hashlib.sha256(data).hexdigest()
    (tmp_path / want).write_bytes(data)
    assert web_engine.fetch("https://cdn.jsdelivr.net/x", want, tmp_path) == data
    (tmp_path / want).write_bytes(b"swapped")
    with pytest.raises(web_engine.Bad):
        web_engine.fetch("https://cdn.jsdelivr.net/x", want, tmp_path)


@pytest.mark.parametrize("url", ["http://cdn.jsdelivr.net/x", "https://evil.example/x", "file:///etc/passwd", "ftp://cdn.jsdelivr.net/x"])
def test_only_https_on_the_three_hosts_is_fetched(url, tmp_path, monkeypatch):
    no_network(monkeypatch)
    with pytest.raises(web_engine.Bad, match="may only name https"):
        web_engine.fetch(url, "0" * 64, tmp_path)


def tiny(tmp_path):
    """A lock of one wheel and a made-up runtime, its files already in a cache: (lock, cache, wheel bytes)."""
    sha = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731
    runtime = {n: n.encode() for n in web_engine.RUNTIME}
    tar = io.BytesIO()
    with tarfile.open(fileobj=tar, mode="w") as t:
        for n, b in runtime.items():
            info = tarfile.TarInfo(f"package/{n}")
            info.size = len(b)
            t.addfile(info, io.BytesIO(b))
    wheel = b"a wheel"
    lock = {"pyodide": {"version": "1", "tarball": {"url": "https://registry.npmjs.org/p.tgz", "sha256": sha(tar.getvalue())},
                        "files": {n: sha(b) for n, b in runtime.items()}},
            "packages": [{"name": "w", "version": "1", "file": "w-1.whl", "url": "https://cdn.jsdelivr.net/w-1.whl", "sha256": sha(wheel),
                          "source": "pyodide", "pin": None}]}
    cache = tmp_path / "cache"
    cache.mkdir()
    (cache / sha(tar.getvalue())).write_bytes(tar.getvalue())
    (cache / sha(wheel)).write_bytes(wheel)
    return lock, cache, wheel


def test_a_second_build_needs_no_network_and_the_folder_holds_what_the_lock_names(tmp_path, monkeypatch):
    sha = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731
    lock, cache, wheel = tiny(tmp_path)
    no_network(monkeypatch)
    out = tmp_path / "out"
    web_engine.build(out, lock, cache)
    assert (out / "w-1.whl").read_bytes() == wheel and (out / "pyodide.mjs").read_bytes() == b"pyodide.mjs"
    assert json.loads((out / "engine.json").read_text())["pyodide"] == ["w"]
    (cache / sha(wheel)).write_bytes(b"swapped")  # the cache is not trusted either
    with pytest.raises(web_engine.Bad):
        web_engine.build(out, lock, cache)


def test_engine_zip_is_the_same_bytes_each_time_and_holds_no_pycache():
    cache = ROOT / "backend" / "anomaly_hunter" / "__pycache__"  # git-ignored; a compiled file must stay out of the zip
    cache.mkdir(exist_ok=True)
    stray = cache / "zz_web_engine_test.pyc"
    stray.write_bytes(b"x")
    try:
        one, two = web_engine.zip_engine(), web_engine.zip_engine()
    finally:
        stray.unlink()
    assert one == two
    names = zipfile.ZipFile(io.BytesIO(one)).namelist()
    assert "anomaly_hunter/server.py" in names and not [n for n in names if "__pycache__" in n]


def test_the_audit_reads_every_locked_pin_strictly(monkeypatch):
    """AH-267: cryptography 47.0.0 (Pyodide's build) carried 4 advisories while constraints.txt's 50.0.2 was clean."""
    seen = {}

    def fake(cmd, **kw):
        seen["cmd"] = cmd
        seen["lines"] = Path(cmd[cmd.index("-r") + 1]).read_text().split()
        return subprocess.CompletedProcess(cmd, 7)

    monkeypatch.setattr(web_engine.subprocess, "run", fake)
    assert web_engine.audit() == 7, "pip-audit's own exit code is the layer's"
    assert seen["lines"] == [f"{p['name']}=={p['version']}" for p in web_engine.load_lock()["packages"]]
    assert {"--strict", "--no-deps", "--disable-pip"} <= set(seen["cmd"]), "a made-up pin must not pass as 'not found'"


def test_ci_runs_the_full_browser_parity_check_not_only_its_self_test():
    """AH-267 fix round 1: tools/check.py --e2e runs `node tools/web_parity.mjs` whole; a CI that ran only --self-test
    would stay green while the web engine's answers drifted from the PC's."""
    ci = " ".join(" ".join(f.read_text().split()) for f in (ROOT / ".github" / "workflows").glob("*.yml"))
    assert re.search(r"node tools/web_parity\.mjs(?! --)", ci), "no CI step runs the whole parity check"


def lock_with(tmp_path, **change):
    lock = json.loads(web_engine.LOCK.read_text(encoding="utf-8"))
    lock["packages"][0].update(change)
    path = tmp_path / "lock.json"
    path.write_text(json.dumps(lock), encoding="utf-8")
    return path


@pytest.mark.parametrize("name", ["../escaped.txt", "a/b.whl", ".hidden.whl", "x..whl", "", "a\\b.whl"])
def test_a_locked_file_name_that_could_leave_the_folder_is_refused(name, tmp_path):
    """AH-267 review: build() writes each file to out/<its name>; "../escaped.txt" with a right hash wrote outside it."""
    with pytest.raises(web_engine.Bad, match="not a plain file name"):
        web_engine.load_lock(lock_with(tmp_path, file=name, url=f"https://cdn.jsdelivr.net/x/{name}"))


def test_a_locked_file_name_must_be_the_last_part_of_its_address(tmp_path):
    lock = web_engine.load_lock()
    with pytest.raises(web_engine.Bad, match="not the file its address names"):
        web_engine.load_lock(lock_with(tmp_path, file=lock["packages"][1]["file"]))


def test_every_real_wheel_name_in_the_lock_is_a_plain_file_name():
    names = [p["file"] for p in web_engine.load_lock()["packages"]]
    assert "python_dateutil-2.9.0.post0-py2.py3-none-any.whl" in names  # dots, a plus-free tag, the longest kind


def test_the_build_never_removes_a_folder_it_did_not_build(tmp_path, monkeypatch):
    """AH-267 review: build() removed whatever --out named first, so `--out .` would have deleted the repo."""
    lock, cache, _ = tiny(tmp_path)
    no_network(monkeypatch)
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep.txt").write_text("mine")
    with pytest.raises(web_engine.Bad, match="not a folder this tool built"):
        web_engine.build(out, lock, cache)
    assert (out / "keep.txt").read_text() == "mine"


def test_the_build_makes_an_empty_folder_and_rebuilds_its_own(tmp_path, monkeypatch):
    lock, cache, wheel = tiny(tmp_path)
    no_network(monkeypatch)
    out = tmp_path / "out"
    out.mkdir()
    web_engine.build(out, lock, cache)
    (out / "stale.whl").write_bytes(b"old")
    web_engine.build(out, lock, cache)
    assert (out / "w-1.whl").read_bytes() == wheel and not (out / "stale.whl").exists()


class _Redirect(__import__("http.server").server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(302)
        self.send_header("Location", self.path[len("/to?"):])
        self.end_headers()

    def log_message(self, *a):
        pass


@pytest.fixture
def redirector():
    import http.server
    import threading
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Redirect)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/to?"
    server.shutdown()


@pytest.mark.parametrize("target", ["http://cdn.jsdelivr.net/x", "https://evil.example/x", "https://127.0.0.1/x"])
def test_a_redirect_to_http_or_another_host_is_refused(target, redirector):
    """AH-267 review: get() checked only the first address, and urlopen follows a redirect anywhere, http included."""
    with pytest.raises(web_engine.Bad, match="redirected to"):
        web_engine.opener({"cdn.jsdelivr.net"}).open(redirector + target, timeout=10)


def test_a_redirect_to_https_on_an_allowed_host_is_followed():
    req = urllib.request.Request("https://cdn.jsdelivr.net/x")
    hop = web_engine.Hops({"cdn.jsdelivr.net"}).redirect_request(req, None, 302, "Found", {}, "https://cdn.jsdelivr.net/y")
    assert hop.full_url == "https://cdn.jsdelivr.net/y"


def test_every_download_goes_through_the_redirect_checking_opener(monkeypatch):
    seen = {}

    class Fake:
        def open(self, url, timeout):
            seen["url"] = url
            return io.BytesIO(b"bytes")
    monkeypatch.setattr(web_engine, "opener", lambda hosts: seen.setdefault("hosts", hosts) and Fake())
    assert web_engine.get("https://cdn.jsdelivr.net/x", web_engine.HOSTS) == b"bytes"
    assert seen == {"hosts": web_engine.HOSTS, "url": "https://cdn.jsdelivr.net/x"}


def test_the_npm_tarball_must_match_npms_published_integrity():
    import base64
    tar = b"a tarball"
    good = "sha512-" + base64.b64encode(hashlib.sha512(tar).digest()).decode()
    assert web_engine.npm_checked(tar, good) == tar
    with pytest.raises(web_engine.Bad, match="npm's integrity"):
        web_engine.npm_checked(tar + b"!", good)


@pytest.mark.parametrize(("made", "code"), [("the lock\n", 0), ("the lock \n", 1)])
def test_relock_check_fails_when_the_lock_differs_and_never_writes_it(made, code, tmp_path, monkeypatch):
    """AH-267 review: the byte-for-byte relock downloads ~30 MB on a cold cache, so it is a command in the network layer
    (`--relock --check`), not an engine test; here it is judged on a made-up lock, offline."""
    lock = tmp_path / "lock.json"
    lock.write_text("the lock\n", encoding="utf-8")
    monkeypatch.setattr(web_engine, "LOCK", lock)
    monkeypatch.setattr(web_engine, "relock", lambda version=None: made)
    assert web_engine.main(["--relock", "--check"]) == code
    assert lock.read_text(encoding="utf-8") == "the lock\n"


def test_the_map_lists_the_engine_in_the_page_right_after_the_pane():
    rows = [line.split("|")[1].strip() for line in (ROOT / "docs" / "MAP.md").read_text(encoding="utf-8").splitlines()
            if re.match(r"\| \d+b? \|", line)]
    assert rows[rows.index("11") + 1] == "11b" and rows[rows.index("11b") + 1] == "12", rows


def test_the_parity_checks_header_says_only_what_check_py_does():
    """AH-267 review: its header said check.py ran it under flock; check.py takes no lock."""
    header = (ROOT / "tools" / "web_parity.mjs").read_text(encoding="utf-8").split("import ", 1)[0]
    assert "web_parity.mjs" in (ROOT / "tools" / "check.py").read_text(encoding="utf-8")
    if "flock" in header:
        assert "flock" in (ROOT / "tools" / "check.py").read_text(encoding="utf-8"), "the header says check.py takes a lock it does not"


def test_a_lock_handed_to_build_is_checked_too_and_nothing_lands_outside(tmp_path, monkeypatch):
    """AH-267 review 2: build() skipped plain() on a lock passed in, so "../escaped.txt" still wrote outside out/."""
    lock, cache, _ = tiny(tmp_path)
    lock["packages"][0].update(file="../escaped.txt", url="https://cdn.jsdelivr.net/escaped.txt")
    no_network(monkeypatch)
    with pytest.raises(web_engine.Bad, match="not a plain file name"):
        web_engine.build(tmp_path / "out", lock, cache)
    assert not (tmp_path / "escaped.txt").exists() and not (tmp_path / "out").exists()


@pytest.mark.parametrize("name", ["pyodide.mjs", "engine.zip", "foo.", "ENGINE.JSON", "w-1.whl.txt"])
def test_a_locked_file_that_is_not_a_wheel_is_refused(name, tmp_path):
    """AH-267 review 2: a "wheel" named pyodide.mjs or engine.json would have written over a runtime file."""
    with pytest.raises(web_engine.Bad, match="not a plain file name"):
        web_engine.load_lock(lock_with(tmp_path, file=name, url=f"https://cdn.jsdelivr.net/x/{name}"))


def test_a_wheel_name_at_its_shortest_is_allowed(tmp_path):
    assert web_engine.load_lock(lock_with(tmp_path, file="a.whl", url="https://cdn.jsdelivr.net/x/a.whl"))


def test_an_out_that_is_a_file_gets_the_same_plain_refusal(tmp_path, monkeypatch):
    """AH-267 review 2: --out naming a file crashed with NotADirectoryError instead of saying so."""
    lock, cache, _ = tiny(tmp_path)
    no_network(monkeypatch)
    out = tmp_path / "notes.txt"
    out.write_text("mine")
    with pytest.raises(web_engine.Bad, match="not a folder this tool built"):
        web_engine.build(out, lock, cache)
    assert out.read_text() == "mine"
