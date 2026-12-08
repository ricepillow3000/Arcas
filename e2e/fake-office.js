// In-memory stand-in for Office.js/Excel: enough of the API surface the panel uses.
(() => {
  const L = (c) => { let s = ""; c++; while (c) { const r = (c - 1) % 26; s = String.fromCharCode(65 + r) + s; c = Math.floor((c - 1) / 26); } return s; };
  const parse = (a) => { const m = /^(?:.*!)?\$?([A-Z]+)\$?(\d+)$/.exec(a); let c = 0; for (const ch of m[1]) c = c * 26 + ch.charCodeAt(0) - 64; return [Number(m[2]) - 1, c - 1]; };
  const sheets = {}; let active = "Sheet1"; const log = [];
  // AH-261: every other change the pane makes to the workbook (a fill, a number format, a setting set, removed or saved),
  // apart from __log's values so its counts stay as they are: a workbook opened and only read has none
  const touches = []; window.__touches = touches;
  // AH-181: the workbook's onChanged handlers, told once per write as Excel does, a moment later. A write the test makes
  // as the user (__edit, __paste) comes with triggerSource "Unknown", any other is the pane's own: "ThisLocalAddin"
  const bookChanged = []; let byUser = false;
  const bookSelected = []; // AH-218: the workbook's onSelectionChanged handlers, told {address, worksheetId} on any tab
  const bookActivated = []; // AH-228 P-15: the workbook's onActivated handlers, told {worksheetId} when __activate brings a tab in front
  // "=B2*C3" in cell (r, c) -> "=RC[-2]*R[1]C[-1]", as Excel's formulasR1C1 gives it (AH-152); "$B$2" -> "R2C2"
  const r1c1 = (f, r, c) => f.replace(/(?<![A-Za-z_\d])(\$?)([A-Z]{1,3})(\$?)(\d+)(?![\d(A-Za-z_])/g, (m, ca, col, ra, row) => {
    const [rr, cc] = parse(col + row), rel = (d) => (d ? `[${d}]` : "");
    return `R${ra ? rr + 1 : rel(rr - r)}C${ca ? cc + 1 : rel(cc - c)}`;
  });
  // and back, as Excel converts a formulasR1C1 write: "=RC[-2]*RC[-1]" in (30, 3) -> "=B31*C31"
  const a1 = (f, r, c) => f.replace(/(?<![A-Za-z_\d])R(\[-?\d+\]|\d+)?C(\[-?\d+\]|\d+)?(?![A-Za-z_\d(])/g, (m, rr, cc) => {
    const at = (x, here) => (!x ? ["", here] : x[0] === "[" ? ["", here + Number(x.slice(1, -1))] : ["$", Number(x) - 1]);
    const [rd, rn] = at(rr, r), [cd, cn] = at(cc, c);
    return `${cd}${L(cn)}${rd}${rn + 1}`;
  });
  function makeSheet(name) {
    const cells = {}; const ws = { name, id: name, cells, changed: [], selected: [] };
    const cell = (r, c) => (cells[r + "," + c] ||= { v: "", f: null, nf: "General", fill: null });
    const range = (r0, c0, nr, nc) => {
      window.__ranges = (window.__ranges || 0) + 1; // Excel objects made: highlights must only touch flagged rows
      const grid = (fn) => Array.from({ length: nr }, (_, i) => Array.from({ length: nc }, (_, j) => fn(cell(r0 + i, c0 + j), r0 + i, c0 + j)));
      const set = (vals, asFormula) => { window.__valueWrites = (window.__valueWrites || 0) + 1; if (ws.locked) throw new Error("The sheet is protected"); tell(); vals.forEach((row, i) => row.forEach((v, j) => {
        const k = cell(r0 + i, c0 + j);
        if (asFormula && typeof v === "string" && v.startsWith("=")) { k.f = v; k.v = v; }
        else { k.f = null; k.v = k.nf === "@" ? String(v) : typeof v === "string" && v.trim() !== "" && !isNaN(Number(v)) ? Number(v) : v; } // a Text-formatted cell keeps what it is given as text (AH-255)
        log.push(["write", name, L(c0 + j) + (r0 + i + 1), v]);
        ws.changed.forEach((h) => h({}));
      })); };
      const tell = () => { const e = { worksheetId: name, address: nr * nc === 1 ? L(c0) + (r0 + 1) : `${L(c0) + (r0 + 1)}:${L(c0 + nc - 1) + (r0 + nr)}`,
        source: "Local", changeType: "RangeEdited", triggerSource: byUser ? "Unknown" : "ThisLocalAddin" };
        setTimeout(() => bookChanged.forEach((h) => h(e)), 0); };
      return {
        isNullObject: false, rowIndex: r0, columnIndex: c0, rowCount: nr, columnCount: nc,
        load() { return this; }, select() { window.__selection = `${name}!${L(c0)}${r0 + 1}`; const address = L(c0) + (r0 + 1) + ":" + L(c0 + nc - 1) + (r0 + nr);
          ws.selected.forEach((h) => h({ address })); bookSelected.forEach((h) => h({ address, worksheetId: name })); },
        get values() { return grid((k) => k.v); }, set values(v) { set(v, false); },
        get formulas() { return grid((k) => k.f ?? k.v); }, set formulas(v) { set(v, true); },
        get formulasR1C1() { return grid((k, r, c) => (k.f ? r1c1(k.f, r, c) : k.v)); },
        set formulasR1C1(v) { set(v.map((row, i) => row.map((f, j) => (typeof f === "string" && f.startsWith("=") ? a1(f, r0 + i, c0 + j) : f))), true); },
        // AH-212: the merged areas inside this range, as Excel 1.13 gives them ("Sheet!A1:F1,Sheet!C3:E3"), set by __merge
        getMergedAreasOrNullObject() { const m = (ws.merged || []).filter((a) => { const [x, y = x] = a.split(":").map(parse); return x[0] >= r0 && x[1] >= c0 && y[0] < r0 + nr && y[1] < c0 + nc; });
          return { isNullObject: !m.length, address: m.map((a) => `${name}!${a}`).join(","), load() { return this; } }; },
        // AH-213: the cells inside this range that break their drop-down list (set by __validate), as Excel 1.9 gives them, from range.dataValidation (Range has no such method of its own, AH-282)
        // ("Sheet!D60,Sheet!D61"): a value not in the list, capitals aside; a blank is allowed
        get dataValidation() { return { getInvalidCellsOrNullObject: () => { const bad = [];
          for (const { range: at, list } of ws.validation || []) { const [x, y = x] = at.split(":").map(parse);
            for (let r = Math.max(x[0], r0); r <= Math.min(y[0], r0 + nr - 1); r++) for (let c = Math.max(x[1], c0); c <= Math.min(y[1], c0 + nc - 1); c++) {
              const v = cell(r, c).v;
              if (v !== "" && v !== null && !list.some((o) => String(o).toLowerCase() === String(v).toLowerCase())) bad.push(`${name}!${L(c)}${r + 1}`);
            } }
          return { isNullObject: !bad.length, address: bad.join(","), load() { return this; } }; } }; },
        getCellProperties() { if (window.__borderError) throw new Error("getCellProperties failed"); // AH-296
          return { value: grid((k) => ({ format: { fill: { color: k.fill || "#FFFFFF" }, borders: { bottom: { style: k.bottom || "None" } }, font: { underline: k.underline || "None" } } })) }; },
        // AH-296: the Excel tables (set by __table) this range touches, as Range.getTables(false) counts them
        getTables() { const n = (ws.tables || []).filter((a) => { const [x, y = x] = a.split(":").map(parse); return x[0] < r0 + nr && y[0] >= r0 && x[1] < c0 + nc && y[1] >= c0; }).length;
          return { count: n, load() { return this; } }; },
        get numberFormat() { return grid((k) => k.nf); }, set numberFormat(v) { touches.push(["format", name]); v.forEach((row, i) => row.forEach((f, j) => (cell(r0 + i, c0 + j).nf = f))); },
        format: { autofitColumns() {}, fill: { load() { return this; }, get color() { const all = grid((k) => k.fill ?? null).flat(); return all.every((x) => x === all[0]) ? all[0] ?? "#FFFFFF" : null; },
          set color(x) { touches.push(["fill", name]); for (let i = 0; i < nr; i++) for (let j = 0; j < nc; j++) cell(r0 + i, c0 + j).fill = x; },
          clear() { this.color = null; } } },
      };
    };
    // window.__usedFromData (AH-255): the used range starts at the first filled cell, as Excel's does, not always at A1
    const used = (valuesOnly) => { let R = -1, C = -1, r0 = 1e9, c0 = 1e9; for (const k in cells) { if (cells[k].v === "" && (valuesOnly || !cells[k].fill)) continue; const [r, c] = k.split(",").map(Number); R = Math.max(R, r); C = Math.max(C, c); r0 = Math.min(r0, r); c0 = Math.min(c0, c); }
      return R < 0 ? null : window.__usedFromData ? range(r0, c0, R - r0 + 1, C - c0 + 1) : range(0, 0, R + 1, C + 1); };
    Object.assign(ws, {
      isNullObject: false, cell, load() { return this; }, activate() { active = name; },
      getUsedRange: () => used(), getUsedRangeOrNullObject: (valuesOnly) => used(valuesOnly) || { isNullObject: true, load() { return this; } },
      getRangeByIndexes: range, getRange: (a) => { const [r, c] = parse(a); return range(r, c, 1, 1); },
      onChanged: { add: (h) => { ws.changed.push(h); return handle(ws.changed, h); } },
      onSelectionChanged: { add: (h) => { ws.selected.push(h); return handle(ws.selected, h); } },
    });
    return ws;
  }
  // AH-218: a write of several cells asks Excel once to hold its recalculation until the sync: counted, and logged in order
  // AH-297: as Office.js resolves "the active tab" again in every batch, never once for a whole call: a proxy that looks it up at each use.
  // window.__onSync(fn): fn runs (and is awaited) at the next sync only: a tab switched, or a sync held, while a call is in flight
  let onSync = null;
  window.__onSync = (fn) => { onSync = fn; };
  const lazyActive = () => { const p = new Proxy({}, { get: (_, k) => { const w = sheets[active]; if (k === "load") return () => p; const v = w[k]; return typeof v === "function" ? v.bind(w) : v; } }); return p; };
  const ctx = { workbook: null, sync: async () => { const f = onSync; if (f) { onSync = null; await f(); } }, application: { suspendApiCalculationUntilNextSync() { window.__suspended = (window.__suspended || 0) + 1; log.push(["suspend"]); } } };
  const handle = (list, h) => ({ context: ctx, remove() { list.splice(list.indexOf(h), 1); } });
  ctx.workbook = { worksheets: {
    getActiveWorksheet: lazyActive, getItem: (n) => { if (!sheets[n]) throw Object.assign(new Error("ItemNotFound"), { code: "ItemNotFound" }); return sheets[n]; }, // as Office.js names it
    getItemOrNullObject: (n) => sheets[n] || { isNullObject: true, load() { return this; } },
    add: (n) => (sheets[n] = makeSheet(n)),
    load() { return this; }, get items() { return Object.values(sheets); }, // in the order the tabs were made
    onChanged: { add: (h) => { bookChanged.push(h); return handle(bookChanged, h); } },
    onSelectionChanged: { add: (h) => { bookSelected.push(h); return handle(bookSelected, h); } },
    onActivated: { add: (h) => { bookActivated.push(h); return handle(bookActivated, h); } },
  } };
  sheets.Sheet1 = makeSheet("Sheet1");
  const settings = {};
  // The workbook outlives the pane: reloading the page (the pane closed and opened again) keeps the sheets and the
  // settings as they were last SAVED (saveAsync), as a real workbook does. Page memory alone forgot both, so nothing
  // could test that Fixed / Dismissed survive a reload (2026-10-20).
  const KEEP = "__fakeWorkbook";
  let saved = {};
  try {
    const was = JSON.parse(sessionStorage.getItem(KEEP) || "null");
    if (was) {
      for (const [n, cells] of Object.entries(was.sheets)) Object.assign((sheets[n] = makeSheet(n)).cells, cells);
      // key by key, not Object.assign of parsed JSON (semgrep insecure-object-assign blocks CI): a copy, so later
      // set() calls never change what was saved
      for (const [k, v] of Object.entries(was.settings)) settings[k] = structuredClone(v);
      saved = was.settings;
      active = was.active;
    }
  } catch { /* a fresh workbook */ }
  addEventListener("pagehide", () => sessionStorage.setItem(KEEP, JSON.stringify({
    sheets: Object.fromEntries(Object.entries(sheets).map(([n, ws]) => [n, ws.cells])), settings: saved, active })));
  const saveAsync = (cb) => { touches.push(["save"]); saved = JSON.parse(JSON.stringify(settings)); if (cb) cb({ status: "succeeded" }); };
  window.Office = {
    HostType: { Excel: "Excel" }, onReady: (cb) => setTimeout(() => cb({ host: "Excel" }), 0),
    // window.__oldExcel = true (before the pane loads), or sessionStorage "__oldExcel" then a reload: an Excel without ExcelApi 1.9; window.__noApi = "1.6": without that one
    // AH-220: sessionStorage "__noShared" (set, then a reload): an Excel without SharedRuntime 1.1
    context: { requirements: { isSetSupported: (set, v) => !(set === "ExcelApi" && (((window.__oldExcel || sessionStorage.getItem("__oldExcel")) && v === "1.9") || v === window.__noApi))
      && !(set === "SharedRuntime" && sessionStorage.getItem("__noShared")) }, document: { settings: { get: (k) => settings[k] ?? null, set: (k, v) => (touches.push(["set", k]), settings[k] = v), remove: (k) => (touches.push(["remove", k]), delete settings[k]), saveAsync, refreshAsync: (cb) => cb() } } },
  };
  // AH-220: the shared runtime's pane. __pane(false) closes it as the person does, __pane(true) opens it; Arcas's own
  // showAsTaskpane() is counted in __shown and opens it. Each tells the onVisibilityModeChanged handlers, as Office does
  const seen = []; window.__shown = 0; window.__open = true;
  window.__pane = (open) => { window.__open = open; seen.forEach((h) => h({ visibilityMode: open ? "Taskpane" : "Hidden" })); };
  window.Office.addin = { showAsTaskpane: async () => { window.__shown++; window.__pane(true); },
    onVisibilityModeChanged: async (h) => { seen.push(h); return async () => { seen.splice(seen.indexOf(h), 1); }; } };
  // window.__cellEdit = n (set before the pane loads, or any time): the next n Excel.run calls reject as real Excel does
  // while the user is typing in a cell. window.__typeError = n: the next n throw a script error, as a bug of ours would.
  // window.__slow = ms: every Excel.run waits that long first, as a big workbook or a busy Excel does (AH-149)
  window.Excel = { run: async (a, b) => {
    if (window.__slow > 0) await new Promise((go) => setTimeout(go, window.__slow));
    if (window.__cellEdit > 0) { window.__cellEdit--; throw Object.assign(new Error("InvalidOperationInCellEditMode"), { code: "InvalidOperationInCellEditMode" }); }
    if (window.__typeError > 0) { window.__typeError--; throw new TypeError("Cannot read properties of undefined (reading 'values')"); }
    return (b || a)(ctx);
  } };
  // test hooks
  window.__load = (name, rows, dateCols = []) => {
    const ws = (sheets[name] = makeSheet(name)); active = name;
    rows.forEach((row, r) => row.forEach((v, c) => { const k = ws.cell(r, c); k.v = v; if (r && dateCols.includes(c)) k.nf = "m/d/yyyy"; }));
  };
  window.__switchTo = (name) => { active = name; };
  window.__edit = (name, a, v) => window.__paste(name, a, [[v]]); // fires onChanged, as the user's edit
  window.__paste = (name, a, grid) => { const [r, c] = parse(a); byUser = true; try { sheets[name].getRangeByIndexes(r, c, grid.length, grid[0].length).values = grid; } finally { byUser = false; } };
  window.__lock = (n, on = true) => { sheets[n].locked = on; }; // AH-255: a protected sheet refuses every write
  window.__sheets = () => Object.keys(sheets); // AH-255: the tabs, to see "What Arcas changed" appear
  window.__changed = (n) => sheets[n].changed.length;
  window.__drop = (n) => { delete sheets[n]; };
  window.__fill = (name, a, color) => { const [r, c] = parse(a); sheets[name].cell(r, c).fill = color; };
  window.__merge = (name, areas) => { sheets[name].merged = areas; }; // AH-212: kept in this page only
  window.__border = (name, a, style) => { const [r, c] = parse(a); sheets[name].cell(r, c).bottom = style; }; // AH-296: a cell's bottom border style
  window.__underline = (name, a, style) => { const [r, c] = parse(a); sheets[name].cell(r, c).underline = style; }; // AH-296: a cell's font underline
  window.__table = (name, range) => { (sheets[name].tables ||= []).push(range); }; // AH-296: an Excel table over the range
  window.__validate = (name, range, list) => { (sheets[name].validation ||= []).push({ range, list }); }; // AH-213: this page only
  window.__formula = (name, a, f) => { const [r, c] = parse(a); sheets[name].cell(r, c).f = f; }; // value stays as loaded
  window.__cell = (name, a) => { const [r, c] = parse(a); const k = sheets[name].cells[r + "," + c] || {}; return { v: k.v, f: k.f, fill: k.fill, nf: k.nf }; };
  window.__format = (name, a, nf) => { const [r, c] = parse(a); sheets[name].cell(r, c).nf = nf; };
  window.__userSelect = (name, address) => { sheets[name].selected.forEach((h) => h({ address })); bookSelected.forEach((h) => h({ address, worksheetId: name })); };
  window.__activate = (n) => { active = n; setTimeout(() => bookActivated.forEach((h) => h({ worksheetId: n, type: "WorksheetActivated" }))); };
  window.__log = log; window.__settings = settings; window.__handlers = (n) => sheets[n].selected.length;
})();
