// Backtesting: single-run backtests with trades on the price chart, equity, trade list, and side-by-side compare.
import { $, act, esc, fmt, get, kv, raw, panel, pill, post, qs, sign, table } from "../core.js";
import { lineChart, priceChart, toUnix } from "../charts.js";
import { bindForm, formHtml, metricTiles, runsTable } from "./_lab.js";

export default async function (el, ctx) {
  const templates = await get("/api/lab/templates");
  const picked = new Set();
  el.innerHTML = `<div class="view-head"><h1>Backtesting</h1><span class="sub">causal bar-by-bar simulation · next-bar fills · commission, spread and slippage · stop before target</span></div>
    ${panel("Run a backtest", formHtml(templates, ["single"]))}
    <div id="bres"></div>
    ${panel("Stored runs", `<div id="bruns"></div>`, { flush: true, cls: "scroll", tools: `<button class="sm" id="bcmp">Compare selected</button><button class="sm" id="bref">Refresh</button>` })}
    <div id="bcmpo"></div>`;
  const read = bindForm(el, templates);
  let charts = [];
  ctx.onDestroy(() => charts.forEach((c) => c.destroy()));

  $("#lrun", el).onclick = (e) => act(async () => {
    const r = await post("/api/lab/run?wait=true", read());
    await show(r); runs();
    return r;
  }, e.target, (r) => `backtest #${r.id}: ${fmt.spct(r.metrics.return_pct)} over ${r.metrics.trades} trades`);

  async function show(r) {
    charts.forEach((c) => c.destroy()); charts = [];
    const x = r.extra || {};
    $("#bres", el).innerHTML = panel(`Run #${r.id} — ${esc(r.kind)} · ${esc(r.strategy)} ${esc(JSON.stringify(r.params))} · ${esc(r.provider)}:${esc(r.symbol)}:${esc(r.timeframe)}`,
      `${metricTiles(r.metrics)}
       <div class="legend" style="margin:6px 0"><span style="color:#26a69a">▲ long entry</span><span style="color:#ef5350">▼ short entry</span><span style="color:#22c55e">● winning exit</span><span style="color:#f5b301">● losing exit</span></div>
       <div class="chart" id="bpx"></div>
       <div class="grid g2" style="margin-top:10px"><div class="chart sm" id="beq"></div><div>${kv({
         period: `${fmt.ts(r.start)} → ${fmt.ts(r.end)} (${r.bars} bars)`, "data hash": raw(`<span class="mono">${esc(r.data_hash.slice(0, 24))}…</span>`),
         costs: JSON.stringify(r.costs), "trades total": x.trades_total ?? r.metrics.trades,
         ...(x.monte_carlo ? { "Monte Carlo (1000 reshuffles) p5/p50/p95": `${fmt.spct(x.monte_carlo.return_pct_p5)} / ${fmt.spct(x.monte_carlo.return_pct_p50)} / ${fmt.spct(x.monte_carlo.return_pct_p95)}`,
           "MC max DD p50": fmt.pct(x.monte_carlo.max_drawdown_pct_p50), "prob. of loss": fmt.pct(x.monte_carlo.prob_loss_pct, 1) } : {}),
         note: "Backtest result on historical data — not a forecast and not live P&L.",
       })}</div></div>
       <h3>Trades (last ${(r.trades || []).length})</h3>${table([{ k: "entry_time", label: "Entry", f: fmt.ts }, { k: "exit_time", label: "Exit", f: fmt.ts },
         { k: "direction", f: (v) => pill(v, v === "long" ? "ok" : "fail") }, { k: "entry", n: 1, f: fmt.px }, { k: "exit", n: 1, f: fmt.px },
         { k: "stop", n: 1, f: fmt.px }, { k: "target", n: 1, f: fmt.px }, { k: "return_pct", label: "Return", n: 1, f: fmt.spct, cls: sign },
         { k: "r_multiple", label: "R", n: 1, f: fmt.r, cls: sign }, { k: "bars", n: 1 }], [...(r.trades || [])].reverse(), { empty: "no trades" })}`);
    if ((r.equity || []).length) charts.push(lineChart($("#beq", el), [{ data: r.equity.map(([t, v]) => ({ time: t, value: v })), color: "#3fa7ff", title: "equity", area: true }]));
    const c = await get(`/api/data/candles?${qs({ provider: r.provider, symbol: r.symbol, timeframe: r.timeframe, start: r.start, end: r.end, limit: 50000 })}`).catch(() => ({ candles: [] }));
    const pc = priceChart($("#bpx", el));
    charts.push(pc);
    pc.setData(c.candles || []);
    const m = [];
    for (const t of r.trades || []) {
      const L = t.direction === "long";
      m.push({ time: toUnix(t.entry_time), position: L ? "belowBar" : "aboveBar", color: L ? "#26a69a" : "#ef5350", shape: L ? "arrowUp" : "arrowDown" });
      m.push({ time: toUnix(t.exit_time), position: L ? "aboveBar" : "belowBar", color: t.return_pct >= 0 ? "#22c55e" : "#f5b301", shape: "circle",
        text: (r.trades || []).length <= 25 ? fmt.r(t.r_multiple) : "" });
    }
    pc.setMarkers(m);
  }
  async function runs() {
    $("#bruns", el).innerHTML = runsTable(await get("/api/lab/runs?limit=200"), picked);
    el.querySelectorAll("#bruns [data-open]").forEach((a) => (a.onclick = (ev) => { ev.preventDefault(); history.replaceState(null, "", `#/backtest/${a.dataset.open}`); act(() => get(`/api/lab/runs/${a.dataset.open}`).then(show)); }));
    el.querySelectorAll("#bruns [data-pick]").forEach((b) => (b.onchange = () => (b.checked ? picked.add(+b.dataset.pick) : picked.delete(+b.dataset.pick))));
  }
  $("#bref", el).onclick = runs;
  $("#bcmp", el).onclick = (e) => act(async () => {
    if (picked.size < 2) throw new Error("tick at least two runs to compare");
    const c = await get(`/api/lab/compare?ids=${[...picked].join(",")}`);
    const keys = ["return_pct", "buy_hold_return_pct", "cagr_pct", "sharpe", "sortino", "calmar", "max_drawdown_pct", "profit_factor", "trades", "win_rate_pct", "expectancy_r"];
    $("#bcmpo", el).innerHTML = panel("Comparison", table([{ k: "id", f: (v) => `#${v}` }, { k: "kind" }, { k: "strategy" }, { k: "instrument" }, { k: "bars", n: 1 },
      ...keys.map((k) => ({ k, n: 1, f: (v) => (v == null ? "–" : fmt.num(v, k === "trades" ? 0 : 2)) }))], c.runs), { flush: true });
  }, e.target);
  await runs();
  if (ctx.params[0]) await act(() => get(`/api/lab/runs/${ctx.params[0]}`).then(show));
}
