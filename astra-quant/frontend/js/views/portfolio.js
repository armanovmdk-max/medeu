// Portfolio: equity, open positions with live marks, manual close / flatten, equity curve.
import { $, act, esc, fmt, get, kpi, panel, pill, post, sign, table } from "../core.js";
import { lineChart, toUnix } from "../charts.js";

export default async function (el, ctx) {
  el.innerHTML = `<div class="view-head"><h1>Portfolio</h1><span class="sub">paper account · positions marked to the latest real quote or candle</span>
    <div class="actions"><button id="mon">Run monitor now</button><button class="danger" id="flat">Flatten all</button></div></div>
    <div id="pk"></div><div id="pp"></div>
    <div class="grid g2">${panel("Equity curve", `<div class="chart sm" id="eq"></div>`, { flush: true })}${panel("Drawdown", `<div class="chart sm" id="dd"></div>`, { flush: true })}</div>`;
  $("#mon", el).onclick = (e) => act(() => post("/api/paper/monitor/run"), e.target, (r) => `monitor pass: ${(r.closed || []).length} closed`).then(draw);
  $("#flat", el).onclick = (e) => {
    const reason = prompt("Close ALL open paper positions at market. Reason:", "manual flatten");
    if (reason) act(() => post("/api/paper/flatten", { reason }), e.target, (r) => `flattened ${(r.closed || []).length} position(s)`).then(draw);
  };
  let charts = [];
  ctx.onDestroy(() => charts.forEach((c) => c.destroy()));

  async function draw() {
    const pf = await get("/api/paper/portfolio");
    const p = pf.portfolio, pos = pf.positions;
    const unreal = pos.reduce((s, x) => s + (x.unrealized_pnl || 0), 0);
    $("#pk", el).innerHTML = `<div class="kpis">
      ${kpi("Equity", fmt.money(p.equity), `as of ${fmt.time(p.as_of)} UTC`)}
      ${kpi("Cash", fmt.money(p.cash), "start + realised − fees")}
      ${kpi("Unrealized", fmt.smoney(unreal), `${pos.length} open`, sign(unreal))}
      ${kpi("Day P&L", fmt.spct(p.day_pnl_pct), "", sign(p.day_pnl_pct))}
      ${kpi("Drawdown", fmt.pct(p.drawdown_pct), `peak ${fmt.money(p.peak_equity)}`, p.drawdown_pct < 0 ? "neg" : "")}
      ${kpi("Open risk", fmt.money(p.open_risk), fmt.pct(p.open_risk_pct, 3))}
      ${kpi("Gross exposure", fmt.pct(p.gross_exposure_pct, 1), fmt.money(p.gross_exposure))}
    </div>${(p.warnings || []).map((w) => `<div class="note warn">${esc(w)}</div>`).join("")}`;
    $("#pp", el).innerHTML = panel("Open positions", table([
      { k: "id", n: 1 }, { k: "symbol", f: (v, r) => `<a href="#/markets/${r.provider}/${encodeURIComponent(v)}/${r.timeframe}">${esc(r.provider)}:${esc(v)}</a>` },
      { k: "direction", f: (v) => pill(v, v === "long" ? "ok" : "fail") }, { k: "quantity", label: "Qty", n: 1, f: fmt.qty },
      { k: "entry", n: 1, f: fmt.px }, { k: "mark", n: 1, f: (v, r) => `${fmt.px(v)}<div class="mute">${fmt.ago(r.mark_ts)}</div>` },
      { k: "stop_loss", label: "Stop", n: 1, f: fmt.px }, { k: "take_profit", label: "Target", n: 1, f: fmt.px },
      { k: "initial_risk", label: "1R $", n: 1, f: (v) => fmt.money(v) }, { k: "entry_fee", label: "Fee", n: 1, f: (v) => fmt.money(v) },
      { k: "unrealized_pnl", label: "Unreal.", n: 1, f: fmt.smoney, cls: sign }, { k: "r_now", label: "R", n: 1, f: fmt.r, cls: sign },
      { k: "opened_at", label: "Opened", f: fmt.ago },
      { k: "src", label: "Origin", f: (v, r) => (r.signal_id ? `<a href="#/signals/${r.signal_id}">signal #${r.signal_id}</a>` : "manual") + ` · risk #${r.risk_decision_id}` },
      { k: "x", label: "", f: (v, r) => `<button class="sm danger" data-close="${r.id}">Close</button>` },
    ], pos, { empty: "no open paper positions — open one in Paper Trading" }), { flush: true });
    el.querySelectorAll("[data-close]").forEach((b) => (b.onclick = () => {
      const reason = prompt(`Close position #${b.dataset.close} at market. Reason:`, "manual close");
      if (reason) act(() => post(`/api/paper/positions/${b.dataset.close}/close`, { reason }), b, (r) => `closed #${b.dataset.close} at ${fmt.px(r.exit ?? r.price)}: net ${fmt.smoney(r.net_pnl ?? r.realized_pnl)}`).then(draw);
    }));
  }
  async function curves() {
    const eq = await get("/api/paper/equity?limit=5000");
    charts.forEach((c) => c.destroy());
    const pts = eq.map((x) => ({ time: toUnix(x.ts), value: x.equity }));
    charts = [lineChart($("#eq", el), [{ data: pts, color: "#3fa7ff", title: "equity", area: true }]),
      lineChart($("#dd", el), [{ data: eq.map((x) => ({ time: toUnix(x.ts), value: x.drawdown_pct })), color: "#ef5350", title: "drawdown %", area: true }])];
  }
  await draw(); await curves();
  ctx.every(5000, draw);
  ctx.every(60000, curves);
}
