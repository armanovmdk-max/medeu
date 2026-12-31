// One document: the original next to recognised rows. Corrections keep history.
import { h, fill, api, post, state, icon, button, badge, status, dialog, onEvent, throttle, select, entries, field, table, facts, panel, period, day, when, num, money, size, label, category, canEdit, toast, ask, link, go, download, plural, clock, check, picture, forWindow } from '../core.js';

export const KIND_CATEGORIES = (kind) => (kind === 'expense' ? state.dict.expense_categories : kind === 'sale' ? state.dict.income_categories : null);
const who = (r) => [r.item, r.counterparty, r.employee].filter(Boolean).join(' · ') || r.text || '—';

export default async function document_({ signal, args, biz }) {
  const id = Number(args[0]);
  let d = await api(`/documents/${id}`), pageId = d.pages.find((p) => p.image)?.id ?? null, filter = '', offset = 0, zoom = 1;
  const head = h('div', { class: 'stack' }), left = h('div', { class: 'orig' }), right = h('div', { class: 'recs' }), under = h('div', { class: 'grid3' });
  const target = Number(args[2]) || null; // #/biz/document/5/record/77
  if (target) { const r = await api(`/records/${target}`); if (r.document_id === id && r.page_id) pageId = r.page_id; }
  const imported = ['json', 'xml'].includes(d.fmt);

  function drawHead() {
    const busy = ['queued', 'processing'].includes(d.status), act = (what) => async () => { const r = await post(`/documents/${id}/${what}`); if (what === 'confirm') toast(r.count ? `Подтверждено: ${plural(r.count, 'запись', 'записи', 'записей')}` : 'Подтверждать нечего: сомнительные записи проверяются по одной', r.count ? 'good' : 'info'); await reload(); };
    fill(head, h('div', { class: 'bar' }, h('div', { class: 'dt' }, button('', () => go('documents'), { ico: 'back', kind: 'ghost', title: 'К списку документов' }), h('div', null, h('h2', null, d.name), h('p', { class: 'mute' }, [label('doc_types', d.doc_type), label('sources', d.source), d.branch, period(d.period_from, d.period_to)].filter((x) => x && x !== '—').join(' · ')))), h('div', { class: 'row' }, status(d.status),
      button('Оригинал', () => download(`/documents/${id}/file`), { ico: 'down', title: 'Скачать исходный файл' }), canEdit() && d.records.recognized > 0 && button(`Подтвердить распознанное: ${d.records.recognized}`, act('confirm'), { ico: 'ok', kind: 'primary', disabled: busy }),
      canEdit() && !imported && button(d.source === 'paper' ? 'Распознать заново' : 'Прочитать заново', act('process'), { ico: 'repeat', disabled: busy }), canEdit() && button('Описание', props, { ico: 'edit', disabled: busy }),
      canEdit() && (d.status === 'rejected' ? button('Вернуть в расчёт', act('restore'), { ico: 'back' }) : button('Исключить', async () => { if (await ask('Исключить документ из расчётов?', 'Записи этого документа перестанут учитываться. Оригинал и записи сохранятся, документ можно вернуть.', 'Исключить', 'danger')) await act('reject')(); }, { ico: 'close', disabled: busy })))),
    d.error && h('p', { class: 'note bad' }, icon('warn'), d.error), d.manual_note && h('p', { class: 'note' }, h('b', null, 'DEMO'), d.manual_note), d.problems.length > 0 && h('div', { class: 'note warn' }, icon('warn'), h('ul', null, d.problems.map((x) => h('li', null, x)))));
  }
  function props() {
    const type = select(Object.entries(state.dict.doc_types), d.doc_type), src = select(Object.entries(state.dict.sources), d.source), br = h('input', { value: d.branch || '', maxLength: 120 }), y = h('input', { type: 'number', min: 1990, max: 2100, value: d.year_hint || '' }), on = h('input', { type: 'date', value: d.doc_date || '' });
    const x = dialog('Описание документа', [h('p', { class: 'mute' }, 'Меняется описание в этой системе. Исходный файл не меняется.'), field('Тип', type, 'При смене типа документ читается заново'), field('Источник', src), field('Подразделение', br), field('Год записей', y, 'Если в документе год не указан'), !imported && field('Дата документа', on, 'Если в таблице нет дат: например, остатки или долги на день')], { actions: [button('Сохранить', async () => {
      const ch = {}; if (type.value !== d.doc_type) ch.doc_type = type.value; if (src.value !== d.source) ch.source = src.value; if (br.value !== (d.branch || '')) ch.branch = br.value; if (Number(y.value || 0) !== (d.year_hint || 0)) ch.year_hint = y.value ? Number(y.value) : null; if (on.value !== (d.doc_date || '')) ch.doc_date = on.value || null;
      if (Object.keys(ch).length) await api(`/documents/${id}`, { method: 'PATCH', body: ch });
      x.close(); await reload();
    }, { kind: 'primary' })] });
  }

  // ---------- the original ----------
  function drawLeft() {
    const pics = d.pages.filter((p) => p.image), p = d.pages.find((x) => x.id === pageId) || pics[0];
    if (p?.image) {
      const img = picture(`/pages/${p.id}/image?r=${d.rotation}-${d.processed_at}`, { alt: `Оригинал: ${p.label || `страница ${p.number}`}`, style: { width: `${zoom * 100}%` } });
      const set = (z) => { zoom = Math.max(1, Math.min(4, z)); img.style.width = `${zoom * 100}%`; };
      fill(left, h('div', { class: 'tools' }, pics.length > 1 ? select(pics.map((x) => [x.id, x.label || `Страница ${x.number}`]), p.id, { 'aria-label': 'Страница', onchange: (e) => { pageId = Number(e.target.value); offset = 0; drawLeft(); drawRight(); } }) : h('b', null, p.label || 'Оригинал'), h('span', { class: 'row' }, p.confidence !== null && h('small', null, `уверенность ${num(p.confidence * 100, 0)}%`), button('−', () => set(zoom - 0.5), { kind: 'ghost small', title: 'Уменьшить' }), button('+', () => set(zoom + 0.5), { kind: 'ghost small', title: 'Увеличить' }),
        canEdit() && d.source === 'paper' && button('', async () => { if (await ask('Повернуть страницу?', 'Копия для просмотра повернётся на 90° и будет распознана заново. Оригинал не меняется.', 'Повернуть')) { await api(`/documents/${id}`, { method: 'PATCH', body: { rotation: (d.rotation + 90) % 360 } }); await reload(); } }, { ico: 'rotate', kind: 'ghost small', title: 'Повернуть' }))),
        h('div', { class: d.status === 'processing' ? 'reads' : '' }, h('div', { class: 'photo', tabIndex: 0 }, img)), p.notes && h('p', { class: 'note' }, p.notes), p.transcription && h('details', { open: d.source === 'paper' }, h('summary', null, 'Распознанный текст'), h('pre', null, p.transcription)));
    } else if (d.sheets.length) fill(left, d.sheets.map(sheet));
    else fill(left, d.pages.filter((x) => x.transcription).map((x) => h('details', { open: true }, h('summary', null, x.label || 'Текст'), h('pre', null, x.transcription))), imported && h('p', { class: 'mute' }, `Ответ внешней системы${d.connection ? ` «${d.connection}»` : ''} сохранён как оригинал.`));
    left.hidden = !left.childNodes.length;
  }
  function sheet(sh) {
    const width = Math.max(...sh.preview.map((r) => r.length), 0), cols = [...Array(width).keys()], edit = canEdit() && !imported;
    const pick = cols.map((i) => select(Object.entries(state.dict.fields), sh.columns[i] || 'skip', { 'aria-label': `Столбец ${i + 1}`, disabled: !edit })), ds = select(Object.entries(state.dict.doc_types).filter(([k]) => k !== 'mixed'), sh.dataset, { disabled: !edit }), hr = h('input', { type: 'number', min: 0, max: 10000, value: sh.header_row + 1, disabled: !edit });
    return h('details', { class: 'sheet-map', open: d.status !== 'done' || !sh.imported }, h('summary', null, `Столбцы таблицы «${sh.name}»: строк ${num(sh.rows)}, загружено записей ${num(sh.imported)}`), h('div', { class: 'two' }, field('Что в таблице', ds), field('Строка заголовков', hr)),
      h('div', { class: 'scroll', tabIndex: 0 }, h('table', { class: 'raw' }, h('thead', null, h('tr', null, h('th', null, '№'), pick.map((x) => h('th', null, x)))), h('tbody', null, sh.preview.map((r, i) => h('tr', { class: i === sh.header_row ? 'hd' : '' }, h('td', null, i + 1), cols.map((c) => h('td', null, r[c] ?? ''))))))),
      edit && h('div', { class: 'row' }, button('Применить соответствие', async () => { await api(`/documents/${id}/mapping`, { method: 'PUT', body: { name: sh.name, header_row: Number(hr.value) - 1, dataset: ds.value, columns: Object.fromEntries(pick.map((x, i) => [i, x.value])) } }); toast('Таблица читается заново'); await reload(); }, { kind: 'primary' }), h('small', null, sh.manual ? 'Соответствие задано вручную' : 'Соответствие определено автоматически')));
  }

  // ---------- records ----------
  async function drawRight() {
    const pic = d.pages.find((x) => x.id === pageId)?.image, scope = pic ? `&page_id=${pageId}` : '', lim = 100;
    const r = await api(`/documents/${id}/records?offset=${offset}&limit=${lim}&status=${filter}${scope}`);
    const tab = (v, t, n) => h('button', { type: 'button', class: `tab ${filter === v ? 'on' : ''}`, onclick: () => { filter = v; offset = 0; drawRight(); } }, t, n !== null && h('b', null, num(n)));
    const all = Object.entries(d.records).reduce((n, [k, v]) => n + (k === 'rejected' ? 0 : v), 0);
    const some = (f) => r.rows.some(f);
    const cols = [['№', (x) => x.row, { num: 1 }], ['Дата', (x) => (x.date ? day(x.date) : h('span', { class: 'miss' }, 'нет даты'))], ['Содержание', (x) => h('span', null, who(x), h('small', null, [label('kinds', x.kind), x.category && !x.category.startsWith('unclassified') && category(x.category), x.payment && label('payments', x.payment)].filter(Boolean).join(' · ')), x.uncertain && h('small', { class: 'warnt' }, x.uncertain), x.flags.length > 0 && h('small', { class: 'mute' }, x.flags.map((f) => label('flags', f)).join(', '))), { cls: 'main' }],
      some((x) => x.qty !== null) && ['Кол-во', (x) => (x.qty === null ? '' : `${num(x.qty)} ${x.unit || ''}`), { num: 1 }], ['Сумма', (x) => (x.amount === null ? (state.dict.money_kinds.includes(x.kind) ? h('span', { class: 'miss' }, 'не читается') : '') : num(x.amount)), { num: 1 }],
      some((x) => !x.manual && x.confidence !== null && x.confidence < 1) && ['Уверенность', (x) => (x.manual ? 'вручную' : x.confidence === null ? '—' : `${num(x.confidence * 100, 0)}%`), { num: 1 }], ['Статус', (x) => status(x.status)]].filter(Boolean);
    fill(right, h('div', { class: 'tools' }, h('div', { class: 'tabset' }, tab('', 'Все', all), tab('review,recognized', 'Проверить', d.records.review + d.records.recognized), tab('confirmed', 'Подтверждены', d.records.confirmed), d.records.rejected > 0 && tab('rejected', 'Отклонены', d.records.rejected)), canEdit() && !imported && button('Добавить', () => editRecord(null, { document_id: id, page_id: pic ? pageId : d.pages[0]?.id ?? null }, reload), { ico: 'edit', title: 'Добавить запись, которой нет в списке' })),
      r.rows.length ? table(cols, r.rows, { onrow: (x) => editRecord(x.id, null, reload), label: 'Записи' }) : h('p', { class: 'mute' }, filter ? 'Таких записей нет.' : ['queued', 'processing'].includes(d.status) ? 'Документ обрабатывается.' : d.status === 'waiting_ai' ? 'Страница ждёт распознавания. Подключите Claude в настройках или внесите записи с фотографии вручную.' : 'Записей нет. Проверьте соответствие столбцов или добавьте записи вручную.'),
      r.total > lim && h('div', { class: 'row pager' }, button('Назад', () => { offset = Math.max(0, offset - lim); drawRight(); }, { disabled: !offset }), h('span', null, `${offset + 1}–${Math.min(r.total, offset + lim)} из ${num(r.total)}`), button('Дальше', () => { offset += lim; drawRight(); }, { disabled: offset + lim >= r.total })));
  }
  function drawUnder() {
    const c = d.checks;
    fill(under, panel('Проверки', d.conclusion ? h('p', null, d.conclusion) : !c && h('p', { class: 'mute' }, 'Проверки появятся, когда в документе будут записи.'), c && facts(['Итогов проверено', c.arithmetic], ['Итоги не сходятся', c.mismatches], ['Ошибок «цена × количество»', c.line_errors], ['Дней сверено с другими источниками', c.cross_days]),
      c?.cross_diffs.length > 0 && table([['Дата', (x) => day(x.date)], ['Здесь', (x) => num(x.here), { num: 1 }], ['Там', (x) => h('span', null, num(x.there), h('small', null, label('sources', x.source))), { num: 1 }], ['Разница', (x) => num(x.diff), { num: 1 }]], c.cross_diffs.slice(0, 12), { label: 'Отличия от других источников' })),
    panel('Происхождение', facts(['Загружен', `${when(d.uploaded_at)}, ${d.uploaded_by || '—'}`], ['Размер', size(d.size)], ['Журнал', d.journal && h('a', { href: link('paper', d.journal.id) }, d.journal.title)], ['SHA-256', h('code', null, d.sha256.slice(0, 24), '…')]), button('Проверить оригинал', async () => { const v = await api(`/documents/${id}/verify`); toast(v.text, v.ok ? 'good' : 'bad'); }, { ico: 'lock' }),
      d.related.length > 0 && h('div', null, h('h3', null, 'Связанные документы'), h('ul', { class: 'plain' }, d.related.slice(0, 15).map((x) => h('li', null, h('a', { href: link('document', x.id) }, x.name), h('small', null, ` ${x.why.join(', ')}`)))))),
    panel('Ход обработки', h('ol', { class: 'feed' }, d.events.map((e) => h('li', { class: e.level }, h('time', null, clock(e.at)), h('div', null, h('p', null, e.message)))))));
  }
  const drawAll = () => { drawHead(); drawLeft(); drawUnder(); return drawRight(); };
  async function reload() { d = await api(`/documents/${id}`); if (pageId === null) pageId = d.pages.find((p) => p.image)?.id ?? null; if (!signal.aborted) await drawAll(); }
  const slow = throttle(reload, 500);
  onEvent((e) => { if (e.document_id === id) slow(); }, signal);
  await drawAll();
  if (target) setTimeout(() => !signal.aborted && editRecord(target, null, reload), 0);
  return [head, h('div', { class: d.pages.some((p) => p.image) ? 'split' : 'stack' }, left, right), under];
}

