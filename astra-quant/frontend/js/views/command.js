// Command Center: one screen with portfolio, risk use, agents, providers and the last briefing.
import { $, act, bar, esc, fmt, get, kpi, panel, pill, post, sign, stateCls, table } from "../core.js";

export default async function (el, ctx) {
  el.innerHTML = `<div class="view-head"><h1>Command Center</h1><span class="sub">paper portfolio, Risk Engine, agents and data in one place</span>
    <div class="actions"><button class="primary" id="cyc">Run agent cycle</button><button id="hc">Check providers</button></div></div>
    <div id="cc"></div>`;
  $("#cyc", el).onclick = (e) => act(() => post("/api/agents/cycle", {}), e.target, "agent cycle started").then(draw);
  $("#hc", el).onclick = (e) => act(() => post("/api/data/providers/health"), e.target, "provider health checked").then(draw);

  async function draw() {
    const d = await get("/api/dashboard/summary");
    const p = d.portfolio, u = d.utilization_pct, a = d.agents;
    const counts = Object.values(a.states).reduce((m, s) => ((m[s] = (m[s] || 0) + 1), m), {});
    const unreal = d.positions.reduce((s, x) => s + (x.unrealized_pnl || 0), 0);
    const b = d.last_cycle?.briefing || d.last_briefing;
    $("#cc", el).innerHTML = `
      ${d.kill_switch.active ? `<div class="note warn"><b>KILL SWITCH ACTIVE</b> since ${fmt.ts(d.kill_switch.since)} by ${esc(d.kill_switch.actor)}: ${esc(d.kill_switch.reason)}. New positions are blocked; open positions are still managed. <a href="#/risk">Risk Control →</a></div>` : ""}
      <div class="kpis">
        ${kpi("Equity", fmt.money(p.equity), `cash ${fmt.money(p.cash)}`)}
        ${kpi("Day P&L", fmt.spct(p.day_pnl_pct), `from ${fmt.money(p.day_start_equity)}`, sign(p.day_pnl_pct))}
        ${kpi("Drawdown", fmt.pct(p.drawdown_pct), `peak ${fmt.money(p.peak_equity)}`, p.drawdown_pct < 0 ? "neg" : "")}
        ${kpi("Unrealized", fmt.smoney(unreal), `${p.open_positions} open position(s)`, sign(unreal))}
        ${kpi("Open risk", fmt.money(p.open_risk), `${fmt.pct(p.open_risk_pct, 3)} of equity`)}
        ${kpi("Gross exposure", fmt.pct(p.gross_exposure_pct, 1), fmt.money(p.gross_exposure))}
      </div>
      <div class="grid g-main">
        ${panel("Open positions", table([
          { k: "symbol", label: "Instrument", f: (v, r) => `<a href="#/markets/${r.provider}/${encodeURIComponent(r.symbol)}/${r.timeframe}">${esc(r.provider)}:${esc(v)}</a>` },
          { k: "direction", f: (v) => pill(v, v === "long" ? "ok" : "fail") },
          { k: "quantity", label: "Qty", n: 1, f: fmt.qty },
          { k: "entry", n: 1, f: fmt.px }, { k: "mark", n: 1, f: fmt.px },
          { k: "stop_loss", label: "Stop", n: 1, f: fmt.px }, { k: "take_profit", label: "Target", n: 1, f: fmt.px },
          { k: "unrealized_pnl", label: "Unreal.", n: 1, f: fmt.smoney, cls: sign },
          { k: "r_now", label: "R", n: 1, f: fmt.r, cls: sign },
        ], d.positions, { empty: "no open paper positions" }), { tools: `<a href="#/portfolio">Portfolio →</a>`, flush: true })}
        ${panel("Risk limits in use", Object.entries(u).map(([k, v]) => `<div class="row" style="justify-content:space-between"><span>${esc(k.replace(/_/g, " "))}</span><span class="mono">${fmt.pct(v, 1)}</span></div>${bar(v)}`).join("")
          + `<div class="note" style="margin-top:8px">Limits are set in <span class="mono">.env</span> and cannot be changed by agents.</div>`, { tools: `<a href="#/risk">Risk →</a>` })}
      </div>
      <div class="grid g2">
        ${panel(`Last briefing ${b ? `<span class="mute">${fmt.ts(b.at || d.last_cycle?.finished_at)}</span>` : ""}`,
          b ? `<p>${esc(b.summary)}</p><ul class="list">${(b.key_points || []).map((k) => `<li>${esc(k)}</li>`).join("")}</ul>
            <div class="mute">narrative: ${esc(b.narrative_source || "deterministic")}${b.audit_passed !== undefined && b.audit_passed !== null ? ` · audit ${b.audit_passed ? "passed" : "FAILED"}` : ""}</div>`
            : `<div class="empty">no agent cycle has run yet. Click “Run agent cycle”.</div>`, { tools: `<a href="#/memory">Memory →</a>` })}
        ${panel(`Agents ${a.busy ? pill("cycle running", "info") : ""}`,
          `<div class="row">${["ok", "blocked", "error", "idle"].map((s) => `${pill(`${s} ${counts[s] || 0}`, stateCls(s))}`).join(" ")}
           <span class="mute">scheduler: ${a.scheduler_interval_min ? `every ${a.scheduler_interval_min} min` : "off"}</span></div>
           <div class="legend" style="margin-top:8px">${Object.entries(a.states).map(([id, s]) => `<span><i class="${stateCls(s)}" style="background:currentColor"></i><a href="#/agents/${id}">${esc(id)}</a></span>`).join("")}</div>`,
          { tools: `<a href="#/network">Graph →</a>` })}
      </div>
      <div class="grid g2">
        ${panel("Data providers", d.providers.length ? table([
          { k: "provider" }, { k: "status", f: (v) => pill(v, stateCls(v)) },
          { k: "latency_ms", label: "Latency", n: 1, f: (v) => (v == null ? "–" : `${Math.round(v)} ms`) },
          { k: "checked_at", label: "Checked", f: fmt.ago }, { k: "error", label: "Detail", f: (v) => `<span class="mute">${esc(v || "")}</span>` },
        ], d.providers) : `<div class="empty">no health check stored yet. Click “Check providers”.</div>`, { flush: true })}
        ${panel("Paper monitor & risk events", `${table([{ k: "k", label: "" }, { k: "v", label: "" }], [
          { k: "monitor", v: d.monitor.interval_s ? `every ${d.monitor.interval_s}s · ${d.monitor.passes} passes · last ${fmt.ago(d.monitor.last_at)}` : "disabled" },
          { k: "auto-execute", v: "risk-approved agent signals are paper-executed" },
          ...Object.entries(d.risk_events).map(([k, v]) => ({ k: `risk events: ${k}`, v })),
        ])}`, { flush: true })}
      </div>`;
  }
  await draw();
  ctx.every(10000, draw);
}
