// AI Agents: the 16 agents, their state, last run, inputs/outputs and log; run a cycle or one agent's history.
import { $, act, esc, fmt, get, panel, pill, post, stateCls, table } from "../core.js";

export default async function (el, ctx) {
  let sel = ctx.params[0] || null;
  el.innerHTML = `<div class="view-head"><h1>AI Agents</h1><span class="sub">16 agents · every run persisted with inputs hash, outputs, validation and log</span>
    <div class="actions"><span id="cur" class="mute"></span>
    <label class="f" style="flex-direction:row;align-items:center;gap:6px">Scheduler<select id="sch">${[0, 5, 15, 30, 60, 240].map((m) => `<option value="${m}">${m ? `every ${m} min` : "off"}</option>`).join("")}</select></label>
    <button class="primary" id="cyc">Run full cycle</button></div></div>
    <div class="grid g-main"><div id="alist"></div><div id="adet"></div></div>
    ${panel("Recent cycles (this server session)", `<div id="cyc-h"></div>`, { flush: true })}`;

  $("#cyc", el).onclick = (e) => act(() => post("/api/agents/cycle", {}), e.target, "cycle started").then(list);
  $("#sch", el).onchange = (e) => act(() => post("/api/agents/scheduler", { interval_min: +e.target.value }), null,
    (r) => (r.scheduler_interval_min ? `scheduler every ${r.scheduler_interval_min} min` : "scheduler off"));

  async function list() {
    const r = await get("/api/agents");
    $("#sch", el).value = String(r.scheduler_interval_min || 0);
    $("#cur", el).innerHTML = r.busy && r.current ? `${pill("running", "info")} ${esc(r.current.now || "")} · ${r.current.done.length}/16 done` : "";
    $("#alist", el).innerHTML = panel(`Agents`, table([
      { k: "name", f: (v, a) => `<b>${esc(v)}</b><div class="mute">${esc(a.id)}</div>` },
      { k: "state", f: (v) => pill(v, stateCls(v)) },
      { k: "last_run_at", label: "Last run", f: fmt.ago },
      { k: "last_duration_ms", label: "ms", n: 1, f: (v) => (v == null ? "–" : Math.round(v)) },
      { k: "runs", n: 1 }, { k: "errors", n: 1, cls: (v) => (v ? "fail" : "") },
      { k: "last_reason", label: "Reason", f: (v) => `<span class="mute">${esc((v || "").slice(0, 90))}</span>` },
    ], r.agents, { rowAttr: (a) => `class="click ${a.id === sel ? "sel" : ""}" data-id="${a.id}"` }), { flush: true });
    el.querySelectorAll("#alist tr[data-id]").forEach((tr) => (tr.onclick = () => { sel = tr.dataset.id; history.replaceState(null, "", `#/agents/${sel}`); detail(); }));
    const h = await get("/api/agents/cycles");
    $("#cyc-h", el).innerHTML = table([
      { k: "cycle_id", label: "Cycle" }, { k: "trigger" }, { k: "started_at", label: "Started", f: fmt.ts },
      { k: "duration_s", label: "s", n: 1 },
      { k: "counts", f: (v) => Object.entries(v || {}).map(([k, n]) => pill(`${k} ${n}`, stateCls(k))).join(" ") },
      { k: "audit", label: "Audit", f: (v) => (v ? pill(v.passed ? "passed" : `${v.failures} failed`, v.passed ? "ok" : "fail") : "–") },
    ], h, { empty: "no cycle in this server session yet" });
    if (!sel && r.agents.length) { sel = r.agents[0].id; detail(); }
  }
  async function detail() {
    if (!sel) return;
    const a = await get(`/api/agents/${sel}`);
    const lr = a.last_run;
    const runs = await get(`/api/agents/runs?agent_id=${sel}&limit=15`);
    $("#adet", el).innerHTML = panel(`${esc(a.name)} ${pill(a.state, stateCls(a.state))}`, `
      <p>${esc(a.description)}</p>
      <ul class="list">${(a.responsibilities || []).map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
      <div class="row mute">requires: ${(a.requires || []).map(esc).join(", ") || "–"} · uses: ${(a.uses || []).map(esc).join(", ") || "–"}</div>
      <div class="tabs" style="margin-top:8px"><button class="on" data-t="out">Outputs</button><button data-t="in">Inputs</button><button data-t="log">Log</button><button data-t="runs">Runs</button></div>
      <div id="atab"></div>`, { tools: `<button class="sm" id="arefresh">Refresh</button>` });
    const tabs = {
      out: () => (lr ? `<div class="mute">run #${lr.id} · ${esc(lr.cycle_id)} · ${pill(lr.status, stateCls(lr.status))} ${lr.reason ? esc(lr.reason) : ""}</div>
        ${(lr.warnings || []).map((w) => `<div class="note warn">${esc(w)}</div>`).join("")}<pre class="json">${esc(JSON.stringify(lr.outputs, null, 2))}</pre>` : `<div class="empty">never run</div>`),
      in: () => (lr ? `<div class="mute">inputs hash ${esc(lr.inputs_hash)}</div><pre class="json">${esc(JSON.stringify(lr.inputs, null, 2))}</pre>` : `<div class="empty">never run</div>`),
      log: () => `<pre class="json">${esc((a.log || []).map((l) => (typeof l === "string" ? l : `${l.ts || ""} ${l.level || ""} ${l.msg || JSON.stringify(l)}`)).join("\n") || "empty")}</pre>`,
      runs: () => table([{ k: "id" }, { k: "cycle_id", label: "Cycle" }, { k: "status", f: (v) => pill(v, stateCls(v)) },
        { k: "started_at", label: "Started", f: fmt.ts }, { k: "reason", f: (v) => `<span class="mute">${esc(v || "")}</span>` }], runs),
    };
    const show = (t) => { el.querySelectorAll("#adet .tabs button").forEach((b) => b.classList.toggle("on", b.dataset.t === t)); $("#atab", el).innerHTML = tabs[t](); };
    el.querySelectorAll("#adet .tabs button").forEach((b) => (b.onclick = () => show(b.dataset.t)));
    $("#arefresh", el).onclick = detail;
    show("out");
    el.querySelectorAll("#alist tr[data-id]").forEach((tr) => tr.classList.toggle("sel", tr.dataset.id === sel));
  }
  await list(); await detail();
  ctx.every(4000, list);
}
