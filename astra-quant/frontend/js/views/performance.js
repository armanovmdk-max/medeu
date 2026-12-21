// Performance Analytics: realised paper results only (net of costs); groups, equity, R distribution.
import { $, esc, fmt, get, kpi, panel, sign, table } from "../core.js";
import { lineChart, toUnix } from "../charts.js";

export default async function (el, ctx) {
  el.innerHTML = `<div class="view-head"><h1>Performance Analytics</h1><span class="sub">realised paper-trading results on real prices — not live trading, not a backtest</span></div><div id="pf"></div>
    <div class="grid g2">${panel("Equity", `<div class="chart sm" id="pe"></div>`, { flush: true })}${panel("R-multiple distribution (closed trades)", `<div id="ph"></div>`)}</div>
    <div class="grid g3" id="pg"></div>`;
  let ch = null;
  ctx.onDestroy(() => ch && ch.destroy());
  async function draw() {
    const [p, eq, closed] = await Promise.all([get("/api/paper/performance"), get("/api/paper/equity?limit=20000"), get("/api/paper/positions?status=closed&limit=2000")]);
    const t = p.trades || {}, e = p.equity || {};
    $("#pf", el).innerHTML = `<div class="note">${esc(p.note)}${p.equity_basis ? ` · ${esc(p.equity_basis)}` : ""}</div><div class="kpis">
      ${kpi("Closed trades", p.closed_trades)}${kpi("Net P&L", fmt.smoney(p.net_pnl), "", sign(p.net_pnl))}
      ${kpi("Total return", fmt.spct(e.total_return_pct, 3), `from ${fmt.money(p.starting_equity, 0)}`, sign(e.total_return_pct))}
      ${kpi("Win rate", fmt.pct(t.win_rate_pct, 1))}${kpi("Profit factor", fmt.num(t.profit_factor))}
      ${kpi("Expectancy", fmt.r(t.expectancy_r), "per trade", sign(t.expectancy_r))}
      ${kpi("Max drawdown", fmt.pct(e.max_drawdown_pct, 3), "", "neg")}
      ${kpi("Sharpe", e.sharpe == null ? "n/a" : fmt.num(e.sharpe), e.sharpe == null ? "needs ≥ 8 daily closes" : "daily, annualised")}
      ${kpi("Sortino", e.sortino == null ? "n/a" : fmt.num(e.sortino))}
      ${kpi("Max losing streak", t.max_consecutive_losses ?? "–")}</div>`;
    if (ch) ch.destroy();
    ch = lineChart($("#pe", el), [{ data: eq.map((x) => ({ time: toUnix(x.ts), value: x.equity })), color: "#3fa7ff", title: "equity", area: true }]);
    const rs = closed.map((c) => c.r_multiple).filter((x) => x != null);
    if (!rs.length) $("#ph", el).innerHTML = `<div class="empty">no closed trades yet</div>`;
    else {
      const bins = []; for (let b = -3; b < 4; b += 0.5) bins.push({ lo: b, n: 0 });
      rs.forEach((r) => { const i = Math.min(bins.length - 1, Math.max(0, Math.floor((r + 3) / 0.5))); bins[i].n++; });
      const mx = Math.max(...bins.map((b) => b.n));
      $("#ph", el).innerHTML = `<div class="hist">${bins.map((b) => `<div class="${b.lo < 0 ? "neg" : "pos"}" style="height:${(b.n / mx) * 100}%" title="${b.lo}R…${b.lo + 0.5}R: ${b.n}"></div>`).join("")}</div>
        <div class="row mute" style="justify-content:space-between"><span>≤ −3R</span><span>0R</span><span>≥ +3.5R</span></div>`;
    }
    const grp = (title, obj) => panel(title, table([{ k: "k", label: "" }, { k: "trades", n: 1 }, { k: "net_pnl", label: "Net", n: 1, f: fmt.smoney, cls: sign },
      { k: "win_rate_pct", label: "Win %", n: 1, f: (v) => fmt.pct(v, 1) }], Object.entries(obj || {}).map(([k, v]) => ({ k, ...v })), { empty: "–" }), { flush: true });
    $("#pg", el).innerHTML = grp("By strategy", p.by_strategy) + grp("By asset class", p.by_asset_class) + grp("By exit reason", p.by_exit_reason);
  }
  await draw();
  ctx.every(30000, draw);
}
