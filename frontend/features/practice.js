import { show } from "../utils/dom.js";
import { emptySheetId, writeIfEmpty } from "../services/excel.js";

export function practiceRows() {
  return [
    ["Account", "Debit", "Credit"],
    ["Cash", 5200, null], ["Accounts Receivable", 1800, null], ["Supplies", 400, null], ["Equipment", 12000, null],
    ["Accounts Payable", null, 2100], ["Owner's Capital", null, 10000], ["Service Revenue", null, 10750],
    ["Rent Expense", "1200 ", null], ["Wages Expense", 2500, null], ["Utilities Expense", 350, null],
    ["Totals", 22250, 22850],
  ];
}

let latest = 0, shownFor = null;

export async function showPractice() {
  const me = ++latest;
  const id = await emptySheetId().catch(() => null);
  if (me !== latest) return;
  shownFor = id;
  show("practice", !!id);
}

export async function writePractice() {
  const rows = practiceRows();
  const written = !!shownFor && await writeIfEmpty(shownFor, rows, rows.map((r) => r.map((v) => (typeof v === "string" && /^\d/.test(v) ? "@" : "General"))));
  if (!written) await showPractice();
  return written;
}
