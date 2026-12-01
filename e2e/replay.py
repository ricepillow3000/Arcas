"""The PC's half of mode web (AH-268): python e2e/replay.py ANSWERS.json
Every request the page sent its own engine, with the answer it got, is asked again of the real Flask app in CPython. The
two must say the same, word for word: the pane's flags, its checks and the engine's refusals."""
import json
import sys

from anomaly_hunter.server import create_app

client = create_app().test_client()
asked = json.load(open(sys.argv[1], encoding="utf-8"))
same = 0
for k, a in enumerate(asked):
    if a["method"] != "POST" or a.get("status") is None:
        continue
    r = client.post(a["path"], data=a["body"], content_type="application/json")
    if (r.status_code, r.get_data(as_text=True)) != (a["status"], a["answer"]):
        sys.exit(f"answer {k} ({a['path']}) differs: the PC says {r.status_code} {r.get_data(as_text=True)[:200]!r}, the page said {a['status']} {a['answer'][:200]!r}")
    same += 1
print(same)
