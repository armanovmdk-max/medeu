{
'use strict';
const C = window.Core;
const SCHEMA = 1;
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const uid = (p) => p + Date.now().toString(36) + Math.random().toString(36).slice(2, 8);
const clone = (o) => JSON.parse(JSON.stringify(o));
const isNum = (v) => typeof v === 'number' && isFinite(v);
const todayStr = () => { const d = new Date(); return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0'); };

/* ================= state ================= */
const S = {
  pages: [], settings: clone(C.DEFAULT_SETTINGS), mode: 'init', fresh: false,
  ui: { view: 'overview', year: '', incl: false, level: 'month', investBase: 'all',
    jq: '', jYear: '', jKind: '', jCat: '', jStatus: '', jSort: { k: 'date', d: 1 }, jPage: 0, jHist: false,
    archFilter: '', openPage: null, hlEntry: null },
  files: new Map(), urls: new Map(), busy: new Set(), chat: []
};
try { const u = JSON.parse(localStorage.getItem('banya-ui') || '{}'); for (const k of ['year', 'incl', 'level', 'investBase']) if (k in u) S.ui[k] = u[k]; } catch (e) { /* storage unavailable */ }
const saveUi = () => { try { localStorage.setItem('banya-ui', JSON.stringify({ year: S.ui.year, incl: S.ui.incl, level: S.ui.level, investBase: S.ui.investBase })); } catch (e) { /* ignore */ } };

const allEntries = () => S.pages.flatMap((p) => (p.entries || []).map((e) => Object.assign({}, e, { pageId: p.id })));

/* ================= formatting ================= */
const nf0 = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 1 });
const cur = () => S.settings.currency || '₸';
const money = (v) => (isNum(v) ? nf0.format(Math.round(v)) + ' ' + cur() : '—');
const moneyC = (v) => {
  if (!isNum(v)) return '—';
  const a = Math.abs(v);
  if (a >= 1e9) return nf1.format(v / 1e9) + ' млрд ' + cur();
  if (a >= 1e6) return nf1.format(v / 1e6) + ' млн ' + cur();
  if (a >= 1e4) return nf0.format(v / 1e3) + ' тыс ' + cur();
  return money(v);
};
const pctf = (v, d = 1) => (isNum(v) ? (d ? nf1 : nf0).format(v) + '%' : '—');
const intf = (v) => (isNum(v) ? nf0.format(v) : '—');
const dateRu = (s) => (s && C.validDate(s) ? s.slice(8, 10) + '.' + s.slice(5, 7) + '.' + s.slice(0, 4) : '—');
const periodTxt = (p) => (p ? dateRu(p.from) + ' – ' + dateRu(p.to) : 'нет данных');
const chg = (v, unit = '%') => (isNum(v) ? `<span class="chg ${v >= 0 ? 'up' : 'down'}">${v >= 0 ? '▲ +' : '▼ '}${nf1.format(v)}${unit}</span>` : '<span class="chg dim">—</span>');
const tsRu = (t) => { const d = new Date(t); return d.toLocaleDateString('ru-RU') + ' ' + d.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' }); };
const years = (n) => (isNum(n) ? nf1.format(n / 12) + ' г. (' + nf0.format(n) + ' мес.)' : '—');
const catName = (k, c) => (k === 'income' ? C.INCOME_CATS[c] : k === 'expense' ? C.EXPENSE_CATS[c] : '') || (k === 'income' || k === 'expense' ? 'Не классифицировано' : '');

/* ================= storage ================= */
const Local = {
  db: null,
  open() {
    return new Promise((res, rej) => {
      const r = indexedDB.open('banya-audit', 1);
      r.onupgradeneeded = () => { const d = r.result; for (const s of ['pages', 'meta', 'blobs']) if (!d.objectStoreNames.contains(s)) d.createObjectStore(s); };
      r.onsuccess = () => { this.db = r.result; res(); };
      r.onerror = () => rej(r.error);
    });
  },
  tx(store, mode, fn) {
    return new Promise((res, rej) => { const t = this.db.transaction(store, mode); const st = t.objectStore(store); const out = fn(st); t.oncomplete = () => res(out && out.result); t.onerror = () => rej(t.error); });
  },
  get(store, key) { return this.tx(store, 'readonly', (s) => s.get(key)); },
  put(store, key, val) { return this.tx(store, 'readwrite', (s) => s.put(val, key)); },
  del(store, key) { return this.tx(store, 'readwrite', (s) => s.delete(key)); },
  all(store) { return this.tx(store, 'readonly', (s) => s.getAll()); }
};

const Store = {
  db: null, assets: null, downloads: null, sample: null, queue: new Map(),
  async start() {
    const hasClaude = !!(window.claude && typeof window.claude.use === 'function');
    if (hasClaude) {
      window.claude.use('sample').then((s) => { this.sample = s; renderAll(); }).catch(() => {});
      window.claude.use('downloads').then((d) => { this.downloads = d; }).catch(() => {});
      window.claude.use('assets').then((a) => { this.assets = a; renderAll(); }).catch(() => {});
      const db = await Promise.race([window.claude.use('db').catch(() => null), new Promise((r) => setTimeout(() => r('timeout'), 20000))]);
      if (db && db !== 'timeout') { this.db = db; S.mode = 'cloud'; this.subscribe(); setStore(); return; }
    }
    try { await Local.open(); S.mode = 'local'; } catch (e) { S.mode = 'memory'; }
    if (S.mode === 'local') {
      S.pages = ((await Local.all('pages')) || []).map(migrate);
      const st = await Local.get('meta', 'settings');
      if (st) S.settings = Object.assign(clone(C.DEFAULT_SETTINGS), st);
    }
    S.fresh = true; setStore(); renderAll();
  },
  subscribe() {
    const timer = setTimeout(() => { if (!S.fresh) toast('Облачная база пока не отвечает — показаны сохранённые ранее данные, если они есть.'); }, 10000);
    this.db.collection('pages').onSnapshot((snap) => {
      if (!snap.metadata.fromCache) { S.fresh = true; clearTimeout(timer); }
      const pending = new Map(S.pages.filter((p) => this.queue.has(p.id)).map((p) => [p.id, p]));
      S.pages = snap.docs.map((d) => pending.get(d.id) || migrate(Object.assign(clone(d.data()), { id: d.id })));
      for (const [id, p] of pending) if (!S.pages.find((x) => x.id === id) && !p._deleted) S.pages.push(p);
      setStore(); renderAll();
    }, (e) => { clearTimeout(timer); S.mode = 'error'; setStore(); toast('Хранилище недоступно: ' + e.code + '. Изменения не сохраняются — сделайте резервную копию.'); });
    this.db.doc('meta/settings').onSnapshot((snap) => {
      if (snap.exists) { S.settings = Object.assign(clone(C.DEFAULT_SETTINGS), clone(snap.data())); renderAll(); }
    }, () => {});
  },
  async savePage(p) {
    p.updatedAt = Date.now(); p.schema = SCHEMA;
    const i = S.pages.findIndex((x) => x.id === p.id);
    if (i >= 0) S.pages[i] = p; else S.pages.push(p);
    const body = clone(p); delete body._deleted;
    const prev = this.queue.get(p.id) || Promise.resolve();
    const job = prev.then(async () => {
      if (S.mode === 'cloud') {
        try { await this.db.collection('pages').doc(p.id).set(body); } catch (e) {
          if (e && e.code === 'unavailable') { await new Promise((r) => setTimeout(r, 800 + Math.random() * 800)); await this.db.collection('pages').doc(p.id).set(body); } else throw e;
        }
      } else if (S.mode === 'local') await Local.put('pages', p.id, body);
    }).catch((e) => { toast('Не удалось сохранить страницу: ' + (e && (e.message || e.code) || e)); })
      .finally(() => { if (this.queue.get(p.id) === job) this.queue.delete(p.id); });
    this.queue.set(p.id, job);
    return job;
  },
  async deletePage(p) {
    S.pages = S.pages.filter((x) => x.id !== p.id);
    if (S.mode === 'cloud') {
      await this.db.collection('pages').doc(p.id).delete();
      if (p.assetId && this.assets) await this.assets.delete(p.assetId).catch(() => {});
    } else if (S.mode === 'local') { await Local.del('pages', p.id); await Local.del('blobs', p.id).catch(() => {}); }
  },
  async saveSettings() {
    if (S.mode === 'cloud') await this.db.doc('meta/settings').set(clone(S.settings)).catch((e) => toast('Настройки не сохранены: ' + e.code));
    else if (S.mode === 'local') await Local.put('meta', 'settings', clone(S.settings));
  },
  async putImage(p, blob) {
    if (S.mode === 'cloud') {
      if (!this.assets) throw new Error('Загрузка фото доступна только владельцу и редакторам этой страницы.');
      const a = await this.assets.upload(blob);
      p.assetId = a.id; p.imgUrl = a.url || ('/_blob/' + a.id);
    } else if (S.mode === 'local') { await Local.put('blobs', p.id, blob); }
    S.files.set(p.id, blob);
  },
  async getImage(p) {
    if (S.files.has(p.id)) return S.files.get(p.id);
    if (S.mode === 'local') { const b = await Local.get('blobs', p.id); if (b) { S.files.set(p.id, b); return b; } }
    if (p.assetId || p.imgUrl) {
      const r = await fetch(p.imgUrl || ('/_blob/' + p.assetId));
      if (r.ok) { const b = await r.blob(); S.files.set(p.id, b); return b; }
    }
    return null;
  },
  imgSrc(p) {
    if (S.urls.has(p.id)) return S.urls.get(p.id);
    if (S.files.has(p.id)) { const u = URL.createObjectURL(S.files.get(p.id)); S.urls.set(p.id, u); return u; }
    if (S.mode === 'cloud' && (p.imgUrl || p.assetId)) return p.imgUrl || ('/_blob/' + p.assetId);
    if (S.mode === 'local') { Local.get('blobs', p.id).then((b) => { if (b) { S.files.set(p.id, b); const u = URL.createObjectURL(b); S.urls.set(p.id, u); $$(`img[data-pid="${CSS.escape(p.id)}"]`).forEach((im) => { im.src = u; }); } }).catch(() => {}); }
    return '';
  },
  async save(filename, data) {
    if (this.downloads) {
      try { await this.downloads.save({ filename, data }); toast('Файл передан для сохранения: ' + filename); }
      catch (e) { if (e.code !== 'declined') toast('Не удалось сохранить файл: ' + (e.message || e.code)); }
      return;
    }
    if (window.claude) { toast('Скачивание недоступно в этом окне. Откройте страницу на claude.ai.'); return; }
    const blob = data instanceof Blob ? data : new Blob([data]);
    const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = filename; document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
  }
};

function migrate(p) {
  p.entries = Array.isArray(p.entries) ? p.entries : [];
  for (const e of p.entries) { e.history = e.history || []; e.flags = e.flags || []; if (!C.STATUSES[e.status]) e.status = 'review'; }
  p.schema = SCHEMA;
  return p;
}

function setStore() {
  const el = $('#store');
  const map = { cloud: ['cloud', 'Облачная база · синхронизировано'], local: ['local', 'Только этот браузер'], memory: ['local', 'Без сохранения'], error: ['local', 'Хранилище недоступно'], init: ['', 'Подключение…'] };
  const [cls, txt] = map[S.mode] || map.init;
  el.className = 'store ' + cls; el.lastElementChild.textContent = S.mode === 'cloud' && !S.fresh ? 'Облачная база · загрузка…' : txt;
  const b = $('#bannerArea');
  b.innerHTML = S.mode === 'local' || S.mode === 'memory'
    ? `<div class="banner" style="margin:12px max(3vw,16px) 0">Данные сохраняются только в этом браузере${S.mode === 'memory' ? ' до закрытия вкладки' : ''}. Регулярно скачивайте резервную копию (раздел «Данные»). Распознавание рукописи работает, когда страница открыта в Claude.</div>`
    : '';
}

/* ================= toast / dialogs ================= */
let toastT;
function toast(msg) { const t = $('#toast'); t.textContent = msg; t.hidden = false; clearTimeout(toastT); toastT = setTimeout(() => { t.hidden = true; }, 5200); }
function ask(title, text, okLabel = 'Подтвердить', danger = false) {
  const d = $('#smallDlg');
  d.innerHTML = `<div class="dh"><h2></h2></div><div class="db"><p class="muted"></p><div class="row" style="justify-content:flex-end"><button class="btn" value="no">Отмена</button><button class="btn ${danger ? 'danger' : 'gold'}" value="ok"></button></div></div>`;
  d.querySelector('h2').textContent = title; d.querySelector('p').textContent = text; d.querySelector('[value=ok]').textContent = okLabel;
  return new Promise((res) => {
    d.querySelectorAll('button').forEach((b) => { b.onclick = () => { d.close(); res(b.value === 'ok'); }; });
    d.onclose = () => res(false);
    d.showModal();
  });
}

/* ================= navigation ================= */
const VIEWS = [
  ['overview', 'Обзор', 'M3 13h4v8H3zM10 8h4v13h-4zM17 3h4v18h-4z'],
  ['finance', 'Доходы и расходы', 'M4 7h16M4 12h10M4 17h6'],
  ['periods', 'Периоды', 'M4 5h16v15H4zM4 9h16M9 3v4M15 3v4'],
  ['compare', 'Сравнение 2024–2026', 'M5 20V9M12 20V4M19 20v-7'],
  ['archive', 'Архив документов', 'M4 4h16v5H4zM5 9v11h14V9M10 13h4'],
  ['journal', 'Журнал записей', 'M6 3h12v18H6zM9 7h6M9 11h6M9 15h4'],
  ['invest', 'Стоит ли покупать?', 'M12 3v18M7 8h7a3 3 0 010 6H8a3 3 0 000 6h9'],
  ['analyst', 'AI-аналитик', 'M4 5h16v11H9l-5 4z'],
  ['data', 'Данные и экспорт', 'M12 4v11M7 10l5 5 5-5M5 20h14']
];
function renderNav() {
  const rv = allEntries().filter((e) => e.status === 'review' || e.status === 'recognized').length;
  const html = VIEWS.map(([id, name, d]) => `<a href="#${id}" ${S.ui.view === id ? 'aria-current="page"' : ''}><svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" aria-hidden="true"><path d="${d}"/></svg>${name}${id === 'archive' && rv ? `<span class="ct" title="Ожидают проверки">${rv}</span>` : ''}</a>`).join('');
  $('#nav').innerHTML = html;
  $('#mnav').innerHTML = VIEWS.map(([id, name]) => `<a href="#${id}" ${S.ui.view === id ? 'aria-current="page"' : ''}>${name}${id === 'archive' && rv ? `<span class="ct">${rv}</span>` : ''}</a>`).join('');
  const cur = $('#mnav [aria-current]'); if (cur) cur.scrollIntoView({ block: 'nearest', inline: 'nearest' });
}
function route() {
  const h = location.hash.slice(1);
  S.ui.view = VIEWS.some((v) => v[0] === h) ? h : 'overview';
  for (const [id] of VIEWS) $('#v-' + id).hidden = id !== S.ui.view;
  $('#viewTitle').textContent = VIEWS.find((v) => v[0] === S.ui.view)[1];
  document.body.classList.toggle('arch', S.ui.view === 'archive');
  renderAll();
  window.scrollTo(0, 0);
}

/* ================= analysis cache ================= */
let A = null;
function analyze() {
  const es = allEntries();
  const pages = S.pages.map((p) => ({ id: p.id, ocrAt: p.ocrAt, status: p.status }));
  A = C.analyze(es, pages, S.settings, { includeUnconfirmed: S.ui.incl, year: S.ui.year || undefined });
  A.all = S.ui.year ? C.analyze(es, pages, S.settings, { includeUnconfirmed: S.ui.incl }) : A;
  A.entries = es;
  return A;
}

/* ================= charts ================= */
const charts = new Map();
const ro = new ResizeObserver((items) => { for (const it of items) { const spec = charts.get(it.target); if (spec) drawChart(it.target, spec); } });
function chart(svg, spec) { if (!svg) return; for (const old of charts.keys()) if (!old.isConnected) { ro.unobserve(old); charts.delete(old); } charts.set(svg, spec); ro.observe(svg); drawChart(svg, spec); }
function drawChart(svg, spec) {
  const W = svg.clientWidth || 600, H = svg.clientHeight || 280;
  const n = spec.labels.length;
  if (!n) { svg.innerHTML = `<text x="${W / 2}" y="${H / 2}" fill="#77726a" text-anchor="middle" font-size="14">Нет подтверждённых данных для графика</text>`; return; }
  const pad = { l: 64, r: 12, t: 14, b: 34 };
  const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
  const vals = [...spec.bars.flatMap((b) => b.values), ...(spec.line ? spec.line.values : [])].filter(isNum);
  let max = Math.max(0, ...vals), min = Math.min(0, ...vals);
  if (max === min) max = min + 1;
  const step = niceStep((max - min) / 4);
  max = Math.ceil(max / step) * step; min = Math.floor(min / step) * step;
  const y = (v) => pad.t + ih - ((v - min) / (max - min)) * ih;
  const bw = iw / n, gb = spec.bars.length;
  const inner = Math.max(1, Math.min(bw * 0.78, 46));
  const each = inner / gb;
  let g = '';
  for (let v = min; v <= max + step / 2; v += step) {
    g += `<line x1="${pad.l}" x2="${W - pad.r}" y1="${y(v)}" y2="${y(v)}" stroke="${v === 0 ? '#4a4d52' : '#26292e'}"/><text x="${pad.l - 8}" y="${y(v) + 4}" fill="#77726a" font-size="11" text-anchor="end">${esc(short(v))}</text>`;
  }
  spec.bars.forEach((b, j) => b.values.forEach((v, i) => {
    if (!isNum(v)) return;
    const x = pad.l + i * bw + (bw - inner) / 2 + j * each;
    const y0 = y(Math.max(0, v)), h = Math.max(1, Math.abs(y(v) - y(0)));
    g += `<rect x="${x.toFixed(1)}" y="${y0.toFixed(1)}" width="${Math.max(1, each - (each > 4 ? 1.5 : 0)).toFixed(1)}" height="${h.toFixed(1)}" rx="${each > 6 ? 2 : 0}" fill="${b.color}"/>`;
  }));
  if (spec.line) {
    let d = '', pts = '';
    spec.line.values.forEach((v, i) => {
      if (!isNum(v)) { d += ' '; return; }
      const x = pad.l + i * bw + bw / 2;
      d += (d.trim() === '' || d.endsWith(' ') ? 'M' : 'L') + x.toFixed(1) + ' ' + y(v).toFixed(1);
      if (n <= 60) pts += `<circle cx="${x.toFixed(1)}" cy="${y(v).toFixed(1)}" r="3" fill="${spec.line.color}"/>`;
    });
    g += `<path d="${d.replace(/ +(?=[ML])/g, '')}" fill="none" stroke="${spec.line.color}" stroke-width="2"/>${pts}`;
  }
  const every = Math.ceil(n / Math.max(1, Math.floor(iw / 70)));
  spec.labels.forEach((l, i) => { if (i % every === 0) g += `<text x="${pad.l + i * bw + bw / 2}" y="${H - 12}" fill="#a19b90" font-size="11" text-anchor="middle">${esc(spec.short ? spec.short[i] : l)}</text>`; });
  g += `<rect x="${pad.l}" y="${pad.t}" width="${iw}" height="${ih}" fill="transparent" class="hit"/>`;
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  svg.innerHTML = g;
  const tip = $('#tip');
  const hit = svg.querySelector('.hit');
  hit.onpointermove = (ev) => {
    const r = svg.getBoundingClientRect();
    const i = Math.min(n - 1, Math.max(0, Math.floor((ev.clientX - r.left - pad.l) / bw)));
    tip.innerHTML = `<b>${esc(spec.labels[i])}</b><br>` + [...spec.bars, ...(spec.line ? [spec.line] : [])].map((s) => `<span style="color:${s.color}">●</span> ${esc(s.name)}: ${esc(s.fmt ? s.fmt(s.values[i]) : money(s.values[i]))}`).join('<br>') + (spec.extra ? '<br><span class="dim">' + esc(spec.extra(i)) + '</span>' : '');
    tip.hidden = false;
    tip.style.left = Math.min(window.innerWidth - 270, ev.clientX + 14) + 'px';
    tip.style.top = (ev.clientY + 14) + 'px';
  };
  hit.onpointerleave = () => { tip.hidden = true; };
}
function niceStep(raw) { const p = 10 ** Math.floor(Math.log10(raw || 1)); const f = raw / p; return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * p; }
function short(v) { const a = Math.abs(v); return a >= 1e6 ? nf1.format(v / 1e6) + 'М' : a >= 1e3 ? nf0.format(v / 1e3) + 'к' : nf0.format(v); }
const COL = { inc: '#d4ae62', exp: '#7c5a3a', profit: '#7fc79b', vis: '#8fb3d9' };
function legend(items) { return `<div class="legend">${items.map(([c, n]) => `<span><i style="background:${c}"></i>${n}</span>`).join('')}</div>`; }

/* ================= common bits ================= */
function kpi({ label, value, tag, sub, cov, hero, na }) {
  const t = tag === 'fact' ? '<span class="tag fact">Факт</span>' : tag === 'est' ? '<span class="tag est">Расчёт</span>' : tag === 'na' ? '<span class="tag na">Нет данных</span>' : '';
  return `<div class="kpi${hero ? ' top1' : ''}"><div class="l"><span>${label}</span>${t}</div><div class="v${na ? ' na' : ''}">${value}</div>${isNum(cov) ? `<div class="bar" title="Полнота данных"><i style="width:${Math.round(Math.min(1, cov) * 100)}%"></i></div>` : ''}<div class="s">${sub || ''}</div></div>`;
}
function scopeTxt() { return (S.ui.year ? S.ui.year + ' год' : 'все годы') + (S.ui.incl ? ' · включая неподтверждённые' : ' · только подтверждённые'); }
function emptyState() {
  return `<div class="panel" style="gap:20px"><header><div><h2>Данных пока нет</h2><p>Показатели появятся после загрузки и подтверждения страниц тетради. Пустые показатели отображаются как «нет данных», а не как ноль.</p></div><a class="btn gold" href="#archive">Загрузить фотографии</a></header>
  <div class="steps"><div><span>1</span><b>Загрузите фото</b>Несколько страниц сразу; одинаковые файлы отсекаются.</div><div><span>2</span><b>Распознавание</b>Claude читает рукопись, извлекает даты, суммы и посещения.</div><div><span>3</span><b>Проверка</b>Сверьте каждую строку с фото, исправьте и подтвердите.</div><div><span>4</span><b>Аналитика</b>Дашборд, сравнение годов и окупаемость пересчитываются сами.</div></div></div>`;
}

/* ================= views ================= */
function vOverview() {
  const { k, s, q } = A;
  const el = $('#v-overview');
  const pend = q.by.review + q.by.recognized;
  if (!k.entryCount) {
    el.innerHTML = `<div class="hero"><div class="lead"><h1>Финансовое состояние бани</h1><p class="muted">Система аудита по рукописной тетради за 2024–2026 годы. Каждая цифра привязана к фотографии страницы и входит в расчёты только после вашего подтверждения.</p></div>${qualityPanel()}</div>${pend ? `<div class="banner">Есть ${pend} распознанных записей, ожидающих проверки. Они не входят в расчёты, пока не подтверждены. <a href="#archive">Перейти к проверке</a></div>` : ''}${emptyState()}`;
    return;
  }
  const yrs = s.year.filter((y) => y.revenue !== null);
  let dyn = null, dynTxt = 'Нужны данные минимум за два года';
  if (!S.ui.year && yrs.length >= 2) {
    const a = yrs[yrs.length - 2], b = yrs[yrs.length - 1];
    dyn = C.change(b.revenue / b.incDays, a.revenue / a.incDays);
    dynTxt = `Выручка за день с записью, ${b.key} к ${a.key}`;
  } else if (s.month.filter((m) => m.revenue !== null).length >= 6) {
    const ms = s.month.filter((m) => m.revenue !== null);
    const last = ms.slice(-3), prev = ms.slice(-6, -3);
    const avg = (arr) => arr.reduce((x, m) => x + m.revenue / m.incDays, 0) / arr.length;
    dyn = C.change(avg(last), avg(prev));
    dynTxt = 'Выручка за день: последние 3 мес. к предыдущим 3';
  }
  const title = k.netProfitActual !== null
    ? `Прибыль ${moneyC(k.netProfitActual)} на выручке ${moneyC(k.revenueActualMonths)} за ${k.actualMonths} полн. мес.`
    : `Выручка ${moneyC(k.revenue)}, прибыль пока не определена`;
  const cards = [
    kpi({ label: 'Общая выручка', value: money(k.revenue), tag: 'fact', hero: true, cov: k.coverage, sub: `${periodTxt(k.period)} · записи за ${k.incDays} из ${k.calendarDays} дн. (${pctf(k.coverage * 100, 0)})` }),
    kpi({ label: 'Общие расходы', value: money(k.expenses), tag: k.expenses === null ? 'na' : 'fact', na: k.expenses === null, sub: k.expenses === null ? 'Расходы в тетради не найдены' : 'Только записанные в тетради статьи' }),
    kpi({ label: 'Чистая прибыль', value: money(k.netProfitActual), tag: k.netProfitActual === null ? 'na' : 'fact', na: k.netProfitActual === null, cov: k.monthsTotal ? k.actualMonths / k.monthsTotal : null, sub: k.netProfitActual === null ? 'Нет месяцев, где записаны и доходы, и расходы' : `По ${k.actualMonths} из ${k.monthsTotal} мес. с доходами и расходами. Расчётная за весь период: ${money(k.estProfit)}` }),
    kpi({ label: 'Рентабельность', value: pctf(k.margin), tag: k.margin === null ? 'na' : 'fact', na: k.margin === null, sub: 'Прибыль / Выручка × 100% по полным месяцам' }),
    kpi({ label: 'Средняя выручка за день', value: money(k.avgDay), tag: 'fact', sub: `Выручка / ${k.incDays} дн. с записями` }),
    kpi({ label: 'Средняя выручка за неделю', value: money(k.avgWeek), tag: 'fact', sub: `Выручка / ${k.weeksWithInc} нед. с записями` }),
    kpi({ label: 'Средняя выручка за месяц', value: money(k.avgMonth), tag: k.partialMonths.length ? 'est' : 'fact', sub: `Выручка / ${k.monthsWithInc} мес.${k.partialMonths.length ? `; ${k.partialMonths.length} мес. заполнены меньше чем наполовину — среднее занижено` : ''}` }),
    kpi({ label: 'Количество посетителей', value: intf(k.visitors), tag: k.visitors === null ? 'na' : 'fact', na: k.visitors === null, sub: k.visitors === null ? 'В записях нет числа гостей' : `Учёт гостей за ${k.visDays} дн.` }),
    kpi({ label: 'Средний чек', value: money(k.avgCheck), tag: k.avgCheck === null ? 'na' : 'fact', na: k.avgCheck === null, sub: 'Выручка / Посещения (только дни, где есть оба значения)' }),
    kpi({ label: 'Доля постоянных клиентов', value: pctf(k.regularsShare), tag: k.regularsShare === null ? 'na' : 'fact', na: k.regularsShare === null, sub: k.regularsShare === null ? 'В тетради не отмечены постоянные гости' : 'Постоянные / все гости в дни с отметкой' }),
    kpi({ label: 'Динамика бизнеса', value: isNum(dyn) ? chg(dyn) : '—', tag: isNum(dyn) ? 'est' : 'na', na: !isNum(dyn), sub: dynTxt })
  ].join('');
  el.innerHTML = `
  <div class="hero"><div class="lead"><h1>${esc(title)}</h1><p class="muted">${esc(scopeTxt())}. Источник: ${k.entryCount} записей с ${new Set(A.entries.filter((e) => C.select([e], { includeUnconfirmed: S.ui.incl, year: S.ui.year || undefined }).length).map((e) => e.pageId)).size} страниц тетради.</p>
  ${pend ? `<div class="banner">${pend} записей ожидают проверки и не входят в расчёты. <a href="#archive">Проверить</a></div>` : ''}
  <div class="panel" style="padding:14px"><header><h3>Выручка, расходы и прибыль по месяцам</h3>${legend([[COL.inc, 'Выручка'], [COL.exp, 'Расходы'], [COL.profit, 'Прибыль (полные мес.)']])}</header><svg class="chart" id="ovChart" role="img" aria-label="График по месяцам"></svg></div></div>
  ${qualityPanel()}</div>
  <div class="grid">${cards}</div>
  <div class="g2">${risksPanel(A.all.risks.slice(0, 6), 'Главные риски', '#invest')}${extremesPanel()}</div>`;
  const m = s.month;
  chart($('#ovChart'), { labels: m.map((x) => x.label), short: m.map((x) => C.MONTHS_SHORT[Number(x.key.slice(5, 7)) - 1] + (new Set(m.map((y) => y.key.slice(0, 4))).size > 1 ? ' ' + x.key.slice(2, 4) : '')), bars: [{ name: 'Выручка', color: COL.inc, values: m.map((x) => x.revenue) }, { name: 'Расходы', color: COL.exp, values: m.map((x) => x.expenses) }], line: { name: 'Прибыль', color: COL.profit, values: m.map((x) => x.profit) }, extra: (i) => (m[i].profitStatus === 'actual' ? `Записи за ${m[i].incDays} дн.` : 'Неполный месяц: прибыль не определена') });
}

function qualityPanel() {
  const q = A.q; const tot = q.total || 0;
  const seg = (n, c) => (tot ? `<i style="width:${(n / tot) * 100}%;background:${c};display:block;height:100%"></i>` : '');
  const chk = A.checks; const bad = chk.filter((c) => !c.ok).length;
  return `<div class="panel"><header><h3>Достоверность данных</h3><a class="small" href="#archive">Архив</a></header>
  <div style="display:flex;height:10px;border-radius:6px;overflow:hidden;background:var(--bg2)">${seg(q.by.confirmed, 'var(--pos)')}${seg(q.by.recognized, 'var(--info)')}${seg(q.by.review, 'var(--warn)')}${seg(q.by.rejected, 'var(--neg)')}</div>
  <table><tbody>
  <tr><td>Страниц в архиве</td><td class="n">${q.pages}</td></tr>
  <tr><td><span class="st confirmed">Подтверждено</span></td><td class="n">${q.by.confirmed}</td></tr>
  <tr><td><span class="st recognized">Распознано</span></td><td class="n">${q.by.recognized}</td></tr>
  <tr><td><span class="st review">Ожидает проверки</span></td><td class="n">${q.by.review}</td></tr>
  <tr><td><span class="st rejected">Отклонено</span></td><td class="n">${q.by.rejected}</td></tr>
  <tr><td>Неразборчивые цифры</td><td class="n">${q.unclear}</td></tr>
  <tr><td>Проверки итогов тетради</td><td class="n">${chk.length ? `${chk.length - bad} сошлось · <span class="${bad ? 'down' : ''}">${bad} нет</span>` : '—'}</td></tr>
  <tr><td>Подтверждённая доля сумм</td><td class="n">${pctf(isNum(q.confirmedShare) ? q.confirmedShare * 100 : null, 0)}</td></tr>
  </tbody></table></div>`;
}

function risksPanel(list, title, link) {
  return `<div class="panel"><header><h3>${title}</h3>${link ? `<a class="small" href="${link}">Подробнее</a>` : ''}</header><div>${list.length ? list.map((r) => `<div class="risk"><span class="lv ${r.level}">${r.level === 'high' ? 'Высокий' : r.level === 'mid' ? 'Средний' : 'Низкий'}</span><b>${esc(r.title)}</b><p>${esc(r.detail)}</p></div>`).join('') : '<p class="muted">Существенных рисков по данным не выявлено.</p>'}</div></div>`;
}

function extremesPanel() {
  const ex = A.ex;
  const row = (label, b, f, note) => `<tr><td>${label}</td><td>${b ? esc(b.label) : '<span class="dim">нет данных</span>'}</td><td class="n">${b ? money(f(b)) : '—'}</td></tr>${note ? '' : ''}`;
  return `<div class="panel"><header><h3>Лучшие и худшие периоды</h3><a class="small" href="#periods">Все периоды</a></header><div class="scroll"><table class="stack"><thead><tr><th>Показатель</th><th>Период</th><th class="n">Значение</th></tr></thead><tbody>
  ${row('Самая прибыльная неделя', ex.bestWeekProfit, (b) => b.profit)}
  ${row('Самая слабая неделя (прибыль)', ex.worstWeekProfit, (b) => b.profit)}
  ${row('Лучшая неделя по выручке', ex.bestWeekRevenue, (b) => b.revenue)}
  ${row('Слабейшая неделя по выручке', ex.worstWeekRevenue, (b) => b.revenue)}
  ${row('Самый прибыльный месяц', ex.bestMonthProfit, (b) => b.profit)}
  ${row(ex.lossMonths.length ? 'Самый убыточный месяц' : 'Наименее прибыльный месяц', ex.worstMonthProfit, (b) => b.profit)}
  </tbody></table></div><p class="note">Прибыль недели зависит от того, в какой день записан расход (счета часто вносятся раз в месяц). Для решений надёжнее месячные данные.</p></div>`;
}

function vFinance() {
  const { k } = A;
  const el = $('#v-finance');
  if (!k.entryCount) { el.innerHTML = `<h1>Доходы и расходы</h1>${emptyState()}`; return; }
  const bars = (obj, cats, cls) => {
    const keys = Object.keys(cats); const total = Object.values(obj).reduce((a, b) => a + b, 0);
    const max = Math.max(1, ...Object.values(obj));
    return `<div class="bars">${keys.map((c) => { const v = obj[c]; const un = c.startsWith('unclassified'); if (un && !v) return ''; return `<div class="b ${cls}${un ? ' flag' : ''}"><span>${cats[c]}${un ? ' ⚠' : ''}</span><span class="t"><i style="width:${v ? (v / max) * 100 : 0}%"></i></span><span class="n">${v ? money(v) + ' <span class="dim small">' + pctf((v / total) * 100, 0) + '</span>' : '<span class="dim">нет записей</span>'}</span></div>`; }).join('')}</div>`;
  };
  const unIn = k.incomeByCat.unclassified_in, unOut = k.expenseByCat.unclassified_out;
  el.innerHTML = `<div><h1>Доходы и расходы</h1><p class="muted" style="margin-top:8px">${esc(scopeTxt())} · ${periodTxt(k.period)}</p></div>
  <div class="g2">
   <div class="panel"><header><h2>Доходы</h2><b>${money(k.revenue)}</b></header>${bars(k.incomeByCat, C.INCOME_CATS, 'inc')}${unIn ? `<p class="note">${money(unIn)} без категории — уточните в <a href="#journal" data-jf="income">журнале</a>.</p>` : ''}</div>
   <div class="panel"><header><h2>Расходы</h2><b>${money(k.expenses)}</b></header>${bars(k.expenseByCat, C.EXPENSE_CATS, 'exp')}${unOut ? `<p class="note">${money(unOut)} без категории — уточните в <a href="#journal" data-jf="expense">журнале</a>.</p>` : ''}</div>
  </div>
  <div class="panel"><header><h2>Маржинальность</h2><p>По ${k.actualMonths} полным месяцам (есть и доходы, и расходы)</p></header>
  <div class="scroll"><table class="stack"><thead><tr><th>Показатель</th><th>Формула</th><th class="n">Значение</th><th>Статус</th></tr></thead><tbody>
   <tr><td>Выручка полных месяцев</td><td class="muted">Σ доходов</td><td class="n">${money(k.revenueActualMonths)}</td><td><span class="tag fact">Факт</span></td></tr>
   <tr><td>Валовая прибыль</td><td class="muted">Выручка − Прямые расходы (${S.settings.directCats.map((c) => C.EXPENSE_CATS[c]).join(', ').toLowerCase() || 'не выбраны'})</td><td class="n">${money(k.grossProfit)}</td><td>${k.grossProfit === null ? '<span class="tag na">Нет данных</span>' : '<span class="tag fact">Факт</span>'}</td></tr>
   <tr><td>Валовая маржа</td><td class="muted">Валовая прибыль / Выручка × 100%</td><td class="n">${pctf(k.grossMargin)}</td><td></td></tr>
   <tr><td>Операционная прибыль</td><td class="muted">Выручка − Все операционные расходы</td><td class="n">${money(k.opProfit)}</td><td>${k.opProfit === null ? '<span class="tag na">Нет данных</span>' : '<span class="tag fact">Факт</span>'}</td></tr>
   <tr><td>Рентабельность продаж</td><td class="muted">Прибыль / Выручка × 100%</td><td class="n">${pctf(k.margin)}</td><td></td></tr>
   <tr><td>Расчётная прибыль за весь период</td><td class="muted">Вся выручка − все записанные расходы, включая неполные месяцы</td><td class="n">${money(k.estProfit)}</td><td><span class="tag est">Расчёт</span></td></tr>
   <tr><td>Средний чек</td><td class="muted">Выручка / Посещения</td><td class="n">${money(k.avgCheck)}</td><td>${k.avgCheck === null ? '<span class="tag na">Нет данных</span>' : '<span class="tag fact">Факт</span>'}</td></tr>
  </tbody></table></div>
  <p class="note">Факт — сумма подтверждённых записей. Расчёт — значение, зависящее от неполных данных. Нет данных — показатель не определён; нули не подставляются. Расходы, которых нет в тетради (налоги, зарплаты и т.д.), прибыль не уменьшают — уточните их у продавца.</p></div>
  ${A.missing.length ? `<div class="panel"><header><h3>Возможные пропуски регулярных расходов</h3></header><div class="scroll"><table class="stack"><thead><tr><th>Статья</th><th>Нет записей в месяцах</th></tr></thead><tbody>${A.missing.map((m) => `<tr><td>${m.label}</td><td>${m.missing.map((x) => C.labelOf('month', x)).join(', ')}</td></tr>`).join('')}</tbody></table></div></div>` : ''}`;
  $$('[data-jf]', el).forEach((a) => a.addEventListener('click', () => { S.ui.jKind = a.dataset.jf; S.ui.jCat = a.dataset.jf === 'income' ? 'unclassified_in' : 'unclassified_out'; }));
}

function vPeriods() {
  const el = $('#v-periods');
  const { s, k } = A;
  if (!k.entryCount) { el.innerHTML = `<h1>Аналитика по периодам</h1>${emptyState()}`; return; }
  const lv = S.ui.level; const list = s[lv];
  const names = { day: 'Дни', week: 'Недели', month: 'Месяцы', quarter: 'Кварталы', year: 'Годы' };
  const yr = A.all.s.year;
  const maxS = Math.max(1, ...A.seas.map((x) => x.avgRevenue || 0));
  el.innerHTML = `<div class="row" style="justify-content:space-between"><div><h1>Аналитика по периодам</h1><p class="muted" style="margin-top:8px">${esc(scopeTxt())}</p></div>
   <div class="seg" role="group" aria-label="Детализация">${Object.entries(names).map(([id, n]) => `<button data-lv="${id}" aria-pressed="${lv === id}">${n}</button>`).join('')}</div></div>
  <div class="panel"><header><h3>${names[lv]}: выручка, расходы, прибыль</h3>${legend([[COL.inc, 'Выручка'], [COL.exp, 'Расходы'], [COL.profit, 'Прибыль']])}</header><svg class="chart tall" id="pChart" role="img" aria-label="График по периодам"></svg></div>
  <div class="g2">${extremesPanel()}
   <div class="panel"><header><h3>Год к году</h3><p>Все годы, без фильтра периода</p></header><div class="scroll"><table class="stack"><thead><tr><th>Год</th><th class="n">Выручка</th><th class="n">Изм.</th><th class="n">Расходы</th><th class="n">Изм.</th></tr></thead><tbody>
   ${yr.map((y, i) => `<tr><td><b>${y.key}</b><div class="dim small">${y.incDays} дн. с выручкой</div></td><td class="n">${money(y.revenue)}</td><td class="n">${i ? chg(C.change(y.revenue, yr[i - 1].revenue)) : ''}</td><td class="n">${money(y.expenses)}</td><td class="n">${i ? chg(C.change(y.expenses, yr[i - 1].expenses)) : ''}</td></tr>`).join('') || '<tr><td colspan="5" class="dim">Нет данных</td></tr>'}
   </tbody></table></div><p class="note">Если годы покрыты записями неравномерно, сравнивайте выручку за день — она в разделе «Сравнение».</p></div></div>
  <div class="panel"><header><h3>Сезонность</h3><p>Средняя выручка месяца по всем годам с данными</p></header>
   <div class="season">${A.seas.map((x) => `<div class="c${x.avgRevenue === null ? ' none' : ''}" title="${esc(x.name)}: ${esc(money(x.avgRevenue))}${x.avgVisitors !== null ? ', гостей ' + esc(intf(x.avgVisitors)) : ''} (лет: ${x.years})"><span class="small">${x.avgRevenue === null ? '—' : esc(short(x.avgRevenue))}</span><i style="height:${x.avgRevenue ? Math.max(3, (x.avgRevenue / maxS) * 120) : 2}px"></i>${C.MONTHS_SHORT[x.month - 1]}</div>`).join('')}</div></div>
  <div class="panel"><header><h3>Таблица: ${names[lv].toLowerCase()}</h3><p>${list.length} периодов</p></header><div class="scroll" style="max-height:520px;overflow-y:auto"><table class="stack"><thead><tr><th>Период</th><th class="n">Выручка</th><th class="n">Расходы</th><th class="n">Прибыль</th><th class="n">Маржа</th><th class="n">Гостей</th><th class="n">Ср. чек</th><th class="n">Дней</th></tr></thead><tbody>
  ${list.slice().reverse().map((b) => `<tr><td>${esc(b.label)}</td><td class="n">${money(b.revenue)}</td><td class="n">${money(b.expenses)}</td><td class="n ${b.profit < 0 ? 'down' : ''}">${b.profitStatus === 'actual' ? money(b.profit) : '<span class="dim" title="Нет доходов или расходов">н/д</span>'}</td><td class="n">${pctf(b.margin)}</td><td class="n">${intf(b.visitors)}</td><td class="n">${money(b.avgCheck)}</td><td class="n">${b.days}</td></tr>`).join('')}
  </tbody></table></div></div>`;
  $$('[data-lv]', el).forEach((b) => b.addEventListener('click', () => { S.ui.level = b.dataset.lv; saveUi(); vPeriods(); }));
  chart($('#pChart'), { labels: list.map((b) => b.label), short: list.map((b) => shortLabel(lv, b)), bars: [{ name: 'Выручка', color: COL.inc, values: list.map((b) => b.revenue) }, { name: 'Расходы', color: COL.exp, values: list.map((b) => b.expenses) }], line: { name: 'Прибыль', color: COL.profit, values: list.map((b) => b.profit) }, extra: (i) => `Дней с записями: ${list[i].days}${list[i].visitors !== null ? ' · гостей ' + list[i].visitors : ''}` });
}
function shortLabel(lv, b) {
  if (lv === 'day') return b.key.slice(8) + '.' + b.key.slice(5, 7);
  if (lv === 'week') return b.key.slice(5);
  if (lv === 'month') return C.MONTHS_SHORT[Number(b.key.slice(5, 7)) - 1] + ' ' + b.key.slice(2, 4);
  if (lv === 'quarter') return b.key.slice(5) + ' ' + b.key.slice(2, 4);
  return b.key;
}

function cmpCell(r, i) {
  const v = r.values[i];
  const f = r.fmt === 'money' ? money(v) : r.fmt === 'pct' ? pctf(v) : intf(v);
  return `<td class="n"><b>${f}</b>${i ? (r.fmt === 'pct' ? chg(r.changes[i], ' п.п.') : chg(r.changes[i])) : ''}</td>`;
}
function vCompare() {
  const el = $('#v-compare');
  const cmp = A.all.cmp; const ys = cmp.years;
  const all = A.all.s.year;
  const perDay = ys.map((y) => { const b = all.find((x) => x.key === String(y)); return b && b.revenue !== null && b.incDays ? b.revenue / b.incDays : null; });
  el.innerHTML = `<div><h1>Сравнение 2024–2026</h1><p class="muted" style="margin-top:8px">${S.ui.incl ? 'Включая неподтверждённые записи' : 'Только подтверждённые записи'} · изменение к предыдущему году</p></div>
  <div class="panel"><div class="scroll"><table class="cmp"><thead><tr><th>Показатель</th>${ys.map((y) => `<th class="n">${y}</th>`).join('')}</tr></thead><tbody>
  ${cmp.rows.map((r) => `<tr><td>${r.label}</td>${ys.map((_, i) => cmpCell(r, i)).join('')}</tr>`).join('')}
  <tr><td>Выручка за день с записью<div class="dim small">Сопоставима при разной полноте годов</div></td>${perDay.map((v, i) => `<td class="n"><b>${money(v)}</b>${i ? chg(C.change(v, perDay[i - 1])) : ''}</td>`).join('')}</tr>
  <tr><td>Период и полнота данных</td>${cmp.coverage.map((c) => `<td class="n small">${c.period ? `${dateRu(c.period.from)}–${dateRu(c.period.to)}<br><span class="muted">${pctf(c.coverage * 100, 0)} дней, неполных мес.: ${c.partialMonths.length}</span>` : '<span class="dim">нет данных</span>'}</td>`).join('')}</tr>
  </tbody></table></div><p class="note">Если у года меньше записей, его итоговая выручка ниже не из-за бизнеса, а из-за пробелов в тетради. Смотрите строку «Выручка за день с записью» и полноту данных.</p></div>
  <div class="panel"><header><h3>Расходы по статьям и их рост</h3><p>Среднемесячно, по месяцам с записанными расходами</p></header><div class="scroll"><table class="stack"><thead><tr><th>Статья</th>${all.map((y) => `<th class="n">${y.key}, в мес.</th>`).join('')}<th class="n">Тренд</th></tr></thead><tbody>
  ${A.all.trends.map((t) => `<tr><td>${t.label}</td>${all.map((y) => { const p = t.perYear.find((x) => x.year === y.key); return `<td class="n">${p ? money(p.monthlyAvg) : '—'}</td>`; }).join('')}<td class="n">${chg(t.trend)}</td></tr>`).join('') || `<tr><td colspan="${all.length + 2}" class="dim">Нет данных о расходах</td></tr>`}
  </tbody></table></div></div>`;
}

/* ---------- archive ---------- */
function vArchive() {
  const el = $('#v-archive');
  const es = A.entries;
  const canOcr = !!Store.sample;
  const f = S.ui.archFilter;
  const pages = S.pages.filter((p) => p.kind !== 'manual').map((p) => ({ p, st: C.pageStatus(p, es) })).filter((x) => !f || x.st === f)
    .sort((a, b) => (b.p.uploadedAt || 0) - (a.p.uploadedAt || 0));
  const counts = {}; S.pages.filter((p) => p.kind !== 'manual').forEach((p) => { const st = C.pageStatus(p, es); counts[st] = (counts[st] || 0) + 1; });
  const stName = { uploaded: 'Загружено', recognized: 'Распознано', review: 'Ожидает проверки', confirmed: 'Подтверждено', rejected: 'Отклонено' };
  if (el.querySelector('#hintYear') && el.contains(document.activeElement)) { patchArchiveList(pages, stName); return; }
  el.innerHTML = `<div class="row" style="justify-content:space-between"><div><h1>Архив документов</h1><p class="muted" style="margin-top:8px">Оригиналы фотографий хранятся вместе с записями. Каждая цифра ведёт к своей странице.</p></div></div>
  <div class="panel">
   <div class="cam"><button class="btn gold" id="camBtn"><svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M4 8h3l2-3h6l2 3h3v11H4z"/><circle cx="12" cy="13" r="3.5"/></svg>Сфотографировать страницу</button><button class="btn" id="galBtn">Выбрать из галереи</button></div>
   <p class="dim small">Снимок сразу сохраняется в архив${Store.sample ? ' и отправляется на распознавание' : ''}. Снимайте страницу целиком, сверху, без бликов. Можно снимать подряд — каждая следующая страница добавится в очередь.</p>
   <div class="drop" id="drop" tabindex="0" role="button" aria-label="Выбрать фотографии">
    <svg width="44" height="44" viewBox="0 0 24 24" fill="none" stroke="#d4ae62" stroke-width="1.5" aria-hidden="true"><rect x="3" y="5" width="18" height="15" rx="2"/><circle cx="12" cy="12.5" r="3.5"/><path d="M8 5l1.5-2h5L16 5"/></svg>
    <b>Перетащите фотографии страниц или нажмите, чтобы выбрать</b>
    <span class="muted small">JPEG, PNG или WebP · можно несколько сразу · повторно загруженный файл будет отсечён</span>
   </div>
   <div class="row">
    <label class="field">Год записей (если в тетради не указан)<input type="number" id="hintYear" min="2020" max="2030" placeholder="напр. 2024" value="${esc(S.ui.hintYear || '')}" style="width:160px"></label>
    <label class="field" style="flex:1 1 260px">Подсказка для распознавания (необязательно)<input type="text" id="hintText" style="width:100%" placeholder="напр. «первый столбец — гости, второй — сумма»" value="${esc(S.ui.hintText || '')}"></label>
   </div>
   <div class="queue" id="queue"></div>
   ${canOcr ? '' : `<p class="note">${window.claude ? 'Распознавание станет доступно, когда Claude подключится к странице.' : 'Автоматическое распознавание работает, когда страница открыта в Claude. Здесь можно загрузить фото и внести записи вручную, сверяя с изображением.'}</p>`}
  </div>
  <div class="row"><div class="seg" role="group" aria-label="Фильтр по статусу"><button data-af="" aria-pressed="${!f}">Все ${S.pages.filter((p) => p.kind !== 'manual').length}</button>${Object.entries(stName).map(([k, n]) => counts[k] ? `<button data-af="${k}" aria-pressed="${f === k}">${n} ${counts[k]}</button>` : '').join('')}</div>
   ${pages.some((x) => x.st === 'uploaded') && canOcr ? '<button class="btn gold sm" id="ocrAll">Распознать все новые</button>' : ''}</div>
  <div class="pages" id="pagesList"></div>`;
  patchArchiveList(pages, stName);
  $('#camBtn').onclick = () => $('#camIn').click();
  $('#galBtn').onclick = () => $('#fileIn').click();
  const drop = $('#drop');
  drop.onclick = () => $('#fileIn').click();
  drop.onkeydown = (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); $('#fileIn').click(); } };
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add('over'); };
  drop.ondragleave = () => drop.classList.remove('over');
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove('over'); addFiles([...e.dataTransfer.files]); };
  $('#hintYear').onchange = (e) => { S.ui.hintYear = e.target.value; };
  $('#hintText').onchange = (e) => { S.ui.hintText = e.target.value; };
  $$('[data-af]', el).forEach((b) => b.addEventListener('click', () => { S.ui.archFilter = b.dataset.af; vArchive(); }));
  const oa = $('#ocrAll'); if (oa) oa.onclick = async () => { for (const x of pages.filter((y) => y.st === 'uploaded')) { await recognize(x.p).catch(() => {}); } };
  renderQueue();
}
function patchArchiveList(pages, stName) {
  const box = $('#pagesList'); if (!box) return;
  box.innerHTML = pages.length ? pages.map(({ p, st }) => {
    const es = (p.entries || []).filter((e) => e.status !== 'rejected');
    const inc = es.filter((e) => e.kind === 'income').length, exp = es.filter((e) => e.kind === 'expense').length;
    const src = Store.imgSrc(p);
    return `<button class="pg" data-open="${esc(p.id)}"><div class="im">${src || S.mode === 'local' ? `<img alt="Страница ${esc(p.fileName)}" data-pid="${esc(p.id)}" src="${esc(src)}" style="transform:rotate(${p.rotation || 0}deg)">` : 'Фото недоступно'}</div>
    <div class="inf"><b>${esc(p.pageDate ? 'Записи от ' + dateRu(p.pageDate) : p.fileName)}</b><span><span class="st ${st}">${S.busy.has(p.id) ? 'Распознаётся…' : stName[st]}</span></span><span class="dim">${inc} дох. · ${exp} расх. · ${es.length} строк</span>${p.dupOf ? '<span class="flag">Возможный дубликат</span>' : ''}</div></button>`;
  }).join('') : '<p class="muted">Страниц пока нет.</p>';
  $$('[data-open]', box).forEach((b) => b.addEventListener('click', () => openPage(b.dataset.open)));
}

