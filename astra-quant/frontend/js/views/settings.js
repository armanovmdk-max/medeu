// Settings: read-only configuration, frozen risk limits, credential status (never the keys), environment check, providers.
import { $, act, esc, fmt, get, kv, raw, panel, pill, post, table } from "../core.js";

export default async function (el, ctx) {
  el.innerHTML = `<div class="view-head"><h1>Settings</h1><span class="sub">configuration lives in <span class="mono">.env</span>; this page shows it and never exposes API keys</span></div>
    <div class="note">To change a setting or a risk limit, edit <span class="mono">.env</span> and restart (<span class="mono">scripts\\run.ps1</span> on Windows). Agents and the UI cannot change risk limits, and live trading cannot be enabled in this build.</div>
    <div class="grid g2"><div id="sc"></div><div id="sl"></div></div>
    <div class="grid g2"><div id="sp"></div><div id="ss"></div></div>
    ${panel("Environment check", `<div id="se"></div>`, { flush: true, tools: `<button class="sm" id="senet">Check with network</button><button class="sm" id="sel">Re-check</button>` })}`;
  async function draw() {
    const [cfg, info, prov, ag, pf] = await Promise.all([get("/api/system/config"), get("/api/system/info"), get("/api/data/providers"), get("/api/agents"), get("/api/paper/portfolio")]);
    const s = cfg.settings;
    $("#sc", el).innerHTML = panel("Application", kv({ environment: s.env, "trading mode": raw(`<span class="pill ok">${esc(s.trading_mode)}</span>`),
      "live trading": raw(`<span class="pill fail">${s.live_trading_enabled ? "ENABLED?!" : "disabled (hard-coded)"}</span>`), host: `${s.host}:${s.port}`,
      database: s.database_backend, "log level": s.log_level, "paper starting equity": fmt.money(s.paper_starting_equity), "base currency": s.base_currency,
      "AI provider": s.ai_provider === "none" ? "none — agents use deterministic rules" : `${s.ai_provider} ${s.ai_model || ""}`,
      python: info.python, platform: info.platform, "in virtualenv": String(info.executable_in_venv), tables: info.tables.length }), { flush: true });
    $("#sl", el).innerHTML = panel("Risk limits (frozen at startup)", table([{ k: "k", label: "Limit" }, { k: "v", label: "Value", n: 1 }, { k: "env", label: ".env key", f: (v) => `<span class="mono mute">${esc(v)}</span>` }],
      Object.entries(cfg.risk_limits).map(([k, v]) => ({ k, v: String(v), env: `RISK_${k.toUpperCase()}` }))), { flush: true });
    $("#sp", el).innerHTML = panel("Data providers & credentials", table([{ k: "provider" },
      { k: "cred", label: "Key", f: (v, r) => (r.requires_key ? (s.provider_credentials[r.provider] ? pill("configured", "ok") : pill("missing", "warn")) : pill("not needed", "")) },
      { k: "asset_classes", label: "Classes", f: (v) => esc((v || []).join(", ")) }, { k: "websocket", label: "WS", f: (v) => (v ? "yes" : "–") },
      { k: "http", label: "Requests / errors", n: 1, f: (v) => (v ? `${v.requests} / ${v.errors}` : "–") },
      { k: "lat", label: "Latency", n: 1, f: (v, r) => (r.http?.last_latency_ms ? `${Math.round(r.http.last_latency_ms)} ms` : "–") }], prov.providers)
      + `<div class="note">Keys are read from .env on the server only. Missing keys: add them to <span class="mono">.env</span> (see <span class="mono">.env.example</span>) and restart.</div>`,
    { flush: true, tools: `<button class="sm" id="sph">Check health</button>` });
    $("#sph", el).onclick = (e) => act(() => post("/api/data/providers/health"), e.target, "health checked").then(draw);
    $("#ss", el).innerHTML = panel("Automation", `${kv({ "agent scheduler": ag.scheduler_interval_min ? `every ${ag.scheduler_interval_min} min` : "off",
      "paper monitor": pf.monitor.interval_s ? `every ${pf.monitor.interval_s}s (${pf.monitor.passes} passes, last ${fmt.ago(pf.monitor.last_at)})` : "off",
      "auto-execute approvals": pf.auto_execute ? "on (paper)" : "off" })}
      <div class="row" style="margin-top:8px"><label class="f">Agent scheduler<select id="ssch">${[0, 5, 15, 30, 60, 240].map((m) => `<option value="${m}" ${m === (ag.scheduler_interval_min || 0) ? "selected" : ""}>${m ? `every ${m} min` : "off"}</option>`).join("")}</select></label></div>`);
    $("#ssch", el).onchange = (e) => act(() => post("/api/agents/scheduler", { interval_min: +e.target.value }), null, "scheduler updated");
  }
  async function env(network = false) {
    const r = await get(`/api/system/env-check${network ? "?network=true" : ""}`);
    $("#se", el).innerHTML = table([{ k: "name", label: "Check" }, { k: "status", f: (v) => pill(v, v === "ok" ? "ok" : v === "warn" ? "warn" : "fail") },
      { k: "detail", f: (v) => `<span class="mute">${esc(v)}</span>` }], r);
  }
  $("#sel", el).onclick = (e) => act(() => env(false), e.target);
  $("#senet", el).onclick = (e) => act(() => env(true), e.target);
  await draw(); await env();
  ctx.every(15000, draw);
}
