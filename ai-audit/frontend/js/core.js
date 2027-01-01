// DOM, API, formats, dialogs. Text from documents only ever goes through textContent.
/** Set by web/page.js when the program runs inside a web page: requests, events, pictures and files go through it. */
export const WEB = globalThis.AUDIT_WEB || null;
export const state = { user: null, dict: null, businesses: [], biz: null, claude: null, visit: 0, lan: false };

const SVG = 'http://www.w3.org/2000/svg';
function build(el, props, kids) {
  for (const [k, v] of Object.entries(props || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') el.setAttribute('class', v);
    else if (k === 'style') Object.entries(v).forEach(([p, x]) => (p.startsWith('--') ? el.style.setProperty(p, x) : (el.style[p] = x)));
    else if (k === 'data') Object.assign(el.dataset, v);
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k in el && !(el instanceof SVGElement) && !['list', 'form', 'type', 'role'].includes(k) && !k.includes('-')) el[k] = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  add(el, kids);
  return el;
}
export function add(el, kids) {
  for (const c of [kids].flat(9)) if (c !== null && c !== undefined && c !== false && c !== '') el.append(c instanceof Node ? c : String(c));
  return el;
}
export const h = (tag, props, ...kids) => build(document.createElement(tag), props, kids);
export const s = (tag, props, ...kids) => build(document.createElementNS(SVG, tag), props, kids);
export const fill = (el, ...kids) => { el.replaceChildren(); return add(el, kids); };
export const $ = (q, el = document) => el.querySelector(q);

const ICONS = {
  command: 'M12 3v3M12 18v3M3 12h3M18 12h3M6 6l2 2M16 16l2 2M18 6l-2 2M8 16l-2 2M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6', docs: 'M6 3h8l4 4v14H6zM14 3v4h4M9 12h6M9 16h6', paper: 'M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3zM9 4v16M12 9h4M12 13h4',
  chart: 'M4 20h16M7 16v-5M12 16V6M17 16v-8', search: 'M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14M16 16l5 5', profit: 'M4 16l5-5 4 3 7-8M15 6h5v5', report: 'M5 3h14v18H5zM8 8h8M8 12h8M8 16h5', plug: 'M9 3v5M15 3v5M6 8h12v3a6 6 0 0 1-12 0zM12 17v4',
  gear: 'M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6M12 3v3M12 18v3M4.2 7.5l2.6 1.5M17.2 15l2.6 1.5M4.2 16.5L6.8 15M17.2 9l2.6-1.5', upload: 'M12 16V4M7 9l5-5 5 5M4 20h16', play: 'M7 4l12 8-12 8z', pause: 'M8 5v14M16 5v14', stop: 'M6 6h12v12H6z',
  repeat: 'M4 12a8 8 0 0 1 14-5l2 2M20 4v5h-5M20 12a8 8 0 0 1-14 5l-2-2M4 20v-5h5', down: 'M12 4v11M7 11l5 5 5-5M4 20h16', close: 'M6 6l12 12M18 6L6 18', ok: 'M5 12l5 5L20 7', warn: 'M12 4l9 16H3zM12 10v4M12 17v.5', more: 'M5 12h.1M12 12h.1M19 12h.1',
  phone: 'M7 3h10v18H7zM11 18h2', sound: 'M4 9h4l5-4v14l-5-4H4zM16.5 9a4.5 4.5 0 0 1 0 6M19 6.5a8 8 0 0 1 0 11', silent: 'M4 9h4l5-4v14l-5-4H4zM17 9.5l5 5M22 9.5l-5 5', camera: 'M4 8h4l2-3h4l2 3h4v11H4zM12 10a3.5 3.5 0 1 0 0 7 3.5 3.5 0 0 0 0-7', rotate: 'M20 12a8 8 0 1 1-3-6.2M20 3v5h-5', back: 'M15 5l-7 7 7 7', edit: 'M4 20l4-1L19 8l-3-3L5 16zM14 7l3 3', lock: 'M6 11h12v9H6zM9 11V8a3 3 0 0 1 6 0v3', clock: 'M12 4a8 8 0 1 0 0 16 8 8 0 0 0 0-16M12 8v4l3 2', user: 'M12 4a4 4 0 1 0 0 8 4 4 0 0 0 0-8M5 20a7 7 0 0 1 14 0',
};
export const icon = (name, cls = '') => s('svg', { viewBox: '0 0 24 24', class: `ico ${cls}`, 'aria-hidden': 'true' }, s('path', { d: ICONS[name] || ICONS.more }));

// ---------- API ----------
export class ApiError extends Error { constructor(status, text) { super(text); this.status = status; } }
export async function api(path, { method = 'GET', body, form } = {}) {
  let r;
  try {
    r = await (WEB?.fetch || fetch)(`/api${path}`, { method, headers: { ...(method !== 'GET' && { 'X-Audit': '1' }), ...(body !== undefined && { 'Content-Type': 'application/json' }) }, body: form || (body !== undefined ? JSON.stringify(body) : undefined) });
  } catch { throw new ApiError(0, 'Нет связи с сервером. Проверьте, что программа запущена'); }
  const data = await r.json().catch(() => null);
  if (r.ok) return data;
  if (r.status === 401 && state.user) { location.reload(); }
  const d = data?.detail;
  throw new ApiError(r.status, Array.isArray(d) ? d.map((x) => `${(x.loc || []).slice(1).join('.')}: ${x.msg}`).join('; ') : d || `Ошибка ${r.status}`);
}
export const post = (p, body = {}) => api(p, { method: 'POST', body });

// ---------- live events ----------
const listeners = new Set();
let source, last = 0, rest = 0;
/** A hidden tab gives its connection back (browsers allow six per site) and later asks for what it missed. */
export function live(onState) {
  const open = () => {
    source = new (WEB?.Events || EventSource)(`/api/stream${last ? `?after=${last}` : ''}`);
    source.onopen = () => onState(true);
    source.onerror = () => onState(false);
    source.onmessage = (m) => { const e = JSON.parse(m.data); if (e.id) last = e.id; listeners.forEach((f) => f(e)); };
  };
  document.addEventListener('visibilitychange', () => {
    clearTimeout(rest);
    if (document.hidden) rest = setTimeout(() => { source.close(); source = null; }, 15000);
    else if (!source) open();
  });
  open();
}
export function onEvent(fn, signal) { listeners.add(fn); signal?.addEventListener('abort', () => listeners.delete(fn)); }
/** Runs `fn` at most once per `ms`, always once more after the last call. A lost connection is shown by the dot; what was missed comes after it returns. */
export function throttle(fn, ms) {
  let t = 0, busy = false, again = false;
  const run = async () => { busy = true; again = false; try { await fn(); } catch (e) { if (e.status !== 0) throw e; } finally { busy = false; if (again) t = setTimeout(run, ms); } };
  return () => { if (busy) { again = true; return; } clearTimeout(t); t = setTimeout(run, ms); };
}

// ---------- formats ----------
const nf = (d) => new Intl.NumberFormat('ru-RU', { maximumFractionDigits: d });
export const num = (v, d = 2) => (v === null || v === undefined || v === '' ? '—' : nf(d).format(v));
export const money = (v, d = 0) => (v === null || v === undefined ? 'нет данных' : `${nf(Math.abs(v) < 100 ? 2 : d).format(v)} ${state.biz?.currency || ''}`.trim());
export function compact(v) {
  const a = Math.abs(v);
  return a >= 1e9 ? `${nf(1).format(v / 1e9)} млрд` : a >= 1e6 ? `${nf(1).format(v / 1e6)} млн` : a >= 1e4 ? `${nf(0).format(v / 1e3)} тыс.` : nf(0).format(v);
}
export const day = (v) => (v ? `${v.slice(8, 10)}.${v.slice(5, 7)}.${v.slice(0, 4)}` : '—');
export const when = (v) => (v ? new Date(v).toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }) : '—');
export const clock = (v) => new Date(v).toLocaleTimeString('ru-RU');
export const period = (a, b) => (a || b ? (a === b ? day(a) : `${day(a)} — ${day(b)}`) : '—');
export const size = (b) => (b > 1048576 ? `${nf(1).format(b / 1048576)} МБ` : `${nf(0).format(Math.max(1, b / 1024))} КБ`);
export function dur(ms) {
  if (ms === null || ms === undefined) return '—';
  if (ms < 1000) return '< 1 с';
  const t = Math.round(ms / 1000);
  return t < 60 ? `${t} с` : t < 3600 ? `${Math.floor(t / 60)} мин ${t % 60} с` : `${Math.floor(t / 3600)} ч ${Math.floor(t / 60) % 60} мин`;
}
export function plural(n, one, few, many) {
  const a = Math.abs(n) % 100, b = a % 10;
  return `${nf(0).format(n)} ${a > 10 && a < 20 ? many : b === 1 ? one : b > 1 && b < 5 ? few : many}`;
}
export const STATUS = { // text, tone
  pending: ['Ожидание', 'mute'], queued: ['В очереди', 'mute'], running: ['Выполняется', 'run'], done: ['Завершено', 'good'], review: ['Требуется проверка', 'warn'], error: ['Ошибка', 'bad'], paused: ['Приостановлено', 'mute'], stopped: ['Остановлено', 'mute'],
  uploaded: ['Загружен', 'mute'], processing: ['Обрабатывается', 'run'], waiting_ai: ['Ждёт Claude', 'warn'], rejected: ['Исключён', 'mute'], new: ['Не проверено', 'mute'], ok: ['Работает', 'good'], sync: ['Загрузка', 'run'],
  recognized: ['Распознано', 'mute'], confirmed: ['Подтверждено', 'good'],
};
export const GLYPH = { good: 'ok', warn: 'warn', bad: 'close', run: 'repeat', mute: 'clock' };
export const badge = (text, tone = 'mute') => h('span', { class: `badge ${tone}` }, icon(GLYPH[tone] || 'clock'), text);
export const status = (st) => badge(...(STATUS[st] || [st, 'mute']));

