"""Builds the web engine (AH-267): the Arcas engine running inside the Excel pane, no exe, nothing to install.
    python tools/web_engine.py [--out dist/web-engine]     build the folder frontend/engine/worker.js loads
    python tools/web_engine.py --audit                      pip-audit (strict) on name==version of every package in it
Everything downloaded is named in tools/web_engine.lock.json by exact version and sha256, and a file whose bytes are not
those fails the build, so a changed CDN or registry file can never get into the folder. Files are cached by their sha256
(dist/web-engine-cache, or $ARCAS_WEB_CACHE): a second build needs no network. The folder holds the Pyodide runtime, the
packages the engine imports (Pyodide's own builds, and pure-Python wheels at the repo's pins where Pyodide has none),
engine.zip (backend/anomaly_hunter) and engine.json (what the worker loads). Standard library only."""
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


def fetch(url, want, cache=None):
    """One locked file: from the cache when it is there (and still the right bytes), else from its address."""
    cache = cache or cache_dir()
    kept = cache / want
    if kept.exists():
        return checked(url, kept.read_bytes(), want)
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in HOSTS:
        raise Bad(f"{url}: the lock may only name https addresses on {', '.join(sorted(HOSTS))}")
    # nosemgrep: dynamic-urllib-use-detected - https only, on the three hosts above, and the bytes are checked below
    with urllib.request.urlopen(url, timeout=120) as r:  # noqa: S310
        data = checked(url, r.read(), want)
    cache.mkdir(parents=True, exist_ok=True)
    tmp = kept.with_name(f"{want}.part")
    tmp.write_bytes(data)
    tmp.replace(kept)  # a half-written file never gets the name a later run trusts
    return data


def load_lock(path=LOCK):
    lock = json.loads(path.read_text(encoding="utf-8"))
    for p in lock["packages"]:
        if not re.fullmatch(r"[0-9a-f]{64}", p["sha256"]):
            raise Bad(f"{p['name']}: not a sha256")
    return lock


def zip_engine(src=ROOT / "backend" / "anomaly_hunter"):
    """backend/anomaly_hunter as engine.zip: sorted, one fixed date, no __pycache__, so the same code is the same bytes."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(src.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                z.writestr(zipfile.ZipInfo(f"anomaly_hunter/{f.relative_to(src).as_posix()}", (1980, 1, 1, 0, 0, 0)), f.read_bytes())
    return out.getvalue()


def build(out, lock=None, cache=None):
    lock = lock or load_lock()
    py = lock["pyodide"]
    tar = fetch(py["tarball"]["url"], py["tarball"]["sha256"], cache)
    with tarfile.open(fileobj=io.BytesIO(tar)) as t:
        runtime = {n: checked(n, t.extractfile(f"package/{n}").read(), py["files"][n]) for n in RUNTIME}
    wheels = {p["file"]: fetch(p["url"], p["sha256"], cache) for p in lock["packages"]}
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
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
        out = Path(argv[argv.index("--out") + 1]) if "--out" in argv else ROOT / "dist" / "web-engine"
        size = build(out.resolve())
    except Bad as e:
        print(f"web engine not built: {e}", file=sys.stderr)
        return 1
    print(f"web engine built in {out}: {size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
