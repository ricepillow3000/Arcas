// A stranger on the live website (AH-355): open it in Edge, click Download, keep the file the browser saves, and fail
// unless it is the very Arcas.exe this run built. Usage: BUILT=<built Arcas.exe> SHOTS=<folder> node site-download.mjs
import { createRequire } from "node:module";
import { pathToFileURL } from "node:url";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";
const pw = await import("playwright")
  .catch(() => import(pathToFileURL(createRequire(import.meta.url).resolve("playwright", { paths: [process.env.NODE_PATH || ""] })).href));
const { chromium } = pw.chromium ? pw : pw.default;
const { BUILT, SHOTS } = process.env;
const sha = (f) => crypto.createHash("sha256").update(fs.readFileSync(f)).digest("hex");

const browser = await chromium.launch({ channel: "msedge" });
const page = await browser.newPage({ viewport: { width: 1280, height: 900 } });
await page.goto("https://ricepillow3000.github.io/Arcas/");
await page.waitForSelector('a[href$="/releases/latest/download/Arcas.exe"]', { state: "visible" });
if (SHOTS) await page.screenshot({ path: `${SHOTS}/site-1-opened.png` });
const [download] = await Promise.all([page.waitForEvent("download"), page.click('a[href$="/releases/latest/download/Arcas.exe"]')]);
const dest = path.join(process.env.USERPROFILE, "Downloads", "Arcas.exe");
fs.mkdirSync(path.dirname(dest), { recursive: true });
await download.saveAs(dest);
if (SHOTS) await page.screenshot({ path: `${SHOTS}/site-2-downloaded.png` });
await browser.close();

const got = sha(dest), built = sha(BUILT);
console.log(`${download.suggestedFilename()} saved to ${dest}\nwebsite's download: ${got}\nthis run's build:   ${built}`);
if (got !== built) { console.error("FAIL: the website gave a different Arcas.exe than this run built"); process.exit(1); }
console.log("ok - the website's Download button gives today's build");
