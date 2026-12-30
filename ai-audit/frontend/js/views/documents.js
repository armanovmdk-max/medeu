// Upload and the register of documents.
import { h, fill, $, api, state, icon, button, status, dialog, onEvent, throttle, select, entries, field, table, period, when, num, plural, label, go, canEdit, toast, link, empty, picture, changes, waits } from '../core.js';

const ACCEPT = '.jpg,.jpeg,.png,.webp,.heic,.heif,.pdf,.xlsx,.xlsm,.xls,.csv,.tsv,.txt,.docx,.json,image/*';

/** Sends files in small groups, so that one bad file or a break does not lose the rest. */
export async function send(biz, files, extra, onProgress) {
  const res = { accepted: [], rejected: [] };
  let n = 0;
  for (const f of files) {
    onProgress?.(n, files.length, f.name);
    const fd = new FormData();
    fd.append('files', f, f.name || 'photo.jpg');
    for (const [k, v] of Object.entries(extra)) if (v) fd.append(k, v);
    try { const r = await api(`/businesses/${biz.id}/documents`, { method: 'POST', form: fd }); res.accepted.push(...r.accepted); res.rejected.push(...r.rejected); } catch (e) { res.rejected.push({ name: f.name, error: e.message }); }
    n += 1;
  }
  onProgress?.(n, files.length, '');
  return res;
}
export function dropzone(onfiles, text = 'Перетащите файлы сюда или выберите') {
  const input = h('input', { type: 'file', multiple: true, accept: ACCEPT, class: 'vh' }), cam = h('input', { type: 'file', accept: 'image/*', capture: 'environment', class: 'vh' });
  for (const i of [input, cam]) i.addEventListener('change', () => { if (i.files.length) onfiles([...i.files]); i.value = ''; });
  const z = h('div', { class: 'drop' }, icon('upload'), h('p', null, text), h('small', null, 'JPG, PNG, HEIC, PDF, Excel, CSV, Word. Оригиналы сохраняются без изменений'), h('div', { class: 'row' }, h('label', { class: 'btn primary' }, icon('docs'), 'Выбрать файлы', input), h('label', { class: 'btn cam' }, icon('camera'), 'Снять страницу', cam)));
  z.addEventListener('dragover', (e) => { e.preventDefault(); z.classList.add('over'); });
  z.addEventListener('dragleave', () => z.classList.remove('over'));
  z.addEventListener('drop', (e) => { e.preventDefault(); z.classList.remove('over'); if (e.dataTransfer.files.length) onfiles([...e.dataTransfer.files]); });
  return z;
}
export function report(res) {
  if (res.accepted.length) toast(`Принято: ${plural(res.accepted.length, 'файл', 'файла', 'файлов')}. Идёт обработка`, 'good');
  if (res.rejected.length) dialog('Не загружены', h('ul', { class: 'plain' }, res.rejected.map((x) => h('li', null, h('b', null, x.name), h('p', null, x.error), x.document_id && h('a', { href: link('document', x.document_id) }, 'Открыть загруженный раньше')))));
}
export function uploadDialog(biz, done, extra = {}) {
  const src = select(entries(state.dict.sources, 'Определить автоматически'), ''), type = select(entries(state.dict.doc_types, 'Определить автоматически'), ''), branch = h('input', { maxLength: 120, placeholder: 'Например: Зал на Абая' }), year = h('input', { type: 'number', min: 1990, max: 2100, placeholder: String(new Date().getFullYear()) }), on = h('input', { type: 'date' });
  const state_ = h('p', { class: 'mute', role: 'status' });
  const zone = dropzone(async (files) => {
    zone.classList.add('busy');
    const res = await send(biz, files, { source: src.value, doc_type: type.value, branch: branch.value.trim(), year_hint: year.value, doc_date: on.value, ...extra }, (i, n, name) => { state_.textContent = name ? `Отправка ${i + 1} из ${n}: ${name}` : ''; });
    zone.classList.remove('busy'); d.close(); report(res); await done?.();
  });
  const d = dialog('Загрузить документы', [zone, state_, h('details', null, h('summary', null, 'Уточнить источник и тип'), h('div', { class: 'two' }, field('Источник', src), field('Тип документа', type), field('Подразделение', branch), field('Год записей', year, 'Если в документе год не указан'), field('Дата документа', on, 'Если в таблице нет дат: остатки, долги')))], { wide: true });
}