// ---------- motion ----------
const still = matchMedia('(prefers-reduced-motion: reduce)');
let choice = null; // the person's own choice comes before the setting of the device
try { choice = localStorage.getItem('motion'); } catch { /* a page without storage */ }
export const motion = {
  get on() { return choice ? choice === 'on' : !still.matches; },
  set on(yes) { choice = yes ? 'on' : 'off'; try { localStorage.setItem('motion', choice); } catch { /* until the page is closed */ } calm(); },
};
const calm = () => document.documentElement.classList.toggle('calm', !motion.on);
still.addEventListener('change', calm); calm();
/** Numbers that run from the value seen before to the new one and stop on the exact one. A redraw does not stop them. One memory per screen. */
export function numbers() {
  const all = new Map();
  return (key, value, format = money, props) => {
    const el = h('b', props, format(value)), now = performance.now(), was = all.get(key), at = (q, t) => q.from + (q.to - q.from) * (1 - (1 - Math.min(1, Math.max(0, t - q.t0) / 900)) ** 3);
    const x = was && was.to === value ? was : { from: was && typeof was.to === 'number' ? at(was, now) : 0, to: value, t0: now, news: Boolean(was) };
    all.set(key, x);
    if (typeof value !== 'number' || !motion.on || document.hidden || now - x.t0 > 1400) return el;
    if (x.news) { el.classList.add('news'); el.style.setProperty('--late', `${Math.round(x.t0 - now)}ms`); }
    const whole = Math.abs(value) >= 100 || Number.isInteger(value);
    const step = (t) => {
      if (!motion.on || t - x.t0 >= 900) { el.textContent = format(value); return; }
      const v = at(x, t);
      el.textContent = format(whole ? Math.round(v) : v);
      if (el.isConnected || t - now < 900) requestAnimationFrame(step);
    };
    if (now - x.t0 < 900 && x.from !== value) step(now);
    return el;
  };
}
/** Remembers the rows of a list and says which are new or have changed: a class and how long ago, for css. Nothing on the first look. */
export function changes(sign, key = (x) => x.id) {
  let was = null;
  const born = new Map();
  return {
    look(rows) {
      const t = performance.now();
      if (was) for (const x of rows) { const k = key(x); if (!was.has(k)) born.set(k, ['fresh', t]); else if (was.get(k) !== sign(x)) born.set(k, ['news', t]); }
      was = new Map(rows.map((x) => [key(x), sign(x)]));
    },
    of(x) { const [cls, t] = born.get(key(x)) || [], ms = performance.now() - t; return cls && ms < 1800 ? { class: cls, style: { '--late': `-${Math.round(ms)}ms` } } : { class: '', style: {} }; },
  };
}

