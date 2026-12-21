// System Logs: application log (redacted), audit trail and agent runs.
import { $, csv, esc, fmt, get, panel, pill, stateCls, table } from "../core.js";

export default async function (el, ctx) {
  let tab = "app", rows = [];
  el.innerHTML = `<div class="view-head"><h1>System Logs</h1><span class="sub">every operation is logged; secrets are redacted before they reach the browser</span>
    <div class="actions"><select id="lv"><option value="">all levels</option><option>DEBUG</option><option>INFO</option><option>WARNING</option><option>ERROR</option></select>
    <input id="lq" placeholder="contains…"><label class="row"><input type="checkbox" id="lauto" checked> auto-refresh</label><button id="lx">Export CSV</button></div></div>
    <div class="tabs"><button class="on" data-t="app">Application log</button><button data-t="audit">Audit trail</button><button data-t="runs">Agent runs</button></div><div id="lo"></div>`;
  const lvlCls = (v) => ({ ERROR: "fail", CRITICAL: "fail", WARNING: "warn", error: "fail", warning: "warn", critical: "fail" }[v] || "");
  async function load() {
    const lv = $("#lv", el).value, q = $("#lq", el).value.trim();
    if (tab === "app") {
      rows = await get(`/api/system/logs?lines=500${lv ? `&level=${lv}` : ""}${q ? `&contains=${encodeURIComponent(q)}` : ""}`);
      $("#lo", el).innerHTML = panel(`astra.log <span class="mute">${rows.length} lines (newest first)</span>`, table([{ k: "ts", label: "Time", f: fmt.ts },
        { k: "level", f: (v) => pill(v, lvlCls(v)) }, { k: "logger" }, { k: "msg", f: (v, r) => `${esc(v)} ${r.ctx ? `<span class="mute mono">${esc(JSON.stringify(r.ctx))}</span>` : ""}${r.exc ? `<pre class="json">${esc(r.exc)}</pre>` : ""}` }], rows, { empty: "log is empty" }), { flush: true });
    } else if (tab === "audit") {
      rows = (await get("/api/system/audit?limit=500")).filter((r) => (!lv || r.level.toUpperCase() === lv) && (!q || JSON.stringify(r).toLowerCase().includes(q.toLowerCase())));
      $("#lo", el).innerHTML = panel(`Audit trail <span class="mute">${rows.length}</span>`, table([{ k: "id", n: 1 }, { k: "ts", label: "Time", f: fmt.ts }, { k: "actor" },
        { k: "action" }, { k: "level", f: (v) => pill(v, lvlCls(v)) }, { k: "entity_id", label: "Entity", f: (v, r) => esc([r.entity, v].filter(Boolean).join(" ")) },
        { k: "details", f: (v) => `<span class="mute mono">${esc(JSON.stringify(v)).slice(0, 300)}</span>` }], rows), { flush: true });
    } else {
      rows = (await get("/api/agents/runs?limit=300")).filter((r) => !q || JSON.stringify(r).toLowerCase().includes(q.toLowerCase()));
      $("#lo", el).innerHTML = panel(`Agent runs <span class="mute">${rows.length}</span>`, table([{ k: "id", n: 1 }, { k: "started_at", label: "Started", f: fmt.ts },
        { k: "agent_id", label: "Agent", f: (v) => `<a href="#/agents/${v}">${esc(v)}</a>` }, { k: "cycle_id", label: "Cycle" }, { k: "status", f: (v) => pill(v, stateCls(v)) },
        { k: "reason", f: (v) => `<span class="mute">${esc(v || "")}</span>` }, { k: "inputs_hash", label: "Inputs hash", f: (v) => `<span class="mono mute">${esc((v || "").slice(0, 12))}</span>` }], rows), { flush: true });
    }
  }
  el.querySelectorAll(".tabs button").forEach((b) => (b.onclick = () => { tab = b.dataset.t; el.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("on", x === b)); load(); }));
  $("#lv", el).onchange = load; $("#lq", el).onchange = load;
  $("#lx", el).onclick = () => csv(rows, `astra_${tab}_log.csv`);
  await load();
  ctx.every(5000, () => $("#lauto", el).checked && load());
}
