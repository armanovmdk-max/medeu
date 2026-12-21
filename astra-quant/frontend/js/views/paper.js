// Paper Trading: order ticket on the live quote → Risk Engine preview → paper fill; usable approvals; orders & fills.
import { $, act, esc, fmt, get, opts, panel, pill, post, PROVIDERS, qs, table, TIMEFRAMES } from "../core.js";
import { decisionHtml } from "./_decision.js";

export default async function (el, ctx) {
  const instruments = await get("/api/data/instruments").catch(() => []);
  let q = null;
  el.innerHTML = `<div class="view-head"><h1>Paper Trading</h1><span class="sub">simulated fills on real bid/ask with fees and slippage · no real order is ever sent</span></div>
    <div class="note">Entry is the live <b>ask</b> (long) or <b>bid</b> (short) plus slippage. The Risk Engine sizes the position from your stop — you do not pick the quantity. A stop-loss is mandatory.</div>
    <div class="grid g2">
      ${panel("Order ticket", `<div class="form" style="grid-template-columns:repeat(3,1fr)">
        <label class="f">Provider<select id="op">${opts(PROVIDERS, "binance")}</select></label>
        <label class="f">Symbol<input id="os" value="BTC/USDT" list="oslist"><datalist id="oslist">${instruments.map((i) => `<option value="${esc(i.symbol)}">${esc(i.provider)}</option>`).join("")}</datalist></label>
        <label class="f">Timeframe (stop/target checks)<select id="otf">${opts(TIMEFRAMES, "1m")}</select></label>
      </div>
      <div class="quote" style="margin:10px 0"><div class="side"><div class="lbl">BID — sell / short</div><div class="px neg" id="qb">–</div></div><div class="side"><div class="lbl">ASK — buy / long</div><div class="px pos" id="qa">–</div></div></div>
      <div class="mute" id="qm"></div>
      <div class="segs" style="margin:10px 0"><button class="seg on" data-d="long">LONG</button><button class="seg" data-d="short">SHORT</button></div>
      <div class="form" style="grid-template-columns:repeat(4,1fr)">
        <label class="f">Stop %<input id="osp" type="number" step="0.1" value="1.0"></label>
        <label class="f">Stop price<input id="osl" type="number" step="any"></label>
        <label class="f">Target R<input id="orr" type="number" step="0.5" value="2"></label>
        <label class="f">Take profit<input id="otp" type="number" step="any"></label>
      </div>
      <div class="row" style="margin-top:10px"><button id="oprev">Preview with Risk Engine</button><button class="buy" id="osub">Submit paper order</button></div>
      <div id="oout" style="margin-top:10px"></div>`)}
      ${panel("Usable approvals (from agents)", `<div id="appr"></div>`, { flush: true, tools: `<button class="sm" id="monrun">Run monitor</button>` })}
    </div>
    <div class="grid g2">${panel("Orders", `<div id="ord"></div>`, { flush: true, cls: "scroll" })}${panel("Fills", `<div id="fil"></div>`, { flush: true, cls: "scroll" })}</div>`;

  let dir = "long";
  el.querySelectorAll(".segs button").forEach((b) => (b.onclick = () => {
    dir = b.dataset.d; el.querySelectorAll(".segs button").forEach((x) => x.classList.toggle("on", x === b));
    $("#osub", el).className = dir === "long" ? "buy" : "sell"; levels(true);
  }));
  // The quote must belong to the instrument currently in the ticket.
  const entry = () => (q && q.provider === $("#op", el).value && q.symbol === $("#os", el).value.trim().toUpperCase()
    ? (dir === "long" ? +q.ask : +q.bid) : null);
  function levels(force = false) {
    const e = entry(); if (!e) return;
    const sp = +$("#osp", el).value / 100, rr = +$("#orr", el).value;
    if (force || !$("#osl", el).value || document.activeElement !== $("#osl", el)) {
      const sl = dir === "long" ? e * (1 - sp) : e * (1 + sp);
      $("#osl", el).value = +sl.toPrecision(8);
      $("#otp", el).value = rr > 0 ? +(dir === "long" ? e + (e - sl) * rr : e - (sl - e) * rr).toPrecision(8) : "";
    }
  }
  ["#osp", "#orr"].forEach((id) => ($(id, el).oninput = () => levels(true)));
  ["#op", "#os"].forEach((id) => ($(id, el).onchange = () => quote().then(() => levels(true))));
  async function quote() {
    try {
      q = await get(`/api/data/quote?${qs({ provider: $("#op", el).value, symbol: $("#os", el).value.trim() })}`);
      q.symbol = String(q.symbol).toUpperCase();
      $("#qb", el).textContent = fmt.px(+q.bid); $("#qa", el).textContent = fmt.px(+q.ask);
      $("#qm", el).textContent = `${q.source} · ${fmt.time(q.ts)} UTC`;
      if (!$("#osl", el).value) levels(true);
    } catch (e) { q = null; $("#qm", el).innerHTML = `<span class="warn">${esc(e.message)}</span>`; }
  }
  const body = () => ({ provider: $("#op", el).value, symbol: $("#os", el).value.trim(), direction: dir, timeframe: $("#otf", el).value,
    stop_loss: +$("#osl", el).value || null, take_profit: +$("#otp", el).value || null });
  $("#oprev", el).onclick = (e) => act(async () => {
    await quote();
    if (!entry()) throw new Error("no live quote for this instrument");
    const b = body();
    const ac = instruments.find((i) => i.provider === b.provider && i.symbol === b.symbol.toUpperCase())?.asset_class || "crypto";
    const d = await post("/api/risk/check", { ...b, asset_class: ac, entry: entry() });
    $("#oout", el).innerHTML = decisionHtml(d);
  }, e.target);
  $("#osub", el).onclick = (e) => {
    const b = body();
    if (!confirm(`Submit PAPER ${b.direction.toUpperCase()} ${b.provider}:${b.symbol} at market, stop ${b.stop_loss}?`)) return;
    act(async () => {
      const r = await post("/api/paper/orders", b);
      $("#oout", el).innerHTML = (r.executed ? `<div class="note">Filled ${fmt.qty(r.fill.quantity)} @ ${fmt.px(r.fill.fill)} — position #${r.fill.position_id}. <a href="#/portfolio">Portfolio →</a></div>`
        : `<div class="note warn">Not executed${r.error ? `: ${esc(r.error)}` : ""}</div>`) + decisionHtml(r.decision);
      lists();
      return r;
    }, e.target, (r) => (r.executed ? "paper order filled" : "order rejected by the Risk Engine"));
  };
  $("#monrun", el).onclick = (e) => act(() => post("/api/paper/monitor/run"), e.target, (r) => `monitor: ${(r.closed || []).length} closed`).then(lists);

  async function lists() {
    const ds = (await get("/api/risk/decisions?approved=true&limit=50")).filter((d) => d.usable);
    $("#appr", el).innerHTML = table([{ k: "id" }, { k: "symbol", f: (v, r) => `${esc(r.provider)}:${esc(v)}` }, { k: "direction" },
      { k: "quantity", n: 1, f: fmt.qty }, { k: "stop_loss", label: "Stop", n: 1, f: fmt.px }, { k: "expires_at", label: "Expires", f: fmt.time },
      { k: "x", label: "", f: (v, r) => `<button class="sm primary" data-ex="${r.id}">Execute</button>` }], ds,
    { empty: "no unused approvals — agents' approvals are executed automatically when auto-execute is on" });
    el.querySelectorAll("[data-ex]").forEach((b) => (b.onclick = () => act(() => post(`/api/paper/execute/${b.dataset.ex}`), b, "executed").then(lists)));
    const [o, t] = await Promise.all([get("/api/paper/orders?limit=200"), get("/api/paper/trades?limit=300")]);
    $("#ord", el).innerHTML = table([{ k: "id", n: 1 }, { k: "created_at", label: "Time", f: fmt.ts }, { k: "symbol", f: (v, r) => `${esc(r.provider)}:${esc(v)}` },
      { k: "side", f: (v) => pill(v, v === "buy" ? "ok" : "fail") }, { k: "quantity", n: 1, f: fmt.qty }, { k: "fill_price", label: "Fill", n: 1, f: fmt.px },
      { k: "reason" }, { k: "reduce_only", label: "Reduce", f: (v) => (v ? "yes" : "") }, { k: "status" }, { k: "mode", f: (v) => pill(v, "info") }], o, { empty: "no orders" });
    $("#fil", el).innerHTML = table([{ k: "id", n: 1 }, { k: "executed_at", label: "Time", f: fmt.ts }, { k: "symbol", f: (v, r) => `${esc(r.provider)}:${esc(v)}` },
      { k: "side" }, { k: "quantity", n: 1, f: fmt.qty }, { k: "price", n: 1, f: fmt.px }, { k: "fee", n: 1, f: (v) => fmt.money(v) },
      { k: "realized_pnl", label: "Gross P&L", n: 1, f: fmt.smoney }, { k: "price_source", label: "Price source", f: (v) => `<span class="mute">${esc(v)}</span>` }], t, { empty: "no fills" });
  }
  await quote(); levels(true); await lists();
  ctx.every(2500, async () => { await quote(); levels(false); });
  ctx.every(8000, lists);
}
