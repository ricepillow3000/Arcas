"""AH-269: the website and the pane with its engine are one folder (tools/build_site.py), published together by pages.yml.
What goes out is named, not collected: a file nobody listed, a key, a local path or the PC's manifest stops the build."""
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import build_site  # noqa: E402
import web_engine  # noqa: E402
from test_web_engine import no_network, tiny  # noqa: E402


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("site")
    lock, cache, _ = tiny(tmp)
    out = tmp / "dist"
    build_site.build(out, lock, cache)
    return out, lock


def test_the_site_is_at_the_root_and_the_pane_with_its_engine_is_under_app(built):
    out, _ = built
    assert (out / "index.html").is_file() and (out / "styles.css").is_file()
    assert (out / "app" / "taskpane.html").is_file() and (out / "app" / "app.js").is_file()
    assert (out / "app" / "engine" / "worker.js").is_file(), "the worker"
    assert (out / "app" / "engine" / "web-engine" / "engine.json").is_file(), "worker.js loads ./web-engine/ beside itself"


def test_what_is_not_for_the_public_stays_out(built):
    out, _ = built
    names = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()} - {build_site.MARKER}
    assert "app/manifest.xml" not in names, "the PC's manifest names 127.0.0.1"
    assert not names & {"app/selfcheck.js", "app/package.json"}
    assert not [n for n in names if n.startswith(".") or "/." in n], "a hidden file went out"
    assert not [n for n in names if web_engine.MARKER in n], "the engine build's marker went out"


def test_the_folder_is_exactly_the_files_the_build_names(built):
    out, lock = built
    names = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()} - {build_site.MARKER}
    assert names == build_site.expected(lock)
    assert build_site.problems(out, lock) == []


def test_every_page_the_site_has_is_published(built):
    out, _ = built
    for page in (ROOT / "site").glob("*.html"):
        assert (out / page.name).read_bytes() == page.read_bytes()


@pytest.mark.parametrize("name", ["cert.pem", "app/id.key", "app/.env", "app/x.crt", "app/x.p12", "app/server.pfx", "app/.env.local", "app/notes.md", "extra.html.bak", "app/secrets.txt.orig"])
def test_a_key_a_certificate_an_env_file_or_any_file_nobody_listed_is_reported(built, name):
    out, lock = built
    path = out / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x")
    try:
        assert any(name in p for p in build_site.problems(out, lock)), build_site.problems(out, lock)
    finally:
        path.unlink()


FAKE_KEY = "-----BEGIN " + "PRIVATE KEY-----"

@pytest.mark.parametrize("text", ["/home/user/Arcas/x", "/root/.ssh", "C:\\Users\\me", "/Users/me/", "file:///etc/passwd", FAKE_KEY])
def test_a_local_path_or_a_private_key_inside_a_published_file_is_reported(built, text):
    out, lock = built
    page = out / "index.html"
    old = page.read_bytes()
    page.write_bytes(old + b"<!-- " + text.encode() + b" -->")
    try:
        assert any("index.html" in p for p in build_site.problems(out, lock)), build_site.problems(out, lock)
    finally:
        page.write_bytes(old)


def test_the_engines_own_runtime_may_name_its_own_folders_since_the_lock_holds_its_bytes(built):
    """The real pyodide.mjs names /home/pyodide and /tmp: scanning it failed the first real build (AH-269)."""
    out, lock = built
    path = out / "app" / "engine" / "web-engine" / "pyodide.mjs"
    old = path.read_bytes()
    path.write_bytes(old + b"/home/pyodide /tmp/")
    try:
        assert build_site.problems(out, lock) == []
    finally:
        path.write_bytes(old)


def test_a_file_that_is_listed_but_missing_is_reported(built):
    out, lock = built
    path = out / "app" / "taskpane.html"
    old = path.read_bytes()
    path.unlink()
    try:
        assert any("taskpane.html" in p and "missing" in p for p in build_site.problems(out, lock))
    finally:
        path.write_bytes(old)


