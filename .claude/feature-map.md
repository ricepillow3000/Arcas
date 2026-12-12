# Arcas feature map (GEN-76)

Walk every row the change can touch, as a normal user, laptop and phone width. Never admin: Arcas has no admin (CLAUDE.md).

## Start it locally
- Pane (Excel task pane, stand-in Excel): `pip install -e ".[dev]" -c constraints.txt`, then `e2e/all.sh` (engine on https://127.0.0.1:5055 + AI stand-in on :5099, drives the pane with `e2e/fake-office.js`). Port 5055 must be free.
  By hand: `python e2e/engine.py <cert-dir>` then open https://127.0.0.1:5055/taskpane.html (`e2e/run.mjs:112`).
- Website: `node tools/test_site.mjs --browser` serves `site/` itself (no real network). Plain look: `python -m http.server -d site` then http://localhost:8000/.
- Gate: `python tools/check.py` (add `--e2e` for the browser half).

## Pane (frontend/taskpane.html)
| Feature | User path | Working looks like | Covered by |
|---|---|---|---|
| Start-up and engine down | open the pane; stop the engine; press `#retry-health` "Try again" | skeleton, then main screen; with no engine a "trying again" note and a button that recovers | e2e/run.mjs (flow), e2e/launch.mjs |
| Find problems | press `#scan` "Find problems in this sheet" | busy bar, then `#summary`, the legend, "Rows to check" worst first, cells coloured | e2e/run.mjs flow; backend/tests/test_blindspots.py |
| Stop a scan | press `#scan`, then `#stop-scan` | scan ends, no results, no error | e2e/run.mjs |
| How hard to look | open `#strength-box`, move the slider 1-10, scan | hint words change per level; counts match `MEASURED` | backend/tests/test_strength.py, test_strength_promise.py, e2e/run.mjs |
| Filter by kind, open a row | click a chip in `#kind-filter`, click a row | list narrows; fix view shows the reason and the suggested fix | e2e/run.mjs |
| Accept, Dismiss, Undo, Next row | in the fix view press `#fix-apply`, `#fix-undo`, `#fix-dismiss`, `#fix-next` | cell changes only on Accept; Undo restores it; Dismiss keeps the row off after a reload | e2e/run.mjs flow, flow2 |
| Never check this | `#fix-mute` in the fix view | that kind in that column stops flagging; listed under stopped checks | e2e/run.mjs flow2 |
| Remove highlights | `#clear-highlights` | colour off, no value changed | e2e/run.mjs |
| Exact limits per column | `#edit-limits`, edit a row, `#save-limits`; `#auto-limits` | scan runs again with the new limit; automatic limits come back | e2e/run.mjs |
| Ask AI for a fix | fix view, open `#ai-fold`, type in `#fix-intent`, `#fix-ask` | a drafted fix card to accept; nothing sent before the press | e2e/run.mjs ai, nokey (stub_ai.py) |
| Check words / subject rules with AI | `#odd-check`, `#rules-check` in `#ai-checks` | extra flags listed; rules shown before they are kept | e2e/run.mjs ai |
| Check the cells I change | tick `#live`, edit a cell, `#live-sound` | a note names the cell; Show me jumps to it; sound only when ticked | e2e/run.mjs live, ai tone counter |
| Auto-fix exact mistakes | tick `#auto-fix`, scan; `#undo-auto` | only case and space slips fixed; one press undoes them | e2e/run.mjs flow2 |
| Changes Arcas made | open `#history-box`, press Undo on one | that change goes back if its cells still hold the fix | e2e/run.mjs |
| Power BI copy | tick `#power-bi`, scan | latest-scan.csv and latest-flags.csv written; off writes none | backend/tests/test_powerbi.py, e2e/run.mjs |
| AI help settings | open `#settings`, `#own-key`: `#save-key`, `#remove-key` | saved key flips `#ai-state`; removed key goes back to the free AI | e2e/run.mjs ai, nokey |
| Forget what the AI learned | `#forget-ai` | state line says "Done. Ask AI no longer knows..." (frontend/pages/settings.js:31) | none for the button (not in e2e/run.mjs); only its privacy wording: backend/tests/test_privacy_promises.py |
| Forget what this workbook saved | `#forget-book` | decisions and settings gone; a reload shows rows flagged again | e2e/run.mjs flow2 |
| Pane layout | open at 360px wide | no sideways scroll, main button above the fold, contrast holds | e2e/launch.mjs, e2e/contrast.mjs |

## Website (site/, pages listed in tools/test_site.mjs:15)
| Feature | User path | Working looks like | Covered by |
|---|---|---|---|
| Home and menu | open index.html; phone width: press Menu | Product, Checks, Privacy & security, Support, Download all land | tools/test_site.mjs --browser |
| Download | `#download` section, "Download for Windows" | link to releases/latest/download/Arcas.exe; SHA-256 line loads from the GitHub API or degrades | tools/test_site.mjs (API answered by stand-ins) |
| Preview sample | scroll to the preview, switch filters | sample rows match the engine's own result | backend/tests/test_site_sample.py, test_site.mjs |
| Checks page | click "See every check" (checks.html) | every check listed; "Row N" links mark the sample row | tools/test_site.mjs |
| Case studies | cases.html | three public tables with what Arcas found | backend/tests/test_site_cases.py |
| Contact form | `#contact`: fill `#c-message`, tick `#c-public`, "Open my message on GitHub"; "Email John" | builds a GitHub issue link or mailto, sends nothing itself; thanks.html shown | tools/test_site.mjs --browser |
| Support, Privacy, Terms, Code signing | footer or menu links | pages load, every link and anchor lands, 404.html for a missing address | tools/test_site.mjs |
| Privacy pages match the code | privacy.html, frontend/privacy.html, PRIVACY.md | name every place data goes | backend/tests (test_both_privacy_pages_name_every_place_data_goes_and_every_file_the_app_keeps), test_privacy_promises.py |
