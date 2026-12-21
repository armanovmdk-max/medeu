// UI smoke test: opens every dashboard section in headless Chromium and fails on any
// JavaScript error, console error or HTTP >= 400. Usage: node tests/ui/smoke.js http://127.0.0.1:8000 [shots_dir]
// Requires Node.js and the `playwright` package (npm i -g playwright && npx playwright install chromium).
const { chromium } = require("playwright");

const BASE = (process.argv[2] || "http://127.0.0.1:8000").replace(/\/$/, "");
const SHOTS = process.argv[3];
const SECTIONS = ["command", "markets", "agents", "network", "signals", "memory", "portfolio", "risk", "paper",
  "history", "performance", "lab", "backtest", "logs", "settings"];

(async () => {
  const browser = await chromium.launch(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {});
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  const problems = [];
  page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
  page.on("console", (m) => m.type() === "error" && problems.push(`console: ${m.text()}`));
  page.on("response", (r) => r.status() >= 400 && problems.push(`HTTP ${r.status()}: ${r.url()}`));
  await page.goto(`${BASE}/`);
  if (!(await page.textContent(".badge-paper")).includes("PAPER TRADING ONLY")) problems.push("paper badge missing");
  for (const s of SECTIONS) {
    await page.goto(`${BASE}/#/${s}`);
    await page.waitForTimeout(1500);
    const text = await page.textContent("#view");
    if (/Failed to load|loading .*…$/.test(text.trim())) problems.push(`${s}: did not render (${text.slice(0, 120)})`);
    const active = await page.getAttribute(".nav a.active", "data-id");
    if (active !== s) problems.push(`${s}: nav shows ${active}`);
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/${s}.png` });
    console.log(`ok  ${s}`);
  }
  await browser.close();
  if (problems.length) {
    console.error(problems.join("\n"));
    process.exit(1);
  }
  console.log(`UI smoke: ${SECTIONS.length} sections, no errors`);
})().catch((e) => { console.error(e); process.exit(2); });
