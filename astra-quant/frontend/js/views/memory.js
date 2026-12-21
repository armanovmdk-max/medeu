// AI Memory: what the system has learned from its own history — strategy lessons, signal lifecycles, cycle briefings.
import { $, esc, fmt, get, panel, pill, sigStatusCls, sign, table } from "../core.js";

const stage = (label, v, okFn, txt) => (v == null ? `<span class="stage">${label}: –</span>`
  : `<span class="stage ${okFn(v) ? "ok" : "warn"}">${label}: ${txt(v)}</span>`);

export default async function (el, ctx) {
  el.innerHTML = `<div class="view-head"><h1>AI Memory</h1><span class="sub">persistent record of signals, verdicts, outcomes and briefings — derived from stored data, never invented</span></div>
    ${panel("Lessons by strategy", `<div id="ml"></div>`, { flush: true })}
    <div class="grid g2">${panel("Signal lifecycles", `<div id="ms"></div>`, { cls: "scroll" })}${panel("Cycle briefings (Commander + Auditor)", `<div id="mb"></div>`, { cls: "scroll" })}</div>`;
  async function draw() {
    const [l, s, b] = await Promise.all([get("/api/memory/lessons"), get("/api/memory/signals?limit=100"), get("/api/memory/briefings?limit=30")]);
    $("#ml", el).innerHTML = table([{ k: "strategy" }, { k: "signals", n: 1 }, { k: "passed_backtest", label: "Passed BT", n: 1 },
      { k: "backtest_pass_rate_pct", label: "BT pass %", n: 1, f: (v) => fmt.pct(v, 1) },
      { k: "statuses", f: (v) => Object.entries(v || {}).map(([k, n]) => pill(`${k} ${n}`, sigStatusCls(k))).join(" ") },
      { k: "closed_trades", label: "Closed", n: 1 }, { k: "win_rate_pct", label: "Win %", n: 1, f: (v) => fmt.pct(v, 1) },
      { k: "avg_r", label: "Avg R", n: 1, f: fmt.r, cls: sign }, { k: "net_pnl", label: "Net P&L", n: 1, f: fmt.smoney, cls: sign }], l,
    { empty: "no lessons yet — they accumulate as agent cycles produce signals and trades" });
    $("#ms", el).innerHTML = s.length ? s.map((x) => `<div style="padding:8px 0;border-bottom:1px solid var(--line)">
      <div class="row"><a href="#/signals/${x.id}">#${x.id}</a> <b>${esc(x.provider)}:${esc(x.symbol)}</b> ${esc(x.timeframe)} ${pill(x.direction, x.direction === "long" ? "ok" : "fail")}
        ${pill(x.status, sigStatusCls(x.status))} <span class="mute">${esc(x.strategy || "")} · ${fmt.ts(x.created_at)}</span></div>
      <div class="stages">
        ${stage("backtest", x.stages.backtest, (v) => (v.profit_factor || 0) >= 1, (v) => `${fmt.spct(v.return_pct)} PF ${fmt.num(v.profit_factor)}`)}
        ${stage("walk-forward", x.stages.walk_forward, (v) => (v.profitable_folds_pct || 0) >= 50, (v) => `${fmt.pct(v.profitable_folds_pct, 0)} folds +`)}
        ${stage("risk", x.stages.risk, (v) => v.approved, (v) => (v.approved ? `approved ${fmt.qty(v.quantity)}` : `rejected: ${esc((v.reasons || [])[0] || "")}`))}
        ${stage("position", x.stages.position, (v) => v.status === "open" || (v.net_pnl || 0) >= 0, (v) => (v.status === "open" ? "open" : `${esc(v.exit_reason)} ${fmt.smoney(v.net_pnl)}`))}
      </div></div>`).join("") : `<div class="empty">no signals yet</div>`;
    $("#mb", el).innerHTML = b.length ? b.map((x) => `<div style="padding:8px 0;border-bottom:1px solid var(--line)">
      <div class="row"><b>${fmt.ts(x.at)}</b> ${pill(x.status, x.status === "ok" ? "ok" : "warn")}
        ${x.audit_passed == null ? "" : pill(x.audit_passed ? "audit passed" : `audit: ${x.audit_failures} failed`, x.audit_passed ? "ok" : "fail")}
        <span class="mute">${esc(x.narrative_source || "")}</span></div>
      <div>${esc(x.summary)}</div><ul class="list">${(x.key_points || []).map((k) => `<li>${esc(k)}</li>`).join("")}</ul></div>`).join("") : `<div class="empty">no briefings yet</div>`;
  }
  await draw();
  ctx.every(30000, draw);
}
