"""Builds the folder GitHub Pages publishes (AH-269): the website, the Excel pane under app/ and its engine under
app/engine/web-engine/, where frontend/engine/worker.js looks for it.
    python tools/build_site.py [--out dist/site]
What goes out is decided twice. The source side: only files git tracks, in site/ and frontend/, on a short suffix allow-list,
never a symlink, never a hidden file; the PC's manifest and the pane's own dev files (any case) stay out; any other file
there stops the build and is named. The folder side: what was built must be exactly the files that list names, no text file
holds a local path or a private key, and every page under app/ carries its own <meta> policy (Pages sends no headers).
Standard library only, plus git; the engine part is tools/web_engine.py, with its lock."""
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import web_engine

ROOT = Path(__file__).resolve().parents[1]
MARKER = ".built-by-build_site.py"
PANE_SKIP = {"manifest.xml", "selfcheck.js", "package.json"}
ENGINE = "app/engine/web-engine/"
ALLOWED = {".html", ".css", ".js", ".png", ".svg", ".webp", ".woff2", ".txt", ".xml"}
TEXT = {".html", ".css", ".js", ".svg", ".txt", ".xml"}
LOCAL = re.compile(r"/home/|/root/|/Users/|/tmp/|[A-Za-z]:\\|file://|BEGIN [A-Z ]*PRIVATE KEY")
POLICY = re.compile(r'<meta http-equiv="Content-Security-Policy" content="default-src \'(?:none|self)\'[^"]*"')
COMMENT = re.compile(r"<!--.*?-->", re.S)
KEY = re.compile(r"BEGIN [A-Z ]*PRIVATE KEY")
ENGINE_SRC = "backend/anomaly_hunter"
ENGINE_SUFFIXES = {".py", ".json"}


class Bad(Exception):
    pass


def tracked(top):
    git = shutil.which("git")
    if not git:
        raise Bad("git is needed: only files it tracks are published")
    out = subprocess.run([git, "-C", str(ROOT), "ls-files", "-z", "--", top], capture_output=True, check=True).stdout  # noqa: S603
    return {n.decode()[len(top) + 1:] for n in out.split(b"\0") if n}


def scan(top, skip=()):
    """The files of one source folder that may go out, and the problems with the others."""
    base, known, names, found = ROOT / top, tracked(top), [], []
    for here, dirs, files in os.walk(base):
        rel = Path(here).relative_to(base)
        for d in list(dirs):
            if os.path.islink(Path(here) / d):
                found.append(f"{top}/{(rel / d).as_posix()}: a symlink")
            if d.startswith(".") or d == "__pycache__" or os.path.islink(Path(here) / d):
                dirs.remove(d)
        for f in files:
            name = (rel / f).as_posix()
            if f.startswith(".") or f.lower() in skip:
                continue
            if os.path.islink(base / name):
                found.append(f"{top}/{name}: a symlink")
            elif name not in known:
                found.append(f"{top}/{name}: not tracked by git")
            elif Path(f).suffix not in ALLOWED:
                found.append(f"{top}/{name}: a suffix nobody allowed")
            else:
                names.append(name)
    return sorted(names), found


def sources():
    site, bad1 = scan("site")
    pane, bad2 = scan("frontend", PANE_SKIP)
    if bad1 or bad2:
        raise Bad("the source holds files that must not go out:\n  " + "\n  ".join(bad1 + bad2))
    return site, pane


def expected(lock=None):
    lock = lock or web_engine.load_lock()
    engine = [*web_engine.RUNTIME, *(p["file"] for p in lock["packages"]), "engine.zip", "engine.json"]
    site, pane = sources()
    return set(site) | {f"app/{f}" for f in pane} | {ENGINE + f for f in engine}


def engine_problems(out):
    """What is inside engine.zip, not only its name: web_engine.zip_engine zips whatever lies in the folder, tracked or not."""
    path = out / ENGINE / "engine.zip"
    if not path.is_file():
        return []
    known, base, found = tracked(ENGINE_SRC), ROOT / ENGINE_SRC, []
    for here, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        found += [f"{ENGINE_SRC}/{(Path(here) / n).relative_to(base).as_posix()}: a symlink" for n in dirs + files if os.path.islink(Path(here) / n)]
    with zipfile.ZipFile(path) as z:
        for info in z.infolist():
            rel = info.filename.removeprefix("anomaly_hunter/")
            if rel not in known:
                found.append(f"engine.zip: {rel}: not tracked by git")
            elif Path(rel).suffix not in ENGINE_SUFFIXES or any(part.startswith(".") for part in Path(rel).parts):
                found.append(f"engine.zip: {rel}: a suffix or a hidden name nobody allowed")
            elif KEY.search(z.read(info).decode("utf-8", "replace")):
                found.append(f"engine.zip: {rel}: holds a private key")
    return found


def problems(out, lock=None):
    names = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()} - {MARKER}
    want = expected(lock)
    found = [f"{n}: not a file the build names" for n in sorted(names - want)]
    found += [f"{n}: listed but missing" for n in sorted(want - names)]
    ours = sorted(names & want)
    text = {n: (out / n).read_text(encoding="utf-8", errors="replace") for n in ours if Path(n).suffix in TEXT}  # the engine's runtime (.mjs) names /home/pyodide itself: its bytes are held by the lock
    found += [f"{n}: holds a local path or a private key" for n, t in text.items() if LOCAL.search(t)]
    found += [f"{n}: no working <meta> policy, and Pages sends no headers" for n, t in text.items() if n.startswith("app/") and Path(n).suffix == ".html" and not POLICY.search(COMMENT.sub("", t))]
    found += engine_problems(out)
    return found


def build(out, lock=None, cache=None):
    out = Path(out)
    if out.exists() and any(out.iterdir()) and not (out / MARKER).is_file():
        raise Bad(f"{out} is not a folder this tool built (no {MARKER} in it): choose another --out, or empty it yourself")
    lock = lock or web_engine.load_lock()
    if out.exists():
        shutil.rmtree(out)
    site, pane = sources()
    for name in site:
        copy(ROOT / "site" / name, out / name)
    for name in pane:
        copy(ROOT / "frontend" / name, out / "app" / name)
    try:
        web_engine.build(out / ENGINE, lock, cache)
    except web_engine.Bad as e:
        raise Bad(str(e)) from e
    (out / ENGINE / web_engine.MARKER).unlink()
    (out / MARKER).write_text("tools/build_site.py empties and rebuilds this folder\n", encoding="utf-8")
    found = problems(out, lock)
    if found:
        raise Bad("the folder would publish what it should not:\n  " + "\n  ".join(found))
    return sum(p.stat().st_size for p in out.rglob("*") if p.is_file())


def copy(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(src.read_bytes())


def main(argv):
    out = Path(argv[argv.index("--out") + 1]) if "--out" in argv else ROOT / "dist" / "site"
    try:
        size = build(out.resolve())
    except Bad as e:
        print(f"site not built: {e}", file=sys.stderr)
        return 1
    print(f"site built in {out}: {size / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
