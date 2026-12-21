// Strategy Lab: grid optimisation and walk-forward validation (out-of-sample) on stored real candles.
import { $, act, esc, fmt, get, kv, raw, panel, pill, sign, table } from "../core.js";
import { lineChart } from "../charts.js";
import { bindForm, formHtml, metricTiles, runJob, runsTable } from "./_lab.js";

export default async function (el, ctx) {
  const templates = await get("/api/lab/templates");
  el.innerHTML = `<div class="view-head"><h1>Strategy Lab</h1><span class="sub">optimisation and walk-forward on stored candles · costs included · every run stored with a data hash</span></div>
    ${panel("New study", formHtml(templates, ["walk_forward", "optimization"]))}
    <div id="lres"></div>
    ${panel("Stored studies", `<div id="lruns"></div>`, { flush: true, cls: "scroll", tools: `<button class="sm" id="lref">Refresh</button>` })}`;
  const read = bindForm(el, templates);
  let ch = null;
  ctx.onDestroy(() => ch && ch.destroy());
  $("#lrun", el).onclick = (e) => act(async () => {
    const b = read();
    $("#lres", el).innerHTML = `<div class="note">running ${esc(b.kind)} ${esc(b.template)} on ${esc(b.provider)}:${esc(b.symbol)}:${esc(b.timeframe)}… <span id="lt">0</span>s</div>`;
    const r = await runJob(b, (s) => { const x = $("#lt", el); if (x) x.textContent = s; });
    show(r); runs();
    return r;
  }, e.target, (r) => `study #${r.id} stored`).catch(() => {});

  function show(r) {
    const x = r.extra || {};
    const wf = r.kind === "walk_forward";
    $("#lres", el).innerHTML = panel(`Run #${r.id} — ${esc(r.kind)} · ${esc(r.strategy)} · ${esc(r.provider)}:${esc(r.symbol)}:${esc(r.timeframe)}`,
      `${wf ? `<div class="note">Out-of-sample only: each test window uses parameters chosen on the preceding training window.</div>` : `<div class="note warn">In-sample optimisation — the best row is optimistic. Validate with walk-forward before trusting it.</div>`}
       ${metricTiles(r.metrics)}
       <div class="grid g2"><div><div class="chart sm" id="leq"></div></div><div>${kv({
         bars: `${r.bars} (${fmt.ts(r.start)} → ${fmt.ts(r.end)})`, "data hash": raw(`<span class="mono">${esc(r.data_hash.slice(0, 16))}…</span>`),
         costs: JSON.stringify(r.costs), duration: `${fmt.num(r.duration_ms / 1000, 1)} s`,
         ...(wf ? { folds: `${x.folds_ok}/${x.folds} ok`, "profitable folds": fmt.pct(x.profitable_folds_pct, 1), "distinct param sets": x.distinct_param_sets } :
           { combos: `${x.valid}/${x.combos} valid (≥ ${x.min_trades} trades)`, objective: x.objective, "median score": fmt.num(x.score_p50), "share positive": fmt.pct(x.share_positive_pct, 1), "best params": JSON.stringify(r.params) }),
         ...(x.monte_carlo ? { "Monte Carlo p5/p50/p95": `${fmt.spct(x.monte_carlo.return_pct_p5)} / ${fmt.spct(x.monte_carlo.return_pct_p50)} / ${fmt.spct(x.monte_carlo.return_pct_p95)}`, "prob. of loss": fmt.pct(x.monte_carlo.prob_loss_pct, 1) } : {}),
       })}</div></div>
       <h3>${wf ? "Folds" : "Top parameter sets"}</h3>
       ${wf ? table([{ k: "test_start", label: "Test window", f: (v, f) => `${fmt.ts(v).slice(0, 10)} → ${fmt.ts(f.test_end).slice(0, 10)}` },
          { k: "status", f: (v) => pill(v, v === "ok" ? "ok" : "warn") }, { k: "params", f: (v) => `<span class="mono">${esc(JSON.stringify(v))}</span>` },
          { k: "train_score", label: "Train score", n: 1, f: fmt.num }, { k: "return_pct", label: "OOS return", n: 1, f: fmt.spct, cls: sign },
          { k: "sharpe", n: 1, f: fmt.num }, { k: "profit_factor", label: "PF", n: 1, f: fmt.num }, { k: "trades", n: 1 }, { k: "max_drawdown_pct", label: "Max DD", n: 1, f: fmt.pct }], x.fold_results || [])
        : table([{ k: "params", f: (v) => `<span class="mono">${esc(JSON.stringify(v))}</span>` }, { k: "score", n: 1, f: fmt.num },
          { k: "return_pct", label: "Return", n: 1, f: fmt.spct, cls: sign }, { k: "sharpe", n: 1, f: fmt.num }, { k: "profit_factor", label: "PF", n: 1, f: fmt.num },
          { k: "trades", n: 1 }, { k: "max_drawdown_pct", label: "Max DD", n: 1, f: fmt.pct }], x.top || [])}`,
      { tools: `<a href="#/backtest/${r.id}">open in Backtesting →</a>` });
    if (ch) ch.destroy();
    ch = (r.equity || []).length ? lineChart($("#leq", el), [{ data: r.equity.map(([t, v]) => ({ time: t, value: v })), color: "#7c5cff", title: wf ? "OOS equity" : "best-params equity", area: true }]) : null;
  }
  async function runs() {
    const rs = (await get("/api/lab/runs?limit=200")).filter((r) => r.kind !== "single");
    $("#lruns", el).innerHTML = runsTable(rs);
    el.querySelectorAll("#lruns [data-open]").forEach((a) => (a.onclick = (ev) => { ev.preventDefault(); act(() => get(`/api/lab/runs/${a.dataset.open}`).then(show)); }));
  }
  $("#lref", el).onclick = runs;
  await runs();
}
