// Financial dashboard. Every number opens its formula and primary records.
import { h, fill, api, state, dialog, select, entries, field, table, facts, period, day, num, money, compact, label, link, plural, button, check, onEvent, throttle, icon, empty, go, numbers, waits } from '../core.js';
import { lineChart, waterfall, bars } from '../charts.js';

const PRECISION = { actual: ['по данным', 'good'], partial: ['неполные данные', 'warn'], estimate: ['оценка', 'warn'], none: ['нет данных', 'mute'] };
const TILES = ['revenue', 'cogs', 'gross_profit', 'opex', 'fixed', 'variable', 'payroll', 'rent', 'utilities', 'writeoffs', 'refunds', 'discounts', 'voids', 'purchases', 'stock', 'receivable', 'payable', 'cash_flow', 'margin', 'guests', 'avg_check'];
const MONTHS = ['янв', 'фев', 'мар', 'апр', 'май', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];
export const metricValue = (m) => (m.value === null ? 'нет данных' : m.unit === 'pct' ? `${num(m.value, 1)}%` : m.unit === 'int' ? num(m.value, 0) : money(m.value));
const monthName = (k) => (/^\d{4}-\d{2}$/.test(k) ? `${MONTHS[Number(k.slice(5)) - 1]} ${k.slice(0, 4)}` : k);

export async function drill(biz, key, query) {
  let offset = 0;
  const body = h('div'), d = dialog('Из чего сложился показатель', body, { drawer: true, wide: true });
  async function load() {
    const q = new URLSearchParams(query); q.set('offset', offset); q.set('limit', 100);
    const m = await api(`/businesses/${biz.id}/metrics/${key}?${q}`);
    d.el.querySelector('h2').textContent = m.label;
    fill(body, h('p', { class: 'hero' }, metricValue(m)), h('div', { class: 'formula' }, h('span', null, 'Формула расчёта'), h('code', null, m.formula)), facts(['Точность', PRECISION[m.status][0]], ['Записей', num(m.total)]),
      m.warnings.map((w) => h('p', { class: 'note warn' }, icon('warn'), w)),
      m.parts.length > 0 && table([['Слагаемое', (p) => monthName(p.label)], ['', (p) => (p.sign === '-' || p.sign === '−' ? '−' : p.sign || '')], ['Значение', (p) => (p.value === null ? 'нет данных' : m.unit === 'pct' ? num(p.value) : money(p.value)), { num: 1 }], ['Записей', (p) => (p.records ? num(p.records) : ''), { num: 1 }]], m.parts, { label: 'Слагаемые' }),
      m.rows.length > 0 && [h('h3', { class: 'sub' }, 'Первичные записи'), evidenceTable(m.rows), m.total > 100 && h('div', { class: 'row pager' }, button('Назад', () => { offset = Math.max(0, offset - 100); return load(); }, { disabled: !offset }), h('span', null, `${offset + 1}–${Math.min(m.total, offset + 100)} из ${num(m.total)}`), button('Дальше', () => { offset += 100; return load(); }, { disabled: offset + 100 >= m.total }))]);
  }
  fill(body, h('p', { class: 'mute' }, 'Загрузка…'));
  await load();
}
export const evidenceTable = (rows) => table([['Дата', (r) => (r.date ? day(r.date) : '—')], ['Что', (r) => h('span', null, [r.item, r.counterparty, r.employee].filter(Boolean).join(' · ') || label('kinds', r.kind), h('small', null, `${label('kinds', r.kind)}${r.doc_number ? ` № ${r.doc_number}` : ''}`)), { cls: 'main' }], ['Кол-во', (r) => (r.qty === null ? '' : `${num(r.qty)} ${r.unit || ''}`), { num: 1 }], ['Сумма', (r) => (r.amount === null ? '' : num(r.amount)), { num: 1 }],
  ['Документ', (r) => h('a', { href: link('document', r.document_id, 'record', r.id), title: 'Открыть первичный документ' }, r.document, h('small', null, `${r.page && r.page !== 'Sheet' ? `${r.page}, ` : ''}строка ${r.row}${r.manual ? ', внесено вручную' : ''}`))]], rows, { label: 'Первичные записи' });

