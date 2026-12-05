# Systems map: which system-design pieces this app uses, where, and when the rest would be needed

The app is **one user's PC**: an Excel pane, a local engine on 127.0.0.1, an optional AI relay (one Cloudflare Worker),
and GitHub CI that builds and releases the Windows exe. Pieces made for many servers or many users don't apply here, and
adding them would only add code that can break. Every verdict below was **measured on 2026-10-16**:
- **Stress test:** 20 experiments on the real engine (latency up to 2M cells, 300 scans in a row, concurrency, floods,
  a faked failing Google, the relay's caps, TLS). Synthetic sheets only.
- **Blind test:** 40 random real public tables with 206 planted mistakes, run through the real pane and engine by an
  agent that never saw the answer key. It found the accuracy bugs fixed in PR #18.
- **Council:** three reviewers (minimal, accuracy, reliability + security) argued every item; the verdicts are below.
- **Second blind test:** 30 more random real tables nobody had tuned against (209 planted), main vs this work:
  planted caught 155 -> 164; Medium+ false alarms on planted sheets 1,622 -> 237 (after four more fixes it found);
  exact fixes 55 -> 48 (the lost ones were medians that happened to land within 1% of the truth).

Add a piece only when its "add it when" signal shows up in a measurement, and say which one in the commit.

## Failure handling
| Piece | Here | Where | Add more when |
|---|---|---|---|
| Timeouts | pane: 300 s for a scan, an Accept re-check, AI; 120 s otherwise. Engine: an idle socket is dropped at 60 s; an AI request has 240 s in all | `services/api.js`, `server.py`, `ai/client.py` | a measured call takes over half its timeout on a slow PC |
| Retries + exponential backoff + jitter | own-key Google calls: 2, 4, 8, 16, 30 s plus up to 1 s; `Retry-After` honoured; a "per day" 429 stops at once. With backups listed (`client.GEMINI_FALLBACKS`, the relay's `MODELS`; none by default), a "per day" 429 or a 502/503 goes once to the next model instead (AH-145). After a timeout, the next try may wait until the deadline | `client._wait`, `client._call` | never for the relay (each call counts toward the invite's day) |
| Idempotency | a scan has no side effects except replacing `latest-scan.csv` and `latest-flags.csv` (only when "Save each scan for Power BI" is on). A repeated AI question is answered from the cache, never asked again | `client._ask` | an action that charges or writes twice |
| Circuit breaker | not needed: one AI call at a time, each with a deadline | | many calls per second to a dependency that's down |
| Health check | `/health` (status, version, AI); the installer waits for it; the pane checks it at start; CI smoke-tests it | `server.py`, `app.py`, `build-exe.yml` | |
| Back pressure | the pane sends one action at a time; one AI call at a time (a second gets "still working"); size caps (2M cells, 256 MB). No scan lock: concurrent scans give no throughput but are correct (24/24 identical), and need two workbooks | `hooks/use-action.js`, `client._LOCK`, `server.MAX_CELLS` | users report "busy" or memory errors with two workbooks |
| Rate limiting | relay: daily caps per invite and in total, counted before Google; per network and IPv6 /48 for the public tier; 15 a minute per network or invite before the counter (Workers Rate Limiting, `BURST`, AH-158); a Google "busy this minute" gives its count back. `relay/load.mjs`: 2,200 at once, exactly the caps through. Engine: none needed (a refused request costs 2 ms; `/health` p99 19 ms under a 2,000-request flood) | `relay/worker.js` | the engine is ever reachable from outside the PC |
| Logging | `server.log`: errors only (Werkzeug's per-request lines are off; a 60 KB URL wrote 60 KB each, about 600 MB a minute in a flood). Never keys or cell values on purpose | `server.py` | a support question the log can't answer |

## Inside one process
| Piece | Here | Where | Add more when |
|---|---|---|---|
| Race conditions, thread safety | no shared mutable state but two locks; same sheet = same answer, 8 at once = serial | `test_server.py`, stress test | a new module-level cache or RNG |
| Pessimistic lock | one AI call at a time (non-blocking); one Power BI write (both files) at a time | `client._LOCK`, `server._CSV_LOCK` | |
| Optimistic lock (compare-and-set) | Accept, Undo and auto-fix write only if the row is still what the scan read | `features/fix.js`, `autofix.js` | |
| Deadlock | can't happen: two locks, never held together, the AI one never waits | | a second lock held while taking another |
| Persistent state | Fixed / Dismissed live in the workbook's own settings (no database, no file, no engine route): a code per row (53-bit hash of its values + its copy number), at most 5,000 per sheet and 8 sheets, oldest dropped (Office keeps about 2 MB of settings per add-in). Ask AI's memory of accepted fixes (AH-143) lives on this PC in the pane's localStorage, across workbooks: at most 200 lines of 158 characters, oldest dropped, up to 5 of the flagged column's sent with Ask AI; Undo and "Forget what the AI learned" remove them | `features/decisions.js`, `features/memory.js` | a user decides on more than 5,000 rows of one sheet |
| Memory leak / GC | none: +0.3 MB per 100 scans; a 2M scan peaks at 813 MB and settles at ~400 MB; longest GC pause 0.39 s | stress test | the engine is seen growing over days |
| Slow paths (query optimisation) | checks over pairs of columns are capped in sheet order (wrong-column: first 100 category columns; products and fractions: first 64 number columns; fairness: 400 tests); labels over 60 characters are never compared. | `pipeline.shifted`, `pairs`, `fairness.MAX_TESTS` | a real sheet is measured slow (2M cells take 31 s here) |

## Speed
| Piece | Here | Where | Add more when |
|---|---|---|---|
| Tail latency (P99) | P99 / P50 at most 1.3x: 1k 0.44 s, 100k 2.2 s, 2M 32 s (pane waits 300 s) | stress test | P99 passes half the pane's timeout on a slow PC |
| Caching | finished AI answers (500 files, answers never prompts); pane icons cached a day; pane code never cached (stale JS once hid a bug) | `client._ask`, `server.no_cache` | the same scan is measured repeating |
| Cache invalidation | the AI cache key includes provider, model and prompt: a new model never reads an old answer | `client._ask` | |
| N+1 calls | every Excel loop batches `context.sync()` (10 syncs read 2M cells) | `services/excel.js`, `highlight.js` | a new per-row Excel call |
| Database indexing, connection pooling | not applicable: no database; every answer closes its connection | | a database |
| Cold start | 2.6 s to the first `/health`; the exe unpacks in 10-30 s once at logon | stress test, `app.py` | |
| Engine in a page (AH-267) | a Web Worker runs the real Flask app in Pyodide: 12.9 s cold to ready, a 50,000-row scan 10 s with the page's frames never waiting over 17 ms; 38.7 MB folder, fetched once and cached by the browser | `frontend/engine/worker.js`, `tools/web_engine.py`, `tools/web_parity.mjs` | a measurement says the cold start or the folder's size loses people (AH-268 wired it: the pane opens at once and a scan waits for it, counting the seconds; Stop gives a worker up and starts another, since a scan inside Pyodide cannot be interrupted without headers a static host cannot send) |

## Delivery
| Piece | Here | Where | Add more when |
|---|---|---|---|
| CI/CD | every push: tests, fuzzing, accuracy benches, Semgrep, Bandit, ZAP, pip-audit. Main (a push, or the merge robot's dispatch): build the exe, install it on a fresh Windows PC, release | `.github/workflows/` | |
| Dependency hell | every package, indirect ones too, is pinned in `constraints.txt` and checked by `tools/pinned.py` (an unpinned scikit-learn 1.9.1 broke every Windows install, 2026-10-11) | `constraints.txt`, `tools/pinned.py` | regenerate when pyproject changes (see `tools/pinned.py`) |
| Publishing the site, the pane and the engine (AH-269) | `pages.yml` runs `tools/build_site.py`: one folder, every file named (`test_build_site.py`), the engine's files hash-checked against `tools/web_engine.lock.json`, the site and its manifest checked first; only that folder is uploaded to Pages. Nothing is installed in CI (standard library, a pinned Python) | `.github/workflows/pages.yml`, `tools/build_site.py` | a second host or a cache in front of the 37 MB engine folder (a measurement says the first load loses people) |
| Build caching | pip cache keyed on `pyproject.toml` + `constraints.txt` | workflows | builds get slow |
| Versioning | release tags `v0.1.<run>`; the pane shows the engine's version. No API versioning: the engine serves its own pane, so they can't disagree | `server.version`, `build-exe.yml` | someone else's code calls the engine |
| Rollback | every release stays downloadable; mark a good one latest and revert main. An older exe installed over a newer one replaces it, except across the rename: a release before v0.1.263 never stops Arcas.exe, which keeps the port until the user signs out (AH-107) | GitHub Releases, `app.install`, `docs/RUNBOOK.md` (each piece's rollback and what to back up) | |
| Blue-green, rolling | not applicable: one PC; an update stops the old engine, swaps the file and waits for `/health` | `app.install` | a server many people use |
| Docker, Kubernetes, Helm, Terraform | not applicable to a Windows desktop app: the one-file exe is the box (pinned, proven on a fresh Windows PC), and no server takes the crowd (`docs/SHARING.md`, AH-95); CI uses Docker for ZAP; `relay/wrangler.toml` is the relay's infrastructure as code | | a hosted multi-user service |

## Security
| Piece | Here | Where |
|---|---|---|
| Encryption in transit | TLS 1.2+ only (ECDHE suites), a certificate good only for localhost/127.0.0.1; HTTPS to Google and the relay | `server.tls_context`, `make_cert` |
| Encryption at rest | not added: the files live in the user's own Windows profile (`PRIVACY.md` lists them, including the plain-text Power BI copy of the last sheet, made only when the user turns it on) | `PRIVACY.md` |
| SQL injection's relatives | no SQL; formula injection (CSV text always quoted, AI formulas allow-listed) and prompt injection are guarded | `powerbi.inert`, `client.SAFE` |
| DDoS | the engine listens on 127.0.0.1 only and refuses other websites; the relay sits behind Cloudflare with daily caps | `own_panel_only`, `relay/worker.js` |
| DNS | DNS rebinding refused (Host must be localhost) | `own_panel_only` |

## Not applicable at this size (and the signal that would change that)
| Pieces | Why not here | Needed when |
|---|---|---|
| Load balancer, reverse proxy, API gateway | one engine per PC; Cloudflare already fronts the relay | more than one server |
| Message queues, pub/sub, event-driven, dead-letter queues | every action is one request and its answer | work that outlives a request or many consumers |
| WebSockets, SSE, long polling | a scan is one request with a progress bar | live updates from a server |
| Sharding, partitioning, replication, read replicas | no database; a sheet is at most 2M cells in memory | data that doesn't fit one machine |
| Leader election, service discovery, distributed locks, sagas, distributed transactions, CAP, eventual consistency, multi-region | one process; the relay's counter is a single Cloudflare Durable Object (one writer, consistent) | several servers sharing state |
| Auto-scaling, vertical scaling, serverless, cost | the relay is serverless (no cold starts to speak of) and capped; the engine is the user's own CPU | a bill that grows with users |
| Metrics, alerts, distributed tracing, on-call | one live probe of the relay in CI (`relay-live.yml`), with one real call through the public tier every day (`relay/canary.mjs`, AH-162) and one through a canary invite once its secret is set (AH-108); incidents are written up as tests and lessons (CLAUDE.md, SECURITY-LESSONS.md) | users John can't hear from directly |
| Clock skew | certificate valid from a day back; deadlines use a monotonic clock; the relay's day is Pacific time on Cloudflare's clock | machines comparing their own times |
| HTTP/2, HTTP/3 | loopback, one request at a time; Cloudflare speaks them to the relay | many requests per page over the internet |

## Residual risks accepted (2026-10-16)
- A crafted workbook can still make a scan slow through per-column overhead (~25 ms per column): 16,000 columns would
  take minutes of the user's own CPU. Real wide sheets (300-1,000 columns) take seconds. A column limit would refuse
  real survey exports.
- From the round-2 blind judge, left as they are: a real negative in a column with almost none gets a sign-flip card
  (4 rows; the stray-minus rule catches far more slips than it costs); repeated trials in a tasting design read as
  duplicates (the card says to delete only the copy that's out of place); blanks of sparse records (genuinely
  missing); a sheet's own "NA" code in columns that rarely have it; storm days in a forecast ensemble.
