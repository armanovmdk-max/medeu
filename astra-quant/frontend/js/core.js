// Core helpers shared by every view: API client, formatting, HTML builders.

export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
export const esc = (v) => (v === null || v === undefined ? "" : String(v))
  .replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function detailText(d) {
  if (Array.isArray(d)) return d.map((e) => `${(e.loc || []).slice(1).join(".") || "request"}: ${e.msg}`).join("; ");
  if (d && typeof d === "object") return JSON.stringify(d);
  return d;
}

export async function api(path, { method = "GET", body } = {}) {
  const r = await fetch(path, {
    method,
    headers: body !== undefined ? { "content-type": "application/json" } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) {
    const err = new Error(`${path.split("?")[0]}: ${detailText(j.detail) || "HTTP " + r.status}`);
    err.status = r.status;
    throw err;
  }
  return j;
}
export const get = (p) => api(p);
export const post = (p, body = {}) => api(p, { method: "POST", body });
export const qs = (o) => Object.entries(o).filter(([, v]) => v !== undefined && v !== null && v !== "")
  .map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join("&");

// ---------- formatting ----------
const isNum = (v) => typeof v === "number" && Number.isFinite(v);
// Formatters are also used directly as table cell renderers, which call f(value, row):
// a non-numeric second argument falls back to the default number of decimals.
const dp = (d, def) => (typeof d === "number" && d >= 0 && d <= 10 ? d : def);
export const fmt = {
  num(v, d) { d = dp(d, 2); return isNum(v) ? v.toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }) : "–"; },
  px(v) {
    if (!isNum(v)) return "–";
    const a = Math.abs(v), d = a >= 1000 ? 2 : a >= 1 ? 4 : 6;
    return v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: d });
  },
  qty(v) { return isNum(v) ? (+v.toPrecision(8)).toString() : "–"; },
  pct(v, d) { return isNum(v) ? `${v.toFixed(dp(d, 2))}%` : "–"; },
  spct(v, d) { return isNum(v) ? `${v > 0 ? "+" : ""}${v.toFixed(dp(d, 2))}%` : "–"; },
  money(v, d) { d = dp(d, 2); return isNum(v) ? `${v < 0 ? "−" : ""}$${Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d })}` : "–"; },
  smoney(v) { return isNum(v) ? `${v > 0 ? "+" : v < 0 ? "−" : ""}$${Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : "–"; },
  r(v) { return isNum(v) ? `${v > 0 ? "+" : ""}${v.toFixed(2)}R` : "–"; },
  ts(v) { return v ? String(v).slice(0, 19).replace("T", " ") : "–"; },
  time(v) { return v ? String(v).slice(11, 19) : "–"; },
  ago(v) {
    if (!v) return "never";
    const s = (Date.now() - new Date(v).getTime()) / 1000;
    if (s < 60) return `${Math.max(0, Math.round(s))}s ago`;
    if (s < 3600) return `${Math.round(s / 60)}m ago`;
    if (s < 86400) return `${(s / 3600).toFixed(1)}h ago`;
    return `${(s / 86400).toFixed(1)}d ago`;
  },
};
export const sign = (v) => (isNum(v) ? (v > 0 ? "pos" : v < 0 ? "neg" : "") : "");

// ---------- HTML builders ----------
export function panel(title, body, { tools = "", cls = "", id = "", flush = false } = {}) {
  return `<section class="panel ${cls}" ${id ? `id="${id}"` : ""}><div class="ph"><h2>${title}</h2><div class="tools">${tools}</div></div>
    <div class="pb ${flush ? "flush" : ""}">${body}</div></section>`;
}
export function kpi(k, v, s = "", cls = "") {
  return `<div class="kpi"><div class="k">${esc(k)}</div><div class="v ${cls}">${v}</div><div class="s">${s}</div></div>`;
}
/** cols: [{k, label, f?: (v,row)=>html, n?: numeric align, cls?: (v,row)=>class}] */
export function table(cols, rows, { empty = "no data", rowAttr = null, cls = "" } = {}) {
  if (!rows || !rows.length) return `<div class="empty">${esc(empty)}</div>`;
  const head = cols.map((c) => `<th class="${c.n ? "n" : ""}">${esc(c.label ?? c.k)}</th>`).join("");
  const body = rows.map((r) => `<tr ${rowAttr ? rowAttr(r) : ""}>${cols.map((c) => {
    const v = c.k ? r[c.k] : undefined;
    const html = c.f ? c.f(v, r) : esc(v ?? "");
    const k = c.cls ? c.cls(v, r) : "";
    return `<td class="${c.n ? "n" : ""} ${k}">${html}</td>`;
  }).join("")}</tr>`).join("");
  return `<table class="t ${cls}"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>`;
}
/** Mark a string as trusted HTML for kv(); everything else is escaped. */
export const raw = (html) => ({ __html: String(html) });
export function kv(obj) {
  const cell = (v) => (v && v.__html !== undefined ? v.__html : esc(typeof v === "object" && v !== null ? JSON.stringify(v) : v));
  return `<table class="t kv">${Object.entries(obj).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${cell(v)}</td></tr>`).join("")}</table>`;
}
export function bar(pct) {
  const x = Math.min(100, Math.max(0, pct || 0));
  const c = x >= 80 ? "var(--fail)" : x >= 50 ? "var(--warn)" : "var(--ok)";
  return `<div class="bar"><i style="width:${x}%;background:${c}"></i></div>`;
}
export const stateCls = (s) => ({ ok: "ok", blocked: "warn", error: "fail", running: "info", idle: "dim", up: "ok",
  down: "fail", degraded: "warn", unconfigured: "dim" }[s] || "");
export function pill(text, cls = "") { return `<span class="pill ${cls}">${esc(text)}</span>`; }
export const sigStatusCls = (s) => ({ validated: "ok", risk_approved: "ok", executed: "info", closed: "mute",
  rejected_backtest: "fail", risk_rejected: "fail", candidate: "warn" }[s] || "");

// ---------- notifications ----------
export function toast(msg, kind = "") {
  const box = document.getElementById("toasts");
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), kind === "err" ? 9000 : 4500);
}
/** Run an async action, reporting errors as toasts. Disables `btn` while busy. */
export async function act(fn, btn = null, okMsg = null) {
  if (btn) btn.disabled = true;
  try {
    const r = await fn();
    if (okMsg) toast(typeof okMsg === "function" ? okMsg(r) : okMsg, "ok");
    window.dispatchEvent(new Event("astra:refresh")); // header (equity, kill switch) follows every action
    return r;
  } catch (e) {
    toast(e.message || String(e), "err");
    return undefined;
  } finally {
    if (btn) btn.disabled = false;
  }
}
export function csv(rows, filename) {
  if (!rows.length) return toast("nothing to export");
  const cols = Object.keys(rows[0]);
  const q = (v) => `"${String(v ?? "").replace(/"/g, '""')}"`;
  const text = [cols.join(","), ...rows.map((r) => cols.map((c) => q(typeof r[c] === "object" ? JSON.stringify(r[c]) : r[c])).join(","))].join("\n");
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], { type: "text/csv" }));
  a.download = filename;
  a.click();
  URL.revokeObjectURL(a.href);
}
export const TIMEFRAMES = ["1m", "5m", "15m", "30m", "1h", "4h", "1d"];
export const PROVIDERS = ["binance", "kraken", "twelvedata", "alpaca"];
export const opts = (list, sel) => list.map((x) => `<option ${x === sel ? "selected" : ""}>${esc(x)}</option>`).join("");
