// Puts the browser's own Python where the interface expects a server. Loaded before js/app.js.
import { film } from './js/film.js';

const root = document.getElementById('app');
const waiting = new Map(), tools = new Map(), asks = new Map();
let count = 0, worker, listener = null, ready, started = false;
const el = (tag, props, ...kids) => { const x = Object.assign(document.createElement(tag), props); x.append(...kids); return x; };

// ---------- first screen ----------
const bar = el('i'), line = el('p', { className: 'mute' }, 'Готовлю'), meter = el('span', { className: 't' }, bar);
const mb = (n) => `${(n / 1048576).toFixed(0)}`;
/** The same choice as in js/core.js, which is not loaded yet. */
function moves() {
  let choice = null;
  try { choice = localStorage.getItem('motion'); } catch { /* a page without storage */ }
  return choice ? choice === 'on' : !matchMedia('(prefers-reduced-motion: reduce)').matches;
}
function splash() {
  if (line.isConnected) return;
  root.replaceChildren(el('main', { id: 'main', className: 'center gate' }, film(moves()), el('div', { className: 'auth web-start' },
    el('div', { className: 'brand big' }, el('i', { className: 'orb' }), el('div', {}, el('b', {}, 'AI Audit'), el('span', {}, 'Command Center'))),
    el('h1', {}, 'Программа запускается'), line, el('div', { className: 'meter' }, meter),
    el('p', { className: 'mute' }, 'Она работает прямо в вашем браузере. Файлы и расчёты остаются на этом устройстве.'))));
}
function stop(title, text, label, action) {
  root.replaceChildren(el('main', { id: 'main', className: 'center' }, el('div', { className: 'empty' }, el('h3', {}, title), el('p', {}, text), el('button', { type: 'button', className: 'btn primary', onclick: action }, label))));
}

// ---------- worker ----------
const send = (m, move = []) => worker.postMessage(m, move);
const call = (m, move) => new Promise((ok) => { const id = count += 1; waiting.set(id, ok); send({ ...m, id }, move); });
const on = {
  stage: (m) => { line.textContent = m.text; },
  progress: (m) => { bar.style.width = `${Math.min(100, (m.done / m.total) * 100)}%`; line.textContent = m.done < m.total ? `Загружено ${mb(m.done)} из ${mb(m.total)} МБ` : 'Запускаю программу'; },
  ready: (m) => { WEB.keeps = m.keeps; ready.ok(); connect(); },
  http: (m) => { waiting.get(m.id)?.(m); waiting.delete(m.id); },
  flushed: (m) => { waiting.get(m.id)?.(m); waiting.delete(m.id); },
  event: (m) => listener?.(m.text),
  saved: () => { WEB.saved = Date.now(); WEB.trouble = ''; },
  notsaved: (m) => { WEB.trouble = m.message; },
  failed: (m) => (started ? console.error(m.message) : ready.no(new Error(m.message))),
  ask: async (m) => { send({ t: 'answer', id: m.id, value: await answer(m.kind, m.data) }); },
  toolanswer: (m) => { const w = tools.get(m.id); tools.delete(m.id); if (m.error === undefined) w?.ok(m.text); else w?.no(new Error(m.error)); },
};
const JOBS = { picture, crops, jpeg, claude };
async function answer(kind, data) {
  if (kind === 'claude.stop') { asks.get(data.id)?.abort(); return { ok: true }; }
  try { return { ok: true, value: await JOBS[kind](data) }; } catch (e) { return { ok: false, code: e?.code || 'error', message: String(e?.message || e), reason: e?.reason || '' }; }
}
on['claude.stop'] = (m) => asks.get(m.id)?.abort();

