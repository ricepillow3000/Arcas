"""AH-361: the real-ledger blind round, graded like the ledger scorecard (tests/test_ledger_scorecard.py).
python backend/bench/blind_ledgers.py scan GRIDS.json OUT.json   - the real pane code and engine on the grids, no key
python backend/bench/blind_ledgers.py grade GRIDS.json OUT.json KEY.json - the four numbers against John's bar (fixed counts only plants the sheet's own arithmetic proves, AH-384)
The grids and the key live outside the repo (blind_round1_plant.py makes them); only this script and the planter are kept."""
import importlib.util
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import provable

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("card", os.path.join(HERE, "..", "tests", "test_ledger_scorecard.py"))
card = importlib.util.module_from_spec(spec)
spec.loader.exec_module(card)


def scan(books):
    tables = card.node([{"op": "table", "grid": d["grid"], "formulas": d.get("formulas")} for d in books])
    out = []
    for d, t in zip(books, tables):
        lim = card.scan(t, None, d.get("borders"))
        limits = {k: list(v) for k, v in lim["suggested_limits"].items()}
        res = card.scan(t, limits, d.get("borders"))
        flagged = [k for k, row in enumerate(res["rows"]) if card.flag(row)]
        recs = card.node([{"op": "rec", "columns": t["columns"], "rows": t["rows"], "i": k, "limits": limits,
                           "reason": res["rows"][k]["reason"], "startRow": t["startRow"], "startCol": t["startCol"],
                           "extra": res["rows"][k], "calc": t["calc"][k] if t.get("calc") else None} for k in flagged]) if flagged else []
        rows = [t["startRow"] + 1 + k for k in flagged]
        out.append({"name": d["name"], "table": t, "res": res, "recs": {"rows": rows, "recs": recs}})
    return out


def grade(books, scanned, key):
    graded = []
    for d, s in zip(books, scanned):
        d = dict(d, planted=provable.mark(d["grid"], sorted(key[d["name"]], key=lambda p: p["row"])), dup_sources=d.get("dup_sources", []))
        graded.append((d, card.grade(d, s["table"], s["res"], s["recs"])))
    result = card.tally([d for d, _ in graded], [g for _, g in graded])
    result["seconds"] = 0.0
    card.show(result)
    bar = {"found >= 90": result["found"] >= 90, "fixed >= 80": result["fixed"] >= 80,
           "wrong == 0": result["total"]["wrong"] == 0, "clean FA == 0": result["total"]["fa"] == 0}
    print("BAR", "pass" if all(bar.values()) else "FAIL: " + ", ".join(k for k, ok in bar.items() if not ok))
    return all(bar.values())


if __name__ == "__main__":
    books = json.load(open(sys.argv[2], encoding="utf-8"))
    if sys.argv[1] == "scan":
        json.dump(scan(books), open(sys.argv[3], "w", encoding="utf-8"))
    else:
        sys.exit(0 if grade(books, json.load(open(sys.argv[3], encoding="utf-8")), json.load(open(sys.argv[4], encoding="utf-8"))) else 1)
