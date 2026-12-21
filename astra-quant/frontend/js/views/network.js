// Network Graph: the agent pipeline as a DAG (solid = hard requirement, dashed = optional input), live state colours.
import { $, esc, fmt, get, panel, pill, stateCls } from "../core.js";

const COL = { ok: "#22c55e", blocked: "#f5b301", error: "#ef4444", running: "#38bdf8", idle: "#4f5d6e" };
const W = 168, H = 46, GX = 70, GY = 18;

function layout(agents) {
  const by = Object.fromEntries(agents.map((a) => [a.id, a]));
  const lvl = {};
  const depth = (id, seen = new Set()) => {
    if (lvl[id] !== undefined) return lvl[id];
    if (seen.has(id) || !by[id]) return 0;
    seen.add(id);
    const deps = [...(by[id].requires || []), ...(by[id].uses || [])].filter((d) => by[d]);
    lvl[id] = deps.length ? 1 + Math.max(...deps.map((d) => depth(d, seen))) : 0;
    return lvl[id];
  };
  agents.forEach((a) => depth(a.id));
  const cols = {};
  agents.forEach((a) => (cols[lvl[a.id]] ||= []).push(a.id));
  const pos = {};
  const maxRows = Math.max(...Object.values(cols).map((c) => c.length));
  Object.entries(cols).forEach(([c, ids]) => {
    const off = ((maxRows - ids.length) * (H + GY)) / 2;
    ids.forEach((id, i) => (pos[id] = { x: 20 + +c * (W + GX), y: 20 + off + i * (H + GY) }));
  });
  const ncols = Object.keys(cols).length;
  return { pos, width: 40 + ncols * W + (ncols - 1) * GX, height: 40 + maxRows * (H + GY) - GY };
}

export default async function (el, ctx) {
  el.innerHTML = `<div class="view-head"><h1>Network Graph</h1><span class="sub">data flow between the 16 agents; Risk Engine sits between strategy and execution and cannot be bypassed</span></div>
    ${panel("Agent pipeline", `<div class="graph" id="g"></div>`, { tools: `<span class="legend">
      ${Object.entries(COL).map(([k, c]) => `<span><i style="background:${c}"></i>${k}</span>`).join("")}
      <span><i style="background:#2a3c52"></i>requires</span><span><i style="background:repeating-linear-gradient(90deg,#24364a 0 3px,transparent 3px 6px)"></i>uses</span></span>` })}
    <div id="gsel"></div>`;
  let sel = null, agents = [];
  async function draw() {
    const r = await get("/api/agents");
    agents = r.agents;
    const cur = r.current?.now;
    const { pos, width, height } = layout(agents);
    const edges = [];
    for (const a of agents) for (const [kind, list] of [["req", a.requires || []], ["uses", a.uses || []]]) for (const d of list) {
      if (!pos[d]) continue;
      const s = pos[d], t = pos[a.id];
      const x1 = s.x + W, y1 = s.y + H / 2, x2 = t.x, y2 = t.y + H / 2, mx = (x1 + x2) / 2;
      const hot = sel && (sel === a.id || sel === d);
      edges.push(`<path class="edge ${kind === "uses" ? "uses" : ""} ${hot ? "hot" : ""}" d="M${x1},${y1} C${mx},${y1} ${mx},${y2} ${x2},${y2}" marker-end="url(#arr)"/>`);
    }
    const nodes = agents.map((a) => {
      const p = pos[a.id], st = cur === a.id ? "running" : a.state, c = COL[st] || COL.idle;
      return `<g class="node ${st === "running" ? "running" : ""}" data-id="${a.id}" transform="translate(${p.x},${p.y})">
        <rect width="${W}" height="${H}" fill="#0f1823" stroke="${sel === a.id ? "#3fa7ff" : c}"/>
        <rect width="4" height="${H}" fill="${c}" stroke="none"/>
        <text x="12" y="19">${esc(a.name)}</text>
        <text class="st" x="12" y="35" fill="${c}">${esc(st)} · ${esc(fmt.ago(a.last_run_at))}</text></g>`;
    }).join("");
    $("#g", el).innerHTML = `<svg viewBox="0 0 ${width} ${height}" style="min-height:${Math.min(height, 760)}px">
      <defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto"><path d="M0,0 L10,5 L0,10 z" fill="#3b5370"/></marker></defs>
      ${edges.join("")}${nodes}</svg>`;
    el.querySelectorAll(".node").forEach((n) => (n.onclick = () => { sel = n.dataset.id; draw(); }));
    const a = agents.find((x) => x.id === sel);
    $("#gsel", el).innerHTML = a ? panel(`${esc(a.name)} ${pill(a.state, stateCls(a.state))}`,
      `<p>${esc(a.description)}</p><div class="mute">requires: ${(a.requires || []).join(", ") || "–"}<br>uses: ${(a.uses || []).join(", ") || "–"}<br>
       feeds: ${agents.filter((x) => [...(x.requires || []), ...(x.uses || [])].includes(a.id)).map((x) => x.id).join(", ") || "–"}</div>
       <div class="mute">last reason: ${esc(a.last_reason || "–")}</div>`, { tools: `<a href="#/agents/${a.id}">open agent →</a>` }) : "";
  }
  await draw();
  ctx.every(4000, draw);
}