// ---------- pictures ----------
async function open(data, type = '') {
  const url = URL.createObjectURL(new Blob([data], { type }));
  try {
    const img = new Image(); img.src = url;
    await img.decode();
    return img; // the browser has already turned it the way the camera was held
  } catch { throw Object.assign(new Error('decode'), { code: 'decode' }); } finally { setTimeout(() => URL.revokeObjectURL(url), 1000); }
}
function draw(src, w, h, sx, sy, sw, sh) {
  const c = el('canvas', { width: Math.max(1, Math.round(w)), height: Math.max(1, Math.round(h)) }), g = c.getContext('2d', { willReadFrequently: true });
  g.imageSmoothingQuality = 'high'; g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height);
  g.drawImage(src, sx, sy, sw, sh, 0, 0, c.width, c.height);
  return c;
}
const encode = (c) => new Promise((ok, no) => { c.toBlob(async (b) => (b ? ok(new Uint8Array(await b.arrayBuffer())) : no(new Error('Не удалось сохранить изображение'))), 'image/jpeg', 0.9); });
const fit = (w, h, edge) => Math.min(1, edge / Math.max(w, h));
async function picture({ data, rotation, edge }) {
  const img = await open(data), w = img.naturalWidth, h = img.naturalHeight, k = fit(w, h, edge);
  let c = draw(img, w * k, h * k, 0, 0, w, h);
  if (rotation) {
    const side = rotation % 180 !== 0, t = el('canvas', { width: side ? c.height : c.width, height: side ? c.width : c.height }), g = t.getContext('2d', { willReadFrequently: true });
    g.translate(t.width / 2, t.height / 2); g.rotate((rotation * Math.PI) / 180); g.drawImage(c, -c.width / 2, -c.height / 2);
    c = t;
  }
  return { jpeg: await encode(c), width: c.width, height: c.height, small: grey(c, 17, 16) };
}
/** 17 × 16 average brightness: every point counts, as in the installed program, so fingerprints agree. */
function grey(c, W, H) {
  const { data, width, height } = c.getContext('2d').getImageData(0, 0, c.width, c.height), out = new Uint8Array(W * H);
  for (let y = 0; y < H; y += 1) for (let x = 0; x < W; x += 1) {
    let sum = 0, n = 0;
    const y1 = Math.max(Math.floor(((y + 1) * height) / H), Math.floor((y * height) / H) + 1), x1 = Math.max(Math.floor(((x + 1) * width) / W), Math.floor((x * width) / W) + 1);
    for (let j = Math.floor((y * height) / H); j < y1 && j < height; j += 1) for (let i = Math.floor((x * width) / W); i < x1 && i < width; i += 1) { const p = (j * width + i) * 4; sum += data[p] * 0.299 + data[p + 1] * 0.587 + data[p + 2] * 0.114; n += 1; }
    out[y * W + x] = Math.round(sum / Math.max(1, n));
  }
  return out;
}
/** The whole page and two enlarged overlapping halves: small handwriting stays readable. */
async function crops({ data }) {
  const img = await open(data, 'image/jpeg'), w = img.naturalWidth, h = img.naturalHeight, cut = (x, y, cw, ch, edge) => { const k = fit(cw, ch, edge); return encode(draw(img, cw * k, ch * k, x, y, cw, ch)); };
  const out = [await cut(0, 0, w, h, 1568)];
  if (Math.max(w, h) > 1200) {
    if (h >= w) out.push(await cut(0, 0, w, Math.floor(h * 0.58), 1920), await cut(0, Math.floor(h * 0.42), w, h - Math.floor(h * 0.42), 1920));
    else out.push(await cut(0, 0, Math.floor(w * 0.58), h, 1920), await cut(Math.floor(w * 0.42), 0, w - Math.floor(w * 0.42), h, 1920));
  }
  return out;
}
function jpeg({ rgba, width, height }) {
  const c = el('canvas', { width, height });
  c.getContext('2d').putImageData(new ImageData(new Uint8ClampedArray(rgba.buffer, rgba.byteOffset, width * height * 4), width, height), 0, 0);
  return encode(c);
}

// ---------- Claude on the viewer's own account ----------
let sample = null, tts;
/** The voice of Claude, or null where claude.ai does not offer it. The interface asks only after a press. */
const speech = () => { tts ||= Promise.resolve(window.claude?.use('tts')).then((t) => t || null, () => null); return tts; };
async function connect() {
  speech();
  try { sample = (await window.claude?.use('sample')) || null; } catch { sample = null; }
  const can = sample ? await sample.limits().catch(() => null) : null;
  WEB.images = can?.images || null;
  send({ t: 'claude', ready: Boolean(sample), images: Boolean(can?.images), tools: Boolean(can?.tools) });
}
async function claude({ id, prompt, images, tools: kit, tier, effort }) {
  if (!sample) throw Object.assign(new Error('Claude недоступен'), { code: 'none' });
  const ctl = new AbortController(); asks.set(id, ctl);
  try {
    const r = await sample(prompt, {
      signal: ctl.signal, modelTier: tier, effort, cache: false,
      ...(images.length && { images: images.slice(0, WEB.images?.maxCount || 1).map((x) => new Blob([x], { type: 'image/jpeg' })) }),
      ...(kit.length && { tools: kit.map((t) => ({ name: t.name, description: t.description, inputSchema: JSON.parse(t.schema), execute: (input) => new Promise((ok, no) => { const n = count += 1; tools.set(n, { ok, no }); send({ t: 'tool', id: n, ask: id, name: t.name, input: JSON.parse(JSON.stringify(input || {})) }); }) })) }),
    });
    return { text: r.text, truncated: r.truncated };
  } finally { asks.delete(id); }
}

