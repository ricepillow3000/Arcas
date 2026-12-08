"""The tester job's download (AH-355): python tools/tester_download.py TAG ASSETS.json OUT
Opens the live site, follows its Download link by hand and fails unless the file it gets is the release just published:
the link's first redirect names /releases/download/TAG/Arcas.exe, and the file's SHA-256 is the one GitHub lists for that
release's Arcas.exe. The final address says nothing (a release's files are served from a storage host), so it is never read."""
import hashlib
import json
import re
import sys
from http.client import HTTPConnection, HTTPSConnection
from pathlib import Path
from urllib.parse import urljoin, urlsplit

SITE = "https://ricepillow3000.github.io/Arcas/"
LINK = re.compile(r'href="([^"]*releases/latest/download/Arcas\.exe)"')


def fetch(url):
    """(where it redirects to or None, the body): http.client never follows a redirect, so the first hop stays visible"""
    u = urlsplit(url)
    conn = (HTTPSConnection if u.scheme == "https" else HTTPConnection)(u.netloc, timeout=120)
    conn.request("GET", u.path + ("?" + u.query if u.query else ""))
    r = conn.getresponse()
    if 300 <= r.status < 400:
        return r.getheader("Location"), b""
    if r.status != 200:
        sys.exit(f"{url} answered {r.status}")
    return None, r.read()


def run(fetch, tag, assets, out):
    found = LINK.search(fetch(SITE)[1].decode("utf-8", "replace"))
    if not found:
        sys.exit(f"no Download link to releases/latest/download/Arcas.exe on {SITE}")
    url = urljoin(SITE, found.group(1))
    hop = None
    for n in range(8):
        where, body = fetch(url)
        if n == 0:
            hop = urljoin(url, where or "")
            if not hop.endswith(f"/releases/download/{tag}/Arcas.exe"):
                sys.exit(f"the website's link led to {hop}, not the {tag} build")
        if not where:
            break
        url = urljoin(url, where)
    else:
        sys.exit("the website's link redirected more than 8 times")
    got = "sha256:" + hashlib.sha256(body).hexdigest()
    want = next((a.get("digest") for a in assets if a["name"] == "Arcas.exe"), None)
    if got != want:
        sys.exit(f"the file the website gave is {got}, but the {tag} release's Arcas.exe is {want}")
    Path(out).write_bytes(body)
    print(f"the website's link -> {hop} -> {got}")


if __name__ == "__main__":
    run(fetch, sys.argv[1], json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")), sys.argv[3])
