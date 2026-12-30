// Python with the whole program. Runs beside the page, so that a long calculation never freezes the screen.
import { loadPyodide } from './python/pyodide.mjs';

const waiting = new Map();
const loaded = {};
let count = 0, py, host, list, saving = null, next = null, keeps = false;

const post = (m, move = []) => self.postMessage(m, move);
const bytes = (v) => (v instanceof Uint8Array ? v : new Uint8Array(v));

// ---------- files of the page ----------
let total = 0, done = 0;
async function get(name, quiet) {
  const r = await fetch(new URL(`./lib/${name}`, import.meta.url));
  if (!r.ok) throw new Error(`Файл ${name} не загружен (${r.status})`);
  if (!r.body) { const all = bytes(await r.arrayBuffer()); if (!quiet) { done += all.length; post({ t: 'progress', done, total }); } return all; }
  const parts = [], reader = r.body.getReader(); let n = 0;
  for (;;) {
    const { done: end, value } = await reader.read();
    if (end) break;
    parts.push(value); n += value.length;
    if (!quiet) { done += value.length; post({ t: 'progress', done, total }); }
  }
  const all = new Uint8Array(n); let at = 0;
  for (const p of parts) { all.set(p, at); at += p.length; }
  return all;
}
const text = new TextDecoder();
const unpack = async (name, quiet) => JSON.parse(text.decode(await get(name, quiet)));

/** Python reads its standard library from an uncompressed zip: it is put together here from the sources. */
function zip(files) {
  const enc = new TextEncoder(), table = new Uint32Array(256), out = [], index = []; let at = 0;
  for (let i = 0; i < 256; i += 1) { let c = i; for (let k = 0; k < 8; k += 1) c = c & 1 ? 0xEDB88320 ^ (c >>> 1) : c >>> 1; table[i] = c; }
  const crc = (b) => { let c = 0xFFFFFFFF; for (let i = 0; i < b.length; i += 1) c = table[(c ^ b[i]) & 255] ^ (c >>> 8); return (c ^ 0xFFFFFFFF) >>> 0; };
  for (const f of files) {
    const name = enc.encode(f.path), body = enc.encode(f.text), sum = crc(body);
    const head = new DataView(new ArrayBuffer(30)), dir = new DataView(new ArrayBuffer(46));
    head.setUint32(0, 0x04034b50, true); head.setUint16(4, 20, true); head.setUint16(6, 0x800, true); head.setUint16(12, 0x5821, true); head.setUint32(14, sum, true); head.setUint32(18, body.length, true); head.setUint32(22, body.length, true); head.setUint16(26, name.length, true);
    dir.setUint32(0, 0x02014b50, true); dir.setUint16(4, 20, true); dir.setUint16(6, 20, true); dir.setUint16(8, 0x800, true); dir.setUint16(14, 0x5821, true); dir.setUint32(16, sum, true); dir.setUint32(20, body.length, true); dir.setUint32(24, body.length, true); dir.setUint16(28, name.length, true); dir.setUint32(42, at, true);
    out.push(head.buffer, name, body); index.push(dir.buffer, name); at += 30 + name.length + body.length;
  }
  const size = index.reduce((n, x) => n + x.byteLength, 0), end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true); end.setUint16(8, files.length, true); end.setUint16(10, files.length, true); end.setUint32(12, size, true); end.setUint32(16, at, true);
  return new Blob([...out, ...index, end.buffer]);
}

const made = new Set();
function put(path, data) {
  const dir = path.slice(0, path.lastIndexOf('/'));
  if (!made.has(dir)) { py.FS.mkdirTree(dir); made.add(dir); }
  py.FS.writeFile(path, data);
  py.FS.utime(path, 1e12, 1e12); // one date for all: Python then trusts its saved compiled copies
}
/** Pure Python comes as JSON lines of sources, compiled parts as .wasm, fonts as fonts. */
function need(group) {
  loaded[group] ||= (async () => {
    const g = list.groups[group], quiet = group !== 'core';
    const all = await Promise.all(g.map((f) => (f.name.endsWith('.json') ? unpack(f.name, quiet) : get(f.name, quiet))));
    g.forEach((f, i) => { if (f.name.endsWith('.json')) all[i].forEach((x) => put(x.path, x.text)); else put(f.to, all[i]); });
    py.runPython('import importlib; importlib.invalidate_caches()');
  })();
  return loaded[group];
}