// ---------- what the interface calls ----------
async function request(url, { method = 'GET', headers = {}, body } = {}) {
  let kind = headers['Content-Type'] || '', data = null;
  if (body instanceof FormData || body instanceof Blob) { const r = new Response(body); kind = r.headers.get('Content-Type') || kind; data = await r.arrayBuffer(); } else if (body !== undefined && body !== null) data = new TextEncoder().encode(body).buffer;
  const m = await call({ t: 'http', method, url, kind, body: data }, data ? [data] : []);
  return new Response([204, 304].includes(m.status) ? null : m.body, { status: m.status, headers: { 'Content-Type': m.type || 'application/octet-stream', ...(m.name && { 'X-Name': encodeURIComponent(m.name) }) } });
}
const NOSAVE = { declined: 'Сохранение отменено', rate_limited: 'Сначала ответьте на прошлый вопрос о сохранении', too_large: 'Файл слишком большой', rejected_extension: 'Файлы этого вида страница сохранить не может', extension_not_enabled: 'Файлы этого вида страница сохранить не может', host_unavailable: 'Это приложение не сохраняет файлы. Откройте страницу в браузере' };
async function download(url) {
  const r = await request(url);
  if (!r.ok) throw new Error((await r.json().catch(() => null))?.detail || `Ошибка ${r.status}`);
  const files = await window.claude?.use('downloads').catch(() => null);
  if (!files) throw new Error('Сохранение файлов доступно, когда страница открыта на claude.ai из вашего аккаунта');
  try { await files.save({ filename: decodeURIComponent(r.headers.get('X-Name') || 'file.json'), data: await r.blob() }); } catch (e) { if (e?.code === 'declined') return false; throw new Error(NOSAVE[e?.code] || 'Файл не сохранён. Попробуйте ещё раз'); }
  return true;
}
const pictures = new Map();
async function image(url) {
  if (!pictures.has(url)) {
    const job = request(url).then(async (r) => { if (!r.ok) throw new Error('Изображения нет'); return URL.createObjectURL(await r.blob()); });
    pictures.set(url, job); job.catch(() => pictures.delete(url));
    if (pictures.size > 60) { const [old, was] = pictures.entries().next().value; pictures.delete(old); was.then((u) => URL.revokeObjectURL(u), () => {}); }
  }
  return pictures.get(url);
}
class Live {
  constructor() { listener = (text) => this.onmessage?.({ data: text }); setTimeout(() => this.onopen?.(), 0); }

  close() { listener = null; }
}
const WEB = globalThis.AUDIT_WEB = { fetch: request, Events: Live, download, image, tts: speech, keeps: false, saved: 0, trouble: '', images: null, flush: () => call({ t: 'save' }) };

// ---------- start ----------
async function run() {
  splash();
  if (typeof WebAssembly !== 'object' || typeof Worker !== 'function') { stop('Браузер слишком старый', 'Обновите браузер: подойдут новые Chrome, Edge, Safari или Firefox.', 'Повторить', () => location.reload()); return; }
  const wait = new Promise((ok, no) => { ready = { ok, no }; });
  worker = new Worker(new URL('./worker.js', import.meta.url), { type: 'module' });
  worker.onmessage = ({ data }) => on[data.t]?.(data);
  worker.onerror = (e) => { if (!started) ready.no(new Error(e.message || 'Рабочий поток не запустился')); };
  let store = false;
  try { store = Boolean(globalThis.indexedDB); } catch { store = false; }
  send({ t: 'start', store });
  try { await wait; } catch (e) { worker.terminate(); console.error(e); stop('Программа не запустилась', `${e.message}. Проверьте интернет и повторите. На телефоне закройте лишние вкладки: программе нужна память.`, 'Повторить', run); return; }
  started = true;
  navigator.storage?.persist?.().catch(() => {});
  addEventListener('pagehide', () => send({ t: 'save', id: 0 }));
  await import('./js/app.js');
}
/** Two open copies would overwrite each other's data: the second one waits. */
function single() {
  if (!navigator.locks) { run(); return; }
  navigator.locks.request('ai-audit', { ifAvailable: true }, (lock) => {
    if (!lock) { stop('Программа уже открыта', 'Она работает в другой вкладке этого браузера. Закройте её или продолжите там.', 'Повторить', single); return null; }
    run();
    return new Promise(() => {});
  }).catch(run);
}
splash();
single();
