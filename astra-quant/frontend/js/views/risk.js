// Risk Control: limits and their use, kill switch, what-if check, decisions and risk events.
import { $, act, bar, esc, fmt, get, kpi, panel, pill, post, table } from "../core.js";
import { decisionHtml } from "./_decision.js";

export default async function (el, ctx) {
  el.innerHTML = `<div class="view-head"><h1>Risk Control</h1><span class="sub">the Risk Engine has priority over every agent; limits come from .env and cannot be changed from the UI or by agents</span></div>
    <div id="rk"></div>
    <div class="grid g2">
      ${panel("Kill switch", `<div id="ks"></div>
        <div class="form" style="margin-top:8px"><label class="f">Reason<input id="ksr" placeholder="why (required, ≥ 3 chars)"></label>
        <label class="f">Confirmation (to resume: type RESUME)<input id="ksc" placeholder="RESUME"></label></div>
        <div class="row" style="margin-top:8px"><button class="danger" id="ksa">Activate kill switch</button><button id="ksd">Deactivate</button></div>`)}
      ${panel("What-if check (not stored, cannot be executed)", `<div class="form" style="grid-template-columns:repeat(3,1fr)">
        <label class="f">Provider<select id="wp"><option>binance</option><option>kraken</option><option>twelvedata</option><option>alpaca</option></select></label>
        <label class="f">Symbol<input id="ws" value="BTC/USDT"></label>
        <label class="f">Class<select id="wc"><option>crypto</option><option>forex</option><option>stock</option><option>etf</option><option>commodity</option></select></label>
        <label class="f">Direction<select id="wd"><option>long</option><option>short</option></select></label>
        <label class="f">Entry<input id="we" type="number" step="any"></label>
        <label class="f">Stop loss<input id="wsl" type="number" step="any"></label>
        <label class="f">Take profit<input id="wtp" type="number" step="any"></label>
        <label class="f">&nbsp;<button id="wq">Use live quote</button></label>
        <label class="f">&nbsp;<button class="primary" id="wgo">Check</button></label></div><div id="wout" style="margin-top:8px"></div>`)}
    </div>
    <div class="grid g2">${panel("Risk decisions", `<div id="rd"></div>`, { flush: true, cls: "scroll" })}${panel("Risk events", `<div id="re"></div>`, { flush: true, cls: "scroll" })}</div>
    <div id="rdd"></div>`;

  const ks = (action) => act(() => post("/api/risk/kill-switch", { action, reason: $("#ksr", el).value.trim(), confirm: $("#ksc", el).value.trim() || null }),
    null, `kill switch ${action}d`).then(draw);
  $("#ksa", el).onclick = () => ks("activate");
  $("#ksd", el).onclick = () => ks("deactivate");
  $("#wq", el).onclick = (e) => act(async () => {
    const q = await get(`/api/data/quote?provider=${$("#wp", el).value}&symbol=${encodeURIComponent($("#ws", el).value)}`);
    const px = $("#wd", el).value === "long" ? +q.ask : +q.bid;
    $("#we", el).value = px; $("#wsl", el).value = +(px * ($("#wd", el).value === "long" ? 0.98 : 1.02)).toPrecision(8);
    $("#wtp", el).value = +(px * ($("#wd", el).value === "long" ? 1.04 : 0.96)).toPrecision(8);
  }, e.target);
  $("#wgo", el).onclick = (e) => act(async () => {
    const num = (id) => ($(id, el).value ? +$(id, el).value : null);
    const d = await post("/api/risk/check", { provider: $("#wp", el).value, symbol: $("#ws", el).value.trim(), asset_class: $("#wc", el).value,
      direction: $("#wd", el).value, entry: num("#we"), stop_loss: num("#wsl"), take_profit: num("#wtp") });
    $("#wout", el).innerHTML = decisionHtml(d);
  }, e.target);

  async function draw() {
    const s = await get("/api/risk/status");
    const p = s.portfolio, L = s.limits, k = s.kill_switch;
    $("#rk", el).innerHTML = `<div class="kpis">
      ${kpi("Kill switch", k.active ? "ACTIVE" : "off", k.active ? esc(k.reason) : "new entries allowed", k.active ? "fail" : "ok")}
      ${kpi("Day P&L", fmt.spct(p.day_pnl_pct), `limit −${L.max_daily_loss_pct}%`)}
      ${kpi("Drawdown", fmt.pct(p.drawdown_pct), `limit −${L.max_drawdown_pct}%`)}
      ${kpi("Open risk", fmt.pct(p.open_risk_pct, 3), `limit ${L.max_total_risk_pct}%`)}
      ${kpi("Positions", p.open_positions, `limit ${L.max_open_positions}`)}
    </div>${s.breaches.length ? `<div class="note warn">Breaches: ${s.breaches.map((b) => esc(b.message || b.rule)).join("; ")}</div>` : ""}
    <div class="grid g2">${panel("Limit utilisation", Object.entries(s.utilization_pct).map(([n, v]) => `<div class="row" style="justify-content:space-between"><span>${esc(n.replace(/_/g, " "))}</span><span class="mono">${fmt.pct(v, 1)}</span></div>${bar(v)}`).join(""))}
      ${panel("Limits (read-only)", table([{ k: "k", label: "Limit" }, { k: "v", label: "Value", n: 1 }], Object.entries(L).map(([kk, v]) => ({ k: kk, v: String(v) }))), { flush: true })}</div>`;
    $("#ks", el).innerHTML = k.active ? `<div class="note warn"><b>ACTIVE</b> since ${fmt.ts(k.since)} by ${esc(k.actor)} — ${esc(k.reason)}<br>Opening orders are refused; stops/targets of open positions are still managed. Only a user with confirmation RESUME can deactivate it.</div>`
      : `<div class="note">Off. Activating blocks every new entry immediately. It also turns on automatically when the daily-loss or drawdown limit is breached.</div>`;
    const ds = await get("/api/risk/decisions?limit=100");
    $("#rd", el).innerHTML = table([{ k: "id", n: 1 }, { k: "created_at", label: "Time", f: fmt.ts }, { k: "symbol", f: (v, r) => `${esc(r.provider)}:${esc(v)}` },
      { k: "direction" }, { k: "approved", f: (v) => pill(v ? "approved" : "rejected", v ? "ok" : "fail") },
      { k: "quantity", n: 1, f: fmt.qty }, { k: "risk_pct", label: "Risk %", n: 1, f: (v) => fmt.pct(v, 3) }, { k: "actor" },
      { k: "consumed_at", label: "Used", f: (v, r) => (v ? "executed" : r.usable ? "usable" : "–") }],
    ds, { empty: "no decisions yet", rowAttr: (r) => `class="click" data-id="${r.id}"` });
    el.querySelectorAll("#rd tr[data-id]").forEach((tr) => (tr.onclick = async () => {
      const d = await get(`/api/risk/decisions/${tr.dataset.id}`);
      $("#rdd", el).innerHTML = panel(`Decision #${d.id} — ${esc(d.provider)}:${esc(d.symbol)} ${esc(d.direction)} @ ${fmt.px(d.entry)} stop ${fmt.px(d.stop_loss)}`, decisionHtml(d));
      $("#rdd", el).scrollIntoView({ behavior: "smooth" });
    }));
    const ev = await get("/api/risk/events?limit=100");
    $("#re", el).innerHTML = table([{ k: "ts", label: "Time", f: fmt.ts }, { k: "rule" },
      { k: "severity", f: (v) => pill(v, v === "critical" ? "fail" : v === "warning" ? "warn" : "") },
      { k: "blocked", f: (v) => (v ? "blocked" : "") }, { k: "message", f: (v) => `<span class="mute">${esc(v)}</span>` }], ev, { empty: "no risk events" });
  }
  await draw();
  ctx.every(8000, draw);
}
