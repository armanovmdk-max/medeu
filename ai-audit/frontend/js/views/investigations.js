// Finding cards: what was found, the formula, evidence, other explanations, a decision of a person.
import { h, fill, api, post, state, icon, badge, button, dialog, select, facts, day, num, money, link, plural, canEdit, onEvent, throttle, agent, toast, empty, go, when, numbers, changes, waits } from '../core.js';
import { evidenceTable } from './dashboard.js';

const RISK = { high: 'bad', mid: 'warn', low: 'mute' }, QC = { passed: 'good', failed: 'bad', needs_human: 'warn', pending: 'mute' }, DEC = { open: ['Решение не принято', 'mute'], confirmed: ['Подтверждено человеком', 'good'], dismissed: ['Снято человеком', 'mute'] };
export const MANY = { confirmed_loss: 'Подтверждённые потери', deviation: 'Расчётные отклонения', suspicious: 'Операции для проверки' };
export const amount = (f) => (f.amount === null ? 'сумма не рассчитывается' : money(f.amount));

/** Used on every page that needs the audit list. */
export async function pickAudit(biz, wanted, view) {
  const list = await api(`/businesses/${biz.id}/audits`), a = list.find((x) => x.id === Number(wanted)) || list[0];
  const el = list.length > 1 && select(list.map((x) => [x.id, `${x.title} · № ${x.id}`]), a?.id, { 'aria-label': 'Аудит', onchange: (e) => go(view, e.target.value) });
  return { audit: a, el };
}
export const noAudit = (text) => waits('chief', empty('Аудит ещё не проводился', text, button('В командный центр', () => go('command'), { kind: 'primary' })));

export async function showFinding(id, changed) {
  const body = h('div'), d = dialog('Карточка расследования', body, { drawer: true, wide: true });
  async function load() {
    const f = await api(`/findings/${id}`), note = h('textarea', { rows: 2, maxLength: 2000, value: f.decision_note, placeholder: 'Что показала проверка' });
    d.el.querySelector('h2').textContent = `${f.number}. ${f.title}`;
    const decide = (decision) => async () => { await post(`/findings/${id}/decision`, { decision, note: note.value }); toast('Решение сохранено. Пересоберите отчёт, чтобы оно вошло в него', 'good'); await load(); changed?.(); };
    fill(body, h('div', { class: 'row' }, badge(state.dict.categories[f.category], f.category === 'confirmed_loss' ? 'bad' : f.category === 'deviation' ? 'warn' : 'mute'), badge(`Риск: ${state.dict.risks[f.risk].toLowerCase()}`, RISK[f.risk]), badge(state.dict.qc[f.qc], QC[f.qc]), f.origin === 'claude' && badge('Гипотеза Claude', 'mute')),
      h('p', { class: 'hero' }, amount(f)), h('p', { class: 'lead-t' }, f.problem), h('div', { class: 'formula' }, h('span', null, 'Формула расчёта'), h('code', null, f.formula)),
      facts(['Дата', f.date && day(f.date)], ['Уверенность', `${num(f.confidence * 100, 0)}%`], ['Проверил', f.agent_title], ['Независимый контроль', f.qc_note]),
      f.category !== 'confirmed_loss' && h('p', { class: 'note' }, 'Это повод для проверки. Карточка не доказывает нарушение и не указывает на виновного.'),
      f.overlaps.length > 0 && h('p', { class: 'note' }, 'Сумма пересекается с карточками: ', f.overlaps.map((n, i) => [i > 0 && ', ', f.overlap_ids[n] ? h('button', { type: 'button', class: 'lnk', onclick: () => { d.close(); showFinding(f.overlap_ids[n], changed); } }, n) : n]), '. В итогах она считается один раз.'),
      h('div', { class: 'two' }, h('div', null, h('h4', null, 'Другие объяснения'), h('ul', null, f.alternatives.map((x) => h('li', null, x)))), h('div', null, h('h4', null, 'Что проверить человеку'), h('ul', { class: 'checks' }, f.checks.map((x) => h('li', null, x))))),
      f.ai_comment && h('div', { class: 'ai' }, h('h4', null, 'Комментарий Claude'), h('p', null, f.ai_comment)), f.details.length > 0 && h('details', null, h('summary', null, `Расшифровка: ${f.details.length}`), h('ul', { class: 'plain' }, f.details.map((x) => h('li', null, typeof x === 'string' ? x : Object.values(x).filter((v) => v !== null && typeof v !== 'object').join(' · '))))),
      h('h3', { class: 'sub' }, `Доказательные записи: ${num(f.total_records)}`), evidenceTable(f.evidence), f.total_records > f.evidence.length && h('p', { class: 'mute' }, `Показаны первые ${f.evidence.length}.`),
      h('p', null, 'Первичные документы: ', f.document_list.map((x, i) => [i > 0 && ', ', h('a', { href: link('document', x.id) }, x.name)])), f.recommendations.length > 0 && h('p', null, 'Рекомендации: ', f.recommendations.map((x, i) => [i > 0 && ', ', h('a', { href: link('profit', f.audit_id) }, x.title)])),
      h('section', { class: 'decision' }, h('h3', null, 'Решение человека'), h('p', null, badge(...DEC[f.decision]), f.decided_by && ` ${f.decided_by}`), canEdit() ? [note, h('div', { class: 'row' }, button('Подтвердить', decide('confirmed'), { kind: 'primary', ico: 'ok' }), button('Снять', decide('dismissed'), { ico: 'close', title: 'Нужна причина' }), f.decision !== 'open' && button('Вернуть на проверку', decide('open'), { ico: 'repeat' }))] : f.decision_note && h('p', null, f.decision_note)));
  }
  fill(body, h('p', { class: 'mute' }, 'Загрузка…'));
  await load();
}

