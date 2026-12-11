"""The three privacy pages keep up with what the code does (AH-87): what the pane keeps and how to clear it, the relay's
terms as configured, and a cost Google can charge. The twins' rule (test_fix.py) checks they name every place and file;
this checks the rest of what they promise, and that the pane's and the website's sections stay word for word the same.
"""
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PAGES = ("PRIVACY.md", "frontend/privacy.html", "site/privacy.html")


def words(page):
    return " ".join(re.sub(r"<[^>]+>|`|\*\*", "", (ROOT / page).read_text(encoding="utf-8")).replace("&gt;", ">").split())


def test_every_privacy_page_says_what_the_pane_keeps_how_to_clear_it_and_the_relays_terms_as_configured():
    caps = tomllib.loads((ROOT / "relay" / "wrangler.toml").read_text(encoding="utf-8"))["vars"]
    promises = (
        "anomalyHunterAutoFix", "anomalyHunterPowerBi", "anomalyHunterAiMemory", "anomalyHunterLive", "anomalyHunterSound", "anomalyHunterProvenCodes",
        "localStorage",  # the pane's own keys, by name
        "Forget what this workbook saved", "Options > Saved in this workbook", "It changes no cell",
        # the relay's counter is the last day's until the next day's first call replaces it (relay/worker.js Counter)
        "for the last day anyone used it", "The first call of a new day replaces it",
        f"{caps['DAILY_PER_INVITE']} AI calls per invite and {caps['DAILY_TOTAL']} for everyone together a day",
        "John can turn off any invite at any time", "no promise it is up",
        "billing turned on can be charged by Google",
        # AH-104: the key and the invite code are sealed for this Windows account, and what that does not stop is said
        "sealed with Windows' own encryption (DPAPI) for your Windows account", "a program running as you could still open it",
        "server.log.1 keeps the run before",  # AH-106: the last run's log outlives the next start
    )
    for page in PAGES:
        said = words(page)
        assert [p for p in promises if p not in said] == [], page
        assert "one counter for today" not in said, page


def test_the_panes_privacy_sections_and_the_websites_are_word_for_word_the_same():
    def sections(page):
        src = (ROOT / page).read_text(encoding="utf-8")
        return {m[1]: " ".join(re.sub(r"<[^>]+>", "", m[2]).split())
                for m in re.finditer(r'<section[^>]*\sid="(\w+)"[^>]*>(.*?)</section>', src, re.DOTALL)}
    pane, site = sections("frontend/privacy.html"), sections("site/privacy.html")
    assert set(pane) == {"intro", "collect", "use", "share", "rights", "security", "changes"}
    assert {k: v for k, v in site.items() if k != "site"} == pane


def test_every_privacy_page_says_how_a_kits_invite_code_is_kept_and_all_that_accepts_undo_keeps():
    """AH-130: the kit's code was said to be copied (it now is sealed, as a pasted one is, and the kit's own file stays
    plain), Accept's Undo record keeps the old number formats and what Accept wrote as well as the old values, the kit's
    uninstall clears Excel's add-in cache like the app's, and a developer setting can send invite calls elsewhere."""
    promises = (
        "It saves the kit's invite code in the folder above, sealed like a code you paste",
        "The kit folder keeps its own invite-code.txt as plain text",
        "Like the app's uninstall, it also deletes Excel's add-in cache",
        "the old values and number formats of the cells you changed with Accept, and what Accept wrote in them",
        "ANOMALY_HUNTER_RELAY",
        "if Windows still holds it, it stays until the next update or uninstall",
    )
    for page in PAGES:
        said = words(page)
        assert [p for p in promises if p not in said] == [], page
        assert "copies the kit's invite code" not in said, page
    assert "site/privacy.html" in words("PRIVACY.md")  # its twins, both named
    hint = words("frontend/taskpane.html")
    assert "the old values and number formats of the cells you changed with Accept, and what Accept wrote (for Undo)" in hint
    assert '"ANOMALY_HUNTER_RELAY"' in (ROOT / "backend/anomaly_hunter/ai/client.py").read_text(encoding="utf-8")