export default async function dashboard({ signal, biz }) {
  const f = await api(`/businesses/${biz.id}/filters`);
  if (!f.to) return waits('finance', empty('Показателей пока нет', 'Загрузите продажи, расходы или кассовый журнал. Система посчитает показатели и покажет документ за каждой цифрой.', button('Загрузить документы', () => go('documents'), { kind: 'primary', ico: 'upload' })));
  const count = numbers(), wide = new Map(), shown = (x) => (v) => metricValue({ ...x, value: v });
  let last = '';
  const from = h('input', { type: 'date', value: f.from }), to = h('input', { type: 'date', value: f.to }), step = select([['day', 'По дням'], ['week', 'По неделям'], ['month', 'По месяцам']], (new Date(f.to) - new Date(f.from)) / 864e5 > 45 ? 'week' : 'day');
  const sel = { branch: select(entries(Object.fromEntries(f.branches.map((x) => [x, x])), 'Все подразделения')), source: select(entries(Object.fromEntries(f.sources.map((x) => [x, label('sources', x)])), 'Все источники')), category: select(entries(Object.fromEntries(f.categories.map((x) => [x, state.dict.expense_categories[x] || state.dict.income_categories[x] || x])), 'Все категории')), supplier: select(entries(Object.fromEntries(f.suppliers.map((x) => [x, x])), 'Все поставщики')), employee: select(entries(Object.fromEntries(f.employees.map((x) => [x, x])), 'Все сотрудники')) };
  const un = check('С неподтверждёнными'), body = h('div', { class: 'dash' });
  const query = () => { const q = {}; if (from.value) q.from = from.value; if (to.value) q.to = to.value; for (const [k, el] of Object.entries(sel)) if (el.value) q[k] = el.value; if (un.input.checked) q.unconfirmed = 'true'; return q; };
  const quick = (n) => () => { if (n === 0) { from.value = f.from; to.value = f.to; } else { const e = new Date(f.to), s = new Date(e); s.setDate(e.getDate() - n + 1); from.value = s.toISOString().slice(0, 10); to.value = f.to; } step.value = n === 1 || n === 7 || n === 30 ? 'day' : step.value; return load(); };
  let turn = 0;
  async function load() {
    if (from.value && to.value && from.value > to.value) throw new Error('Начало периода позже конца');
    const my = ++turn, q = query();
    body.classList.add('stale');
    try { const d = await api(`/businesses/${biz.id}/metrics?${new URLSearchParams({ ...q, step: step.value })}`); if (my === turn && !signal.aborted) draw(d, q); } finally { if (my === turn) body.classList.remove('stale'); }
  }
  function draw(d, q) {
    const m = d.metrics, open = (k) => drill(biz, k, q), v = (k) => m[k]?.value, cov = d.coverage;
    const tile = (k) => { const x = m[k], [t, tone] = PRECISION[x.status]; return h('button', { type: 'button', class: `tile ${tone}`, onclick: () => open(k), title: x.formula }, h('span', null, x.label), count(k, x.value, shown(x)), h('small', null, x.status === 'none' ? 'нет записей' : t)); };
    const series = d.series.map((p) => ({ ...p, label: step.value === 'month' ? monthName(p.key) : `${p.from.slice(8, 10)}.${p.from.slice(5, 7)}`, full: step.value === 'month' ? monthName(p.key) : period(p.from, p.to) }));
    const short = step.value === 'week' && d.series.some((p) => (new Date(p.to) - new Date(p.from)) / 864e5 < 6);
    const net = m.net_profit, flow = [];
    if (v('revenue') !== null) {
      flow.push({ name: 'Выручка', value: v('revenue'), total: true, key: 'revenue' });
      if (v('cogs') !== null) flow.push({ name: 'Себестоимость', value: -v('cogs'), key: 'cogs' });
      if (v('payroll') !== null) flow.push({ name: 'Зарплата', value: -v('payroll'), key: 'payroll' });
      if (v('rent') !== null) flow.push({ name: 'Аренда', value: -v('rent'), key: 'rent' });
      if (v('utilities') !== null) flow.push({ name: 'Коммунальные', value: -v('utilities'), key: 'utilities' });
      if (v('opex') !== null) { const other = v('opex') - (v('payroll') || 0) - (v('rent') || 0) - (v('utilities') || 0); if (Math.abs(other) > 1) flow.push({ name: 'Прочие расходы', value: -other, key: 'opex' }); }
      const run = flow.reduce((s, x) => s + x.value, 0);
      if (v('net_profit') !== null && Math.abs(run - v('net_profit')) > 1) flow.push({ name: 'Вне полных месяцев', value: v('net_profit') - run });
      if (v('net_profit') !== null) flow.push({ name: 'Чистая прибыль', value: v('net_profit'), total: true, key: 'net_profit' });
    }
    const sign = JSON.stringify([series, flow]), still = sign === last; // the same data after an event: nothing to draw again
    last = sign;
    const b = d.breakdowns, rank = (rows) => rows.map((r) => ({ name: r.name, value: r.value, key: r.key, hint: plural(r.records, 'запись', 'записи', 'записей') })), set = (name) => (r) => { sel[name].value = r.key; if (sel[name].value !== r.key) sel[name].value = ''; load(); };
    fill(body,
      h('section', { class: 'lead' }, h('button', { type: 'button', class: 'heroes', onclick: () => open('net_profit') }, h('span', null, net.label), count('net', net.value, shown(net), { class: net.value < 0 ? 'badt' : '' }), h('small', null, `${PRECISION[net.status][0]} · ${net.formula}`)),
        h('div', { class: 'cov' }, h('p', null, `Данные за ${period(cov.from, cov.to)}: ${plural(cov.records, 'запись', 'записи', 'записей')}, дней с продажами — ${cov.sale_days} из ${cov.calendar_days}.`), cov.excluded_unconfirmed > 0 && h('p', { class: 'warnt' }, `Не учтены неподтверждённые записи: ${num(cov.excluded_unconfirmed)}.`), cov.missing.length > 0 && h('p', { class: 'mute' }, `Не хватает: ${cov.missing.map((k) => label('kinds', k).toLowerCase()).join(', ')}.`), d.narrowed && h('p', { class: 'note' }, 'Выбран фильтр по категории, поставщику или сотруднику: прибыль по такой выборке не равна прибыли бизнеса.'))),
      h('div', { class: 'tiles' }, TILES.filter((k) => m[k]).map(tile)),
      h('div', { class: 'grid2' }, series.length > 0 && lineChart({ still, title: 'Выручка, расходы и закупки', sub: `${short ? 'Есть неполные недели: точный период виден при наведении. ' : ''}${step.value !== 'month' && (cov.monthly_costs.length || cov.monthly_sums.length) ? 'Суммы, записанные за месяц целиком, видны при шаге «По месяцам». ' : ''}Нажмите на точку, чтобы выбрать этот период`, points: series, series: [{ key: 'revenue', name: 'Выручка', color: 'var(--c1)' }, { key: 'expenses', name: 'Расходы и зарплата', color: 'var(--c2)' }, { key: 'purchases', name: 'Закупки', color: 'var(--c3)' }], onpick: (p) => { from.value = p.from; to.value = p.to; step.value = 'day'; load(); } }),
        flow.length > 1 && waterfall({ still, title: 'Как выручка превращается в прибыль', sub: 'Нажмите на столбец, чтобы увидеть формулу и документы', rows: flow, onpick: (x) => open(x.key) })),
      h('div', { class: 'grid3' }, bars({ was: wide, title: 'Расходы по статьям', rows: rank(b.costs), onpick: set('category') }), bars({ was: wide, title: 'Продажи по товарам', rows: rank(b.items) }), bars({ was: wide, title: 'Закупки по поставщикам', rows: rank(b.suppliers), onpick: set('supplier') }), bars({ was: wide, title: 'Продажи по сотрудникам', rows: rank(b.sales_employees), onpick: set('employee') }), bars({ was: wide, title: 'Способы оплаты', rows: rank(b.payments).map((r) => ({ ...r, name: state.dict.payments[r.name] || r.name, key: null })) }), b.branches.length > 1 && bars({ was: wide, title: 'Продажи по подразделениям', rows: rank(b.branches), onpick: set('branch') })),
      d.sources_daily.length > 0 && h('details', { class: 'panel' }, h('summary', null, `Сверка выручки по источникам: ${plural(d.sources_daily.length, 'день', 'дня', 'дней')}`), sourceTable(d.sources_daily)));
  }
  function sourceTable(rows) {
    const src = [...new Set(rows.flatMap((r) => Object.keys(r).filter((k) => k !== 'date')))], diff = (r) => { const x = src.map((k) => r[k]).filter((n) => n !== undefined); return Math.max(...x) - Math.min(...x); };
    return table([['Дата', (r) => day(r.date)], ...src.map((k) => [label('sources', k), (r) => (r[k] === undefined ? '—' : num(r[k])), { num: 1 }]), ['Расхождение', (r) => h(diff(r) > 1 ? 'b' : 'span', { class: diff(r) > 1 ? 'badt' : '' }, num(diff(r))), { num: 1 }]], [...rows].sort((a, b) => diff(b) - diff(a)).slice(0, 120), { label: 'Сверка источников' });
  }
  [from, to, step, un.input, ...Object.values(sel)].forEach((x) => x.addEventListener('change', () => load().catch((e) => fill(body, h('p', { class: 'err' }, e.message)))));
  const slow = throttle(load, 1500);
  onEvent((e) => { if (e.business_id === biz.id && ['document.conclusion', 'record.confirmed', 'sync.finished'].includes(e.type)) slow(); }, signal);
  await load();
  return [h('div', { class: 'filters dashf' }, h('div', { class: 'tabset' }, [['День', 1], ['Неделя', 7], ['Месяц', 30], ['Всё', 0]].map(([t, n]) => button(t, quick(n), { kind: 'ghost small' }))), field('С', from), field('По', to), field('Шаг', step), h('details', { class: 'more' }, h('summary', null, 'Фильтры'), h('div', { class: 'three' }, field('Подразделение', sel.branch), field('Источник', sel.source), field('Категория', sel.category), field('Поставщик', sel.supplier), field('Сотрудник', sel.employee), un))), body];
}
export { compact };
