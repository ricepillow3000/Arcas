import { SEV } from "../constants/index.js";
import { esc } from "../utils/text.js";
import { plainReason } from "../features/scan.js";
import { reasonLines } from "../utils/dom.js";
import { place } from "../utils/layout.js";
import { state } from "../hooks/use-state.js";

// One row in the "Rows to check" list: a button that opens the row. done = "Fixed" / "Dismissed" / ... or null.
export function rowItem(r, startRow, onClick, done = null) {
  const li = document.createElement("li");
  li.className = done ? "done" : `sev-${r.severity}`;
  li.dataset.i = r.i; // the row it opens: the list may show one kind, or more than its first 50 (AH-228)
  const b = document.createElement("button");
  b.innerHTML = `<span class="row-head"><span class="swatch"></span>Row ${esc(startRow + r.i + 2)}<span class="sev">${esc(done || SEV[r.severity])}</span></span>` +
    '<span class="row-why"></span>';
  b.lastChild.replaceChildren(...reasonLines(plainReason(r.reason, undefined, "\n", startRow + (place(state.lastScan, r.i)?.o || 0)) || "Looks right now."));
  b.onclick = (e) => onClick(e.currentTarget); // the row pressed: its card hinges where it was, and its head becomes the title
  li.appendChild(b);
  return li;
}