def test_both_support_pages_answer_invite_kit_users_the_certificate_question_and_where_the_log_is():
    """AH-130: the checker, update and uninstall answers named only Arcas.exe, which a kit has not; nothing said what to
    do when Windows asks about the certificate (a No stops the install) or where the log every engine error names is."""
    from anomaly_hunter import server
    bat = (ROOT / "install.bat").read_text(encoding="utf-8")
    app = (ROOT / "backend/anomaly_hunter/app.py").read_text(encoding="utf-8")
    assert '"%~1"=="/u"' in bat and 'rd /s /q "%LOCALAPPDATA%\\Microsoft\\Office\\16.0\\Wef"' in bat  # the kit's uninstall, as said
    assert "Windows didn't trust the certificate" in app and "return fail(" in app  # a No ends the install
    for page in ("frontend/support.html", "site/support.html"):
        said = words(page)
        missing = [p for p in (
            # AH-227 W-13: "invite kit" in plain words: the folder John shares
            "With a setup kit from John, double-click install.bat in the kit folder instead",
            "run install.bat /u in the kit folder, then delete the kit folder",
            "Like the app's uninstall, it also clears Excel's add-in cache",
            f'a certificate from "{server.CERT_NAME}". Click Yes',
            "It works only for localhost and 127.0.0.1 on this PC", "the key that made it is never saved", "uninstall removes it",
            "If you click No, the install stops",
            'Some PCs show "Open File - Security Warning" instead: click Run',
            f"%LOCALAPPDATA%\\{server.HOME.name}", "server.log is this run's, server.log.1 the run before",
            "It can quote values from your sheet",
        ) if p not in said]
        assert missing == [], page
    assert "nothing is sent until" not in words("site/support.html") and "nothing is posted until you press Submit there" in words("site/support.html")


EMAIL = "john4000.nguyen@gmail.com"
MAILTO = f'<a href="mailto:{EMAIL}">{EMAIL}</a>'

