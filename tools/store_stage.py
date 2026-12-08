"""Lays out the Store package's files: the manifest with its identity filled in, and the website's add-in file byte for byte."""
import argparse
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def stage(dest, name, publisher):
    dest = Path(dest)
    (dest / "addin").mkdir(parents=True)
    text = (ROOT / "packaging" / "store" / "AppxManifest.xml").read_text(encoding="utf-8")
    (dest / "AppxManifest.xml").write_bytes(text.replace("{{NAME}}", name).replace("{{PUBLISHER}}", publisher).encode("utf-8"))
    shutil.copyfile(ROOT / "site" / "arcas.xml", dest / "addin" / "arcas.xml")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("dest")
    ap.add_argument("--name", required=True)
    ap.add_argument("--publisher", required=True)
    a = ap.parse_args()
    stage(a.dest, a.name, a.publisher)
