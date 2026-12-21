// Trading Signals: every signal with its status, plus the full chain (backtests → risk decisions → positions).
import { $, csv, esc, fmt, get, kv, panel, pill, sigStatusCls, table } from "../core.js";

const STATUSES = ["", "candidate", "rejected_backtest", "validated", "risk_approved", "risk_rejected", "executed", "closed"];

export default async function (el, ctx) {
  let sel = ctx.params[0] ? +ctx.params[0] : null, rows = [];
  el.innerHTML = `<div class="view-head"><h1>Trading Signals</h1><span class="sub">rule-based signals from Strategy Builder; validated by backtest, sized and approved by the Risk Engine</span>
    <div class="actions"><select id="sf">${STATUSES.map((s) => `<option value="${s}">${s || "all statuses"}</option>`).join("")}</select><button id="sx">Export CSV</button></div></div>
    <div class="grid g-main"><div id="sl"></div><div id="sd"></div></div>`;
  $("#sf", el).onchange = list;
  $("#sx", el).onclick = () => csv(rows, "signals.csv");
  async function list() {
    const st = $("#sf", el).value;
    rows = await get(`/api/signals?limit=300${st ? `&status=${st}` : ""}`);
    $("#sl", el).innerHTML = panel(`Signals <span class="mute">${rows.length}</span>`, table([
      { k: "id", n: 1 }, { k: "created_at", label: "Time", f: fmt.ts },
      { k: "symbol", f: (v, r) => `${esc(r.provider)}:${esc(v)}` }, { k: "timeframe", label: "TF" },
      { k: "direction", f: (v) => pill(v, v === "long" ? "ok" : "fail") },
      { k: "confidence", label: "Conf.", n: 1, f: (v) => fmt.num(v, 2) },
      { k: "entry", n: 1, f: (v) => fmt.px(+v) }, { k: "stop_loss", label: "Stop", n: 1, f: (v) => fmt.px(+v) },
      { k: "take_profit", label: "Target", n: 1, f: (v) => fmt.px(+v) },
      { k: "status", f: (v) => pill(v, sigStatusCls(v)) },
    ], rows, { empty: "no signals yet — signals appear after an agent cycle finds a setup (they are never random)",
      rowAttr: (r) => `class="click ${r.id === sel ? "sel" : ""}" data-id="${r.id}"` }), { flush: true, cls: "scroll" });
    el.querySelectorAll("#sl tr[data-id]").forEach((tr) => (tr.onclick = () => { sel = +tr.dataset.id; history.replaceState(null, "", `#/signals/${sel}`); detail(); list(); }));
  }
  async function detail() {
    if (!sel) { $("#sd", el).innerHTML = panel("Signal detail", `<div class="empty">select a signal</div>`); return; }
    const d = await get(`/api/signals/${sel}`).catch((e) => ({ error: e.message }));
    if (d.error) { $("#sd", el).innerHTML = panel("Signal detail", `<div class="note warn">${esc(d.error)}</div>`); return; }
    $("#sd", el).innerHTML = panel(`Signal #${d.id} ${pill(d.status, sigStatusCls(d.status))}`, `
      ${kv({ instrument: `${d.provider}:${d.symbol} · ${d.timeframe}`, direction: d.direction, strategy: `${d.strategy || "–"} v${d.strategy_version ?? "–"}`,
        entry: fmt.px(d.entry), stop: fmt.px(d.stop_loss), target: fmt.px(d.take_profit), confidence: fmt.num(d.confidence, 2),
        "inputs hash": d.inputs_hash, created: fmt.ts(d.created_at) })}
      <h3>Rationale</h3><pre class="json">${esc(typeof d.rationale === "string" ? d.rationale : JSON.stringify(d.rationale, null, 2))}</pre>
      <h3>Backtests</h3>${table([{ k: "id", f: (v) => `<a href="#/backtest/${v}">#${v}</a>` }, { k: "kind" }, { k: "bars", n: 1 },
        { k: "metrics", label: "Return / PF / trades", f: (m) => `${fmt.spct(m?.return_pct)} · ${fmt.num(m?.profit_factor)} · ${m?.trades ?? "–"}` }], d.backtests || [], { empty: "none" })}
      <h3>Risk decisions</h3>${table([{ k: "id" }, { k: "approved", f: (v) => pill(v ? "approved" : "rejected", v ? "ok" : "fail") },
        { k: "quantity", n: 1, f: fmt.qty }, { k: "risk_pct", label: "Risk %", n: 1, f: (v) => fmt.pct(v, 3) },
        { k: "reasons", f: (v) => `<span class="mute">${esc((v || []).join("; "))}</span>` }], d.risk_decisions || [], { empty: "none" })}
      <h3>Positions</h3>${table([{ k: "id" }, { k: "status" }, { k: "entry", n: 1, f: fmt.px }, { k: "exit", n: 1, f: fmt.px },
        { k: "exit_reason", label: "Exit" }, { k: "realized_pnl", label: "Net P&L", n: 1, f: fmt.smoney }, { k: "r_multiple", label: "R", n: 1, f: fmt.r }], d.positions || [], { empty: "none" })}`);
  }
  await list(); await detail();
  ctx.every(15000, list);
}