// ---------- pictures of the program (3D, see img/README.md) ----------
/** A robot of an agent. What it does comes from the class of its parent or its own: run, good, warn, bad or nothing. */
export const bot = (id, state_ = '') => h('i', { class: `bot ${id} ${state_}`, 'aria-hidden': 'true' });

// ---------- widgets ----------
export function toast(text, tone = 'info') {
  const t = h('div', { class: `toast ${tone}` }, text);
  $('#toasts').append(t);
  setTimeout(() => t.remove(), tone === 'bad' ? 9000 : 5000);
}
/** A button that shows its work and reports its error. */
export function button(label, fn, { kind = '', ico, title, disabled } = {}) {
  const b = h('button', { type: 'button', class: `btn ${kind}`, title, disabled }, ico && icon(ico), label && h('span', null, label));
  if (!label) b.setAttribute('aria-label', title || '');
  b.addEventListener('click', async (e) => {
    if (b.disabled) return;
    b.disabled = true; b.classList.add('busy');
    try { await fn(e); } catch (x) { toast(x.message, 'bad'); if (!(x instanceof ApiError)) console.error(x); } finally { b.disabled = false; b.classList.remove('busy'); }
  });
  return b;
}
export function dialog(title, body, { wide = false, drawer = false, actions = [], onclose } = {}) {
  const d = h('dialog', { class: `${drawer ? 'drawer' : 'modal'} ${wide ? 'wide' : ''}`, 'aria-label': title });
  const close = () => d.close();
  add(d, [h('header', null, h('h2', null, title), button('', close, { ico: 'close', kind: 'ghost', title: 'Закрыть' })), h('div', { class: 'body' }, body), actions.length ? h('footer', null, actions) : null]);
  d.addEventListener('close', () => { d.remove(); onclose?.(); });
  d.addEventListener('mousedown', (e) => { if (e.target === d) close(); });
  document.body.append(d);
  d.showModal();
  return { el: d, close };
}
let wanted = 0;
/** Loads what a window needs. Gives null when the person has gone to another section or asked for another window meanwhile: a late window must not cover something else. */
export async function forWindow(load) {
  const visit = state.visit, mine = ++wanted, data = await load;
  return visit === state.visit && mine === wanted ? data : null;
}
export function ask(title, text, yes = 'Продолжить', kind = 'primary') {
  return new Promise((res) => {
    let ok = false;
    const d = dialog(title, h('p', null, text), { onclose: () => res(ok), actions: [button('Отмена', () => d.close()), button(yes, () => { ok = true; d.close(); }, { kind })] });
  });
}
let fid = 0;
export function field(label, input, hint) {
  input.id ||= `f${++fid}`;
  return h('div', { class: 'field' }, h('label', { htmlFor: input.id }, label), input, hint && h('small', null, hint));
}
export const check = (label, props = {}) => { const i = h('input', { type: 'checkbox', ...props }); return Object.assign(h('label', { class: 'check' }, i, h('span', null, label)), { input: i }); };
export const select = (options, value, props = {}) => {
  const el = h('select', props, options.map(([v, t]) => h('option', { value: v ?? '' }, t)));
  el.value = value ?? '';
  return el;
};
export const entries = (obj, first) => [...(first ? [['', first]] : []), ...Object.entries(obj)];
export const empty = (title, text, ...actions) => h('div', { class: 'empty' }, h('h3', null, title), h('p', null, text), actions.length ? h('div', { class: 'row' }, actions) : null);
/** The same with the robot whose work it is. */
export const waits = (id, el) => { el.prepend(bot(id)); return el; };
export const panel = (title, ...kids) => h('section', { class: 'panel' }, title && h('header', { class: 'ph' }, typeof title === 'string' ? h('h2', null, title) : title), kids);
/** columns: [title, cell(row), {num, cls}]; mark(row) gives { class, style } of a row */
export function table(columns, rows, { onrow, label, cards = false, mark } = {}) {
  return h('div', { class: 'scroll', tabIndex: 0, role: 'region', 'aria-label': label || 'Таблица' }, h('table', { class: cards ? 'tcards' : '' },
    h('thead', null, h('tr', null, columns.map(([t, , o]) => h('th', { class: o?.num ? 'num' : '' }, t)))),
    h('tbody', null, rows.map((r) => {
      const { class: news = '', style = {} } = mark?.(r) || {}, tr = h('tr', { class: `${onrow ? 'link' : ''} ${news}`, style }, columns.map(([t, cell, o]) => h('td', { class: `${o?.num ? 'num' : ''} ${o?.cls || ''}`, data: { t } }, cell(r))));
      if (onrow) { tr.tabIndex = 0; tr.addEventListener('click', (e) => { if (!e.target.closest('a,button,input,select')) onrow(r); }); tr.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target === tr) onrow(r); }); }
      return tr;
    }))));
}
export const facts = (...pairs) => h('dl', { class: 'facts' }, pairs.filter((p) => p && ![null, undefined, '', false].includes(p[1])).map(([k, v]) => h('div', null, h('dt', null, k), h('dd', null, v))));
export const label = (group, key) => state.dict?.[group]?.[key] ?? key ?? '—';
export const agent = (id) => state.dict.agents.find((a) => a.id === id) || { id, name: id, title: id, duty: '' };
export const canEdit = () => state.user && state.user.role !== 'viewer';
export const isAdmin = () => state.user?.role === 'admin';
export const link = (view, ...args) => `#/${state.biz?.id ?? 0}/${[view, ...args].join('/')}`;
export const go = (view, ...args) => { location.hash = link(view, ...args); };
export const download = (path) => {
  if (WEB) return WEB.download(`/api${path}`).then((done) => { if (done) toast('Файл сохранён', 'good'); });
  const a = h('a', { href: `/api${path}`, download: '' }); document.body.append(a); a.click(); a.remove();
  return null;
};
/** An image of the program by its API path. */
export function picture(path, props) {
  const img = h('img', WEB ? props : { ...props, src: `/api${path}` });
  if (WEB) WEB.image(`/api${path}`).then((url) => { img.src = url; }, () => {});
  return img;
}
export const category = (c) => (c ? state.dict.expense_categories[c] || state.dict.income_categories[c] || c : '—');