export default async function documents({ signal, biz }) {
  let docs = [], hidden = false;
  const seen = changes((d) => d.status);
  const body = h('div'), q = h('input', { type: 'search', placeholder: 'Поиск по названию', 'aria-label': 'Поиск по названию' }), st = select([['', 'Все статусы'], ['work', 'В обработке'], ['review', 'Требует проверки'], ['waiting_ai', 'Ждёт Claude'], ['error', 'С ошибкой'], ['done', 'Обработан'], ['rejected', 'Исключён']], '', { 'aria-label': 'Статус' }), src = select(entries(state.dict.sources, 'Все источники'), '', { 'aria-label': 'Источник' }), type = select(entries(state.dict.doc_types, 'Все типы'), '', { 'aria-label': 'Тип' });
  function draw() {
    const rows = docs.filter((d) => (!q.value || d.name.toLowerCase().includes(q.value.toLowerCase())) && (!st.value || (st.value === 'work' ? ['queued', 'processing'].includes(d.status) : d.status === st.value)) && (!src.value || d.source === src.value) && (!type.value || d.doc_type === type.value));
    if (!docs.length) { fill(body, waits('ocr', empty('Документов нет', 'Подойдут выгрузки из 1С и iiko, выписка банка, накладные, фотографии журналов. Тип и столбцы система определит сама.'))); return; }
    fill(body, rows.length ? table([
      ['Документ', (d) => h('span', { class: `dn ${d.status === 'processing' ? 'reading' : ''}` }, d.preview ? picture(`/pages/${d.preview}/image`, { alt: '', loading: 'lazy' }) : h('i', { class: 'ext' }, d.fmt), h('span', null, h('b', null, d.name), (d.error || d.problems[0]) && h('small', { class: d.error ? 'err' : '' }, d.error || d.problems[0]))), { cls: 'main' }],
      ['Тип', (d) => label('doc_types', d.doc_type)], ['Источник', (d) => label('sources', d.source)], ['Период', (d) => period(d.period_from, d.period_to)], ['Загружен', (d) => when(d.uploaded_at)],
      ['Записей', (d) => num(d.record_count), { num: 1 }], ['Проверить', (d) => (d.to_review ? num(d.to_review) : '—'), { num: 1 }], ['Статус', (d) => status(d.status)]], rows, { onrow: (d) => go('document', d.id), label: 'Документы', cards: true, mark: seen.of }) : h('p', { class: 'mute' }, 'По этим условиям документов нет.'));
  }
  async function load() { docs = await api(`/businesses/${biz.id}/documents?rejected=${hidden}`); if (!signal.aborted) { seen.look(docs); draw(); } }
  [q, st, src, type].forEach((x) => x.addEventListener('input', async () => { if (x === st && st.value === 'rejected' && !hidden) { hidden = true; await load(); } draw(); }));
  const slow = throttle(load, 500);
  onEvent((e) => { if (e.business_id === biz.id && /^(document|record|sync)\./.test(e.type)) slow(); }, signal);
  await load();
  const zone = canEdit() && dropzone(async (files) => { zone.classList.add('busy'); const p = $('p', zone), t = p.textContent; const res = await send(biz, files, {}, (i, n, name) => { p.textContent = name ? `Отправка ${i + 1} из ${n}: ${name}` : t; }); zone.classList.remove('busy'); report(res); await load(); });
  return [zone, h('div', { class: 'filters' }, q, st, src, type), body];
}
