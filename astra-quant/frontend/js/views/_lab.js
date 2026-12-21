// Shared pieces of Strategy Lab and Backtesting: request form, metric tiles, run list, job polling.
import { $, esc, fmt, get, kpi, opts, pill, post, PROVIDERS, sign, table, TIMEFRAMES } from "../core.js";

export const METRICS = [["return_pct", "Return", fmt.spct], ["buy_hold_return_pct", "Buy & hold", fmt.spct], ["cagr_pct", "CAGR", fmt.spct],
  ["sharpe", "Sharpe", fmt.num], ["sortino", "Sortino", fmt.num], ["max_drawdown_pct", "Max DD", fmt.pct], ["profit_factor", "Profit factor", fmt.num],
  ["trades", "Trades", (v) => v ?? "–"], ["win_rate_pct", "Win rate", (v) => fmt.pct(v, 1)], ["expectancy_r", "Expectancy", fmt.r]];

export function metricTiles(m = {}) {
  return `<div class="kpis">${METRICS.map(([k, l, f]) => kpi(l, f(m[k]), "", ["return_pct", "cagr_pct", "expectancy_r", "buy_hold_return_pct"].includes(k) ? sign(m[k]) : "")).join("")}</div>`;
}

export function formHtml(templates, kinds) {
  return `<div class="form" style="grid-template-columns:repeat(6,1fr);align-items:end">
    <label class="f">Kind<select id="lk">${kinds.map((k) => `<option value="${k}">${k.replace("_", "-")}</option>`).join("")}</select></label>
    <label class="f">Template<select id="lt">${templates.map((t) => `<option value="${t.name}">${t.name} (${t.style})</option>`).join("")}</select></label>
    <label class="f">Provider<select id="lp">${opts(PROVIDERS, "binance")}</select></label>
    <label class="f">Symbol<input id="ls" value="BTC/USDT"></label>
    <label class="f">Timeframe<select id="ltf">${opts(TIMEFRAMES, "1h")}</select></label>
    <label class="f">Last N bars (blank = all)<input id="lb" type="number" min="100" placeholder="all"></label>
    <label class="f lk-opt">Objective<select id="lo">${opts(["sharpe", "return_pct", "profit_factor", "calmar", "expectancy_r"], "sharpe")}</select></label>
    <label class="f lk-opt">Min trades<input id="lmt" type="number" value="10" min="1"></label>
    <label class="f lk-wf">Train bars<input id="ltr" type="number" value="2000" min="50"></label>
    <label class="f lk-wf">Test bars<input id="lte" type="number" value="500" min="20"></label>
    <label class="f lk-wf"><span><input id="lopt" type="checkbox" checked> optimise per fold</span><span><input id="lanc" type="checkbox"> anchored</span></label>
    <label class="f lk-single">Params JSON (optional)<input id="lpar" placeholder='{"fast":20}'></label>
    <button class="primary" id="lrun">Run</button>
  </div><div id="ltinfo" class="mute" style="margin-top:6px"></div>`;
}

export function bindForm(el, templates) {
  const sync = () => {
    const k = $("#lk", el).value;
    el.querySelectorAll(".lk-opt").forEach((x) => (x.style.display = k === "single" ? "none" : ""));
    el.querySelectorAll(".lk-wf").forEach((x) => (x.style.display = k === "walk_forward" ? "" : "none"));
    el.querySelectorAll(".lk-single").forEach((x) => (x.style.display = k === "optimization" ? "none" : ""));
    const t = templates.find((x) => x.name === $("#lt", el).value);
    $("#ltinfo", el).innerHTML = t ? `<b>${esc(t.name)} v${t.version}</b> — ${esc(t.description)}<br>defaults ${esc(JSON.stringify(t.params))} · stop ${t.stop_atr} ATR · target ${t.reward_risk}R · grid ${esc(JSON.stringify(t.param_space))}` : "";
  };
  $("#lk", el).onchange = sync; $("#lt", el).onchange = sync; sync();
  return () => {
    const k = $("#lk", el).value, par = $("#lpar", el).value.trim();
    let params = null;
    if (par) { try { params = JSON.parse(par); } catch { throw new Error("Params must be valid JSON"); } }
    const b = { kind: k, template: $("#lt", el).value, provider: $("#lp", el).value, symbol: $("#ls", el).value.trim().toUpperCase(),
      timeframe: $("#ltf", el).value, bars: $("#lb", el).value ? +$("#lb", el).value : null, params };
    if (k !== "single") Object.assign(b, { objective: $("#lo", el).value, min_trades: +$("#lmt", el).value });
    if (k === "walk_forward") Object.assign(b, { train_bars: +$("#ltr", el).value, test_bars: +$("#lte", el).value,
      optimize_params: $("#lopt", el).checked, anchored: $("#lanc", el).checked });
    return b;
  };
}

/** Submit as a background job and poll until it finishes; returns the stored run. */
export async function runJob(body, onTick) {
  const job = await post("/api/lab/run", body);
  const t0 = Date.now();
  for (;;) {
    await new Promise((r) => setTimeout(r, 1000));
    const j = await get(`/api/lab/jobs/${job.id}`);
    onTick && onTick(Math.round((Date.now() - t0) / 1000));
    if (j.status === "done") return get(`/api/lab/runs/${j.run_id}`);
    if (j.status === "error") throw new Error(j.error || "job failed");
  }
}

export function runsTable(runs, selected = new Set()) {
  return table([
    { k: "pick", label: "", f: (v, r) => `<input type="checkbox" data-pick="${r.id}" ${selected.has(r.id) ? "checked" : ""}>` },
    { k: "id", n: 1, f: (v) => `<a href="#" data-open="${v}">#${v}</a>` }, { k: "created_at", label: "Time", f: fmt.ts },
    { k: "kind", f: (v) => pill(v, v === "walk_forward" ? "info" : v === "optimization" ? "warn" : "") },
    { k: "strategy" }, { k: "symbol", f: (v, r) => `${esc(r.provider)}:${esc(v)}:${esc(r.timeframe)}` }, { k: "bars", n: 1 },
    { k: "ret", label: "Return", n: 1, f: (v, r) => fmt.spct(r.metrics?.return_pct), cls: (v, r) => sign(r.metrics?.return_pct) },
    { k: "sh", label: "Sharpe", n: 1, f: (v, r) => fmt.num(r.metrics?.sharpe) },
    { k: "pf", label: "PF", n: 1, f: (v, r) => fmt.num(r.metrics?.profit_factor) },
    { k: "tr", label: "Trades", n: 1, f: (v, r) => r.metrics?.trades ?? "–" },
    { k: "signal_id", label: "Signal", f: (v) => (v ? `<a href="#/signals/${v}">#${v}</a>` : "") },
  ], runs, { empty: "no stored runs" });
}