/* upload queue */
const Q = [];
async function hashBlob(b) {
  const buf = await b.arrayBuffer();
  try { const h = await crypto.subtle.digest('SHA-256', buf); return [...new Uint8Array(h)].map((x) => x.toString(16).padStart(2, '0')).join(''); }
  catch (e) { let h = 2166136261; const u = new Uint8Array(buf); for (let i = 0; i < u.length; i++) { h ^= u[i]; h = Math.imul(h, 16777619); } return 'fnv' + (h >>> 0).toString(16) + '-' + u.length; }
}
async function toJpeg(f) {
  if (/^image\/(jpeg|png|webp)$/.test(f.type)) return f;
  try {
    const bmp = await loadBitmap(f);
    const c = document.createElement('canvas'); c.width = bmp.width; c.height = bmp.height;
    c.getContext('2d').drawImage(bmp, 0, 0);
    const b = await new Promise((r) => c.toBlob(r, 'image/jpeg', 0.92));
    return b ? new File([b], (f.name || 'photo').replace(/\.\w+$/, '') + '.jpg', { type: 'image/jpeg' }) : null;
  } catch (e) { return null; }
}
let autoSave = false;
async function addFiles(files, auto) {
  const imgs = [];
  for (const f of files) { if (!/^image\//.test(f.type) && !/\.(heic|heif)$/i.test(f.name || '')) continue; const j = await toJpeg(f); if (j) imgs.push(j); }
  if (files.length && !imgs.length) { toast('Не удалось открыть фото. Поддерживаются JPEG, PNG и WebP; снимки HEIC сохраните как JPEG.'); return; }
  for (const f of imgs) {
    const hash = await hashBlob(f);
    const dupe = S.pages.find((p) => p.hash === hash) || Q.find((q) => q.hash === hash);
    if (auto && dupe) { toast('Эта страница уже есть в архиве (' + (dupe.fileName || dupe.file.name) + ') — снимок пропущен.'); continue; }
    Q.push({ id: uid('q'), file: f, hash, dupe: dupe ? (dupe.fileName || dupe.file.name) : null, url: URL.createObjectURL(f), state: 'ready' });
  }
  renderQueue();
  if (auto) {
    if (savingQ) autoSave = true; else saveQueue();
  }
}
function renderQueue() {
  const box = $('#queue'); if (!box) return;
  if (!Q.length) { box.innerHTML = ''; return; }
  box.innerHTML = Q.map((q) => `<div class="qi"><img src="${q.url}" alt=""><div><b>${esc(q.file.name)}</b><div class="small ${q.dupe ? 'down' : 'muted'}">${q.dupe ? 'Эта страница уже загружена (' + esc(q.dupe) + ') — будет пропущена' : (Math.round(q.file.size / 1024) + ' КБ · ' + (q.state === 'saving' ? 'сохранение…' : q.state === 'error' ? 'ошибка: ' + esc(q.err) : 'готово к сохранению'))}</div></div><button class="btn sm ghost x" data-rm="${q.id}" aria-label="Убрать">Убрать</button></div>`).join('') +
    `<div class="row"><button class="btn gold" id="saveQ">Сохранить ${Q.filter((q) => !q.dupe).length} в архив${Store.sample ? ' и распознать' : ''}</button><button class="btn ghost" id="clearQ">Очистить</button></div>`;
  $$('[data-rm]', box).forEach((b) => b.addEventListener('click', () => { const i = Q.findIndex((q) => q.id === b.dataset.rm); if (i >= 0) { URL.revokeObjectURL(Q[i].url); Q.splice(i, 1); } renderQueue(); }));
  $('#clearQ').onclick = () => { Q.splice(0).forEach((q) => URL.revokeObjectURL(q.url)); renderQueue(); };
  $('#saveQ').onclick = saveQueue;
}
let savingQ = false;
async function saveQueue() {
  if (savingQ) return; savingQ = true;
  const btn = $('#saveQ'); if (btn) btn.disabled = true;
  const created = [];
  for (const q of Q.slice()) {
    if (q.dupe) continue;
    q.state = 'saving'; renderQueue();
    const p = { id: uid('p'), kind: 'page', fileName: q.file.name, hash: q.hash, size: q.file.size, uploadedAt: Date.now(), rotation: 0, hintYear: S.ui.hintYear || '', hintText: S.ui.hintText || '', entries: [], status: 'uploaded', log: [{ at: Date.now(), what: 'Фото загружено' }] };
    try {
      await Store.putImage(p, q.file);
      await Store.savePage(p);
      created.push(p);
      Q.splice(Q.indexOf(q), 1); URL.revokeObjectURL(q.url);
    } catch (e) { q.state = 'error'; q.err = e.message || e.code || String(e); }
    renderQueue();
  }
  Q.filter((q) => q.dupe).forEach((q) => { URL.revokeObjectURL(q.url); Q.splice(Q.indexOf(q), 1); });
  savingQ = false;
  if (autoSave && Q.some((q) => !q.dupe && q.state === 'ready')) { autoSave = false; saveQueue(); }
  renderAll();
  if (created.length) toast(`Сохранено страниц: ${created.length}`);
  if (Store.sample) for (const p of created) { await recognize(p).catch(() => {}); }
}

/* ---------- OCR ---------- */
async function loadBitmap(blob) {
  try { return await createImageBitmap(blob, { imageOrientation: 'from-image' }); } catch (e) {
    return await new Promise((res, rej) => { const im = new Image(); im.onload = () => res(im); im.onerror = rej; im.src = URL.createObjectURL(blob); });
  }
}
async function prepImages(blob, rot, maxCount) {
  const bmp = await loadBitmap(blob);
  const w0 = bmp.width, h0 = bmp.height;
  const swap = rot % 180 !== 0;
  const W = swap ? h0 : w0, H = swap ? w0 : h0;
  const full = document.createElement('canvas'); full.width = W; full.height = H;
  const g = full.getContext('2d'); g.translate(W / 2, H / 2); g.rotate((rot * Math.PI) / 180); g.drawImage(bmp, -w0 / 2, -h0 / 2);
  const render = (sx, sy, sw, sh, maxPx) => {
    const sc = Math.min(1, Math.sqrt(maxPx / (sw * sh)));
    const c = document.createElement('canvas'); c.width = Math.round(sw * sc); c.height = Math.round(sh * sc);
    c.getContext('2d').drawImage(full, sx, sy, sw, sh, 0, 0, c.width, c.height);
    return new Promise((r) => c.toBlob(r, 'image/jpeg', 0.92));
  };
  const out = [await render(0, 0, W, H, 1.2e6)];
  if (maxCount >= 3) {
    const ov = 0.08;
    if (H >= W) { out.push(await render(0, 0, W, H * (0.5 + ov), 1.2e6)); out.push(await render(0, H * (0.5 - ov), W, H * (0.5 + ov), 1.2e6)); }
    else { out.push(await render(0, 0, W * (0.5 + ov), H, 1.2e6)); out.push(await render(W * (0.5 - ov), 0, W * (0.5 + ov), H, 1.2e6)); }
  }
  return out;
}
function ocrPrompt(p, n) {
  const inc = Object.entries(C.INCOME_CATS).filter(([k]) => !k.startsWith('unclass')).map(([k, v]) => `${k} — ${v}`).join('; ');
  const exp = Object.entries(C.EXPENSE_CATS).filter(([k]) => !k.startsWith('unclass')).map(([k, v]) => `${k} — ${v}`).join('; ');
  return `Ты — эксперт по распознаванию рукописных финансовых записей на русском языке. Перед тобой фотография страницы тетради учёта бани (бизнес, который проверяют перед покупкой).
${n > 1 ? `Изображение 1 — вся страница; изображения 2 и ${n} — её ${p.rotation % 180 ? 'левая и правая' : 'верхняя и нижняя'} половины крупнее (с перекрытием, не дублируй строки из зоны перекрытия).` : ''}
Задача: точно переписать каждую строку и извлечь финансовые данные.

ЖЁСТКИЕ ПРАВИЛА:
- Ничего не выдумывай. Не достраивай цифры по смыслу. Если цифра читается неоднозначно (например 1 или 7, 3 или 8, 0 или 6), ставь legible=false и опиши варианты в uncertain.
- amount — число как написано (без пробелов), без пересчёта. Если суммы нет или она не читается — null.
- Даты: формат YYYY-MM-DD. Если год не написан, ${p.hintYear ? `используй год ${p.hintYear} и ставь date_inferred=true` : 'ставь date=null, а в date_raw пиши как написано'}. Если дата стоит над группой строк — применяй её ко всем строкам группы и ставь date_inferred=true.
- kind: income (поступление денег), expense (расход), visits (только количество гостей без суммы), total (итог/сумма, записанная в тетради), note (прочее, не деньги).
- category для income: ${inc}. Для expense: ${exp}. Если категория неочевидна — category=null (не угадывай).
- visitors — число гостей/посещений в строке, если указано; regulars — число постоянных гостей, если отдельно отмечено.
- Для total укажи total_scope: income, expense, balance (остаток/прибыль) или visitors.
- confidence — от 0 до 1, насколько ты уверен в строке целиком.
${p.hintText ? `Подсказка владельца тетради о формате: «${p.hintText}».` : ''}

Ответь ТОЛЬКО JSON-объектом:
{"page_date":"YYYY-MM-DD или null","transcription":"построчная расшифровка всей страницы, нечитаемое как [?]","notes":"что важно знать проверяющему","rows":[{"date":"YYYY-MM-DD или null","date_raw":"как написано","date_inferred":false,"text":"строка дословно","kind":"income","category":"visits","amount":12500,"amount_raw":"12 500","visitors":14,"regulars":null,"total_scope":null,"legible":true,"uncertain":"","confidence":0.95}]}`;
}
async function recognize(p) {
  if (!Store.sample) { toast('Распознавание недоступно в этом окне.'); return; }
  if (S.busy.has(p.id)) return;
  const lim = await Store.sample.limits().catch(() => null);
  if (!lim || !lim.images) { toast('Отправка изображений Claude недоступна в этом окне.'); return; }
  const blob = await Store.getImage(p);
  if (!blob) { toast('Не удалось открыть фото страницы.'); return; }
  S.busy.add(p.id); renderAll(); refreshDlg();
  try {
    const imgs = await prepImages(blob, p.rotation || 0, lim.images.maxCount);
    const res = await Store.sample.json(ocrPrompt(p, imgs.length), { images: imgs, modelTier: 'complex' });
    if (!res || !Array.isArray(res.rows)) throw { code: 'invalid_json', message: 'Ответ без списка строк' };
    const page = S.pages.find((x) => x.id === p.id) || p;
    applyOcr(page, res);
    await Store.savePage(page);
    const sim = C.similarPages(allEntries(), page.id);
    if (sim.length) { page.dupOf = sim[0].pageId; await Store.savePage(page); toast('Внимание: страница похожа на уже загруженную — проверьте, не дубликат ли это.'); }
    else toast(`Распознано строк: ${res.rows.length}. Проверьте и подтвердите их.`);
  } catch (e) {
    const m = { not_granted: 'Доступ к Claude не разрешён для этой страницы.', rate_limited: 'Слишком много запросов. Попробуйте позже.', image_rejected: 'Фото не принято: слишком большое или повреждено.', invalid_json: 'Claude вернул неструктурированный ответ. Попробуйте ещё раз.', refused: 'Claude отказался обрабатывать изображение.' };
    toast('Распознавание не удалось: ' + (m[e && e.code] || (e && (e.message || e.code)) || e));
  } finally { S.busy.delete(p.id); renderAll(); refreshDlg(); }
}
function applyOcr(p, res) {
  const keep = (p.entries || []).filter((e) => e.status === 'confirmed' || e.manual || (e.history || []).some((h) => h.field !== 'status'));
  const rows = res.rows.map((r) => {
    const kind = C.KINDS[r.kind] ? r.kind : 'note';
    let category = r.category || null;
    const valid = kind === 'income' ? C.INCOME_CATS : kind === 'expense' ? C.EXPENSE_CATS : null;
    const flags = [];
    if (valid && (!category || !valid[category] || category.startsWith('unclass'))) { category = kind === 'income' ? 'unclassified_in' : 'unclassified_out'; flags.push('no_category'); }
    if (!valid) category = null;
    const date = C.validDate(r.date) ? r.date : null;
    const amount = C.parseNum(r.amount);
    if (r.legible === false) flags.push('illegible');
    if (r.date_inferred) flags.push('date_inferred');
    if (!date && kind !== 'note') flags.push('no_date');
    if ((kind === 'income' || kind === 'expense' || kind === 'total') && amount === null) flags.push('no_amount');
    const conf = isNum(r.confidence) ? r.confidence : 0;
    if (conf < 0.9) flags.push('low_conf');
    const review = flags.length > 0 || kind === 'note';
    return { id: uid('e'), date, dateRaw: r.date_raw || '', kind, category, amount, amountRaw: r.amount_raw || '', visitors: C.parseNum(r.visitors), regulars: C.parseNum(r.regulars),
      totalScope: kind === 'total' ? (['income', 'expense', 'balance', 'visitors'].includes(r.total_scope) ? r.total_scope : 'income') : null,
      text: r.text || '', uncertain: r.uncertain || '', confidence: conf, flags, status: review ? 'review' : 'recognized', source: 'ocr', createdAt: Date.now(), history: [] };
  });
  p.entries = keep.concat(rows);
  p.ocr = { at: Date.now(), transcription: String(res.transcription || ''), notes: String(res.notes || ''), rows: res.rows.length };
  p.ocrAt = Date.now();
  p.pageDate = C.validDate(res.page_date) ? res.page_date : (rows.find((r) => r.date) || {}).date || null;
  p.log = (p.log || []).concat({ at: Date.now(), what: `Распознано строк: ${rows.length}${keep.length ? `, сохранено ранее проверенных: ${keep.length}` : ''}` });
  p.status = 'recognized';
}

/* ---------- page dialog ---------- */
const FLAG_TXT = { illegible: 'неразборчиво', date_inferred: 'дата выведена', no_date: 'нет даты', no_amount: 'нет суммы', low_conf: 'низкая уверенность', no_category: 'категория не определена', edited: 'исправлено вручную', not_in_total: 'не в итоге дня' };
function openPage(id, entryId) {
  S.ui.openPage = id; S.ui.hlEntry = entryId || null;
  const d = $('#pageDlg');
  renderDlg();
  if (!d.open) d.showModal();
  d.onclose = () => { S.ui.openPage = null; };
  if (entryId) setTimeout(() => { const r = d.querySelector(`[data-eid="${CSS.escape(entryId)}"]`); if (r) r.scrollIntoView({ block: 'center' }); }, 50);
}
function refreshDlg() { const d = $('#pageDlg'); if (d.open && !d.contains(document.activeElement && document.activeElement.matches('input,select,textarea') ? document.activeElement : null)) renderDlg(); }
function renderDlg() {
  const d = $('#pageDlg');
  const p = S.pages.find((x) => x.id === S.ui.openPage);
  if (!p) { if (d.open) d.close(); return; }
  const es = allEntries();
  const st = C.pageStatus(p, es);
  const checks = A ? A.checks.filter((c) => c.pageId === p.id) : [];
  const sim = C.similarPages(es, p.id);
  const busy = S.busy.has(p.id);
  const manual = p.kind === 'manual';
  const src = manual ? '' : Store.imgSrc(p);
  const opt = (obj, v) => Object.entries(obj).map(([k, n]) => `<option value="${k}" ${k === v ? 'selected' : ''}>${n}</option>`).join('');
  const rows = (p.entries || []).map((e) => {
    const cats = e.kind === 'income' ? C.INCOME_CATS : e.kind === 'expense' ? C.EXPENSE_CATS : null;
    return `<div class="er ${e.status}${S.ui.hlEntry === e.id ? ' hl' : ''}" data-eid="${esc(e.id)}">
     <div class="raw">${e.text ? `<q>${esc(e.text)}</q>` : ''}${e.amountRaw ? `<span>сумма в тетради: «${esc(e.amountRaw)}»</span>` : ''}${e.dateRaw ? `<span>дата: «${esc(e.dateRaw)}»</span>` : ''}${e.uncertain ? `<span class="flag">${esc(e.uncertain)}</span>` : ''}</div>
     <div class="fs">
      <input type="date" data-f="date" value="${esc(e.date || '')}" aria-label="Дата">
      <select data-f="kind" aria-label="Тип">${opt(C.KINDS, e.kind)}</select>
      ${cats ? `<select data-f="category" aria-label="Категория">${opt(cats, e.category)}</select>` : e.kind === 'total' ? `<select data-f="totalScope" aria-label="Итог чего">${opt({ income: 'Итог доходов', expense: 'Итог расходов', balance: 'Остаток / прибыль', visitors: 'Итог гостей' }, e.totalScope)}</select>` : '<span></span>'}
      <input type="text" inputmode="decimal" data-f="amount" value="${e.amount ?? ''}" placeholder="Сумма" aria-label="Сумма">
      <input type="text" inputmode="numeric" data-f="visitors" value="${e.visitors ?? ''}" placeholder="Гостей" aria-label="Гостей">
     </div>
     <div class="acts"><span class="st ${e.status}">${C.STATUSES[e.status]}</span><span class="flags">${(e.flags || []).map((f) => `<span class="flag">${FLAG_TXT[f] || esc(f)}</span>`).join('')}</span>
      <span style="margin-left:auto" class="row">${e.status !== 'confirmed' ? '<button class="btn sm gold" data-act="confirm">Подтвердить</button>' : '<button class="btn sm ghost" data-act="unconfirm">Снять подтверждение</button>'}${e.status !== 'rejected' ? '<button class="btn sm ghost danger" data-act="reject">Отклонить</button>' : '<button class="btn sm ghost" data-act="restore">Вернуть</button>'}${(e.history || []).length ? `<button class="btn sm ghost" data-act="hist">История ${e.history.length}</button>` : ''}</span></div>
     <div class="hist" hidden>${(e.history || []).slice().reverse().map((h) => `<span>${tsRu(h.at)} · ${esc(fieldName(h.field))}: ${esc(fmtVal(h.from))} → ${esc(fmtVal(h.to))}</span>`).join('')}</div></div>`;
  }).join('');
  const nRec = (p.entries || []).filter((e) => e.status === 'recognized').length;
  d.innerHTML = `<div class="dh"><h2>${esc(manual ? 'Ручные записи ' + (p.year || '') : p.fileName)}</h2>${manual ? '' : `<span class="st ${st}">${busy ? 'Распознаётся…' : ({ uploaded: 'Загружено' }[st] || C.STATUSES[st])}</span>`}
   ${!manual && Store.sample ? `<button class="btn sm ${p.ocrAt ? '' : 'gold'}" id="dOcr" ${busy ? 'disabled' : ''}>${busy ? '<span class="spin"></span> Распознавание…' : p.ocrAt ? 'Распознать заново' : 'Распознать'}</button>` : ''}
   ${manual ? '' : '<button class="btn sm" id="dRot" title="Повернуть фото на 90°">Повернуть</button>'}
   <button class="btn sm" id="dAdd">+ Строка</button>
   ${!manual ? `<button class="btn sm ghost danger" id="dRej">${p.status === 'rejected' ? 'Вернуть страницу' : 'Отклонить страницу'}</button><button class="btn sm ghost danger" id="dDel">Удалить</button>` : ''}
   <button class="btn sm" id="dClose" aria-label="Закрыть">Закрыть</button></div>
  <div class="db"><div class="${manual ? '' : 'split'}">
   ${manual ? '' : `<div><div class="viewer" id="viewer">${src || S.mode === 'local' ? `<img src="${esc(src)}" data-pid="${esc(p.id)}" alt="Фото страницы" style="transform:rotate(${p.rotation || 0}deg)">` : '<p class="muted" style="padding:20px">Фото недоступно</p>'}</div>
    <p class="dim small" style="margin-top:8px">Нажмите на фото для увеличения. Загружено ${p.uploadedAt ? tsRu(p.uploadedAt) : '—'} · ${esc(p.hash ? 'SHA-256 ' + p.hash.slice(0, 12) + '…' : '')}</p>
    ${p.ocr ? `<details style="margin-top:10px"><summary class="muted" style="cursor:pointer;min-height:44px;display:flex;align-items:center">Полная расшифровка страницы</summary><pre class="tr">${esc(p.ocr.transcription)}</pre>${p.ocr.notes ? `<p class="note" style="margin-top:8px">${esc(p.ocr.notes)}</p>` : ''}</details>` : ''}
    ${(p.log || []).length ? `<details><summary class="muted" style="cursor:pointer;min-height:44px;display:flex;align-items:center">Журнал страницы</summary><div class="hist">${p.log.slice().reverse().map((l) => `<span>${tsRu(l.at)} · ${esc(l.what)}</span>`).join('')}</div></details>` : ''}</div>`}
   <div style="display:grid;gap:12px">
    ${sim.length ? `<div class="banner">Похоже на другую страницу (${Math.round(sim[0].similarity * 100)}% совпадений дата+сумма): <a href="#" data-goto="${esc(sim[0].pageId)}">${esc((S.pages.find((x) => x.id === sim[0].pageId) || {}).fileName || '')}</a>. Если это повтор — отклоните одну из страниц.</div>` : ''}
    ${checks.map((c) => `<div class="banner ${c.ok ? 'info' : ''}">${c.ok ? '✓' : '✗'} Итог в тетради${c.date ? ' за ' + dateRu(c.date) : ''} (${({ income: 'доходы', expense: 'расходы', balance: 'остаток', visitors: 'гости' })[c.scope]}): записано ${c.scope === 'visitors' ? intf(c.stated) : money(c.stated)}, сумма ${c.items} строк ${c.scope === 'visitors' ? intf(c.computed) : money(c.computed)}${c.ok ? ' — сходится' : ` — расхождение ${c.scope === 'visitors' ? intf(c.diff) : money(c.diff)}`}</div>`).join('')}
    ${busy ? '<div class="banner info"><span class="spin"></span> Claude читает страницу. Обычно это занимает 30–90 секунд.</div>' : ''}
    ${!p.ocrAt && !manual && !busy ? `<p class="muted">${Store.sample ? 'Страница ещё не распознана. Нажмите «Распознать» или добавьте строки вручную.' : 'Добавьте строки вручную, сверяя с фото.'}</p>` : ''}
    ${nRec ? `<div class="row"><button class="btn sm gold" id="dConfAll">Подтвердить ${nRec} строк без замечаний</button><span class="dim small">Строки с замечаниями подтверждаются по одной</span></div>` : ''}
    <div class="erows">${rows || '<p class="dim">Строк нет.</p>'}</div>
   </div></div></div>`;
  bindDlg(d, p);
}
const fieldName = (f) => ({ date: 'дата', kind: 'тип', category: 'категория', amount: 'сумма', visitors: 'гостей', status: 'статус', totalScope: 'итог', regulars: 'постоянные' }[f] || f);
const fmtVal = (v) => (v === null || v === undefined || v === '' ? '—' : C.STATUSES[v] || C.KINDS[v] || C.INCOME_CATS[v] || C.EXPENSE_CATS[v] || String(v));
function setField(p, e, field, val) {
  if (String(e[field] ?? '') === String(val ?? '')) return false;
  e.history = (e.history || []).concat({ at: Date.now(), field, from: e[field] ?? null, to: val });
  e[field] = val;
  if (field !== 'status') { if (!e.flags.includes('edited')) e.flags.push('edited'); if (e.status === 'confirmed') { e.history.push({ at: Date.now(), field: 'status', from: 'confirmed', to: 'review' }); e.status = 'review'; } }
  e.updatedAt = Date.now();
  return true;
}
function bindDlg(d, p) {
  const save = () => { Store.savePage(p); renderAll(); };
  d.querySelector('#dClose').onclick = () => d.close();
  const ocr = d.querySelector('#dOcr');
  if (ocr) ocr.onclick = async () => {
    if (p.ocrAt && !(await ask('Распознать заново?', 'Неподтверждённые строки будут заменены новым распознаванием. Подтверждённые и исправленные вручную строки сохранятся.', 'Распознать'))) { openPage(p.id); return; }
    if (!d.open) d.showModal();
    recognize(p);
  };
  const rot = d.querySelector('#dRot');
  if (rot) rot.onclick = () => { p.rotation = ((p.rotation || 0) + 90) % 360; p.log = (p.log || []).concat({ at: Date.now(), what: 'Фото повернуто на ' + p.rotation + '°' }); save(); renderDlg(); };
  d.querySelector('#dAdd').onclick = () => {
    p.entries = p.entries || [];
    p.entries.push({ id: uid('e'), date: p.pageDate || null, kind: 'income', category: 'unclassified_in', amount: null, visitors: null, regulars: null, text: '', flags: ['edited'], status: 'review', source: 'manual', manual: true, createdAt: Date.now(), history: [] });
    save(); renderDlg();
    const last = d.querySelector('.er:last-child input'); if (last) last.focus();
  };
  const rej = d.querySelector('#dRej');
  if (rej) rej.onclick = () => { const was = p.status; p.status = p.status === 'rejected' ? (p.ocrAt ? 'recognized' : 'uploaded') : 'rejected'; p.log = (p.log || []).concat({ at: Date.now(), what: was === 'rejected' ? 'Страница возвращена' : 'Страница отклонена' }); if (p.status === 'rejected') for (const e of p.entries) if (e.status !== 'rejected') setField(p, e, 'status', 'rejected'); save(); renderDlg(); };
  const del = d.querySelector('#dDel');
  if (del) del.onclick = async () => {
    d.close();
    if (await ask('Удалить страницу?', `Фото и ${(p.entries || []).length} строк будут удалены без возможности восстановления. Чтобы исключить страницу из расчётов, но сохранить её, используйте «Отклонить страницу».`, 'Удалить навсегда', true)) { await Store.deletePage(p); renderAll(); toast('Страница удалена'); }
    else openPage(p.id);
  };
  const ca = d.querySelector('#dConfAll');
  if (ca) ca.onclick = () => { for (const e of p.entries) if (e.status === 'recognized') setField(p, e, 'status', 'confirmed'); save(); renderDlg(); };
  const goto = d.querySelector('[data-goto]'); if (goto) goto.onclick = (ev) => { ev.preventDefault(); openPage(goto.dataset.goto); };
  const viewer = d.querySelector('#viewer'); if (viewer) viewer.onclick = () => viewer.classList.toggle('zoom');
  $$('.er', d).forEach((row) => {
    const e = p.entries.find((x) => x.id === row.dataset.eid);
    $$('[data-f]', row).forEach((inp) => inp.addEventListener('change', () => {
      const f = inp.dataset.f; let v = inp.value;
      if (f === 'amount' || f === 'visitors') { v = C.parseNum(v); if (inp.value.trim() && v === null) { toast('Не число: ' + inp.value); inp.value = e[f] ?? ''; return; } }
      if (f === 'date') v = v || null;
      if (setField(p, e, f, v)) {
        if (f === 'kind') { e.category = v === 'income' ? 'unclassified_in' : v === 'expense' ? 'unclassified_out' : null; if (v === 'total') e.totalScope = e.totalScope || 'income'; }
        if (f === 'date') e.flags = e.flags.filter((x) => x !== 'no_date' && x !== 'date_inferred');
        if (f === 'amount') e.flags = e.flags.filter((x) => x !== 'no_amount' && x !== 'illegible');
        if (f === 'category') e.flags = e.flags.filter((x) => x !== 'no_category');
        Store.savePage(p); renderAll();
        if (f === 'kind') renderDlg(); else patchRow(row, e);
      }
    }));
    $$('[data-act]', row).forEach((b) => b.addEventListener('click', () => {
      const a = b.dataset.act;
      if (a === 'hist') { row.querySelector('.hist').hidden = !row.querySelector('.hist').hidden; return; }
      if (a === 'confirm') {
        if ((e.kind === 'income' || e.kind === 'expense') && (!C.validDate(e.date) || e.amount === null)) { toast('Для подтверждения нужны дата и сумма.'); return; }
        setField(p, e, 'status', 'confirmed'); e.flags = e.flags.filter((x) => x === 'edited');
      }
      if (a === 'unconfirm') setField(p, e, 'status', 'review');
      if (a === 'reject') setField(p, e, 'status', 'rejected');
      if (a === 'restore') setField(p, e, 'status', 'review');
      save(); renderDlg();
    }));
  });
}
function patchRow(row, e) {
  row.className = 'er ' + e.status;
  const st = row.querySelector('.st'); st.className = 'st ' + e.status; st.textContent = C.STATUSES[e.status];
  row.querySelector('.flags').innerHTML = (e.flags || []).map((f) => `<span class="flag">${FLAG_TXT[f] || esc(f)}</span>`).join('');
}

/* ---------- journal ---------- */
function vJournal() {
  const el = $('#v-journal');
  const u = S.ui;
  const pageName = new Map(S.pages.map((p) => [p.id, p.kind === 'manual' ? 'Ручной ввод' : p.fileName]));
  let rows = A.entries.slice();
  const qq = u.jq.trim().toLowerCase();
  if (qq) rows = rows.filter((e) => [e.text, e.date, e.amount, catName(e.kind, e.category), e.uncertain, pageName.get(e.pageId)].join(' ').toLowerCase().includes(qq));
  if (u.jYear) rows = rows.filter((e) => (e.date || '').startsWith(u.jYear));
  if (u.jKind) rows = rows.filter((e) => e.kind === u.jKind);
  if (u.jCat) rows = rows.filter((e) => e.category === u.jCat);
  if (u.jStatus) rows = rows.filter((e) => e.status === u.jStatus);
  const sk = u.jSort.k, sd = u.jSort.d;
  const val = (e) => (sk === 'amount' || sk === 'visitors' ? (isNum(e[sk]) ? e[sk] : -Infinity) : sk === 'category' ? catName(e.kind, e.category) : (e[sk] || ''));
  rows.sort((a, b) => { const x = val(a), y = val(b); return (x < y ? -1 : x > y ? 1 : 0) * sd; });
  const per = 100, pages = Math.max(1, Math.ceil(rows.length / per));
  u.jPage = Math.min(u.jPage, pages - 1);
  const view = rows.slice(u.jPage * per, u.jPage * per + per);
  const sumInc = rows.filter((e) => e.kind === 'income' && e.status !== 'rejected').reduce((a, e) => a + (e.amount || 0), 0);
  const sumExp = rows.filter((e) => e.kind === 'expense' && e.status !== 'rejected').reduce((a, e) => a + (e.amount || 0), 0);
  const th = (k, n, cls = '') => `<th class="s ${cls}" data-sort="${k}">${n}${sk === k ? (sd > 0 ? ' ↑' : ' ↓') : ''}</th>`;
  const yearsOpt = [...new Set(A.entries.map((e) => (e.date || '').slice(0, 4)).filter(Boolean))].sort();
  const allCats = Object.assign({}, ...Object.entries(C.INCOME_CATS).map(([k, v]) => ({ [k]: 'Доход: ' + v })), ...Object.entries(C.EXPENSE_CATS).map(([k, v]) => ({ [k]: 'Расход: ' + v })));
  const sel = (id, cur, obj, all) => `<select id="${id}" aria-label="${all}"><option value="">${all}</option>${Object.entries(obj).map(([k, v]) => `<option value="${k}" ${k === cur ? 'selected' : ''}>${v}</option>`).join('')}</select>`;
  const focusId = document.activeElement && el.contains(document.activeElement) ? document.activeElement.id : null;
  const caret = focusId === 'jq' ? document.activeElement.selectionStart : null;
  if (u.jHist) { el.innerHTML = journalHistory(); bindJournalTop(el); return; }
  el.innerHTML = `<div class="row" style="justify-content:space-between"><div><h1>Журнал записей</h1><p class="muted" style="margin-top:8px">Все строки из всех страниц, включая неподтверждённые и отклонённые</p></div><div class="row"><button class="btn" id="jHistBtn">История исправлений</button><button class="btn gold" id="jAdd">+ Запись вручную</button></div></div>
  <div class="panel"><div class="row">
   <input type="search" id="jq" placeholder="Поиск по тексту, сумме, дате" value="${esc(u.jq)}" style="flex:1 1 220px">
   ${sel('jYear', u.jYear, Object.fromEntries(yearsOpt.map((y) => [y, y])), 'Все годы')}
   ${sel('jKind', u.jKind, C.KINDS, 'Все типы')}
   ${sel('jCat', u.jCat, allCats, 'Все категории')}
   ${sel('jStatus', u.jStatus, C.STATUSES, 'Все статусы')}
  </div>
  <p class="small muted">Найдено ${rows.length} · доходы ${money(sumInc)} · расходы ${money(sumExp)} (без отклонённых)</p>
  <div class="scroll"><table class="stack"><thead><tr>${th('date', 'Дата')}${th('kind', 'Тип')}${th('category', 'Категория')}${th('amount', 'Сумма', 'n')}${th('visitors', 'Гостей', 'n')}<th>Запись в тетради</th>${th('status', 'Статус')}<th>Источник</th></tr></thead><tbody>
  ${view.map((e) => `<tr class="click" data-p="${esc(e.pageId)}" data-e="${esc(e.id)}"><td>${dateRu(e.date)}</td><td>${C.KINDS[e.kind]}</td><td>${esc(catName(e.kind, e.category))}</td><td class="n">${e.amount !== null && e.amount !== undefined ? money(e.amount) : '—'}</td><td class="n">${intf(e.visitors)}</td><td>${esc(e.text)}${(e.flags || []).filter((f) => f !== 'edited').length ? ' <span class="flag">⚠</span>' : ''}</td><td><span class="st ${e.status}">${C.STATUSES[e.status]}</span></td><td class="small muted">${esc(pageName.get(e.pageId) || '')}</td></tr>`).join('') || '<tr><td colspan="8" class="dim">Записей нет</td></tr>'}
  </tbody></table></div>
  ${pages > 1 ? `<div class="row"><button class="btn sm" id="jPrev" ${u.jPage ? '' : 'disabled'}>Назад</button><span class="small muted">Стр. ${u.jPage + 1} из ${pages}</span><button class="btn sm" id="jNext" ${u.jPage < pages - 1 ? '' : 'disabled'}>Далее</button></div>` : ''}</div>`;
  bindJournalTop(el);
  const q = $('#jq');
  q.oninput = () => { u.jq = q.value; u.jPage = 0; vJournal(); };
  for (const id of ['jYear', 'jKind', 'jCat', 'jStatus']) $('#' + id).onchange = (ev) => { u[id] = ev.target.value; u.jPage = 0; vJournal(); };
  $$('[data-sort]', el).forEach((t) => t.addEventListener('click', () => { if (u.jSort.k === t.dataset.sort) u.jSort.d *= -1; else u.jSort = { k: t.dataset.sort, d: 1 }; vJournal(); }));
  $$('tr[data-p]', el).forEach((r) => r.addEventListener('click', () => openPage(r.dataset.p, r.dataset.e)));
  const pv = $('#jPrev'), nx = $('#jNext');
  if (pv) pv.onclick = () => { u.jPage--; vJournal(); };
  if (nx) nx.onclick = () => { u.jPage++; vJournal(); };
  if (focusId) { const f = $('#' + focusId); if (f) { f.focus(); if (caret !== null) f.setSelectionRange(caret, caret); } }
}
function bindJournalTop(el) {
  const hb = $('#jHistBtn', el); if (hb) hb.onclick = () => { S.ui.jHist = !S.ui.jHist; vJournal(); };
  const ad = $('#jAdd', el); if (ad) ad.onclick = manualEntryDlg;
}
function journalHistory() {
  const items = [];
  for (const p of S.pages) for (const e of p.entries || []) for (const h of e.history || []) items.push({ h, e, p });
  items.sort((a, b) => b.h.at - a.h.at);
  return `<div class="row" style="justify-content:space-between"><div><h1>История исправлений</h1><p class="muted" style="margin-top:8px">${items.length} изменений · кто и когда менял распознанные данные</p></div><button class="btn" id="jHistBtn">К журналу</button></div>
  <div class="panel"><div class="scroll"><table class="stack"><thead><tr><th>Когда</th><th>Запись</th><th>Поле</th><th>Было</th><th>Стало</th><th>Страница</th></tr></thead><tbody>
  ${items.slice(0, 500).map(({ h, e, p }) => `<tr class="click" data-p="${esc(p.id)}" data-e="${esc(e.id)}"><td>${tsRu(h.at)}</td><td>${dateRu(e.date)} ${esc(e.text || '')}</td><td>${esc(fieldName(h.field))}</td><td>${esc(fmtVal(h.from))}</td><td>${esc(fmtVal(h.to))}</td><td class="small muted">${esc(p.kind === 'manual' ? 'Ручной ввод' : p.fileName)}</td></tr>`).join('') || '<tr><td colspan="6" class="dim">Исправлений пока нет</td></tr>'}
  </tbody></table></div></div>`;
}
function manualEntryDlg() {
  const d = $('#smallDlg');
  const opt = (obj) => Object.entries(obj).map(([k, v]) => `<option value="${k}">${v}</option>`).join('');
  d.innerHTML = `<div class="dh"><h2>Запись вручную</h2></div><form class="db" id="mf">
   <p class="muted small">Для данных, которых нет на фото: квитанции, слова продавца, выписки. Источник отметится как «Ручной ввод».</p>
   <label class="field">Дата<input type="date" id="mDate" required value="${todayStr()}"></label>
   <label class="field">Тип<select id="mKind">${opt({ income: 'Доход', expense: 'Расход', visits: 'Посещения (кол-во)' })}</select></label>
   <label class="field">Категория<select id="mCat">${opt(C.INCOME_CATS)}</select></label>
   <label class="field">Сумма<input type="text" inputmode="decimal" id="mAmt"></label>
   <label class="field">Гостей<input type="text" inputmode="numeric" id="mVis"></label>
   <label class="field">Описание и источник<input type="text" id="mTxt" placeholder="напр. квитанция за свет, март"></label>
   <label class="field">Статус<select id="mSt"><option value="confirmed">Подтверждено (сверено с документом)</option><option value="review">Ожидает проверки</option></select></label>
   <div class="row" style="justify-content:flex-end"><button type="button" class="btn" id="mCancel">Отмена</button><button class="btn gold">Добавить</button></div></form>`;
  const kind = $('#mKind', d), cat = $('#mCat', d);
  kind.onchange = () => { cat.innerHTML = opt(kind.value === 'expense' ? C.EXPENSE_CATS : C.INCOME_CATS); cat.disabled = kind.value === 'visits'; };
  $('#mCancel', d).onclick = () => d.close();
  $('#mf', d).onsubmit = async (ev) => {
    ev.preventDefault();
    const date = $('#mDate', d).value, amount = C.parseNum($('#mAmt', d).value), visitors = C.parseNum($('#mVis', d).value);
    if (!C.validDate(date)) { toast('Укажите дату'); return; }
    if (kind.value !== 'visits' && amount === null) { toast('Укажите сумму'); return; }
    const y = date.slice(0, 4);
    let p = S.pages.find((x) => x.id === 'manual-' + y);
    if (!p) p = { id: 'manual-' + y, kind: 'manual', year: y, fileName: 'Ручной ввод ' + y, entries: [], uploadedAt: Date.now() };
    p.entries.push({ id: uid('e'), date, kind: kind.value, category: kind.value === 'visits' ? null : cat.value, amount, visitors, regulars: null, text: $('#mTxt', d).value, flags: [], status: $('#mSt', d).value, source: 'manual', manual: true, createdAt: Date.now(), history: [{ at: Date.now(), field: 'status', from: null, to: $('#mSt', d).value }] });
    d.close(); await Store.savePage(p); renderAll(); toast('Запись добавлена');
  };
  d.showModal();
}

/* ---------- invest ---------- */
function investBaseS() {
  const s = A.all.s;
  if (S.ui.investBase !== 'last12') return s;
  const act = s.month.filter((m) => m.profitStatus === 'actual');
  return Object.assign({}, s, { month: act.slice(-12) });
}
function vInvest() {
  const el = $('#v-invest');
  const st = S.settings;
  const s = investBaseS();
  const inv = C.investment(A.all.k, s, st);
  const risks = A.all.risks;
  const high = risks.filter((r) => r.level === 'high').length;
  let verdict;
  if (!inv.ok || inv.months < 6) verdict = ['na', 'Недостаточно данных для вывода', `Полных месяцев (с доходами и расходами): ${inv.months || 0}. Для обоснованной оценки нужно минимум 6, лучше 12+ месяцев подтверждённых данных.`];
  else if (inv.adjMonthly <= 0) verdict = ['bad', 'По записям бизнес не приносит прибыли', 'Скорректированная на резерв на ремонт среднемесячная прибыль не положительна.'];
  else if (!isNum(inv.paybackAdjMonths)) verdict = ['mid', 'Укажите цену покупки', 'Без цены нельзя оценить окупаемость. Ориентир цены — ниже.'];
  else {
    const y = inv.paybackAdjMonths / 12;
    verdict = y <= 3 && high <= 1 ? ['good', `Окупаемость ${nf1.format(y)} г. — привлекательно при подтверждении данных`, 'Перед сделкой сверьте выручку с кассой или выписками и запросите документы по расходам, которых нет в тетради.']
      : y <= 5 ? ['mid', `Окупаемость ${nf1.format(y)} г. — приемлемо, но с оговорками`, `Высоких рисков: ${high}. Используйте их как аргументы для снижения цены.`]
        : ['bad', `Окупаемость ${nf1.format(y)} г. — дорого для такого бизнеса`, 'При заявленной цене вложения возвращаются слишком долго. Ориентир цены — ниже.'];
  }
  const inp = (id, label, v, suf, ph = '') => `<label class="field">${label}<span class="row" style="gap:6px;flex-wrap:nowrap"><input type="text" inputmode="decimal" id="${id}" value="${v ?? ''}" placeholder="${ph}" style="width:100%">${suf ? `<span class="muted">${suf}</span>` : ''}</span></label>`;
  const sc = inv.scenarios || {};
  const scRow = (label, f) => `<tr><td>${label}</td>${['pessimistic', 'realistic', 'optimistic'].map((k) => `<td class="n">${sc[k] ? f(sc[k]) : '—'}</td>`).join('')}</tr>`;
  el.innerHTML = `<div><h1>Стоит ли покупать?</h1><p class="muted" style="margin-top:8px">Инвестиционный аудит на основе подтверждённых записей тетради. Историческая прибыль не гарантирует будущих доходов.</p></div>
  <div class="verdict ${verdict[0]}"><span class="small muted">Предварительный сигнал по данным, не инвестиционная рекомендация</span><h2>${esc(verdict[1])}</h2><p class="muted">${esc(verdict[2])}</p></div>
  <div class="panel"><header><h3>Параметры сделки</h3><div class="seg" role="group" aria-label="База расчёта"><button data-ib="all" aria-pressed="${S.ui.investBase === 'all'}">Все полные месяцы</button><button data-ib="last12" aria-pressed="${S.ui.investBase === 'last12'}">Последние 12</button></div></header>
   <div class="grid">${inp('iPrice', 'Цена покупки', st.purchasePrice, cur(), 'запрашиваемая цена')}${inp('iExtra', 'Доп. инвестиции (ремонт, оборудование)', st.extraInvest, cur(), '0')}${inp('iRes', 'Резерв на ремонт', st.repairReservePct, '% выручки')}
   ${inp('iM', 'Мультипликаторы оценки (годовая прибыль ×)', st.multiples.join(' / '), '')}</div>
   <div class="grid">${['pessimistic', 'realistic', 'optimistic'].map((k) => `<div class="field"><b style="color:var(--ink)">${{ pessimistic: 'Пессимистичный', realistic: 'Реалистичный', optimistic: 'Оптимистичный' }[k]}</b><span class="row" style="gap:6px">выручка, %<input type="text" inputmode="decimal" data-sc="${k}" data-sf="rev" value="${st.scenarios[k].rev}" style="width:84px" aria-label="Изменение выручки, %">расходы, %<input type="text" inputmode="decimal" data-sc="${k}" data-sf="cost" value="${st.scenarios[k].cost}" style="width:84px" aria-label="Изменение расходов, %"></span></div>`).join('')}</div>
  </div>
  ${inv.ok ? `<div class="grid">
   ${kpi({ label: 'Реальная среднемесячная прибыль', value: money(inv.monthlyProfit), tag: 'fact', hero: true, sub: `Среднее по ${inv.months} полным мес. · разброс ±${money(inv.profitSd)}` })}
   ${kpi({ label: 'Средняя годовая прибыль', value: money(inv.annualProfit), tag: 'est', sub: 'Среднемесячная × 12' })}
   ${kpi({ label: 'Резерв на ремонт', value: money(inv.reserve), tag: 'est', sub: `${st.repairReservePct}% от средней выручки ${money(inv.avgRevenue)} в мес.` })}
   ${kpi({ label: 'Прибыль после резерва', value: money(inv.adjMonthly), tag: 'est', sub: `В год: ${money(inv.adjAnnual)}` })}
   ${kpi({ label: 'Срок окупаемости', value: years(inv.paybackMonths), tag: isNum(inv.paybackMonths) ? 'est' : 'na', na: !isNum(inv.paybackMonths), sub: 'Стоимость покупки / Среднемесячная чистая прибыль' })}
   ${kpi({ label: 'Окупаемость всех вложений', value: years(inv.paybackAdjMonths), tag: isNum(inv.paybackAdjMonths) ? 'est' : 'na', na: !isNum(inv.paybackAdjMonths), sub: `(Цена + доп. инвестиции = ${money(inv.totalInvest)}) / прибыль после резерва` })}
   ${kpi({ label: 'Годовая доходность', value: pctf(inv.roi), tag: isNum(inv.roi) ? 'est' : 'na', na: !isNum(inv.roi), sub: 'Годовая чистая прибыль после резерва / Общие инвестиции × 100%' })}
   ${kpi({ label: 'Точка безубыточности', value: inv.beRevenue === null ? '—' : money(inv.beRevenue) + '<span class="small muted"> / мес.</span>', tag: inv.beRevenue === null ? 'na' : 'est', na: inv.beRevenue === null, sub: inv.beRevenue === null ? 'В тетради нет постоянных расходов (зарплаты, налоги, обслуживание) — точку безубыточности определить нельзя' : `Пост. расходы ${money(inv.fixed)} / (1 − доля перем. ${pctf(inv.varRatio * 100, 0)})${isNum(inv.beVisitors) ? ` ≈ ${intf(inv.beVisitors)} гостей в мес.` : ''}${isNum(inv.safetyMargin) ? ` · запас прочности ${pctf(inv.safetyMargin, 0)}` : ''}` })}
   ${kpi({ label: 'Необходимые доп. инвестиции', value: inv.extra ? money(inv.extra) : '—', tag: inv.extra ? 'est' : 'na', na: !inv.extra, sub: inv.extra ? 'Указано вами' : 'Оцените после осмотра: кровля, печи, вентиляция, сети' })}
  </div>
  <div class="g2">
   <div class="panel"><header><h3>Сценарии</h3><p>Изменение к среднему месяцу</p></header><div class="scroll"><table><thead><tr><th></th><th class="n">Пессим.</th><th class="n">Реалист.</th><th class="n">Оптим.</th></tr></thead><tbody>
    ${scRow('Выручка в мес.', (x) => money(x.rev))}${scRow('Расходы в мес.', (x) => money(x.exp))}${scRow('Прибыль в мес. (после резерва)', (x) => `<b class="${x.monthly < 0 ? 'down' : ''}">${money(x.monthly)}</b>`)}${scRow('Окупаемость покупки', (x) => years(x.paybackMonths))}${scRow('Окупаемость всех вложений', (x) => years(x.paybackAllMonths))}${scRow('Годовая доходность', (x) => pctf(x.roi))}
   </tbody></table></div></div>
   <div class="panel"><header><h3>Сколько можно предложить</h3><p>Годовая прибыль после резерва × мультипликатор − доп. инвестиции</p></header>
    <div class="bars">${inv.valuation.map((v) => { const mx = Math.max(1, ...inv.valuation.map((x) => x.value || 0)); return `<div class="b"><span>× ${nf1.format(v.multiple)} (${['консервативно', 'рыночно', 'верхняя граница'][inv.valuation.indexOf(v)] || ''})</span><span class="t"><i style="width:${v.value ? (v.value / mx) * 100 : 0}%"></i></span><span class="n"><b>${moneyC(v.value)}</b></span></div>`; }).join('')}</div>
    ${isNum(inv.price) ? `<p class="note">Запрашиваемая цена ${money(inv.price)} = ${nf1.format(inv.price / Math.max(1, inv.adjAnnual))} годовых прибылей после резерва.</p>` : ''}
    <p class="note">Малый офлайн-бизнес обычно оценивают в 2–4 годовых прибыли. Это ориентир для переговоров, а не оценка независимого оценщика; недвижимость и земля оцениваются отдельно.</p></div>
  </div>` : `<div class="panel"><p class="muted">Нет ни одного месяца, где подтверждены и доходы, и расходы, — прибыль, окупаемость и доходность не рассчитываются. ${A.all.k.revenue !== null ? `Подтверждённая выручка: ${money(A.all.k.revenue)}.` : ''}</p></div>`}
  ${risksPanel(risks, 'Риски приобретения')}
  <p class="note">Формулы: Окупаемость = Стоимость покупки / Среднемесячная чистая прибыль. Годовая доходность = Годовая чистая прибыль / Общие инвестиции × 100%. Точка безубыточности = Постоянные расходы / (1 − Переменные расходы / Выручка); переменные статьи настраиваются в разделе «Данные». Все показатели основаны на тетради продавца и должны быть подтверждены документами.</p>`;
  const num = (id) => C.parseNum($('#' + id).value);
  const upd = () => {
    st.purchasePrice = num('iPrice'); st.extraInvest = num('iExtra'); st.repairReservePct = num('iRes') ?? 0;
    const m = $('#iM').value.split(/[\/;\s]+/).map(C.parseNum).filter((x) => x && x > 0); if (m.length) st.multiples = m.slice(0, 4);
    $$('[data-sc]', el).forEach((i) => { const v = C.parseNum(i.value); st.scenarios[i.dataset.sc][i.dataset.sf] = v ?? 0; });
    Store.saveSettings(); analyze(); vInvest();
  };
  $$('input', el).forEach((i) => i.addEventListener('change', upd));
  $$('[data-ib]', el).forEach((b) => b.addEventListener('click', () => { S.ui.investBase = b.dataset.ib; saveUi(); vInvest(); }));
}

/* ---------- analyst ---------- */
const QUESTIONS = [
  'Сколько баня заработала за 2024 год?', 'Какая неделя была самой прибыльной?', 'Сколько чистой прибыли в месяц?', 'Какие расходы растут?',
  'В какие месяцы больше посетителей?', 'Сколько можно предложить за баню?', 'За сколько лет она окупится?', 'Какие финансовые риски обнаружены?', 'Какие данные нужно дополнительно проверить?'
];
function srcTxt(a) { const pages = new Set(C.select(a.entries, { includeUnconfirmed: S.ui.incl }).map((e) => e.pageId)).size; return `${C.select(a.entries, { includeUnconfirmed: S.ui.incl }).length} ${S.ui.incl ? 'записей (вкл. неподтверждённые)' : 'подтверждённых записей'} с ${pages} страниц тетради`; }
function localAnswer(i) {
  const a = A.all, k = a.k, inv = C.investment(k, investBaseS(), S.settings);
  const src = srcTxt(a);
  switch (i) {
    case 0: {
      const y = '2024';
      const kk = C.kpis(a.entries, S.settings, { includeUnconfirmed: S.ui.incl, year: y });
      if (!kk.entryCount) return { body: `За ${y} год подтверждённых записей нет — ответить нельзя.`, period: y, formula: '—', source: src };
      return { body: `Выручка за ${y}: ${money(kk.revenue)} (записи за ${kk.incDays} дн., ${pctf(kk.coverage * 100, 0)} дней периода).\nЗаписанные расходы: ${money(kk.expenses)}.\nЧистая прибыль по ${kk.actualMonths} полным месяцам: ${money(kk.netProfitActual)}${kk.margin !== null ? ` (рентабельность ${pctf(kk.margin)})` : ''}.\nРасчётная прибыль за весь год (выручка − все записанные расходы): ${money(kk.estProfit)}.${kk.partialMonths.length ? `\nНеполные месяцы: ${kk.partialMonths.map((m) => C.labelOf('month', m)).join(', ')} — реальная выручка года может быть выше.` : ''}`, period: periodTxt(kk.period), formula: 'Выручка = Σ подтверждённых доходов; Прибыль = Выручка − Расходы по месяцам, где записаны и доходы, и расходы', source: src };
    }
    case 1: {
      const b = a.ex.bestWeekProfit, r = a.ex.bestWeekRevenue;
      if (!b && !r) return { body: 'Недельных данных нет.', period: '—', formula: '—', source: src };
      return { body: (b ? `Самая прибыльная неделя: ${b.label} — прибыль ${money(b.profit)} (выручка ${money(b.revenue)}, расходы ${money(b.expenses)}).` : 'Нет недель, где записаны и доходы, и расходы.') + (r ? `\nЛучшая неделя по выручке: ${r.label} — ${money(r.revenue)}.` : '') + '\nОговорка: расходы часто записываются раз в месяц, поэтому прибыль отдельной недели условна.', period: periodTxt(k.period), formula: 'Прибыль недели = Σ доходов − Σ расходов с датами этой ISO-недели', source: src };
    }
    case 2:
      if (!inv.ok) return { body: 'Нет месяцев, где подтверждены и доходы, и расходы, — чистую прибыль в месяц определить нельзя.', period: periodTxt(k.period), formula: '—', source: src };
      return { body: `Средняя чистая прибыль: ${money(inv.monthlyProfit)} в месяц (по ${inv.months} полным мес.; разброс ±${money(inv.profitSd)}).\nС учётом резерва на ремонт ${S.settings.repairReservePct}%: ${money(inv.adjMonthly)} в месяц.\nУбыточных месяцев: ${inv.lossMonths}.`, period: S.ui.investBase === 'last12' ? 'последние 12 полных месяцев' : periodTxt(k.period), formula: 'Σ(Выручка − Расходы) полных месяцев / число полных месяцев', source: src };
    case 3: {
      const t = a.trends.filter((x) => x.trend !== null);
      if (!t.length) return { body: 'Для оценки роста расходов нужны данные минимум за два года.', period: periodTxt(k.period), formula: '—', source: src };
      return { body: t.map((x) => `${x.label}: ${x.trend >= 0 ? '+' : ''}${nf1.format(x.trend)}% (в мес.: ${x.perYear.filter((p) => p.monthlyAvg !== null).map((p) => p.year + ' — ' + money(p.monthlyAvg)).join(', ')})`).join('\n'), period: periodTxt(k.period), formula: 'Среднемесячные расходы статьи: последний год к предыдущему, %', source: src };
    }
    case 4: {
      const v = a.seas.filter((x) => x.avgVisitors !== null).sort((x, y) => y.avgVisitors - x.avgVisitors);
      if (!v.length) return { body: 'В записях нет количества посетителей.', period: '—', formula: '—', source: src };
      return { body: 'Больше всего гостей в среднем:\n' + v.slice(0, 4).map((x) => `${x.name}: ${intf(x.avgVisitors)} (лет с данными: ${x.years})`).join('\n') + (v.length > 4 ? '\nМеньше всего: ' + v.slice(-2).map((x) => `${x.name} — ${intf(x.avgVisitors)}`).join(', ') : ''), period: periodTxt(k.period), formula: 'Среднее число гостей календарного месяца по всем годам', source: src };
    }
    case 5:
      if (!inv.ok || inv.adjMonthly <= 0) return { body: 'Прибыль по подтверждённым данным не положительна или не определена — обоснованную цену рассчитать нельзя.', period: periodTxt(k.period), formula: '—', source: src };
      return { body: inv.valuation.map((v) => `× ${v.multiple}: ${money(v.value)}`).join('\n') + `\nОриентир: годовая прибыль после резерва ${money(inv.adjAnnual)}.${inv.months < 12 ? `\nВнимание: расчёт по ${inv.months} мес. — данных меньше года.` : ''}\nТорг: используйте риски из раздела «Стоит ли покупать?».`, period: S.ui.investBase === 'last12' ? 'последние 12 полных месяцев' : periodTxt(k.period), formula: 'Цена = Годовая прибыль после резерва × мультипликатор − доп. инвестиции', source: src };
    case 6:
      if (!isNum(inv.price)) return { body: 'Укажите цену покупки в разделе «Стоит ли покупать?».', period: '—', formula: 'Окупаемость = Стоимость покупки / Среднемесячная чистая прибыль', source: src };
      if (!inv.ok || inv.monthlyProfit <= 0) return { body: 'Прибыль не положительна или не определена — бизнес не окупается по данным тетради.', period: periodTxt(k.period), formula: '—', source: src };
      return { body: `Окупаемость покупки: ${years(inv.paybackMonths)}.\nС учётом доп. инвестиций и резерва на ремонт: ${years(inv.paybackAdjMonths)}.\nПессимистичный сценарий: ${years(inv.scenarios.pessimistic.paybackAllMonths)}; оптимистичный: ${years(inv.scenarios.optimistic.paybackAllMonths)}.`, period: S.ui.investBase === 'last12' ? 'последние 12 полных месяцев' : periodTxt(k.period), formula: 'Стоимость покупки / Среднемесячная чистая прибыль', source: src };
    case 7: return { body: a.risks.map((r) => `[${r.level === 'high' ? 'высокий' : r.level === 'mid' ? 'средний' : 'низкий'}] ${r.title}: ${r.detail}`).join('\n'), period: periodTxt(k.period), formula: 'Правила проверки данных и показателей', source: src };
    case 8: {
      const q = a.q; const bad = a.checks.filter((c) => !c.ok);
      const lines = [];
      if (q.by.review) lines.push(`${q.by.review} строк ожидают проверки (неразборчиво, нет даты или категории).`);
      if (q.by.recognized) lines.push(`${q.by.recognized} строк распознаны без замечаний, но не подтверждены.`);
      if (bad.length) lines.push(`${bad.length} итогов в тетради не сходятся с суммой строк: ` + bad.slice(0, 5).map((c) => `${dateRu(c.date)} (${money(c.diff)})`).join(', '));
      if (a.dupes.length) lines.push(`${a.dupes.length} возможных повторов «дата + сумма» на разных страницах.`);
      if (k.partialMonths.length) lines.push(`Неполные месяцы: ${k.partialMonths.map((m) => C.labelOf('month', m)).join(', ')}.`);
      for (const m of a.missing) lines.push(`${m.label}: нет записей в ${m.missing.map((x) => C.labelOf('month', x)).join(', ')}.`);
      const absent = ['salary', 'taxes', 'electricity', 'water', 'gas'].filter((c) => !k.expenseByCat[c]);
      if (absent.length) lines.push('Запросить у продавца документы: ' + absent.map((c) => C.EXPENSE_CATS[c].toLowerCase()).join(', ') + '.');
      lines.push('Сверить 2–3 месяца с банковскими выписками или кассой.');
      return { body: lines.join('\n'), period: 'все данные', formula: 'Статусы записей, проверки итогов, поиск дубликатов и пропусков', source: src };
    }
  }
}
function vAnalyst() {
  const el = $('#v-analyst');
  if (!el.querySelector('#chatLog')) {
    el.innerHTML = `<div><h1>AI-финансовый аналитик</h1><p class="muted" style="margin-top:8px">Отвечает только по загруженным ${S.ui.incl ? 'данным (включая неподтверждённые — переключатель сверху)' : 'и подтверждённым данным'}. В каждом ответе — период, формула и источник.</p></div>
    <div class="panel"><div class="chips" id="chips">${QUESTIONS.map((q, i) => `<button data-q="${i}">${q}</button>`).join('')}</div>
    <form class="ask" id="askF"><input type="text" id="askIn" placeholder="${Store.sample ? 'Свой вопрос о финансах бани…' : 'Свободные вопросы работают, когда страница открыта в Claude'}" ${Store.sample ? '' : 'disabled'} aria-label="Вопрос"><button class="btn gold" id="askB" ${Store.sample ? '' : 'disabled'}>Спросить</button></form>
    <p class="dim small">Быстрые вопросы считаются прямо здесь по формулам системы. Свободные вопросы отправляются Claude вместе со сводкой подтверждённых показателей.</p></div>
    <div class="log" id="chatLog"></div>`;
    $$('[data-q]', el).forEach((b) => b.addEventListener('click', () => { const i = Number(b.dataset.q); analyze(); pushMsg(QUESTIONS[i], localAnswer(i)); }));
    $('#askF').onsubmit = (e) => { e.preventDefault(); const v = $('#askIn').value.trim(); if (v) { $('#askIn').value = ''; askClaude(v); } };
  } else {
    const dis = !Store.sample; $('#askIn').disabled = dis; $('#askB').disabled = dis;
  }
}
function pushMsg(q, a) {
  const log = $('#chatLog');
  const qd = document.createElement('div'); qd.className = 'msg q'; qd.textContent = q;
  const ad = document.createElement('div'); ad.className = 'msg a';
  ad.innerHTML = '<div class="body"></div><div class="meta"><span><b>Период:</b> <span class="mp"></span></span><span><b>Формула:</b> <span class="mf"></span></span><span><b>Источник:</b> <span class="ms"></span></span></div>';
  ad.querySelector('.body').textContent = a.body; ad.querySelector('.mp').textContent = a.period; ad.querySelector('.mf').textContent = a.formula; ad.querySelector('.ms').textContent = a.source;
  log.prepend(ad); log.prepend(qd);
  return ad;
}
function aiContext() {
  const a = A.all, k = a.k;
  const inv = C.investment(k, investBaseS(), S.settings);
  const r0 = (v) => (isNum(v) ? Math.round(v) : null);
  return JSON.stringify({
    валюта: cur(), режим: S.ui.incl ? 'включая неподтверждённые' : 'только подтверждённые',
    период: k.period, полнота_дней: k.coverage, итоги: { выручка: k.revenue, расходы: k.expenses, прибыль_полные_мес: k.netProfitActual, полных_мес: k.actualMonths, всего_мес: k.monthsTotal, рентабельность: k.margin, ср_день: r0(k.avgDay), ср_неделя: r0(k.avgWeek), ср_мес: r0(k.avgMonth), гостей: k.visitors, ср_чек: r0(k.avgCheck), доля_постоянных: k.regularsShare },
    доходы_по_статьям: k.incomeByCat, расходы_по_статьям: k.expenseByCat,
    месяцы: a.s.month.map((m) => ({ м: m.key, выручка: m.revenue, расходы: m.expenses, прибыль: m.profit, гостей: m.visitors, дней: m.days, расходы_по_статьям: m.expCats })),
    годы: a.cmp.rows.map((r) => ({ показатель: r.label, значения: r.values, изменение_проц: r.changes.map(r0) })),
    инвестиции: inv.ok ? { мес: inv.months, прибыль_мес: r0(inv.monthlyProfit), после_резерва: r0(inv.adjMonthly), цена: inv.price, доп: inv.extra, окупаемость_мес: r0(inv.paybackMonths), доходность: inv.roi, безубыточность_мес: r0(inv.beRevenue), оценка: inv.valuation, сценарии: inv.scenarios } : 'нет полных месяцев',
    риски: a.risks.map((r) => r.title + ': ' + r.detail),
    качество: a.q.by, проверки_итогов: a.checks.filter((c) => !c.ok).slice(0, 20)
  });
}
async function askClaude(q) {
  analyze();
  const ad = pushMsg(q, { body: 'Думаю…', period: '…', formula: '…', source: srcTxt(A.all) });
  const body = ad.querySelector('.body');
  const prompt = `Ты — финансовый аналитик, помогаешь покупателю бани оценить бизнес. Отвечай по-русски, кратко и по делу.
Используй ТОЛЬКО данные ниже (агрегаты из рукописной тетради продавца, ${S.ui.incl ? 'включая неподтверждённые записи' : 'только подтверждённые записи'}). Ничего не придумывай. Если данных недостаточно — так и скажи и назови, что нужно загрузить или проверить. null означает «нет данных», не ноль. Историческая прибыль не гарантирует будущую.
Ответ строго в формате:
ОТВЕТ: <2–8 предложений с цифрами в ${cur()}>
ПЕРИОД: <за какой период>
ФОРМУЛА: <как посчитано>
ИСТОЧНИК: <какие поля данных использованы>

ДАННЫЕ:
${aiContext().slice(0, 200000)}

ВОПРОС: ${q}`;
  try {
    const { text } = await Store.sample(prompt, { cache: false, onText: ({ text }) => { body.textContent = text; } });
    const pick = (lbl) => { const m = text.match(new RegExp(lbl + ':\\s*([\\s\\S]*?)(?=\\n(?:ОТВЕТ|ПЕРИОД|ФОРМУЛА|ИСТОЧНИК):|$)')); return m ? m[1].trim() : ''; };
    body.textContent = pick('ОТВЕТ') || text;
    ad.querySelector('.mp').textContent = pick('ПЕРИОД') || periodTxt(A.all.k.period);
    ad.querySelector('.mf').textContent = pick('ФОРМУЛА') || '—';
    ad.querySelector('.ms').textContent = (pick('ИСТОЧНИК') ? pick('ИСТОЧНИК') + ' · ' : '') + srcTxt(A.all);
  } catch (e) {
    body.textContent = (e && e.text) || '';
    body.textContent += (body.textContent ? '\n\n' : '') + ({ not_granted: 'Доступ к Claude не разрешён.', rate_limited: 'Слишком много запросов, попробуйте позже.' }[e && e.code] || 'Не удалось получить ответ: ' + ((e && (e.message || e.code)) || e));
  }
}

/* ---------- data & export ---------- */
function vData() {
  const el = $('#v-data');
  const st = S.settings;
  const cb = (name, list, c) => `<label class="chk"><input type="checkbox" data-list="${name}" value="${c}" ${list.includes(c) ? 'checked' : ''}>${C.EXPENSE_CATS[c]}</label>`;
  const nE = A.entries.length;
  el.innerHTML = `<div><h1>Данные и экспорт</h1><p class="muted" style="margin-top:8px">Хранилище: ${S.mode === 'cloud' ? 'облачная база Claude — данные сохраняются между сессиями и устройствами и не теряются при обновлении системы' : S.mode === 'local' ? 'этот браузер (IndexedDB)' : 'недоступно'} · страниц ${S.pages.length}, записей ${nE}</p></div>
  <div class="g2">
   <div class="panel"><header><h3>Экспорт отчётов</h3></header>
    <p class="muted small">${esc(scopeTxt())}. В отчёт попадают те же данные, что на дашборде.</p>
    <div class="row"><button class="btn gold" id="xXlsx">Excel (.xlsx)</button><button class="btn" id="xPdf">PDF-отчёт</button><button class="btn" id="xCsv">Записи CSV</button></div><p class="dim small" id="xMsg"></p></div>
   <div class="panel"><header><h3>Резервное копирование</h3></header>
    <p class="muted small">Полная копия: все страницы, записи, история исправлений и настройки${S.mode === 'local' ? ' (с фотографиями)' : '; фотографии остаются в хранилище артефакта'}. Восстановление объединяет данные: более новая версия страницы заменяет старую, ничего не удаляется.</p>
    <div class="row"><button class="btn gold" id="bSave">Скачать копию (.json)</button><button class="btn" id="bLoad">Восстановить из копии</button></div></div>
  </div>
  <div class="panel"><header><h3>Настройки расчётов</h3></header>
   <div class="row"><label class="field">Валюта<input type="text" id="sCur" value="${esc(st.currency)}" style="width:90px"></label></div>
   <div><b>Прямые расходы</b> <span class="muted small">(для валовой прибыли)</span><div class="row">${Object.keys(C.EXPENSE_CATS).filter((c) => !c.startsWith('unclass')).map((c) => cb('directCats', st.directCats, c)).join('')}</div></div>
   <div><b>Переменные расходы</b> <span class="muted small">(растут вместе с выручкой; остальные считаются постоянными для точки безубыточности)</span><div class="row">${Object.keys(C.EXPENSE_CATS).filter((c) => !c.startsWith('unclass')).map((c) => cb('variableCats', st.variableCats, c)).join('')}</div></div>
  </div>
  <div class="panel"><header><h3>Как пользоваться</h3></header><div class="steps">
   <div><span>1</span><b>Фото</b>Снимайте страницу целиком, ровно, при дневном свете. Одна страница — одно фото.</div>
   <div><span>2</span><b>Распознавание</b>Claude переписывает строки и отмечает сомнительные цифры. Ни одна строка не подтверждается автоматически.</div>
   <div><span>3</span><b>Проверка</b>Сверьте строки с фото, исправьте и подтвердите. Каждое исправление попадает в историю.</div>
   <div><span>4</span><b>Решение</b>Смотрите прибыль, сравнение годов и окупаемость. Неподтверждённое можно временно включить переключателем сверху.</div>
  </div></div>`;
  $('#sCur').onchange = (e) => { st.currency = e.target.value.trim() || '₸'; Store.saveSettings(); renderAll(); };
  $$('[data-list]', el).forEach((i) => i.addEventListener('change', () => { st[i.dataset.list] = $$(`[data-list="${i.dataset.list}"]:checked`, el).map((x) => x.value); Store.saveSettings(); analyze(); }));
  $('#bSave').onclick = backup;
  $('#bLoad').onclick = () => $('#restoreIn').click();
  $('#xXlsx').onclick = exportXlsx;
  $('#xPdf').onclick = exportPdf;
  $('#xCsv').onclick = exportCsv;
}
const blobToDataUrl = (b) => new Promise((r) => { const f = new FileReader(); f.onload = () => r(f.result); f.readAsDataURL(b); });
async function backup() {
  const pages = clone(S.pages);
  if (S.mode === 'local') for (const p of pages) { const b = await Local.get('blobs', p.id).catch(() => null); if (b) p.imageData = await blobToDataUrl(b); }
  const data = JSON.stringify({ app: 'banya-audit', schema: SCHEMA, exportedAt: new Date().toISOString(), settings: S.settings, pages }, null, 1);
  await Store.save(`banya-audit-backup-${todayStr()}.json`, data);
}
async function restore(file) {
  let j; try { j = JSON.parse(await file.text()); } catch (e) { toast('Файл не читается как JSON'); return; }
  if (!j || j.app !== 'banya-audit' || !Array.isArray(j.pages)) { toast('Это не резервная копия системы аудита'); return; }
  if (!(await ask('Восстановить данные?', `В копии ${j.pages.length} страниц от ${String(j.exportedAt || '').slice(0, 10)}. Новые страницы добавятся, более новые версии заменят старые. Ничего не удаляется.`, 'Восстановить'))) return;
  let added = 0, updated = 0, kept = 0;
  for (const raw of j.pages) {
    const p = migrate(raw); const img = p.imageData; delete p.imageData;
    const ex = S.pages.find((x) => x.id === p.id);
    if (ex && (ex.updatedAt || 0) >= (p.updatedAt || 0)) { kept++; continue; }
    if (img && S.mode === 'local') { const b = await (await fetch(img)).blob(); await Local.put('blobs', p.id, b); }
    else if (img && S.mode === 'cloud' && Store.assets && !p.assetId) { const b = await (await fetch(img)).blob(); const a = await Store.assets.upload(b); p.assetId = a.id; p.imgUrl = a.url; }
    const ts = p.updatedAt; await Store.savePage(p); p.updatedAt = ts || p.updatedAt;
    ex ? updated++ : added++;
  }
  if (j.settings && !S.settings.purchasePrice) { S.settings = Object.assign(clone(C.DEFAULT_SETTINGS), j.settings); await Store.saveSettings(); }
  renderAll(); toast(`Восстановлено: новых ${added}, обновлено ${updated}, без изменений ${kept}`);
}
function loadLib(src, globalName) {
  if (window[globalName]) return Promise.resolve(window[globalName]);
  return new Promise((res, rej) => { const s = document.createElement('script'); s.src = src; s.onload = () => res(window[globalName]); s.onerror = () => rej(new Error('Не удалось загрузить ' + src)); document.head.append(s); });
}
const LIBS = {
  xlsx: 'https://cdnjs.cloudflare.com/ajax/libs/xlsx/0.18.5/xlsx.full.min.js',
  jspdf: 'https://cdnjs.cloudflare.com/ajax/libs/jspdf/2.5.1/jspdf.umd.min.js',
  h2c: 'https://cdnjs.cloudflare.com/ajax/libs/html2canvas/1.4.1/html2canvas.min.js'
};
function entryRows(es) {
  const pn = new Map(S.pages.map((p) => [p.id, p.kind === 'manual' ? 'Ручной ввод' : p.fileName]));
  return es.slice().sort((a, b) => (a.date || '').localeCompare(b.date || '')).map((e) => ({ 'Дата': e.date || '', 'Тип': C.KINDS[e.kind], 'Категория': catName(e.kind, e.category), 'Сумма': e.amount ?? '', 'Гостей': e.visitors ?? '', 'Постоянных': e.regulars ?? '', 'Запись в тетради': e.text || '', 'Сумма как написано': e.amountRaw || '', 'Замечания': (e.flags || []).map((f) => FLAG_TXT[f] || f).join(', ') + (e.uncertain ? '; ' + e.uncertain : ''), 'Статус': C.STATUSES[e.status], 'Страница': pn.get(e.pageId) || '', 'Исправлений': (e.history || []).filter((h) => h.field !== 'status').length }));
}
async function exportXlsx() {
  const msg = $('#xMsg'); msg.textContent = 'Подготовка Excel…';
  try {
    const X = await loadLib(LIBS.xlsx, 'XLSX');
    analyze();
    const wb = X.utils.book_new();
    const k = A.k;
    const add = (name, rows) => { const ws = X.utils.json_to_sheet(rows.length ? rows : [{ '': 'Нет данных' }]); ws['!cols'] = Object.keys(rows[0] || { a: 1 }).map((h) => ({ wch: Math.max(12, Math.min(48, h.length + 4)) })); X.utils.book_append_sheet(wb, ws, name); };
    add('Сводка', [
      { 'Показатель': 'Объём данных', 'Значение': scopeTxt() }, { 'Показатель': 'Период', 'Значение': periodTxt(k.period) }, { 'Показатель': 'Полнота (дни с выручкой / дни периода)', 'Значение': k.coverage === null ? '' : Math.round(k.coverage * 1000) / 10 + '%' },
      { 'Показатель': 'Выручка', 'Значение': k.revenue ?? 'нет данных' }, { 'Показатель': 'Расходы (записанные)', 'Значение': k.expenses ?? 'нет данных' },
      { 'Показатель': 'Чистая прибыль (полные месяцы)', 'Значение': k.netProfitActual ?? 'нет данных' }, { 'Показатель': 'Полных месяцев', 'Значение': k.actualMonths + ' из ' + k.monthsTotal },
      { 'Показатель': 'Расчётная прибыль за период', 'Значение': k.estProfit ?? 'нет данных' }, { 'Показатель': 'Рентабельность, %', 'Значение': k.margin === null ? 'нет данных' : Math.round(k.margin * 10) / 10 },
      { 'Показатель': 'Валовая прибыль', 'Значение': k.grossProfit ?? 'нет данных' }, { 'Показатель': 'Ср. выручка за день', 'Значение': k.avgDay === null ? 'нет данных' : Math.round(k.avgDay) },
      { 'Показатель': 'Ср. выручка за неделю', 'Значение': k.avgWeek === null ? 'нет данных' : Math.round(k.avgWeek) }, { 'Показатель': 'Ср. выручка за месяц', 'Значение': k.avgMonth === null ? 'нет данных' : Math.round(k.avgMonth) },
      { 'Показатель': 'Посетителей', 'Значение': k.visitors ?? 'нет данных' }, { 'Показатель': 'Средний чек', 'Значение': k.avgCheck === null ? 'нет данных' : Math.round(k.avgCheck) },
      { 'Показатель': 'Валюта', 'Значение': cur() }
    ]);
    const cmp = A.all.cmp;
    add('2024–2026', cmp.rows.map((r) => Object.assign({ 'Показатель': r.label }, ...cmp.years.map((y, i) => ({ [String(y)]: r.values[i] === null ? 'нет данных' : (r.fmt === 'money' ? Math.round(r.values[i]) : Math.round(r.values[i] * 10) / 10), [y + ' изм., %']: r.changes[i] === null ? '' : Math.round(r.changes[i] * 10) / 10 })))));
    for (const [lv, nm] of [['month', 'Месяцы'], ['week', 'Недели'], ['day', 'Дни'], ['quarter', 'Кварталы']]) add(nm, A.s[lv].map((b) => ({ 'Период': b.label, 'Выручка': b.revenue ?? '', 'Расходы': b.expenses ?? '', 'Прибыль': b.profit ?? 'н/д', 'Маржа, %': b.margin === null ? '' : Math.round(b.margin * 10) / 10, 'Гостей': b.visitors ?? '', 'Ср. чек': b.avgCheck === null ? '' : Math.round(b.avgCheck), 'Дней с записями': b.days })));
    add('Статьи', [...Object.entries(k.incomeByCat).map(([c, v]) => ({ 'Тип': 'Доход', 'Статья': C.INCOME_CATS[c], 'Сумма': v })), ...Object.entries(k.expenseByCat).map(([c, v]) => ({ 'Тип': 'Расход', 'Статья': C.EXPENSE_CATS[c], 'Сумма': v }))]);
    add('Все записи', entryRows(A.entries));
    add('Проверки итогов', A.checks.map((c) => ({ 'Дата': c.date || '', 'Итог': c.scope, 'В тетради': c.stated, 'Сумма строк': c.computed, 'Расхождение': c.diff, 'Сходится': c.ok ? 'да' : 'нет' })));
    add('Риски', A.all.risks.map((r) => ({ 'Уровень': r.level, 'Риск': r.title, 'Описание': r.detail })));
    const out = X.write(wb, { bookType: 'xlsx', type: 'array' });
    await Store.save(`banya-audit-${todayStr()}.xlsx`, new Blob([out]));
    msg.textContent = '';
  } catch (e) { msg.textContent = 'Ошибка экспорта: ' + (e.message || e); }
}
async function exportCsv() {
  const rows = entryRows(A.entries);
  const head = Object.keys(rows[0] || { 'Нет данных': '' });
  const q = (v) => '"' + String(v ?? '').replace(/"/g, '""') + '"';
  const csv = '﻿' + [head.map(q).join(';'), ...rows.map((r) => head.map((h) => q(r[h])).join(';'))].join('\r\n');
  await Store.save(`banya-audit-entries-${todayStr()}.csv`, csv);
}
async function exportPdf() {
  const msg = $('#xMsg'); msg.textContent = 'Подготовка PDF…';
  try {
    await loadLib(LIBS.h2c, 'html2canvas'); await loadLib(LIBS.jspdf, 'jspdf');
    analyze();
    const k = A.k, a = A.all; const inv = C.investment(a.k, investBaseS(), S.settings);
    const box = document.createElement('div');
    box.style.cssText = 'position:fixed;left:-10000px;top:0;width:794px;background:#fff;color:#16181b;font:13px/1.5 Manrope,Arial,sans-serif;padding:40px';
    const tr = (l, v) => `<tr><td style="padding:5px 8px;border-bottom:1px solid #e5e1d8">${l}</td><td style="padding:5px 8px;border-bottom:1px solid #e5e1d8;text-align:right"><b>${v}</b></td></tr>`;
    const tb = 'width:100%;border-collapse:collapse;margin:8px 0 18px';
    const h = 'font-size:16px;margin:18px 0 6px;color:#7a5a1c';
    box.innerHTML = `<div style="border-bottom:3px solid #d4ae62;padding-bottom:12px;margin-bottom:16px"><div style="font-size:26px;font-weight:800">Финансовый аудит бани</div><div style="color:#666">${esc(scopeTxt())} · период ${periodTxt(k.period)} · сформировано ${new Date().toLocaleDateString('ru-RU')}</div></div>
    <div style="${h}">Ключевые показатели</div><table style="${tb}">${tr('Выручка', money(k.revenue))}${tr('Расходы (записанные)', money(k.expenses))}${tr(`Чистая прибыль (${k.actualMonths} полн. мес.)`, money(k.netProfitActual))}${tr('Рентабельность', pctf(k.margin))}${tr('Расчётная прибыль за период', money(k.estProfit))}${tr('Ср. выручка за день / неделю / месяц', money(k.avgDay) + ' / ' + money(k.avgWeek) + ' / ' + money(k.avgMonth))}${tr('Посетителей · средний чек', intf(k.visitors) + ' · ' + money(k.avgCheck))}${tr('Полнота данных', pctf(k.coverage === null ? null : k.coverage * 100, 0) + ' дней периода')}</table>
    <div style="${h}">Сравнение 2024–2026</div><table style="${tb}"><tr><th style="text-align:left;padding:5px 8px">Показатель</th>${a.cmp.years.map((y) => `<th style="text-align:right;padding:5px 8px">${y}</th>`).join('')}</tr>${a.cmp.rows.slice(0, 6).map((r) => `<tr><td style="padding:5px 8px;border-bottom:1px solid #e5e1d8">${r.label}</td>${r.values.map((v, i) => `<td style="padding:5px 8px;border-bottom:1px solid #e5e1d8;text-align:right">${r.fmt === 'money' ? money(v) : r.fmt === 'pct' ? pctf(v) : intf(v)}${i && isNum(r.changes[i]) ? `<br><span style="font-size:11px;color:${r.changes[i] >= 0 ? '#2f7d4f' : '#b3412c'}">${r.changes[i] >= 0 ? '+' : ''}${nf1.format(r.changes[i])}${r.fmt === 'pct' ? ' п.п.' : '%'}</span>` : ''}</td>`).join('')}</tr>`).join('')}</table>
    <div style="${h}">По месяцам</div><table style="${tb};font-size:11px"><tr><th style="text-align:left;padding:3px 6px">Месяц</th><th style="text-align:right;padding:3px 6px">Выручка</th><th style="text-align:right;padding:3px 6px">Расходы</th><th style="text-align:right;padding:3px 6px">Прибыль</th><th style="text-align:right;padding:3px 6px">Гостей</th></tr>${A.s.month.map((m) => `<tr><td style="padding:3px 6px;border-bottom:1px solid #eee">${m.label}</td><td style="padding:3px 6px;border-bottom:1px solid #eee;text-align:right">${money(m.revenue)}</td><td style="padding:3px 6px;border-bottom:1px solid #eee;text-align:right">${money(m.expenses)}</td><td style="padding:3px 6px;border-bottom:1px solid #eee;text-align:right">${m.profitStatus === 'actual' ? money(m.profit) : 'н/д'}</td><td style="padding:3px 6px;border-bottom:1px solid #eee;text-align:right">${intf(m.visitors)}</td></tr>`).join('')}</table>
    <div style="${h}">Инвестиционный аудит</div><table style="${tb}">${inv.ok ? tr('Среднемесячная чистая прибыль', money(inv.monthlyProfit)) + tr('После резерва на ремонт', money(inv.adjMonthly)) + tr('Цена покупки', money(inv.price)) + tr('Окупаемость покупки', years(inv.paybackMonths)) + tr('Окупаемость всех вложений', years(inv.paybackAdjMonths)) + tr('Годовая доходность', pctf(inv.roi)) + tr('Точка безубыточности, выручка/мес', money(inv.beRevenue)) + inv.valuation.map((v) => tr('Ориентир цены × ' + v.multiple, money(v.value))).join('') : tr('Расчёт', 'недостаточно данных')}</table>
    <div style="${h}">Риски</div>${a.risks.map((r) => `<div style="margin:0 0 8px"><b>[${r.level === 'high' ? 'высокий' : r.level === 'mid' ? 'средний' : 'низкий'}] ${esc(r.title)}</b><br><span style="color:#555">${esc(r.detail)}</span></div>`).join('')}
    <div style="${h}">Достоверность</div><p>Подтверждено ${A.q.by.confirmed}, ожидают проверки ${A.q.by.review + A.q.by.recognized}, отклонено ${A.q.by.rejected} записей; страниц ${A.q.pages}. Источник — рукописная тетрадь продавца; показатели не заменяют проверку документами. Историческая прибыль не гарантирует будущих доходов.</p>`;
    document.body.append(box);
    const canvas = await window.html2canvas(box, { scale: 2, backgroundColor: '#ffffff' });
    box.remove();
    const { jsPDF } = window.jspdf;
    const pdf = new jsPDF({ unit: 'pt', format: 'a4' });
    const pw = pdf.internal.pageSize.getWidth(), ph = pdf.internal.pageSize.getHeight();
    const sliceH = Math.floor(canvas.width * (ph / pw));
    for (let y = 0, i = 0; y < canvas.height; y += sliceH, i++) {
      const c = document.createElement('canvas'); c.width = canvas.width; c.height = Math.min(sliceH, canvas.height - y);
      const g = c.getContext('2d'); g.fillStyle = '#fff'; g.fillRect(0, 0, c.width, c.height); g.drawImage(canvas, 0, -y);
      if (i) pdf.addPage();
      pdf.addImage(c.toDataURL('image/jpeg', 0.9), 'JPEG', 0, 0, pw, (c.height * pw) / c.width);
    }
    await Store.save(`banya-audit-report-${todayStr()}.pdf`, pdf.output('blob'));
    msg.textContent = '';
  } catch (e) { msg.textContent = 'Ошибка PDF: ' + (e.message || e); }
}

/* ================= render loop ================= */
let raf = 0;
function renderAll() {
  if (raf) return;
  raf = requestAnimationFrame(() => {
    raf = 0;
    analyze();
    renderNav();
    const v = S.ui.view;
    ({ overview: vOverview, finance: vFinance, periods: vPeriods, compare: vCompare, archive: vArchive, journal: vJournal, invest: vInvest, analyst: vAnalyst, data: vData })[v]();
    if (v !== 'archive') renderQueue();
    refreshDlg();
    $('#sideFoot').textContent = S.ui.incl ? 'Включены неподтверждённые записи — показатели предварительные.' : 'Расчёты — только по подтверждённым записям.';
  });
}
function initControls() {
  const ys = $('#yearSel');
  ys.innerHTML = '<option value="">Все годы</option>' + S.settings.years.map((y) => `<option value="${y}">${y}</option>`).join('');
  ys.value = S.ui.year; $('#inclSel').checked = S.ui.incl;
  ys.onchange = () => { S.ui.year = ys.value; saveUi(); renderAll(); };
  $('#inclSel').onchange = (e) => { S.ui.incl = e.target.checked; saveUi(); renderAll(); };
  $('#fileIn').onchange = (e) => { addFiles([...e.target.files]); e.target.value = ''; };
  $('#camIn').onchange = (e) => { const fs = [...e.target.files]; e.target.value = ''; if (fs.length) { toast('Снимок получен — сохраняю' + (Store.sample ? ' и распознаю…' : '…')); addFiles(fs, true); } };
  $('#fab').onclick = () => $('#camIn').click();
  $('#restoreIn').onchange = (e) => { if (e.target.files[0]) restore(e.target.files[0]); e.target.value = ''; };
  window.addEventListener('hashchange', route);
  document.addEventListener('paste', (e) => { const fs = [...(e.clipboardData && e.clipboardData.files || [])]; if (fs.length && S.ui.view === 'archive') addFiles(fs); });
}

initControls();
route();
Store.start().catch((e) => { S.mode = 'memory'; setStore(); toast('Хранилище не запустилось: ' + (e.message || e)); renderAll(); });
window.__banya = { S, Store, analyze: () => analyze(), applyOcr, recognize };
}
