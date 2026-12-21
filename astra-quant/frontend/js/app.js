// Shell: navigation, hash router, view lifecycle, header ticker.
import { $, esc, fmt, get, sign, toast } from "./core.js";

export const ROUTES = [
  { group: "Overview" },
  { id: "command", title: "Command Center", ico: "◆" },
  { id: "markets", title: "Live Markets", ico: "≋" },
  { group: "Intelligence" },
  { id: "agents", title: "AI Agents", ico: "◎" },
  { id: "network", title: "Network Graph", ico: "⋈" },
  { id: "signals", title: "Trading Signals", ico: "⚑" },
  { id: "memory", title: "AI Memory", ico: "◷" },
  { group: "Trading" },
  { id: "portfolio", title: "Portfolio", ico: "▣" },
  { id: "risk", title: "Risk Control", ico: "⛨" },
  { id: "paper", title: "Paper Trading", ico: "⇄" },
  { id: "history", title: "Trade History", ico: "☰" },
  { id: "performance", title: "Performance Analytics", ico: "↗" },
  { group: "Research" },
  { id: "lab", title: "Strategy Lab", ico: "⚗" },
  { id: "backtest", title: "Backtesting", ico: "⟲" },
  { group: "System" },
  { id: "logs", title: "System Logs", ico: "⌸" },
  { id: "settings", title: "Settings", ico: "⚙" },
];

let current = null;

function renderNav(active) {
  $("#nav").innerHTML = `<div class="nav">${ROUTES.map((r) => r.group
    ? `<div class="nav-group">${esc(r.group)}</div>`
    : `<a href="#/${r.id}" class="${r.id === active ? "active" : ""}" data-id="${r.id}"><span class="ico">${r.ico}</span>${esc(r.title)}</a>`).join("")}</div>`;
}

function makeCtx(params) {
  const timers = [], cleanups = [];
  return {
    params,
    every(ms, fn, immediate = false) {
      const run = async () => { try { await fn(); } catch (e) { /* surfaced by views via act() */ console.warn(e); } };
      if (immediate) run();
      timers.push(setInterval(() => { if (!document.hidden) run(); }, ms));
    },
    onDestroy(fn) { cleanups.push(fn); },
    destroy() { timers.forEach(clearInterval); cleanups.forEach((f) => { try { f(); } catch { /* ignore */ } }); },
  };
}

async function route() {
  const [, id = "command", ...rest] = (location.hash || "#/command").split("/");
  const r = ROUTES.find((x) => x.id === id) || ROUTES[1];
  renderNav(r.id);
  if (current) current.ctx.destroy();
  const el = $("#view");
  el.innerHTML = `<div class="empty">loading ${esc(r.title)}…</div>`;
  el.scrollTop = 0;
  const ctx = makeCtx(rest.map(decodeURIComponent));
  current = { id: r.id, ctx };
  document.title = `ASTRA QUANT — ${r.title}`;
  try {
    const mod = await import(`./views/${r.id}.js`);
    if (current.ctx !== ctx) return; // navigated away while loading
    await mod.default(el, ctx);
  } catch (e) {
    el.innerHTML = `<div class="note warn">Failed to load ${esc(r.title)}: ${esc(e.message)}</div>`;
    toast(e.message, "err");
  }
}

async function ticker() {
  try {
    const [h, pf] = await Promise.all([get("/api/health"), get("/api/paper/portfolio")]);
    const p = pf.portfolio;
    $("#tEquity").textContent = fmt.money(p.equity);
    $("#tDay").innerHTML = `<span class="${sign(p.day_pnl_pct)}">${fmt.spct(p.day_pnl_pct)}</span>`;
    $("#tDD").innerHTML = `<span class="${p.drawdown_pct < 0 ? "neg" : ""}">${fmt.pct(p.drawdown_pct)}</span>`;
    $("#tPos").textContent = p.open_positions;
    $("#ksTop").style.display = pf.kill_switch.active ? "" : "none";
    $("#ksTop").title = pf.kill_switch.reason || "";
    $("#tHealth").className = h.status === "ok" ? "ok" : "warn";
    $("#sbVersion").textContent = `v${h.version} · ${h.phase} · mode ${h.trading_mode}`;
    $("#sbDb").textContent = `db ${h.database}`;
    const m = pf.monitor;
    $("#sbMonitor").textContent = m.interval_s ? `monitor ${m.running ? "on" : "off"} · ${m.interval_s}s · ${m.passes} passes` : "monitor off";
  } catch (e) {
    $("#tHealth").className = "fail";
  }
}
async function agentTicker() {
  try {
    const a = await get("/api/agents");
    const c = a.agents.reduce((m, x) => ((m[x.state] = (m[x.state] || 0) + 1), m), {});
    $("#tAgents").innerHTML = a.busy ? `<span class="info">cycle running</span>`
      : `<span class="ok">${c.ok || 0}</span>/<span class="warn">${c.blocked || 0}</span>/<span class="fail">${c.error || 0}</span>`;
    $("#sbScheduler").textContent = a.scheduler_interval_min ? `scheduler every ${a.scheduler_interval_min} min` : "scheduler off";
  } catch { /* header only */ }
}

setInterval(() => { $("#tClock").textContent = new Date().toISOString().slice(11, 19); }, 1000);
window.addEventListener("hashchange", route);
window.addEventListener("astra:refresh", () => { ticker(); agentTicker(); });
ticker(); agentTicker();
setInterval(() => !document.hidden && ticker(), 10000);
setInterval(() => !document.hidden && agentTicker(), 5000);
route();
