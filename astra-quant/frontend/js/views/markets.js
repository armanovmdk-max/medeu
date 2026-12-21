// Live Markets: candles from the database (real provider data), live quote, ingestion and the scanner view.
import { $, act, esc, fmt, get, opts, panel, pill, post, PROVIDERS, qs, sign, table, TIMEFRAMES } from "../core.js";
import { priceChart } from "../charts.js";

export default async function (el, ctx) {
  const [p0, s0, tf0] = ctx.params;
  const st = { provider: p0 || "binance", symbol: s0 || "BTC/USDT", timeframe: tf0 || "1h" };
  const instruments = await get("/api/data/instruments").catch(() => []);
  el.innerHTML = `<div class="view-head"><h1>Live Markets</h1><span class="sub">stored candles from Binance · Kraken · Twelve Data · Alpaca; quotes polled live</span></div>
    <div class="panel"><div class="pb"><div class="form" style="grid-template-columns:repeat(8,auto);align-items:end">
      <label class="f">Provider<select id="mp">${opts(PROVIDERS, st.provider)}</select></label>
      <label class="f">Symbol<input id="ms" list="mslist" value="${esc(st.symbol)}" size="12"><datalist id="mslist">${instruments.map((i) => `<option value="${esc(i.symbol)}">${esc(i.provider)}</option>`).join("")}</datalist></label>
      <label class="f">Timeframe<select id="mt">${opts(TIMEFRAMES, st.timeframe)}</select></label>
      <button class="primary" id="mload">Load</button>
      <button id="mfetch" title="download the latest 500 bars from the provider">Fetch latest</button>
      <button id="mback" title="page back through provider history (up to 5000 bars)">Backfill 5000</button>
      <button id="mstream" title="start the provider WebSocket stream for this symbol">Stream</button>
      <span id="mmeta" class="mute"></span>
    </div></div></div>
    <div class="grid g-main">
      ${panel(`<span id="mtitle"></span>`, `<div class="chart" id="mchart"></div>`, { tools: `<span class="legend"><span><i style="background:#f5b301"></i>EMA20</span><span><i style="background:#3fa7ff"></i>EMA50</span><span><i style="background:#b07cff"></i>EMA200</span></span>`, flush: true })}
      <div>
        ${panel("Live quote", `<div class="quote"><div class="side"><div class="lbl">BID</div><div class="px neg" id="qb">–</div></div><div class="side"><div class="lbl">ASK</div><div class="px pos" id="qa">–</div></div></div><div class="mute" id="qm" style="margin-top:6px"></div>`)}
        ${panel("Stored instruments", table([
          { k: "symbol", f: (v, r) => `<a href="#/markets/${r.provider}/${encodeURIComponent(v)}/${st.timeframe}">${esc(v)}</a>` },
          { k: "provider" }, { k: "asset_class", label: "Class" }], instruments, { empty: "nothing ingested yet" }), { flush: true, cls: "scroll" })}
      </div>
    </div>
    ${panel("Market Scanner — last run", `<div id="scan"></div>`, { tools: `<a href="#/agents/market_scanner">agent →</a>`, flush: true })}`;

  const chart = priceChart($("#mchart", el));
  ctx.onDestroy(() => chart.destroy());
  const read = () => { st.provider = $("#mp", el).value; st.symbol = $("#ms", el).value.trim().toUpperCase(); st.timeframe = $("#mt", el).value; };

  async function loadCandles() {
    const r = await get(`/api/data/candles?${qs({ ...st, limit: 1000 })}`);
    const rows = r.candles || [];
    $("#mtitle", el).textContent = `${st.provider}:${st.symbol} · ${st.timeframe}`;
    chart.setData(rows);
    const last = rows[rows.length - 1];
    $("#mmeta", el).innerHTML = rows.length
      ? `${rows.length} bars · last close <b>${fmt.px(last.close)}</b> at ${new Date(last.time * 1000).toISOString().slice(0, 16).replace("T", " ")} UTC · source ${esc(last.source || "")}`
      : `<span class="warn">no stored candles — use “Fetch latest”</span>`;
    const pos = await get("/api/paper/positions?status=open").catch(() => []);
    const mine = pos.filter((p) => p.provider === st.provider && p.symbol === st.symbol);
    chart.setLines(mine.flatMap((p) => [
      { price: p.entry, color: "#3fa7ff", title: `#${p.id} ${p.direction} entry`, style: 0 },
      { price: p.stop_loss, color: "#ef5350", title: `#${p.id} stop` },
      ...(p.take_profit ? [{ price: p.take_profit, color: "#26a69a", title: `#${p.id} target` }] : []),
    ]));
  }
  async function loadQuote() {
    try {
      const q = await get(`/api/data/quote?${qs({ provider: st.provider, symbol: st.symbol })}`);
      $("#qb", el).textContent = fmt.px(+q.bid); $("#qa", el).textContent = fmt.px(+q.ask);
      const spr = q.bid && q.ask ? ((q.ask - q.bid) / q.ask) * 1e4 : null;
      $("#qm", el).innerHTML = `${esc(q.source)} · ${fmt.time(q.ts)} UTC (${esc(q.ts_source)})${spr != null ? ` · spread ${spr.toFixed(2)} bps` : ""}`;
    } catch (e) {
      $("#qb", el).textContent = $("#qa", el).textContent = "–";
      $("#qm", el).innerHTML = `<span class="warn">${esc(e.message)}</span>`;
    }
  }
  async function loadScanner() {
    const a = await get("/api/agents/market_scanner").catch(() => null);
    const o = a?.last_run?.outputs;
    if (!o) { $("#scan", el).innerHTML = `<div class="empty">scanner has not run — start an agent cycle</div>`; return; }
    const items = o.items || o.instruments || [];
    $("#scan", el).innerHTML = table([
      { k: "symbol", f: (v, r) => `<a href="#/markets/${r.provider}/${encodeURIComponent(v)}/${r.timeframe}">${esc(r.provider)}:${esc(v)}</a>` },
      { k: "timeframe", label: "TF" }, { k: "asset_class", label: "Class" },
      { k: "status", f: (v) => pill(v, v === "eligible" || v === "ok" ? "ok" : "warn") },
      { k: "bars", n: 1 }, { k: "age_hours", label: "Age h", n: 1, f: (v) => fmt.num(v, 1) },
      { k: "close", n: 1, f: (v, r) => fmt.px(r.metrics?.close) },
      { k: "atr", label: "ATR%", n: 1, f: (v, r) => fmt.pct(r.metrics?.atr_pct * 100) },
      { k: "mom", label: "Mom20", n: 1, f: (v, r) => fmt.spct(r.metrics?.momentum_20 * 100), cls: (v, r) => sign(r.metrics?.momentum_20) },
      { k: "tv", label: "24h value", n: 1, f: (v, r) => fmt.money(r.metrics?.traded_value_24, 0) },
      { k: "reason", f: (v) => `<span class="mute">${esc(v || "")}</span>` },
    ], items, { empty: "no instruments in the last scan" });
  }
  async function reload() { read(); history.replaceState(null, "", `#/markets/${st.provider}/${encodeURIComponent(st.symbol)}/${st.timeframe}`); await Promise.all([loadCandles(), loadQuote()]); }

  $("#mload", el).onclick = (e) => act(reload, e.target);
  $("#mfetch", el).onclick = (e) => { read(); act(() => post("/api/data/candles/ingest", { ...st, limit: 500 }), e.target, (r) => `ingested: ${r.inserted ?? "?"} new, ${r.already_stored ?? 0} already stored`).then(loadCandles); };
  $("#mback", el).onclick = (e) => { read(); act(() => post("/api/data/candles/backfill", { ...st, bars: 5000 }), e.target, (r) => `backfill: ${r.inserted ?? "?"} new bars`).then(loadCandles); };
  $("#mstream", el).onclick = (e) => { read(); act(() => post("/api/data/streams/start", { provider: st.provider, symbols: [st.symbol] }), e.target, "stream started"); };

  await act(reload); loadScanner();
  ctx.every(3000, loadQuote);
  ctx.every(30000, loadCandles);
}