// ---------- data kept in this browser ----------
const sync = (point, read) => new Promise((ok, no) => { const { mount } = py.FS.lookupPath(point).node; mount.type.syncfs(mount, read, (e) => (e ? no(e) : ok())); });
async function write() {
  try { host?.settle(); } catch (e) { console.warn(e); }
  try { await sync('/data', false); post({ t: 'saved' }); } catch (e) { post({ t: 'notsaved', message: String(e?.message || e?.name || e) }); }
}
/** One copy at a time; everything asked for meanwhile is covered by the next one. */
function save() {
  if (!keeps) return Promise.resolve();
  if (!saving) { saving = write().finally(() => { saving = null; }); return saving; }
  next ||= saving.then(() => { next = null; return save(); });
  return next;
}
async function keep(point) {
  py.FS.mkdirTree(point);
  py.FS.mount(py.FS.filesystems.IDBFS, {}, point);
  await sync(point, true);
}

// ---------- between Python and the page ----------
const bridge = {
  ask: (kind, data) => new Promise((ok) => { const id = count += 1; waiting.set(id, ok); post({ t: 'ask', id, kind, data }); }),
  tell: (kind, data) => { if (kind === 'save') save(); else post({ t: kind, ...data }); },
  need,
};

async function start({ store }) {
  post({ t: 'stage', text: 'Загружаю программу' });
  list = await (await fetch(new URL('./files.json', import.meta.url))).json();
  total = list.first;
  const core = Promise.all(list.groups.core.map((f) => (f.name.endsWith('.json') ? unpack(f.name) : get(f.name))));
  core.catch(() => {});
  const lib = URL.createObjectURL(zip(await unpack('stdlib.json')));
  py = await loadPyodide({ indexURL: new URL('./python/', import.meta.url).href, stdLibURL: lib, stdout: () => {}, stderr: (s) => console.warn(s) });
  URL.revokeObjectURL(lib);
  if (store) {
    try { await keep('/data'); keeps = true; } catch (e) { console.warn('storage', e); }
    try { await keep('/cache'); } catch { /* only slower next time */ }
  }
  py.FS.mkdirTree('/data');
  const all = await core;
  post({ t: 'stage', text: 'Запускаю программу' });
  list.groups.core.forEach((f, i) => { if (f.name.endsWith('.json')) all[i].forEach((x) => put(x.path, x.text)); else put(f.to, all[i]); });
  loaded.core = Promise.resolve();
  // compiled copies are kept for the next visit; a new version of the page starts its own set
  py.runPython(`
import sys, os, shutil
for d in (os.listdir("/cache") if os.path.isdir("/cache") else []):
    if d != "${list.build}": shutil.rmtree("/cache/" + d, ignore_errors=True)
sys.pycache_prefix = "/cache/${list.build}"
sys.path[:0] = ["/app", "/site"]
`);
  py.globals.set('_bridge', bridge);
  host = await py.runPythonAsync('from audit_web.host import Host\nh = Host(_bridge)\nawait h.start()\nh');
  post({ t: 'ready', keeps });
  await save();
  // the rest arrives while the person looks around
  need('pdf').then(() => need('report')).then(() => { try { sync('/cache', false).catch(() => {}); } catch { /* no storage */ } }).catch((e) => console.warn(e));
}

async function http({ id, method, url, kind, body }) {
  const r = await host.request(method, url, kind || '', body ? bytes(body) : new Uint8Array(0));
  const [status, type, name, view] = r.toJs({ create_proxies: false }); r.destroy();
  const out = view.slice ? view.slice() : bytes(view);
  // "done" is said only when the change is kept: it then survives a page closed right after it
  if (method !== 'GET') await Promise.race([save(), new Promise((ok) => { setTimeout(ok, 4000); })]);
  post({ t: 'http', id, status, type, name, body: out }, [out.buffer]);
}

self.onmessage = async ({ data: m }) => {
  try {
    if (m.t === 'start') await start(m);
    else if (m.t === 'http') await http(m).catch((e) => post({ t: 'http', id: m.id, status: 500, type: 'application/json', name: '', body: new TextEncoder().encode(JSON.stringify({ detail: `Внутренняя ошибка: ${String(e.message || e).trim().split('\n').pop()}` })) }));
    else if (m.t === 'answer') { waiting.get(m.id)?.(m.value); waiting.delete(m.id); } else if (m.t === 'claude') host.claude.connected(m.ready, m.images, m.tools);
    else if (m.t === 'tool') {
      try { post({ t: 'toolanswer', id: m.id, text: await host.tool(m.ask, m.name, JSON.stringify(m.input || {})) }); } catch (e) { post({ t: 'toolanswer', id: m.id, error: String(e.message || e).trim().split('\n').pop().replace(/^\w+Error: /, '') }); }
    } else if (m.t === 'save') { await save(); post({ t: 'flushed', id: m.id }); }
  } catch (e) { post({ t: 'failed', message: String(e?.message || e) }); }
};
