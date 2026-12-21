// Trade History: closed positions (net, R, exit reason), every fill and order; CSV export.
import { $, csv, esc, fmt, get, panel, pill, sign, table } from "../core.js";

export default async function (el, ctx) {
  let data = { closed: [], trades: [], orders: [] }, tab = "closed";
  el.innerHTML = `<div class="view-head"><h1>Trade History</h1><span class="sub">all paper results, net of fees and slippage, each traced to its risk decision</span>
    <div class="actions"><input id="hf" placeholder="filter symbol / reason"><button id="hx">Export CSV</button></div></div>
    <div class="tabs"><button class="on" data-t="closed">Closed positions</button><button data-t="trades">Fills</button><button data-t="orders">Orders</button></div>
    <div id="ht"></div>`;
  const cols = {
    closed: [{ k: "id", n: 1 }, { k: "closed_at", label: "Closed", f: fmt.ts }, { k: "symbol", f: (v, r) => `${esc(r.provider)}:${esc(v)}` },
      { k: "direction", f: (v) => pill(v, v === "long" ? "ok" : "fail") }, { k: "quantity", label: "Qty", n: 1, f: fmt.qty },
      { k: "entry", n: 1, f: fmt.px }, { k: "exit", n: 1, f: fmt.px }, { k: "exit_reason", label: "Exit reason" },
      { k: "realized_pnl", label: "Net P&L", n: 1, f: fmt.smoney, cls: sign }, { k: "r_multiple", label: "R", n: 1, f: fmt.r, cls: sign },
      { k: "held", label: "Held", f: (v, r) => { const m = (new Date(r.closed_at) - new Date(r.opened_at)) / 60000; return m < 120 ? `${m.toFixed(1)}m` : `${(m / 60).toFixed(1)}h`; } },
      { k: "signal_id", label: "Origin", f: (v, r) => (v ? `<a href="#/signals/${v}">signal #${v}</a>` : "manual") + ` · risk #${r.risk_decision_id}` }],
    trades: [{ k: "id", n: 1 }, { k: "executed_at", label: "Time", f: fmt.ts }, { k: "symbol", f: (v, r) => `${esc(r.provider)}:${esc(v)}` },
      { k: "side" }, { k: "quantity", n: 1, f: fmt.qty }, { k: "price", n: 1, f: fmt.px }, { k: "fee", n: 1, f: (v) => fmt.money(v) },
      { k: "realized_pnl", label: "Gross P&L", n: 1, f: fmt.smoney, cls: sign }, { k: "position_id", label: "Pos", n: 1 },
      { k: "price_source", label: "Price source", f: (v) => `<span class="mute">${esc(v)}</span>` }],
    orders: [{ k: "id", n: 1 }, { k: "created_at", label: "Time", f: fmt.ts }, { k: "symbol", f: (v, r) => `${esc(r.provider)}:${esc(v)}` },
      { k: "side" }, { k: "type" }, { k: "quantity", n: 1, f: fmt.qty }, { k: "fill_price", label: "Fill", n: 1, f: fmt.px },
      { k: "reason" }, { k: "status" }, { k: "risk_decision_id", label: "Risk #" }, { k: "mode", f: (v) => pill(v, "info") }],
  };
  const filtered = () => { const f = $("#hf", el).value.toLowerCase(); return data[tab].filter((r) => !f || JSON.stringify(r).toLowerCase().includes(f)); };
  const show = () => {
    const rows = filtered();
    const sum = tab === "closed" && rows.length ? `<div class="row mute" style="padding:8px 12px">${rows.length} trades · net ${fmt.smoney(rows.reduce((s, r) => s + r.realized_pnl, 0))} · avg ${fmt.r(rows.reduce((s, r) => s + (r.r_multiple || 0), 0) / rows.length)}</div>` : "";
    $("#ht", el).innerHTML = panel(`${tab} <span class="mute">${rows.length}</span>`, sum + table(cols[tab], rows, { empty: "nothing yet" }), { flush: true });
  };
  el.querySelectorAll(".tabs button").forEach((b) => (b.onclick = () => { tab = b.dataset.t; el.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("on", x === b)); show(); }));
  $("#hf", el).oninput = show;
  $("#hx", el).onclick = () => csv(filtered(), `astra_${tab}.csv`);
  async function load() {
    const [c, t, o] = await Promise.all([get("/api/paper/positions?status=closed&limit=2000"), get("/api/paper/trades?limit=5000"), get("/api/paper/orders?limit=2000")]);
    data = { closed: c, trades: t, orders: o }; show();
  }
  await load();
  ctx.every(15000, load);
}
