"""Builds the web engine (AH-267): the Arcas engine running inside the Excel pane, no exe, nothing to install.
    python tools/web_engine.py [--out dist/web-engine]     build the folder frontend/engine/worker.js loads
    python tools/web_engine.py --audit                      pip-audit (strict) on name==version of every package in it
    python tools/web_engine.py --relock [--pyodide 314.0.8] write tools/web_engine.lock.json again, from the Pyodide version
                                                            (the lock's own, unless given) and constraints.txt's pins
    python tools/web_engine.py --relock --check             exit 1 when that would change the lock (needs the network
                                                            on a cold cache: tools/check.py's network layer and CI)
Everything downloaded is named in tools/web_engine.lock.json by exact version and sha256, and a file whose bytes are not
those fails the build, so a changed CDN or registry file can never get into the folder. Files are cached by their sha256
(dist/web-engine-cache, or $ARCAS_WEB_CACHE): a second build needs no network. The folder holds the Pyodide runtime, the
packages the engine imports (Pyodide's own builds, and pure-Python wheels at the repo's pins where Pyodide has none),
engine.zip (backend/anomaly_hunter) and engine.json (what the worker loads). Standard library only."""
import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = Path(__file__).with_name("web_engine.lock.json")
HOSTS = {"registry.npmjs.org", "cdn.jsdelivr.net", "files.pythonhosted.org"}  # the only places the lock may name
RELOCK = "python tools/web_engine.py --relock"
RELOCK_HOSTS = HOSTS | {"pypi.org"}  # where a lock is made from: PyPI's file list for a version
# what the engine imports. Pyodide builds these (and what they need); the pure ones it lacks are PyPI wheels at constraints.txt's pin
PYODIDE_TOP = ("numpy", "pandas", "scipy", "jinja2", "markupsafe", "click", "pydantic")
PURE = ("flask", "werkzeug", "itsdangerous", "blinker", "openpyxl", "et-xmlfile", "defusedxml")
MARKER = "built-by-web_engine.py"  # the one sign a folder is ours to empty: --out . once meant rmtree on the repo
RUNTIME = ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "python_stdlib.zip", "pyodide-lock.json")


class Bad(Exception):
    pass


def sha(data):
    return hashlib.sha256(data).hexdigest()


def cache_dir():
    return Path(os.environ.get("ARCAS_WEB_CACHE") or ROOT / "dist" / "web-engine-cache")


def checked(name, data, want):
    """The bytes, or Bad when they are not the ones the lock names."""
    got = sha(data)
    if got != want:
        raise Bad(f"{name}: sha256 is {got}, the lock says {want}")
    return data


