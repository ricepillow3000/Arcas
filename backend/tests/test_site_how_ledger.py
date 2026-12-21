"""AH-491 review: the Inside Arcas page says "Here is how Arcas saw it" over a small ledger with one balance typed wrong
(750 where 570 belongs). A five-row ledger is too short for the running balance check (8+ rows that move it), so the
page told a story the engine does not tell. This reads the ledger from site/how.html, scans it the way the pane does and
holds the page's steps and fix card to the engine's and the pane's own words."""
import re
from pathlib import Path

from anomaly_hunter.server import create_app
from test_site_sample import Tree

ROOT = Path(__file__).resolve().parents[2]
PAGE = (ROOT / "site" / "how.html").read_text(encoding="utf-8")
APP = create_app().test_client()
HEADS = ["Date", "Details", "In", "Out", "Balance"]


def number(text):
    text = text.strip()
    return float(text) if text else None


def ledger():
    tree = Tree()
    tree.feed(PAGE)
    body = tree.root.one("table", cls="how-ledger").one("tbody")
    return [[td.text().strip() for td in tr.all("td")] for tr in body.all("tr")]


def scan():
    rows = [[d, t, number(i), number(o), number(b)] for d, t, i, o, b in ledger()]
    r = APP.post("/scan", json={"columns": HEADS, "rows": rows, "limits": None, "order_by": None, "strength": 5})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["rows"]


def said():
    main = re.search(r"<main[\s\S]*</main>", PAGE).group(0)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", main)).replace("&minus;", "-").replace("\u2212", "-").replace("&amp;", "&")


def test_the_game_ledger_is_long_enough_for_the_balance_check_and_names_no_person():
    rows = ledger()
    assert len(rows) >= 8
    assert not re.search(r"Lee\b|Smith|Jones", " ".join(r[1] for r in rows))


def test_the_engine_flags_the_750_cell_and_only_it_and_suggests_570():
    out = scan()
    flagged = [i for i, r in enumerate(out) if r["severity"] in ("Medium", "High")]
    wrong = [i for i, r in enumerate(ledger()) if r[4] == "750"]
    assert len(wrong) == 1 and flagged == wrong
    row = out[wrong[0]]
    assert row["cells"] == ["Balance"] and row["likely"] == {"Balance": 570.0}
    assert "Balance 620 + In - Out = 570" in row["reason"]
    assert "does not follow the row above" in row["reason"] and "the row below starts from 570" in row["reason"]


def test_the_steps_and_fix_card_quote_what_the_engine_and_the_pane_say():
    text = said()
    reason = scan()[[r[4] for r in ledger()].index("750")]["reason"]
    assert "Balance 620 + In - Out = 570" in reason and "Balance 620 + In - Out = 570" in text
    pane = (ROOT / "frontend" / "features" / "fix.js").read_text(encoding="utf-8")
    assert "`${c} is ${v}, but the row above and the row below both carry on from ${typo}`" in pane
    assert "Balance is 750, but the row above and the row below both carry on from 570." in text
    assert "570. Accept?" not in text


def test_with_no_script_the_hint_points_up_at_the_ledger_it_sits_under():
    html = (ROOT / "site" / "how.html").read_text(encoding="utf-8")
    assert html.index("<table") < html.index("The mistake is marked above.")