const EDITABLE = [['kind', 'Тип записи'], ['date', 'Дата', 'date'], ['amount', 'Сумма', 'number'], ['category', 'Категория'], ['item', 'Товар или услуга'], ['qty', 'Количество', 'number'], ['unit', 'Единица'], ['price', 'Цена', 'number'], ['counterparty', 'Контрагент'], ['employee', 'Сотрудник'], ['doc_number', 'Номер документа'], ['guests', 'Гости', 'number'], ['payment', 'Способ оплаты'], ['branch', 'Подразделение']];

export async function editRecord(rid, fresh, done) {
  const r = rid ? await forWindow(api(`/records/${rid}`)) : { kind: 'expense', date: null, amount: null, flags: [], history: [], text: '', status: 'confirmed', ...fresh }, inputs = {}, ro = !canEdit();
  if (!r) return;
  for (const [k, , type] of EDITABLE) {
    inputs[k] = k === 'kind' ? select(Object.entries(state.dict.kinds), r.kind) : k === 'payment' ? select(entries(state.dict.payments, 'Не указан'), r.payment) : k === 'category' ? h('select') : h('input', { type: type || 'text', value: r[k] ?? '', step: type === 'number' ? 'any' : null });
    inputs[k].disabled = ro;
  }
  const cats = () => { const c = KIND_CATEGORIES(inputs.kind.value); fill(inputs.category, h('option', { value: '' }, '—'), Object.entries(c || {}).map(([v, t]) => h('option', { value: v }, t))); inputs.category.value = r.category ?? ''; inputs.category.closest('.field')?.toggleAttribute('hidden', !c); };
  inputs.kind.addEventListener('change', cats);
  const values = () => { const ch = {}; for (const [k, , type] of EDITABLE) { let v = inputs[k].value.trim(); v = v === '' ? null : type === 'number' ? Number(v) : v; if (v !== (r[k] ?? null)) ch[k] = v; } return ch; };
  const save = (st) => async () => {
    const ch = values(); if (st && st !== r.status) ch.status = st;
    if (rid) { if (Object.keys(ch).length) await api(`/records/${rid}`, { method: 'PATCH', body: ch }); } else await post(`/documents/${r.document_id}/records`, { ...ch, kind: inputs.kind.value, status: st, page_id: r.page_id });
    x.close(); toast('Сохранено', 'good'); await done?.();
  };
  const x = dialog(rid ? `Запись № ${r.row}` : 'Новая запись', [rid && facts(['Документ', h('a', { href: link('document', r.document_id, 'record', r.id) }, `${r.document}${r.page ? `, ${r.page}` : ''}, строка ${r.row}`)], ['Как в документе', r.text], ['Сумма как написана', r.amount_raw], ['Дата как написана', r.date_raw], ['Сомнение', r.uncertain], ['Замечания', r.flags.map((f) => label('flags', f)).join(', ')], ['Уверенность', r.confidence !== null && !r.manual && `${num(r.confidence * 100, 0)}%`], ['Статус', status(r.status)]),
    h('div', { class: 'two' }, EDITABLE.map(([k, t]) => field(t, inputs[k]))),
    r.history?.length > 0 && h('details', { open: true }, h('summary', null, `История изменений: ${r.history.length}`), h('ul', { class: 'plain' }, r.history.map((c) => h('li', null, h('small', null, `${when(c.at)}, ${c.user}`), h('p', null, `${EDITABLE.find((f) => f[0] === c.field)?.[1] || { status: 'Статус', text: 'Текст' }[c.field] || c.field}: ${show(c.field, c.old)} → ${show(c.field, c.new)}`)))))], { wide: true, actions: ro ? [] : [rid && r.status !== 'rejected' && button('Отклонить', save('rejected'), { title: 'Запись не будет участвовать в расчётах' }), rid && button('Сохранить', save(null)), button(rid ? 'Подтвердить' : 'Добавить', save('confirmed'), { kind: 'primary', ico: 'ok' })] });
  cats();
}
const show = (f, v) => (v === null || v === '' ? 'пусто' : f === 'status' ? state.dict.record_statuses[v] || v : f === 'kind' ? label('kinds', v) : f === 'category' ? category(v) : f === 'date' ? day(v) : v);
export { badge, check, money };