export default async function investigations({ signal, args, biz }) {
  const { audit, el } = await pickAudit(biz, args[0], 'investigations');
  if (!audit) return noAudit('Карточки появятся после первого аудита.');
  let data, cat = args[1] || '';
  const count = numbers(), seen = changes((f) => `${f.decision}${f.qc}${f.amount}`);
  const top = h('div', { class: 'sums' }), list = h('div', { class: 'cards wide' }), ag = select([['', 'Все агенты'], ...state.dict.agents.map((a) => [a.id, a.title])], '', { 'aria-label': 'Агент' }), risk = select([['', 'Любой риск'], ...Object.entries(state.dict.risks)], '', { 'aria-label': 'Риск' }), dec = select([['', 'Любое решение'], ['open', 'Без решения'], ['confirmed', 'Подтверждённые'], ['dismissed', 'Снятые']], '', { 'aria-label': 'Решение' }), sort = select([['risk', 'Сначала высокий риск'], ['amount', 'Сначала крупные суммы'], ['date', 'Сначала новые']], 'risk', { 'aria-label': 'Порядок' });
  function draw() {
    const T = data.totals, order = { high: 0, mid: 1, low: 2 };
    fill(top, ['', 'confirmed_loss', 'deviation', 'suspicious'].map((k) => h('button', { type: 'button', class: `sum ${{ confirmed_loss: 'bad', deviation: 'warn' }[k] || 'mute'} ${cat === k ? 'on' : ''}`, 'aria-pressed': String(cat === k), onclick: () => { cat = k; draw(); } }, h('span', null, k ? MANY[k] : 'Все карточки'), k ? count(k, T[k].amount) : count('all', data.items.length, num), h('small', null, k ? `${plural(T[k].count, 'карточка', 'карточки', 'карточек')}${T[k].skipped ? `, без повторного счёта ${T[k].skipped}` : ''}` : T.dismissed ? `снято: ${T.dismissed}` : 'с формулой и документами'))));
    const rows = data.items.filter((f) => (!cat || f.category === cat) && (!ag.value || f.agent === ag.value) && (!risk.value || f.risk === risk.value) && (!dec.value || f.decision === dec.value)).sort((a, b) => (sort.value === 'amount' ? (b.amount || 0) - (a.amount || 0) : sort.value === 'date' ? (b.date || '').localeCompare(a.date || '') : order[a.risk] - order[b.risk] || (b.amount || 0) - (a.amount || 0)));
    fill(list, rows.length ? rows.map((f) => h('button', { type: 'button', class: `card find ${f.category} ${f.decision} ${seen.of(f).class}`, style: seen.of(f).style, onclick: () => showFinding(f.id, load) }, h('header', null, h('code', null, f.number), h('span', { class: 'mute' }, f.date ? day(f.date) : ''), badge(`Риск: ${state.dict.risks[f.risk].toLowerCase()}`, RISK[f.risk])), h('h3', null, f.title), h('b', { class: 'amt' }, amount(f)), h('p', { class: 'cat' }, state.dict.categories[f.category]), h('p', { class: 'mute' }, f.formula), h('footer', null, h('span', null, agent(f.agent).title), h('span', null, plural(f.records, 'запись', 'записи', 'записей')), f.decision !== 'open' ? badge(...DEC[f.decision]) : badge(state.dict.qc[f.qc], QC[f.qc])))) : h('p', { class: 'mute' }, data.items.length ? 'По этим условиям карточек нет.' : 'Отклонений не найдено. Проверьте в отчёте, каких данных не хватило.'));
  }
  async function load() { data = await api(`/audits/${audit.id}/findings`); if (!signal.aborted) { seen.look(data.items); draw(); } }
  [ag, risk, dec, sort].forEach((x) => x.addEventListener('change', draw));
  const slow = throttle(load, 800);
  onEvent((e) => { if (e.audit_id === audit.id && /^(agent\.finished|finding|audit)/.test(e.type)) slow(); }, signal);
  await load();
  if (Number(args[2])) setTimeout(() => !signal.aborted && showFinding(Number(args[2]), load), 0);
  return [h('div', { class: 'bar' }, h('p', { class: 'mute' }, `${audit.title}, ${when(audit.started_at)}`), el), audit.status !== 'done' && h('p', { class: 'note warn' }, icon('warn'), 'Аудит не завершён: список может измениться.'), top, h('div', { class: 'filters' }, ag, risk, dec, sort), list];
}