class Hops(urllib.request.HTTPRedirectHandler):
    """Follows a redirect only to https on the allowed hosts: urlopen followed one anywhere, plain http too (AH-267 review)."""

    def __init__(self, hosts):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parts = urllib.parse.urlsplit(newurl)
        if parts.scheme != "https" or parts.hostname not in self.hosts:
            raise Bad(f"{req.full_url} redirected to {newurl}, which is not https on {', '.join(sorted(self.hosts))}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def opener(hosts):
    return urllib.request.build_opener(Hops(hosts))


def get(url, hosts):
    """The bytes at an https address on one of `hosts`, every redirect checked the same way; nothing else is ever opened."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in hosts:
        raise Bad(f"{url}: the lock may only name https addresses on {', '.join(sorted(hosts))}")
    # nosemgrep: dynamic-urllib-use-detected - https only, on the hosts above (each redirect too), bytes checked by the caller
    with opener(hosts).open(url, timeout=120) as r:
        return r.read()


def npm_checked(tar, integrity):
    """The tarball, or Bad when it is not the one npm published (its dist.integrity, sha512)."""
    if integrity != "sha512-" + base64.b64encode(hashlib.sha512(tar).digest()).decode():
        raise Bad(f"the pyodide tarball is not the one npm's integrity {integrity} names")
    return tar


def keep(cache, data):
    """`data` in the cache under its sha256, never half-written under the name a later run trusts."""
    cache.mkdir(parents=True, exist_ok=True)
    tmp = cache / f"{sha(data)}.part"
    tmp.write_bytes(data)
    tmp.replace(cache / sha(data))


def fetch(url, want, cache=None):
    """One locked file: from the cache when it is there (and still the right bytes), else from its address."""
    cache = cache or cache_dir()
    kept = cache / want
    if kept.exists():
        return checked(url, kept.read_bytes(), want)
    data = checked(url, get(url, HOSTS), want)
    keep(cache, data)
    return data


def norm(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def learned(url, cache):
    """A file whose hash the lock does not have yet: the cache's urls.json remembers which bytes this address gave, so a
    second --relock needs no network; the first one writes down what it read."""
    index = cache / "urls.json"
    seen = json.loads(index.read_text(encoding="utf-8")) if index.exists() else {}
    if url in seen and (cache / seen[url]).exists():
        return checked(url, (cache / seen[url]).read_bytes(), seen[url])
    data = get(url, RELOCK_HOSTS)
    keep(cache, data)
    cache.mkdir(parents=True, exist_ok=True)
    index.write_text(json.dumps({**seen, url: sha(data)}, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return data


def relock(version=None, cache=None, constraints=ROOT / "constraints.txt"):
    """The text of a lock for `version` of Pyodide (the committed lock's when None) and the pins in `constraints`."""
    cache = cache or cache_dir()
    version = version or load_lock()["pyodide"]["version"]
    pins = {norm(a): b.split()[0] for a, b in (line.strip().split("==", 1) for line in constraints.read_text(encoding="utf-8").splitlines() if "==" in line)}
    base = f"https://cdn.jsdelivr.net/pyodide/v{version}/full/"
    published = json.loads(learned(f"https://registry.npmjs.org/pyodide/{version}", cache))["dist"]["integrity"]
    tar = npm_checked(learned(f"https://registry.npmjs.org/pyodide/-/pyodide-{version}.tgz", cache), published)
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        files = {n: sha(t.extractfile(f"package/{n}").read()) for n in RUNTIME}
        index = {norm(k): v for k, v in json.loads(t.extractfile("package/pyodide-lock.json").read())["packages"].items()}
    need, todo = set(), list(PYODIDE_TOP)
    while todo:  # the packages and everything they need, as Pyodide's own lock says
        n = norm(todo.pop())
        if n not in need:
            need.add(n)
            todo += index[n]["depends"]
    packages = []
    for n in sorted(need):
        p = index[n]
        checked(base + p["file_name"], learned(base + p["file_name"], cache), p["sha256"])  # Pyodide's lock vouches for its own wheels
        packages.append({"name": n, "version": p["version"], "file": p["file_name"], "url": base + p["file_name"], "sha256": p["sha256"],
                         "source": "pyodide", "pin": pins.get(n)})
    for n in PURE:
        v = pins[n]
        listing = json.loads(learned(f"https://pypi.org/pypi/{n}/{v}/json", cache))
        wheel = next(u for u in listing["urls"] if u["packagetype"] == "bdist_wheel")
        checked(wheel["url"], learned(wheel["url"], cache), wheel["digests"]["sha256"])  # and PyPI's listing for ours
        packages.append({"name": n, "version": v, "file": wheel["filename"], "url": wheel["url"], "sha256": wheel["digests"]["sha256"],
                         "source": "pypi", "pin": v})
    lock = {"relock": RELOCK, "pyodide": {"version": version, "tarball": {"url": f"https://registry.npmjs.org/pyodide/-/pyodide-{version}.tgz",
                                                                          "sha256": sha(tar)}, "files": files}, "packages": packages}
    return json.dumps(plain(lock), indent=1) + "\n"


def plain(lock):
    """The lock, or Bad when a file name could reach outside the folder or is not the file its address names: build()
    writes each one to out/<name>, and "../escaped.txt" with a right hash once wrote outside it (AH-267 review)."""
    for p in lock["packages"]:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]*\.whl", p["file"]) or ".." in p["file"]:
            raise Bad(f"{p['name']}: {p['file']!r} is not a plain file name")
        if p["file"] != urllib.parse.urlsplit(p["url"]).path.rsplit("/", 1)[-1]:
            raise Bad(f"{p['name']}: {p['file']!r} is not the file its address names")
    return lock


def load_lock(path=LOCK):
    lock = json.loads(path.read_text(encoding="utf-8"))
    for p in lock["packages"]:
        if not re.fullmatch(r"[0-9a-f]{64}", p["sha256"]):
            raise Bad(f"{p['name']}: not a sha256")
    return plain(lock)


def zip_engine(src=ROOT / "backend" / "anomaly_hunter"):
    """backend/anomaly_hunter as engine.zip: sorted, one fixed date, no __pycache__, so the same code is the same bytes."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(src.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                z.writestr(zipfile.ZipInfo(f"anomaly_hunter/{f.relative_to(src).as_posix()}", (1980, 1, 1, 0, 0, 0)), f.read_bytes())
    return out.getvalue()


def build(out, lock=None, cache=None):
    if out.exists() and (not out.is_dir() or any(out.iterdir())) and not (out / MARKER).is_file():
        raise Bad(f"{out} is not a folder this tool built (no {MARKER} in it): choose another --out, or empty it yourself")
    lock = plain(lock or load_lock())
    py = lock["pyodide"]
    tar = fetch(py["tarball"]["url"], py["tarball"]["sha256"], cache)
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        runtime = {n: checked(n, t.extractfile(f"package/{n}").read(), py["files"][n]) for n in RUNTIME}
    wheels = {p["file"]: fetch(p["url"], p["sha256"], cache) for p in lock["packages"]}
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    (out / MARKER).write_text("tools/web_engine.py empties and rebuilds this folder\n", encoding="utf-8")
    for name, data in {**runtime, **wheels, "engine.zip": zip_engine()}.items():
        (out / name).write_bytes(data)
    manifest = {"pyodide": [p["name"] for p in lock["packages"] if p["source"] == "pyodide"],
                "wheels": [p["file"] for p in lock["packages"] if p["source"] == "pypi"], "zip": "engine.zip"}
    (out / "engine.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
    return sum(f.stat().st_size for f in out.iterdir())


def audit(lock=None):
    """Exit code of pip-audit over every locked package, as tools/check.py audits constraints.txt: these are Pyodide's own
    builds, so they are not constraints.txt's pins (cryptography 47.0.0 there carried 4 advisories: the page never loads it)."""
    lines = [f"{p['name']}=={p['version']}" for p in (lock or load_lock())["packages"]]
    with tempfile.TemporaryDirectory() as tmp:
        req = Path(tmp) / "requirements.txt"
        req.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return subprocess.run([sys.executable, "-m", "pip_audit", "-r", str(req), "--no-deps", "--disable-pip", "--strict"]).returncode  # noqa: S603


def main(argv):
    try:
        if "--audit" in argv:
            return audit()
        if "--relock" in argv:
            text = relock(argv[argv.index("--pyodide") + 1] if "--pyodide" in argv else None)
            if "--check" in argv:
                if text != LOCK.read_text(encoding="utf-8"):
                    print(f"{LOCK.name} is not what {RELOCK} writes: run it and commit the lock", file=sys.stderr)
                    return 1
                print(f"{LOCK.name} is what {RELOCK} writes, byte for byte")
                return 0
            LOCK.write_text(text, encoding="utf-8")
            print(f"wrote {LOCK.name}")
            return 0
        out = Path(argv[argv.index("--out") + 1]) if "--out" in argv else ROOT / "dist" / "web-engine"
        size = build(out.resolve())
    except Bad as e:
        print(f"web engine not built: {e}", file=sys.stderr)
        return 1
    print(f"web engine built in {out}: {size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
