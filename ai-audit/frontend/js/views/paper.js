// Paper journals: many photos into one journal, checks over all pages together.
import { h, fill, $, api, post, state, icon, button, status, dialog, onEvent, throttle, select, field, table, facts, panel, period, day, num, plural, label, link, go, canEdit, empty, changes, waits } from '../core.js';
import { send, dropzone, report } from './documents.js';

function form(j) {
  const f = { title: h('input', { value: j?.title || '', maxLength: 200, placeholder: 'Например: Журнал кассы' }), kind: select(Object.entries(state.dict.journal_kinds), j?.kind || 'mixed'), period_from: h('input', { type: 'date', value: j?.period_from || '' }), period_to: h('input', { type: 'date', value: j?.period_to || '' }), year_hint: h('input', { type: 'number', min: 1990, max: 2100, value: j?.year_hint || new Date().getFullYear() }), hint: h('textarea', { rows: 3, maxLength: 2000, value: j?.hint || '', placeholder: 'Например: столбцы — дата, приход, расход, остаток. «А.» — аренда' }) };
  return { el: [field('Название', f.title), h('div', { class: 'two' }, field('Что в журнале', f.kind), field('Год записей', f.year_hint, 'Нужен, если в датах нет года'), field('Начало периода', f.period_from), field('Конец периода', f.period_to)), field('Подсказка для распознавания', f.hint, 'Опишите столбцы и сокращения. Подсказка уходит в Claude вместе с фото')],
    value() { if (!f.title.value.trim()) throw new Error('Введите название журнала'); return { title: f.title.value.trim(), kind: f.kind.value, period_from: f.period_from.value || null, period_to: f.period_to.value || null, year_hint: Number(f.year_hint.value) || null, hint: f.hint.value.trim() }; } };
}

export default async function paper({ signal, args, biz }) {
  return args[0] ? journal(Number(args[0]), signal, biz) : list(signal, biz);
}

async function list(signal, biz) {
  const body = h('div', { class: 'cards' }), warn = h('div');
  const add = () => { const f = form(), d = dialog('Новый журнал', f.el, { actions: [button('Создать', async () => { const j = await post(`/businesses/${biz.id}/journals`, f.value()); d.close(); go('paper', j.id); }, { kind: 'primary' })] }); };
  const seen = changes((j) => JSON.stringify([j.pages, j.statuses]));
  async function load() {
    const [js, st] = await Promise.all([api(`/businesses/${biz.id}/journals`), api(`/claude/status?business_id=${biz.id}`)]);
    if (signal.aborted) return;
    seen.look(js);
    fill(warn, st.photos_problem && h('p', { class: 'note warn' }, icon('warn'), h('span', null, `Фотографии пока не распознаются. ${st.photos_problem} Снимки можно загрузить сейчас: они сохранятся и будут прочитаны после подключения. Записи можно внести вручную.`)));
    fill(body, js.length ? js.map((j) => h('a', { class: `card ${seen.of(j).class}`, style: seen.of(j).style, href: link('paper', j.id) }, h('h3', null, j.title), h('p', { class: 'mute' }, `${label('journal_kinds', j.kind)} · ${period(j.period_from, j.period_to)}`), h('p', null, plural(j.pages, 'страница', 'страницы', 'страниц')), h('div', { class: 'row' }, Object.entries(j.statuses).map(([k, n]) => h('span', { class: 'st' }, status(k), n))))) : waits('ocr', empty('Журналов нет', 'Создайте журнал и добавьте фотографии всех страниц. Система прочитает рукописные записи, проверит суммы, даты и пропуски, затем сверит с 1С и iiko.', canEdit() && button('Создать журнал', add, { kind: 'primary' }))));
  }
  const slow = throttle(load, 700);
  onEvent((e) => { if (e.business_id === biz.id && e.type.startsWith('document.')) slow(); }, signal);
  await load();
  return [h('div', { class: 'bar' }, h('p', { class: 'mute' }, 'Касса, расходы, закупки, продажи, долги, смены и другие записи от руки'), canEdit() && button('Создать журнал', add, { kind: 'primary', ico: 'paper' })), warn, body];
}

