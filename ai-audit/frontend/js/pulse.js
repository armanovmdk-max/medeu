// What is going on in the chosen business: the marks in the menu and the robot beside the title of a section.
import { h, fill, $, api, state, onEvent, throttle, plural, num, bot, label, STATUS, WEB } from './core.js';
import { taskOf } from './scene.js';

const LEAD = { documents: 'ocr', document: 'ocr', paper: 'ocr', dashboard: 'finance', investigations: 'fraud', profit: 'profit', reports: 'qc', sources: 'stock' }; // the other sections belong to the chief
const DONE = { profit: 'Рекомендации готовы', reports: 'Выводы проверены' };
let biz = 0, docs = [], audit = null, view = 'command', shown = {};

async function load() {
  const id = state.biz?.id;
  if (!id) return;
  const [d, list] = await Promise.all([api(`/businesses/${id}/documents`), api(`/businesses/${id}/audits`)]), a = list[0] ? await api(`/audits/${list[0].id}`) : null;
  if (id !== state.biz?.id) return;
  if (biz !== id) shown = {};
  biz = id; docs = d; audit = a; draw();
}

/** tone and text of the robot: only what the database says */
function word() {
  const active = docs.filter((d) => ['queued', 'processing'].includes(d.status)), id = LEAD[view] || 'chief', t = taskOf(audit, id);
  if (id === 'ocr' || view === 'sources') {
    const now = active.find((d) => d.status === 'processing'), ask = docs.filter((d) => d.status === 'waiting_ai').length, review = docs.reduce((n, d) => n + d.to_review, 0);
    if (active.length) return ['run', `В работе: ${plural(active.length, 'документ', 'документа', 'документов')}${now ? `. ${label('stages', now.stage)}` : ''}`];
    const read = docs.filter((d) => d.record_count), broken = docs.filter((d) => d.status === 'error').length;
    if (view === 'sources') return read.length ? ['good', `Прочитано источников: ${new Set(read.map((d) => d.source)).size}`] : ['', 'Данных пока нет'];
    if (broken) return ['bad', `С ошибкой: ${plural(broken, 'документ', 'документа', 'документов')}`];
    if (ask) return ['warn', `Ждут Claude: ${plural(ask, 'документ', 'документа', 'документов')}`];
    if (review) return ['warn', `Проверьте: ${plural(review, 'запись', 'записи', 'записей')}`];
    return read.length ? ['good', `Прочитано: ${plural(read.length, 'документ', 'документа', 'документов')}`] : ['', docs.length ? 'Записей пока нет' : 'Жду документы'];
  }
  if (!audit) return ['', docs.length ? 'Можно начинать аудит' : 'Жду документы'];
  if (audit.status === 'running') return ['run', t?.status === 'running' ? t.step || 'Работаю' : `Аудит идёт: готово ${audit.progress.done} из ${audit.progress.tasks}`];
  if (!t || audit.status !== 'done') return [(STATUS[audit.status] || [])[1] || '', `Аудит: ${(STATUS[audit.status] || ['ожидание'])[0].toLowerCase()}`];
  return [(STATUS[t.status] || [])[1] || '', (t.status === 'done' && DONE[view]) || (t.records ? `Проверено: ${plural(t.records, 'запись', 'записи', 'записей')}` : STATUS[t.status]?.[0] || '')];
}
function draw() {
  const mine = Boolean(state.biz) && biz === state.biz.id; // nothing of the business that was open before
  const active = docs.filter((d) => ['queued', 'processing'].includes(d.status)).length, cards = audit?.findings || 0;
  const marks = !mine ? { command: null, documents: null, investigations: null, reports: null } : { command: audit?.status === 'running' && ['run', 'идёт', 'Аудит идёт'], documents: active > 0 && ['run', num(active), 'Документов в работе'], investigations: cards > 0 && ['', num(cards), 'Карточек в последнем аудите'], reports: audit?.report_at && ['good', 'готов', 'Отчёт последнего аудита готов'] };
  document.querySelectorAll('[data-mark]').forEach((el) => {
    const id = el.dataset.mark, m = marks[id] || null, sign = m ? m.join() : '';
    if (el.dataset.sign === sign) return;
    el.dataset.sign = sign; el.className = `mark ${m ? m[0] : ''} ${m && shown[id] !== undefined && shown[id] !== sign ? 'news' : ''}`;
    el.textContent = m ? m[1] : ''; el.title = m ? m[2] : '';
  });
  if (mine) Object.keys(marks).forEach((id) => { shown[id] = marks[id] ? marks[id].join() : ''; });
  const el = $('#lead');
  if (!el) return;
  const [tone, text] = mine ? word() : ['', ''], id = LEAD[view] || 'chief';
  if (el.dataset.sign === id + tone) $('small', el).textContent = text;
  else { el.dataset.sign = id + tone; fill($('.face', el), bot(id, tone)); $('small', el).textContent = text; }
}
const slow = throttle(load, WEB ? 2000 : 700);
onEvent((e) => { if (e.business_id === state.biz?.id && /^(document|record|audit|agent\.(started|finished|error)|finding|sync)/.test(e.type)) slow(); });

/** The title of a section with its robot. */
export const head = (title) => h('div', { class: 'ttl', id: 'lead' }, h('span', { class: 'face' }), h('div', null, h('h1', null, title), h('small')));
export const mark = (id) => h('em', { class: 'mark', data: { mark: id } });
/** Called when a section opens. */
export function look(at) { view = at; draw(); if (state.biz && biz !== state.biz.id) load().catch(() => {}); }