@pytest.fixture
def source(tmp_path, monkeypatch):
    """A copy of site/ and frontend/ in a git repo of its own, the build pointed at it: a file can be planted in the SOURCE."""
    root = tmp_path / "repo"
    root.mkdir()
    for name in ("site", "frontend"):
        shutil.copytree(ROOT / name, root / name, symlinks=True)
    shutil.copytree(ROOT / "backend" / "anomaly_hunter", root / "backend" / "anomaly_hunter", ignore=shutil.ignore_patterns("__pycache__"))
    subprocess.run(["git", "-C", str(root), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    monkeypatch.setattr(build_site, "ROOT", root)
    zip_real = web_engine.zip_engine
    monkeypatch.setattr(web_engine, "zip_engine", lambda: zip_real(root / "backend" / "anomaly_hunter"))
    lock, cache, _ = tiny(tmp_path)
    no_network(monkeypatch)
    return root, lambda: build_site.build(tmp_path / "out", lock, cache)


def track(root, name, text, tracked=True):
    path = root / name
    path.write_text(text)
    if tracked:
        subprocess.run(["git", "-C", str(root), "add", "-f", name], check=True)


def test_an_untouched_copy_of_the_source_builds(source):
    root, build = source
    assert build() > 0


@pytest.mark.parametrize("name", ["frontend/dev-cert.pem", "frontend/id_rsa", "site/prod.env", "frontend/notes.md", "site/archive.zip", "frontend/app.js.bak", "site/key.PEM", "frontend/server.pfx", "site/x.JSON", "site/notes.TXT", "frontend/old.HTML", "frontend/x.Js"])
def test_a_tracked_file_whose_suffix_nobody_allowed_stops_the_build(source, name):
    """AH-269 review: the build listed the source itself, so a key put in frontend/ was named by the very list it was checked against."""
    root, build = source
    track(root, name, FAKE_KEY + "\n")
    with pytest.raises(build_site.Bad, match=re.escape(name)):
        build()


ENGINE_SRC = "backend/anomaly_hunter"


@pytest.mark.parametrize("name", [".env", "key.pem", "notes.txt", ".hidden.py", "data.JSON", "x.PY"])
def test_a_tracked_file_that_is_not_python_or_json_never_reaches_the_engine_zip(source, name):
    """AH-269 review round 2: zip_engine zips whatever is in the folder, tracked or not, and only the zip's own name was checked."""
    root, build = source
    track(root, f"{ENGINE_SRC}/{name}", "GEMINI_KEY=AIzaFake\n")
    with pytest.raises(build_site.Bad, match=re.escape(name)):
        build()


def test_an_untracked_file_in_the_engine_folder_never_reaches_the_zip(source):
    root, build = source
    track(root, ENGINE_SRC + "/extra.py", "x = 1\n", tracked=False)
    with pytest.raises(build_site.Bad, match="extra.py.*not tracked"):
        build()


def test_a_private_key_inside_an_engine_file_stops_the_build(source):
    root, build = source
    track(root, ENGINE_SRC + "/leak.py", f"K = '{FAKE_KEY}'\n")
    with pytest.raises(build_site.Bad, match="leak.py.*key"):
        build()


@pytest.mark.parametrize("tracked", [True, False])
def test_a_symlink_in_the_engine_folder_stops_the_build(source, tracked):
    root, build = source
    os.symlink("/etc/hostname", root / ENGINE_SRC / "host.py")
    if tracked:
        subprocess.run(["git", "-C", str(root), "add", "-f", ENGINE_SRC + "/host.py"], check=True)
    with pytest.raises(build_site.Bad, match="host.py.*symlink"):
        build()


def test_a_python_cache_folder_linked_from_elsewhere_is_fine_since_the_zip_never_takes_it(source):
    root, build = source
    shutil.rmtree(root / ENGINE_SRC / "__pycache__", ignore_errors=True)
    elsewhere = root.parent / "cache-elsewhere"
    elsewhere.mkdir()
    os.symlink(elsewhere, root / ENGINE_SRC / "__pycache__")
    build()


def test_a_policy_inside_a_comment_is_no_policy(source):
    root, build = source
    page = root / "frontend" / "privacy.html"
    text = page.read_text()
    live = re.search(r'<meta http-equiv="Content-Security-Policy"[^>]*>', text).group(0)
    page.write_text(text.replace(live, "<!-- " + live + " -->"))
    with pytest.raises(build_site.Bad, match="privacy.html.*policy"):
        build()


@pytest.mark.parametrize("policy", ["", '<meta http-equiv="Content-Security-Policy" content="default-src *">'])
def test_a_page_deeper_in_frontend_needs_a_working_policy_too(source, policy):
    root, build = source
    (root / "frontend" / "pages").mkdir(exist_ok=True)
    track(root, "frontend/pages/x.html", f'<html><head>{policy}</head><body><script src="x.js"></script></body></html>')
    with pytest.raises(build_site.Bad, match="pages/x.html.*policy"):
        build()


def test_a_file_git_does_not_track_stops_the_build_even_with_an_allowed_suffix(source):
    root, build = source
    track(root, "site/extra.html", "<p>hi</p>", tracked=False)
    with pytest.raises(build_site.Bad, match="extra.html.*not tracked"):
        build()


@pytest.mark.parametrize("tracked", [True, False])
def test_a_symlink_stops_the_build_tracked_or_not(source, tracked):
    root, build = source
    os.symlink("/etc/hostname", root / "site" / "host.txt")
    if tracked:
        subprocess.run(["git", "-C", str(root), "add", "-f", "site/host.txt"], check=True)
    with pytest.raises(build_site.Bad, match="host.txt.*symlink"):
        build()


def test_a_symlinked_folder_stops_the_build(source):
    root, build = source
    os.symlink("/etc", root / "site" / "etc")
    with pytest.raises(build_site.Bad, match="symlink"):
        build()


@pytest.mark.parametrize("name", ["Manifest.xml", "MANIFEST.XML", "SelfCheck.js", "Package.JSON"])
def test_the_panes_own_files_stay_out_whatever_their_case(source, name):
    root, build = source
    track(root, "frontend/" + name, "<x>https://127.0.0.1:5055</x>")
    build()
    assert not [p for p in (root.parent / "out" / "app").iterdir() if p.name.lower() == name.lower()]


def test_a_local_path_in_the_source_stops_the_build(source):
    root, build = source
    track(root, "site/leak.html", "<!-- /home/user/Arcas -->")
    with pytest.raises(build_site.Bad, match="leak.html"):
        build()


def test_a_page_under_app_without_its_own_policy_stops_the_build(source):
    root, build = source
    page = root / "frontend" / "privacy.html"
    page.write_text(re.sub(r"<meta http-equiv=\"Content-Security-Policy\"[^>]*>\n?", "", page.read_text()))
    with pytest.raises(build_site.Bad, match="privacy.html.*policy"):
        build()


def test_the_build_never_removes_a_folder_it_did_not_build(tmp_path, monkeypatch):
    lock, cache, _ = tiny(tmp_path)
    no_network(monkeypatch)
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep.txt").write_text("mine")
    with pytest.raises(build_site.Bad, match="not a folder this tool built"):
        build_site.build(out, lock, cache)
    assert (out / "keep.txt").read_text() == "mine"


def test_the_build_rebuilds_its_own_folder_and_a_stale_file_is_gone(tmp_path, monkeypatch):
    lock, cache, _ = tiny(tmp_path)
    no_network(monkeypatch)
    out = tmp_path / "out"
    build_site.build(out, lock, cache)
    (out / "stale.html").write_text("old")
    build_site.build(out, lock, cache)
    assert not (out / "stale.html").exists() and (out / "index.html").is_file()


def test_the_real_engine_files_are_all_named_before_a_build(built):
    names = build_site.expected(web_engine.load_lock())
    base = "app/engine/web-engine/"
    assert {base + n for n in ("pyodide.mjs", "pyodide.asm.wasm", "engine.zip", "engine.json")} <= names
    assert all(base + p["file"] in names for p in web_engine.load_lock()["packages"])


WORKFLOW = yaml.safe_load((ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8"))
TRIGGER = WORKFLOW[True]  # YAML reads the key `on` as True


def test_pages_publishes_again_when_the_pane_the_engine_or_the_build_changes():
    paths = set(TRIGGER["push"]["paths"])
    for want in ("site/**", "frontend/**", "backend/anomaly_hunter/**", "tools/web_engine.py", "tools/web_engine.lock.json", "tools/build_site.py", "tools/test_site.mjs", ".github/workflows/pages.yml"):
        assert want in paths, f"pages.yml does not run when {want} changes"


def test_pages_builds_the_folder_checks_it_and_uploads_that_folder_not_site():
    steps = WORKFLOW["jobs"]["build"]["steps"]
    runs = " ".join(s.get("run", "") for s in steps)
    assert "python tools/build_site.py --out dist/site" in runs
    assert "node tools/test_site.mjs" in runs
    assert runs.index("node tools/test_site.mjs") < runs.index("python tools/build_site.py"), "the site is checked before it is built"
    upload = [s for s in steps if "upload-pages-artifact" in s.get("uses", "")]
    assert len(upload) == 1 and upload[0]["with"]["path"] == "dist/site"


def test_only_a_run_on_main_deploys_whatever_branch_a_person_starts_it_on():
    """AH-269 review: workflow_dispatch can run on any branch, and the deploy job had no guard of its own."""
    assert WORKFLOW["jobs"]["deploy"]["if"] == "github.ref == 'refs/heads/main'"
    assert WORKFLOW["jobs"]["deploy"]["needs"] == "build"


def test_the_python_that_builds_the_site_is_one_exact_version():
    steps = WORKFLOW["jobs"]["build"]["steps"]
    versions = [str(s["with"]["python-version"]) for s in steps if "setup-python" in s.get("uses", "")]
    assert versions and all(re.fullmatch(r"\d+\.\d+\.\d+", v) for v in versions), versions


def test_pages_uses_only_pinned_tools():
    text = (ROOT / ".github" / "workflows" / "pages.yml").read_text(encoding="utf-8")
    uses = re.findall(r"uses:\s*(\S+)", text)
    assert uses and all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", u) for u in uses), uses
    rest = re.sub(r"\n  live:\n(?:(?:    .*)?\n)*", "\n", text)  # the whole file but the live job, which tests the published pane after: it may install these three, never write
    assert "\n  live:" in text and "\n  live:" not in rest and "playwright@" not in rest
    assert "pip install" not in rest and "npm install" not in rest and "npx" not in rest, "the build uses the standard library and the lock, nothing installed"
    lines = [ln.split(" #")[0].strip() for s in WORKFLOW["jobs"]["live"]["steps"] for ln in s.get("run", "").splitlines()]
    assert [ln for ln in lines if re.search(r'pip install|npm install|npx|playwright"? install', ln)] == [
        'pip install -e ".[dev]" -c constraints.txt',
        'npm install --prefix "$RUNNER_TEMP/pw" playwright@1.56.1 --no-save --silent',
        '"$RUNNER_TEMP/pw/node_modules/.bin/playwright" install --with-deps chromium']
    assert WORKFLOW["jobs"]["live"]["needs"] == "deploy" and WORKFLOW["jobs"]["live"]["permissions"] == {"contents": "read"}
    steps = WORKFLOW["jobs"]["build"]["steps"]
    assert any("setup-python" in s.get("uses", "") for s in steps), "ubuntu-latest's python is not a pinned one"


def test_a_build_with_anything_to_report_fails_and_says_what(tmp_path, monkeypatch):
    lock, cache, _ = tiny(tmp_path)
    no_network(monkeypatch)
    monkeypatch.setattr(build_site, "problems", lambda out, lock=None: ["x.pem: not a file the build names"])
    with pytest.raises(build_site.Bad, match=r"x\.pem"):
        build_site.build(tmp_path / "out", lock, cache)