def test_every_privacy_page_names_who_runs_arcas_and_how_to_reach_him():
    # AH-125 (John, "so we don't get sued"): a privacy policy names who is responsible for it and how to reach them.
    # A phone and the support page, and since AH-134 (John, 2026-11-05: "add my official email") his one email address,
    # never any other (AH-125 had kept every address out: a public inbox fills with spam, a risk John chose to take)
    for page in PAGES:
        said, src = words(page), (ROOT / page).read_text(encoding="utf-8")
        assert "Arcas is made and run by John Nguyen (GitHub: ricepillow3000)" in said, page
        assert "(770) 265-9930" in said and "support page" in said.lower() and EMAIL in said, page
        assert set(re.findall(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", src, re.I)) == {EMAIL}, page
        assert "An email to John goes to his Gmail, so Google's terms apply to it" in said, page
    for page in PAGES[1:]:  # the phone is a link a phone can call, the email one that opens a new email
        src = (ROOT / page).read_text(encoding="utf-8")
        assert '<a href="tel:+17702659930">(770) 265-9930</a>' in src and MAILTO in src, page


def test_every_privacy_page_says_a_crisis_request_goes_nowhere():
    # AH-125: ai/care.py answers words of someone in crisis itself; the pages say so, under what AI help sends
    for page in PAGES:
        assert "If what you type to Ask AI reads as someone in crisis, the pane shows helpline numbers instead and sends nothing to the AI" in words(page), page


def test_the_relay_stores_no_upload_keeps_no_logs_and_has_no_public_bucket():
    # AH-125 ("uploads not stored publicly, no public storage buckets"): the relay's only storage is the Durable Object
    # that holds the day's counter (relay/worker.js Counter); no KV, R2 or D1 binding exists for a request to land in,
    # and Workers' saved logs (on by default) are off. relay/test.mjs checks the counter never holds a request's words
    conf = tomllib.loads((ROOT / "relay" / "wrangler.toml").read_text(encoding="utf-8"))
    assert conf["observability"]["enabled"] is False
    assert [b["class_name"] for b in conf["durable_objects"]["bindings"]] == ["Counter"]
    stores = ("kv_namespaces", "r2_buckets", "d1_databases", "queues", "vectorize", "analytics_engine_datasets",
              "hyperdrive", "logpush", "tail_consumers", "services")
    assert [s for s in stores if s in conf] == []
    assert "logs" not in conf.get("observability", {}) or conf["observability"]["logs"].get("enabled") is False


def test_every_privacy_page_says_the_website_alone_may_count_page_views_and_what_the_counter_sends():
    # AH-126 (John, 2026-11-04): the website may count page views with GoatCounter (site/count.js, silent until John sets
    # his code there). The pages said "no analytics and no tracking" of everything and named no counter among the third
    # parties, which the counter would make false for the website; the add-in itself still has neither
    for page in PAGES:
        said, src = words(page), (ROOT / page).read_text(encoding="utf-8")
        assert "There are no accounts and no cookies, and the add-in has no analytics and no tracking" in said, page
        assert "no accounts, no analytics and no tracking" not in said, page
        assert "never the add-in, the pane or the engine" in said and "the page's address" in said, page
        assert "no cookie, no referrer, no title, no screen size" in said and "Do Not Track or Global Privacy Control" in said, page
        assert "https://www.goatcounter.com/help/privacy" in src, page
    site = words("site/privacy.html")
    assert "runs no analytics" not in site and "no cookies or analytics" not in site
    # what the pages promise is what the code does: the path alone, no referrer, silent with no code, under DNT and GPC
    js = (ROOT / "site" / "count.js").read_text(encoding="utf-8")
    assert re.search(r'^\s*const COUNTER = "[a-z0-9-]{0,63}";$', js, re.M)  # empty until John sets his code
    assert '".goatcounter.com/count?p=" + encodeURIComponent(location.pathname)' in js and 'referrerPolicy = "no-referrer"' in js
    assert 'doNotTrack === "1"' in js and "globalPrivacyControl" in js
    # ... and the pane and the engine never reach it: only the privacy page's link names it outside the website
    named = [p.relative_to(ROOT).as_posix() for d in ("frontend", "backend/anomaly_hunter") for p in (ROOT / d).rglob("*")
             if p.is_file() and p.suffix in (".html", ".js", ".py", ".css", ".xml") and "node_modules" not in p.parts
             and "goatcounter" in p.read_text(encoding="utf-8", errors="ignore").lower()]
    assert named == ["frontend/privacy.html"], named


def test_both_support_pages_give_johns_phone_beside_the_question_form():
    # AH-126: the pane's support page said its buttons were "the only public ways to reach John" once the privacy pages
    # also gave his phone (AH-125), and the website's support page named neither him nor the phone
    for page in ("frontend/support.html", "site/support.html"):
        src = (ROOT / page).read_text(encoding="utf-8")
        assert '<a href="tel:+17702659930">(770) 265-9930</a>' in src and "John" in src and MAILTO in src, page
        assert set(re.findall(r"[\w.+-]+@[\w-]+\.[a-z]{2,}", src, re.I)) == {EMAIL}, page
    assert f"The only public ways to reach John are the buttons on this page, his email, {EMAIL}, and his phone, (770) 265-9930" in words("frontend/support.html")


def test_every_message_form_assigns_john_so_his_phone_is_pinged():
    # AH-134 (John, 2026-11-05: "make it so that the message appears as a text for me"): a message from the website lands
    # as a GitHub issue; each issue form assigns it to John, and the GitHub app on his phone sends a push alert for every
    # issue assigned to him. A form set in the template applies for anyone, unlike an assignees= link parameter
    for form in ("contact.yml", "support_request.yml"):
        src = (ROOT / ".github" / "ISSUE_TEMPLATE" / form).read_text(encoding="utf-8")
        assert re.search(r'^assignees: \["ricepillow3000"\]$', src, re.M), form
    assert "Arcas is made and run by John Nguyen" in words("site/support.html")


def test_every_privacy_page_says_the_websites_forms_send_nothing_and_the_profile_links_load_nothing():
    # AH-133 (John, 2026-11-05): the home page gained a contact form and links to John's LinkedIn, Handshake and GitHub.
    # The form sends nothing itself (support.js opens a prefilled public GitHub issue the visitor submits there), and the
    # profiles are plain links: tools/test_site.mjs holds the page to both. The three twins say so in the same words
    said = (
        "The website's contact form and support form send nothing themselves: each opens a public GitHub issue filled in "
        "with what you typed, which you submit on GitHub yourself, or, with Email John instead, a new email in your own "
        "email app, which you send yourself",  # AH-135: the forms' second way, for a visitor with no GitHub account
        "The links to John's LinkedIn, Handshake and GitHub profiles are plain links: nothing loads from LinkedIn, "
        "Handshake or GitHub until you click one, and then that site's own terms apply",
    )
    for page in PAGES:
        assert [s for s in said if s not in words(page)] == [], page


def test_every_privacy_page_says_arcas_is_listed_in_installed_apps_and_removes_its_own_file():
    # AH-136: the installer now writes a per-user Installed apps entry (app.UNINSTALL) and an uninstall from there deletes
    # the running app file too; the twins name what is installed and what uninstall removes, so they say both
    for page in PAGES:
        said = words(page)
        assert "Settings > Apps > Installed apps" in said and "its Installed apps entry" in said, page
        assert "the app file too" in said and "except the app file itself" not in said, page


def test_every_privacy_page_says_uninstall_clears_excels_add_in_cache_and_leaves_workbooks_alone():
    """AH-276 review: sentences cut to fit a page-size cap made the pages untrue; app.uninstall deletes the Wef folder
    (other add-ins forget their settings) and never opens a workbook."""
    for page in PAGES:
        said = words(page)
        assert "may need to be added again and may forget their settings" in said, page
        assert ("It never touches your workbooks, so settings a scan saved inside a workbook stay there until you use "
                "Forget what this workbook saved in each one") in said, page
        assert "the app file too, a few seconds after it closes" in said, page
        assert "(the Wef folder)" in said, page


def test_every_privacy_page_says_what_ask_ai_remembers_how_much_of_it_goes_and_how_to_forget_it():
    # AH-143 (John, 2026-11-06): Ask AI remembers the fixes the user accepted, on this PC, and will send up to 5 of the
    # flagged column's with each request once its memory is switched on. The numbers are the pane's (features/memory.js)
    # and the engine's (/fix). AH-145: while it is off (client.py), the pages say the fixes are not sent yet
    from anomaly_hunter.ai import client
    from anomaly_hunter.server import create_app
    off = "with_memory(_fix_prompt, _fits, on=False)" in (ROOT / "backend/anomaly_hunter/ai/client.py").read_text(encoding="utf-8")
    assert off, "Ask AI's memory is on: say in the three privacy pages and #fix-sends that the fixes are sent, then here"
    src = (ROOT / "frontend/features/memory.js").read_text(encoding="utf-8")
    kept, sent, offered = map(int, re.search(r"MAX_KEPT = (\d+), SENT = (\d+), OFFERED = (\d+)", src).groups())
    body = {"columns": ["Units"], "rows": [[1], [500]], "row_index": 1, "start_row": 0, "start_col": 0}
    one = {"h": "Units", "k": "fix", "o": "1", "n": "2"}
    assert create_app().test_client().post("/fix", json={**body, "memory": [one] * (offered + 1)}).status_code == 400
    # AH-153: the pane hands the engine up to 20; the engine picks which go to the AI, never more than the pages say
    from anomaly_hunter.ai import memory
    assert (memory.SENT, memory.OFFERED) == (sent, offered)
    many = [{**one, "o": str(k), "n": str(k + 1)} for k in range(offered)]
    assert len(memory.select(memory.rank(many, "Units weird limit is 90; this is 500", 500), "Units weird limit is 90; this is 500", 500)) == sent
    assert '"anomalyHunterAiMemory"' in (ROOT / "frontend/constants/index.js").read_text(encoding="utf-8")
    promises = (
        f"Ask AI's memory (anomalyHunterAiMemory) is saved there too: up to {kept} fixes you accepted",
        "each with its column name, the kind of fix, and the old and new values. Undo takes a fix back out",
        f"Up to {sent} fixes you accepted before in a column with the same name as the flagged one",
        "are sent with Ask AI only once the AI memory is switched on in a later update. Until then they stay on this PC",
        "Forget what the AI learned", "It removes every fix Ask AI remembers on this PC, for every workbook",
        "Uninstalling also removes them with Excel's add-in cache",
    )
    for page in PAGES:
        said = words(page)
        assert [p for p in promises if p not in said] == [], page
    hint = words("frontend/taskpane.html")
    assert (f"Up to {sent} fixes you accepted before in a column with this name (the name, the kind of fix, and the old and new "
            "values) are sent only once the AI memory is switched on in a later update") in hint
    # AH-145 (John, 2026-11-07): with your own key a busy or used-up main model hands the request to the engine's backups,
    # named on every page; the relay (deployed by John by hand) asks its one model, and the pages say invites get only it
    assert len(client.GEMINI_FALLBACKS) == 1, "the pages name one backup: name every one, then here"
    relay = tomllib.loads((ROOT / "relay" / "wrangler.toml").read_text(encoding="utf-8"))["vars"]["MODELS"]
    assert relay == client.GEMINI_MODEL, "the relay asks a backup: say so in the three privacy pages, then here"
    for page in PAGES:
        assert (f"With your own key or an invite code, Google's main Gemini model ({client.GEMINI_MODEL}) answers. With your own Google key, if that "
                "model is busy or its free requests for the day are used up, the same request goes to a backup Gemini model "
                f"({client.GEMINI_FALLBACKS[0]}), also Google's, and the pane says so. With an invite code, only the main "
                "model answers") in words(page), page
    assert f"Ask AI remembers up to {kept} fixes you accepted, on this PC and for every workbook" in hint


def test_every_privacy_page_says_where_the_free_ai_sends_what_it_counts_and_its_caps_as_configured():
    # AH-151 (John, 2026-11-09): with no key or invite of its own, Ask AI goes to the relay's public tier. The pages name
    # its model and caps from relay/wrangler.toml, and what the relay keeps of a network: a keyed hash, never the IP
    conf = tomllib.loads((ROOT / "relay" / "wrangler.toml").read_text(encoding="utf-8"))
    caps, minute = conf["vars"], next(r["simple"]["limit"] for r in conf["ratelimits"] if r["name"] == "BURST")
    assert "," not in caps["PUBLIC_MODELS"], "the free AI asks a backup: name every model in the three privacy pages, then here"
    promises = (
        "With no key or invite code of your own, AI help uses John's free AI",
        # AH-227 W-13: "John's relay" named neither a relay nor what it is to a stranger: his server on Cloudflare
        f"to John's server on Cloudflare, which passes it to Google's {caps['PUBLIC_MODELS']} with John's key",
        "counts each network's AI calls for the day under a code made from the day and your IP address with the server's secret key",
        "It never stores your IP address or the request",
        f"{caps['PUBLIC_DAILY_PER_NETWORK']} AI calls per network and {caps['PUBLIC_DAILY_TOTAL']} for every free user together a day",
        # AH-158: the minute's limit (BURST) and an IPv6 /48's day, as configured
        f"at most {minute} calls a minute from one network, and {caps['PUBLIC_DAILY_PER_48']} a day from one IPv6 /48",
    )
    for page in PAGES:
        said = words(page)
        assert [p for p in promises if p not in said] == [], page
        assert "AI help works only after you paste" not in said and "To turn off AI help, click" not in said, page


def test_every_privacy_page_says_the_workbook_keeps_the_numbers_of_the_last_check_and_forget_removes_them():
    """AH-157: the pane says the last check when a workbook opens again, from a record it keeps in the workbook: its
    numbers only, never a value or a reason. The three privacy pages, the pane's own hint and Forget name it. AH-261: that
    record is also what lets the pane check that sheet again by itself when the file opens, changing nothing in the workbook."""
    kept = ("the numbers of the last check (the sheet's name, when it ran, the slider's level, and how many rows it read "
            "and flagged, never a value or a reason, so the pane can say them when the file opens again, and check that sheet again then without changing anything)")
    for page in PAGES:
        said = words(page)
        assert kept in said, page
        assert "the colours your highlighted cells had before, the numbers of the last check, and the setting that opens the pane with the file" in said, page
    assert '"anomalyHunterLastScan"' in (ROOT / "frontend/constants/index.js").read_text(encoding="utf-8")
    assert "the numbers of the last check (how many rows it read and flagged, never a value)" in words("frontend/taskpane.html")
    assert "When you open a workbook it checked before, it checks that sheet again by itself and changes nothing in the workbook until you tap." in words("frontend/taskpane.html")


def test_every_privacy_page_says_apply_all_writes_a_what_arcas_changed_sheet_into_your_workbook_and_forget_leaves_it():
    """AH-255: Apply all (and Fix proven mistakes by itself, a switch kept in the workbook) writes into the person's own
    workbook: the cells it fixes, and a sheet named What Arcas changed, values only. The pages, the pane's own hints and
    Forget say so, and the pane keeps the switch under the key Forget removes."""
    said = ("the Fix proven mistakes by itself switch (anomalyHunterApplyAll, kept only if you turn it on)",
            "Apply all and Fix proven mistakes by itself change a cell only for a slip of extra zeros, a flipped sign or a short form the column spells out",
            "a sheet named What Arcas changed to your workbook the first time, then a row for every cell it changes: when, the sheet, the cell, the old value, the new value and why, as plain values and never a formula",
            "Undo all marks those rows Undone and deletes none",
            "The sheet stays in the file until you delete it, and Forget what this workbook saved leaves it",
            "the limits, the strength slider, the Fix proven mistakes by itself switch, the auto-fix list")
    for page in PAGES:
        assert [p for p in said if p not in words(page)] == [], page
    pane = words("frontend/taskpane.html")
    assert "adds a sheet named What Arcas changed to this workbook" in pane
    assert "the Fix proven mistakes by itself switch" in pane
    assert 'PROVEN_KEY = "anomalyHunterApplyAll"' in (ROOT / "frontend/constants/index.js").read_text(encoding="utf-8")
    assert '[PROVEN_KEY, "the Fix proven mistakes by itself switch"]' in (ROOT / "frontend/features/forget.js").read_text(encoding="utf-8")
    assert 'export const RECEIPT = "What Arcas changed";' in (ROOT / "frontend/features/ready.js").read_text(encoding="utf-8")


def test_every_privacy_page_says_what_the_pane_reads_before_a_scan_and_that_it_sends_and_saves_nothing():
    """AH-169: Before you scan reads the sheet on this PC to say what a scan will check. The pages say how much it reads,
    and the pane reads exactly that much."""
    said = ("Before a scan, the pane reads your sheet's header and first 500 rows on your PC to say what the scan will check; "
            "it sends nothing to the internet and saves nothing.")
    for page in PAGES:
        assert said in words(page), page
    assert "const ROWS = 500," in (ROOT / "frontend/features/profile.js").read_text(encoding="utf-8")


def test_every_privacy_page_says_what_the_copied_tabs_check_and_check_as_you_work_read_and_that_they_send_and_save_nothing():
    """AH-180: Find problems reads every tab to find two holding the same numbers, on this PC. AH-181: Check as you work
    reads the sheet a user changes, on this PC, and keeps its two switches there. The pages say how much is read and the
    switches' names, and the pane reads exactly that much and keeps them under those names. AH-220: where Excel allows
    it, Check as you work goes on after the pane is closed, until the workbook is: the manifest's runtime lives as long."""
    said = ("Find problems also reads the first 5,000 rows of every tab (up to 20) on your PC, to say when two tabs hold the "
            "same numbers; it sends nothing to the internet and saves nothing.",
            "Check as you work reads the sheet you change on your PC, a moment after you change it, to say when a cell you "
            "changed looks wrong, and where your Excel allows it, goes on after you close the pane until you close the workbook; "
            "it sends nothing to the internet and saves nothing.",
            "The two Check as you work switches (anomalyHunterLive and anomalyHunterSound) are saved there too.")
    for page in PAGES:
        assert [p for p in said if p not in words(page)] == [], page
    assert "const TABS = 20, TAB_ROWS = 5000;" in (ROOT / "frontend/services/excel.js").read_text(encoding="utf-8")
    constants = (ROOT / "frontend/constants/index.js").read_text(encoding="utf-8")
    assert '"anomalyHunterLive"' in constants and '"anomalyHunterSound"' in constants
    assert "scanRequest(s, false)" in (ROOT / "frontend/features/live.js").read_text(encoding="utf-8")  # no Power BI copy
    assert '<Runtime resid="Taskpane.Url" lifetime="long"/>' in (ROOT / "frontend/manifest.xml").read_text(encoding="utf-8")


def test_every_privacy_page_says_the_workbook_keeps_codes_of_the_values_dismissed_and_the_checks_stopped():
    """AH-205: a Dismiss teaches the sheet and "Stop checking ..." mutes a check, both kept in the workbook: codes and
    [kind, column], never a value. The pages, the pane's own hint and Forget name them, and the pane keeps them under
    the keys Forget removes."""
    kept = ("a short code for each value you dismissed and the checks you stopped (the column and the kind of check, worked "
            "out on your PC, never the values themselves, so the next scan of that sheet, and Check as you work, do not flag "
            "them again)")
    for page in PAGES:
        said = words(page)
        assert kept in said, page
        assert "the code of each row you fixed or dismissed, the codes of the values you dismissed and the checks you stopped," in said, page
    assert "a short code for each value you dismissed and the checks you stopped (never the values)" in words("frontend/taskpane.html")
    forget = (ROOT / "frontend/features/forget.js").read_text(encoding="utf-8")
    assert '[ACCEPTED_KEY, "the codes of the values you dismissed"]' in forget and '[IGNORED_KEY, "the checks you stopped"]' in forget


def test_every_privacy_page_says_the_workbook_keeps_the_subject_rules_that_held_as_their_kind_and_headers():
    """AH-217: a subject rule that held is kept in the workbook (its kind and the headers it names, never a cell or the
    AI's words) and checked by every later scan with no AI. The pages, the pane's own hints and Forget name it, and the
    pane keeps it under the key Forget removes, as the rule's kind and headers alone."""
    kept = ("the subject rules that held when you clicked Check subject rules with AI (each rule's kind and the column "
            "headers it names, never a cell or the AI's words, so every later scan of that sheet checks them on your PC "
            "with no AI)")
    for page in PAGES:
        said = words(page)
        assert kept in said, page
        assert "the checks you stopped, the subject rules that held, the colours" in said, page
        assert "The rules that hold are kept in the workbook, and every later scan of that sheet checks them on this PC without asking the AI." in said, page
    pane = words("frontend/taskpane.html")
    assert "the subject rules that held (their kind and headers)" in pane
    assert "Rules that hold are kept in this workbook, and every scan checks them on this PC with no AI." in pane
    assert '[RULES_KEY, "the subject rules that held"]' in (ROOT / "frontend/features/forget.js").read_text(encoding="utf-8")
    assert 'RULES_KEY = "anomalyHunterRules"' in (ROOT / "frontend/constants/index.js").read_text(encoding="utf-8")
    kept_js = (ROOT / "frontend/features/rules.js").read_text(encoding="utf-8")
    assert 'const NAMES = ["target", "first", "then", "value", "when", "after", "id", "parent"], LISTS = ["plus", "minus", "factors"];' in kept_js
    assert "const out = { kind: r.kind };" in kept_js  # a rule is rebuilt from its kind and these headers alone


def test_every_privacy_page_and_the_pane_say_ask_ai_swaps_emails_phones_ssns_and_cards_and_check_words_does_not():
    """AH-206: Ask AI masks emails, phone numbers, SSNs and card numbers on this PC (ai/pii.py) and puts them back in
    the answer; Check words sends its words as they are. The pages, and the pane beside the Ask AI box, say both."""
    from anomaly_hunter.ai import client
    swapped = ("Before it goes, emails, phone numbers, US Social Security numbers and card numbers written in their usual "
               "forms are swapped on this PC for stand-ins such as [EMAIL_1], and the AI's answer gets the real ones back here.")
    for page in PAGES:
        said = words(page)
        assert swapped in said and "they go as they are: judging a word needs the word itself" in said, page
    assert ("card numbers in it are swapped on this PC for stand-ins such as [EMAIL_1] and put back in the answer here"
            in words("frontend/taskpane.html"))
    from anomaly_hunter.ai import pii
    assert client.MASK is True and pii.mask(["a@example.com"])[0] == ["[EMAIL_1]"]  # on, and the stand-in the pages show


def test_every_privacy_page_opens_with_five_lines_in_short_each_said_again_below():
    """AH-227 P-37: the website's privacy page is 14 screens. Five plain lines come first, each one a promise the page
    makes again further down, so the short version never says more than the long one."""
    lines = (
        "A scan runs on your PC and sends nothing to the internet.",
        "Your sheet's data leaves your PC only when you click Ask AI, Check words with AI or Check subject rules with AI, and then only the part described below.",
        "There are no accounts and no cookies, and the add-in has no analytics and no tracking.",
        "Only this project's website may count its page views, with GoatCounter (see who else sees something).",
        "You can delete your saved AI key with Remove key, and uninstall Arcas from Settings > Apps.",
    )
    for page in PAGES:
        src = (ROOT / page).read_text(encoding="utf-8")
        if page.endswith(".md"):
            block = re.search(r"^## In short\n\n((?:- .*\n)+)", src, re.M)
            said = [" ".join(re.sub(r"`|\*\*", "", x).split()) for x in re.findall(r"^- (.*)$", block[1], re.M)] if block else []
        else:
            block = re.search(r"<h2[^>]*>In short</h2>\s*<ul>(.*?)</ul>", src, re.S)
            said = [" ".join(re.sub(r"<[^>]+>", "", x).replace("&gt;", ">").split()) for x in re.findall(r"<li>(.*?)</li>", block[1], re.S)] if block else []
        assert said == list(lines), (page, said)
        assert src.index("In short") < src.index('id="intro"' if not page.endswith(".md") else "## Always on this PC"), page
    # each line is said again lower down: the scan, what AI help sends, the files, Remove key and the uninstall
    for page in PAGES:
        rest = words(page)
        for p in ("Remove key", "Installed apps", "A scan never sends anything to the internet" if page != "PRIVACY.md" else "scan runs in the engine"):
            assert p in rest, (page, p)


def test_every_privacy_page_says_how_a_scan_runs_and_who_hosts_the_pane_without_the_install():
    """AH-270: with no install the pane runs the same engine in a web worker and loads from the website, so the pages
    cannot say the scan always runs at 127.0.0.1."""
    assert (ROOT / "frontend/engine/worker.js").is_file()
    said = (
        "Without the install, the same engine runs inside the pane itself, in Excel on your PC.",
        "Without the install there is no engine listening at all: the checker runs inside the pane and answers only it.",
        "With the install, the pane and its fonts are on your PC; without it, Excel loads the pane, its fonts and its "
        "checker from the Arcas website, and GitHub, which hosts it, sees your IP address. Your sheet is never sent to it.",
    )
    for page in PAGES:
        for sentence in said:
            assert sentence in words(page), (page, sentence)
