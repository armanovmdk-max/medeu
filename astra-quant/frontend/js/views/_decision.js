// Shared rendering of a Risk Engine decision (used by Risk Control and Paper Trading).
import { esc, fmt, kv, pill, table } from "../core.js";

export function decisionHtml(d) {
  const sz = d.sizing || {};
  const failed = d.checks ? d.checks.filter((c) => !c.passed && c.blocking).map((c) => c.message) : (d.approved ? [] : d.reasons || []);
  return `<div class="row">${pill(d.approved ? "APPROVED" : "REJECTED", d.approved ? "ok" : "fail")}
      ${d.id || d.decision_id ? `<span class="mute">decision #${d.id || d.decision_id}</span>` : `<span class="mute">what-if (not stored)</span>`}
      ${d.expires_at ? `<span class="mute">expires ${fmt.ts(d.expires_at)} · ${d.consumed_at ? "used" : d.usable ? "usable" : "not usable"}</span>` : ""}</div>
    ${failed.length ? `<div class="note warn">${failed.map(esc).join("<br>")}</div>` : ""}
    ${kv({ quantity: fmt.qty(d.quantity), notional: fmt.money(d.notional), "risk amount (incl. costs)": fmt.money(d.risk_amount),
      "risk % equity": fmt.pct(d.risk_pct, 3), "binding cap": sz.binding_cap || "–", "stop distance": fmt.px(sz.stop_distance),
      "risk budget": fmt.money(sz.risk_budget), "qty caps": sz.qty_caps ? Object.entries(sz.qty_caps).map(([k, v]) => `${k} ${fmt.qty(v)}`).join(" · ") : "–" })}
    ${d.checks ? table([{ k: "rule" }, { k: "passed", label: "", f: (v, c) => pill(v ? "pass" : c.blocking ? "FAIL" : "warn", v ? "ok" : c.blocking ? "fail" : "warn") },
      { k: "message", f: (v) => `<span class="mute">${esc(v)}</span>` }, { k: "limit", n: 1, f: (v) => esc(v ?? "") }], d.checks) : ""}`;
}
