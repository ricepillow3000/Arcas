"""The CPython half of the web engine's parity check (AH-267), run by tools/web_parity.mjs: python tools/web_parity.py OUT.json
Builds the bodies the pane really sends for every bench sheet (backend/bench/score.py . and --blind: the pane's own
tableFromGrid reads each grid, bench/bridge.js) plus bad bodies, answers each through the real Flask app, and writes
{requests, answers, big}. The browser half replays the very same request texts through the worker, so the two sides can't
drift into asking different questions. Answers are [label, status, body]; headers are not compared (the worker's contract is
status + body)."""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "backend" / "bench"
sys.path[:0] = [str(ROOT / "backend"), str(BENCH)]
import datasets  # noqa: E402
import datasets2  # noqa: E402
import datasets3  # noqa: E402
from anomaly_hunter.server import create_app  # noqa: E402

PROFILE_ROWS = 500  # frontend/features/profile.js ROWS


def pane_tables():
    """Every bench sheet as the pane reads it: (group, name, table) with the bench's own seeds."""
    sets = {"main": datasets.make(7) + [d for sd in (11, 12, 13) for d in datasets2.make(sd)],
            "blind": [d for sd in (21, 22, 23) for d in datasets3.make(sd)]}
    jobs = []
    for ds in sets.values():
        for d in ds:
            fcols = [k for k, c in enumerate(d["grid"][d["header"]]) if c in d.get("formulas", {})]
            # excel.js reads formulasR1C1 as the formula or null for every cell
            formulas = [[f"=B{r + 1}-C{r + 1}" if r > d["header"] and k in fcols else None for k in range(len(row))]
                        for r, row in enumerate(d["grid"])] if fcols else None
            jobs.append({"op": "table", "grid": d["grid"], "formulas": formulas})
    tables = json.loads(subprocess.run(["node", str(BENCH / "bridge.js"), str(ROOT / "frontend")], input=json.dumps(jobs),  # noqa: S603, S607 - fixed command
                                       capture_output=True, text=True, check=True).stdout)
    names = [(g, d["name"]) for g, ds in sets.items() for d in ds]
    return [(g, n, t) for (g, n), t in zip(names, tables, strict=True)]


def scan_body(t, limits=None):
    """frontend/features/scan.js scanRequest, for a sheet with no saved decisions, rules or learned values."""
    return {"columns": t["columns"], "rows": t["rows"], "limits": limits, "order_by": None, "strength": 5, "power_bi": False,
            "start_row": t["startRow"], "sheet": "Sheet1", "decisions": None,
            "formulas": t["calc"] if t.get("calc") and any(any(r) for r in t["calc"]) else None,
            "learned": None, "off_list": None, "formats": None, "rules": None}


def main(out):
    client = create_app().test_client()
    requests, answers = [], []

    def ask(label, path, body, headers=None):
        text = body if isinstance(body, str) else json.dumps(body)
        r = client.post(path, data=text, content_type="application/json", headers=headers or {})
        requests.append({"label": label, "path": path, "body": text, "headers": headers or {}})
        answers.append([label, r.status_code, r.get_data(as_text=True)])
        return r

    tables = pane_tables()
    for i, (group, name, t) in enumerate(tables):
        tag = f"{group} {name}"
        first = ask(f"{tag} /scan", "/scan", scan_body(t)).get_json()
        ask(f"{tag} /scan with suggested limits", "/scan", scan_body(t, {k: list(v) for k, v in first["suggested_limits"].items()}))
        ask(f"{tag} /profile", "/profile", {"columns": t["columns"], "rows": t["rows"][:PROFILE_ROWS]})
        ri = next((k for k, row in enumerate(first["rows"]) if row["severity"]), 0)  # frontend/features/fix.js checkFix
        ask(f"{tag} /check", "/check", {"columns": t["columns"], "rows": t["rows"], "limits": first["limits"], "strength": 5,
                                        "row_index": ri, "changes": [{"col": 0, "value": t["rows"][ri][0]}]})
    t0 = tables[0][2]
    ask("bad: not JSON", "/scan", "this is { not json")
    ask("bad: not even text of a body", "/scan", "")
    ask("bad: nested too deep", "/scan", "[" * 100000 + "]" * 100000)
    ask("bad: too many cells", "/scan", scan_body({**t0, "columns": ["A"], "rows": [[0]] * 2_000_001, "calc": None}))
    ask("bad: wrong field types", "/scan", {"columns": "abc", "rows": 5, "strength": "high"})
    ask("bad: Origin evil", "/scan", scan_body(t0), {"Origin": "https://evil.example"})
    ask("bad: Origin evil on /check", "/check", {"columns": t0["columns"], "rows": t0["rows"]}, {"Origin": "https://evil.example"})
    big = scan_body(t0)  # the page-freeze check: the biggest sheet the pane sends is 50,000 rows here
    big["rows"] = [t0["rows"][k % len(t0["rows"])] for k in range(50_000)]
    big["formulas"] = None
    Path(out).write_text(json.dumps({"requests": requests, "answers": answers, "big": json.dumps(big), "sheets": len(tables),
                                    "not_found": client.get("/no-such-route").get_data(as_text=True)}), encoding="utf-8")
    print(f"{len(answers)} answers from CPython ({len(tables)} sheets)")


if __name__ == "__main__":
    main(sys.argv[1])