async function journal(id, signal, biz) {
  let j = await api(`/journals/${id}`);
  const seen = changes((d) => d.status);
  const head = h('div'), pages = h('div', { class: 'pages' }), checks = h('div', { class: 'grid2' });
  const rec = (d, r, text) => h('a', { href: link('document', d, 'record', r) }, text);
  function draw() {
    seen.look(j.documents);
    const n = j.records, c = j.checks, open = (n.recognized || 0) + (n.review || 0);
    fill(head, h('div', { class: 'bar' }, h('div', { class: 'dt' }, button('', () => go('paper'), { ico: 'back', kind: 'ghost', title: 'К журналам' }), h('div', null, h('h2', null, j.title), h('p', { class: 'mute' }, `${label('journal_kinds', j.kind)} · заявлен период ${period(j.period_from, j.period_to)} · найдены записи ${period(j.found_from, j.found_to)}`))),
      h('div', { class: 'row' }, open > 0 && h('span', { class: 'mute' }, `Ждут проверки: ${plural(open, 'запись', 'записи', 'записей')}`), canEdit() && button('Изменить', () => { const f = form(j), d = dialog('Журнал', f.el, { actions: [button('Сохранить', async () => { await api(`/journals/${id}`, { method: 'PATCH', body: f.value() }); d.close(); await load(); }, { kind: 'primary' })] }); }, { ico: 'edit' }))));
    fill(pages, j.documents.map((d) => h('a', { class: `pg ${d.status === 'processing' ? 'reads' : ''} ${seen.of(d).class}`, style: seen.of(d).style, href: link('document', d.id) }, h('b', null, d.name), h('small', null, `${period(d.period_from, d.period_to)} · ${num(d.record_count)} зап.`), status(d.status), d.error && h('small', { class: 'err' }, d.error))));
    if (!c) { fill(checks, h('p', { class: 'mute' }, 'Проверки появятся, когда страницы будут прочитаны или записи внесены вручную.')); return; }
    const bad = c.arithmetic.filter((a) => !a.ok), none = (t) => h('p', { class: 'okline' }, icon('ok'), t);
    fill(checks,
      panel('Арифметика', c.arithmetic.length ? table([['Страница', (a) => h('a', { href: link('document', a.document_id, 'record', a.total_id) }, a.document)], ['Записано', (a) => num(a.stated), { num: 1 }], ['Посчитано', (a) => num(a.computed), { num: 1 }], ['Разница', (a) => h('b', { class: a.ok ? '' : 'badt' }, num(a.diff)), { num: 1 }], ['', (a) => (a.doubtful_ids.length ? h('small', { class: 'warnt' }, `сомнительных строк: ${a.doubtful_ids.length}`) : a.ok ? 'сходится' : 'не сходится')]], c.arithmetic, { label: 'Проверка итогов' }) : h('p', { class: 'mute' }, 'Итогов на страницах нет: сравнивать не с чем.'),
        bad.some((a) => a.doubtful_ids.length) && h('p', { class: 'note' }, 'Разница может быть ошибкой распознавания. Сначала проверьте сомнительные строки по фото.'), c.line_math.length > 0 && h('ul', { class: 'plain' }, c.line_math.map((x) => h('li', null, rec(x.document_id, x.record_id, x.formula))))),
      panel('Даты и нумерация', c.dates.gaps.length ? h('div', null, h('h4', null, 'Дни без записей'), h('ul', { class: 'plain' }, c.dates.gaps.map((g) => h('li', null, `${period(g.from, g.to)} (${plural(g.days, 'день', 'дня', 'дней')})`)))) : none('Больших пропусков дат нет'), c.dates.back.length ? h('div', null, h('h4', null, 'Даты идут назад'), h('ul', { class: 'plain' }, c.dates.back.map((b) => h('li', null, rec(b.document_id, b.record_id, b.text))))) : none('Порядок дат соблюдён'),
        c.numbering.missing.length ? h('div', null, h('h4', null, 'Пропущенные номера'), h('ul', { class: 'plain' }, c.numbering.missing.map((m) => h('li', null, `${label('kinds', m.kind)}: ${m.prefix}${m.numbers.slice(0, 20).join(', ')}`)))) : none('Пропусков в нумерации не видно'), c.numbering.repeated.length > 0 && h('div', null, h('h4', null, 'Повторы номеров'), h('p', null, c.numbering.repeated.map((r) => r.number).join(', ')))),
      panel('Повторные страницы', c.similar_pages.length ? h('ul', { class: 'plain' }, c.similar_pages.map((x) => { const n1 = j.documents.find((d) => d.id === x.a[0]), n2 = j.documents.find((d) => d.id === x.b[0]); return h('li', null, h('a', { href: link('document', x.a[0]) }, n1?.name || x.a[0]), ' и ', h('a', { href: link('document', x.b[0]) }, n2?.name || x.b[0]), `: совпадает ${num(x.similarity * 100, 0)}%`); })) : none('Одинаковых страниц нет'), facts(['Подтверждено', num(n.confirmed || 0)], ['Распознано, ждёт подтверждения', num(n.recognized || 0)], ['Требует проверки', num(n.review || 0)])));
  }
  async function load() { j = await api(`/journals/${id}`); if (!signal.aborted) draw(); }
  const slow = throttle(load, 500);
  onEvent((e) => { if (e.business_id === biz.id && /^(document|record)\./.test(e.type)) slow(); }, signal);
  draw();
  const zone = canEdit() && dropzone(async (files) => { zone.classList.add('busy'); const p = $('p', zone), t = p.textContent, res = await send(biz, files, { journal_id: id, source: 'paper', doc_type: 'journal', year_hint: j.year_hint }, (i, n, name) => { p.textContent = name ? `Отправка ${i + 1} из ${n}: ${name}` : t; }); zone.classList.remove('busy'); report(res); await load(); }, 'Добавьте страницы: можно выбрать сразу все фотографии');
  return [head, zone, h('h3', { class: 'sub' }, 'Страницы'), j.documents.length ? pages : pages, checks];
}
export { day };
