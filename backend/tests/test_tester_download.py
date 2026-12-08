"""AH-355: the tester job proves the file the website's Download link gives IS the release just published."""
import hashlib
import importlib.util
import pathlib
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SITE = "https://ricepillow3000.github.io/Arcas/"
LINK = "https://github.com/ricepillow3000/Arcas/releases/latest/download/Arcas.exe"
NEW, OLD = b"today's build", b"yesterday's build"


def script():
    spec = importlib.util.spec_from_file_location("tester_download", ROOT / "tools" / "tester_download.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def sha(b):
    return "sha256:" + hashlib.sha256(b).hexdigest()


def world(hop_tag="v2", body=NEW, link=LINK, final_url="https://release-assets.githubusercontent.com/x/Arcas.exe"):
    """The site's page, the link's first redirect to the release's own URL, then a second to storage, then the file."""
    page = f'<a class="dl" href="{link}">Download</a>'.encode()
    hop = f"https://github.com/ricepillow3000/arcas/releases/download/{hop_tag}/Arcas.exe"
    pages = {SITE: (None, page), LINK: (hop, b""), hop: (final_url, b""), final_url: (None, body)}
    return lambda url: pages[url]


def assets(tag_body=NEW):
    return [{"name": "AnomalyHunter.exe", "digest": sha(tag_body)}, {"name": "Arcas.exe", "digest": sha(tag_body)}]


def test_the_file_of_the_tag_just_published_passes(tmp_path):
    out = tmp_path / "Arcas.exe"
    script().run(world(), "v2", assets(), out)
    assert out.read_bytes() == NEW


@pytest.mark.parametrize("what,fetch", [
    ("a different file than the release's asset", world(body=OLD)),
    ("the first redirect names an older tag", world(hop_tag="v1")),
    ("the first redirect names a tag that only starts with this one", world(hop_tag="v22")),
])
def test_anything_but_the_release_just_published_fails(tmp_path, what, fetch):
    with pytest.raises(SystemExit) as e:
        script().run(fetch, "v2", assets(), tmp_path / "Arcas.exe")
    assert "v2" in str(e.value) or "sha256" in str(e.value), what


def test_a_release_with_no_exe_asset_fails(tmp_path):
    with pytest.raises(SystemExit):
        script().run(world(), "v2", [{"name": "AnomalyHunter.exe", "digest": sha(NEW)}], tmp_path / "Arcas.exe")


def test_the_final_storage_address_is_not_what_names_the_tag(tmp_path):
    out = tmp_path / "Arcas.exe"
    script().run(world(final_url="https://release-assets.githubusercontent.com/github-production/abc?sig=1"), "v2", assets(), out)
    with pytest.raises(SystemExit):
        script().run(world(hop_tag="v1", final_url="https://github.com/ricepillow3000/arcas/releases/download/v2/Arcas.exe"), "v2", assets(), out)


def test_a_page_with_no_download_link_fails(tmp_path):
    def fetch(url):
        return (None, b"<p>nothing here</p>")
    with pytest.raises(SystemExit):
        script().run(fetch, "v2", assets(), tmp_path / "Arcas.exe")


def test_the_real_fetch_reports_a_redirect_instead_of_following_it():
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/go":
                self.send_response(302)
                self.send_header("Location", "/there")
                self.end_headers()
            else:
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"file")

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        base = f"http://127.0.0.1:{srv.server_port}"
        fetch = script().fetch
        assert fetch(base + "/go")[0] == "/there"
        assert fetch(base + "/there") == (None, b"file")
    finally:
        srv.shutdown()
