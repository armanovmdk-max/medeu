// The report: 19 sections, each line leads to its card, document or metric.
import { h, api, post, state, icon, button, badge, table, period, when, num, money, link, go, canEdit, download, onEvent, facts, dur, dialog } from '../core.js';
import { pickAudit, noAudit, showFinding } from './investigations.js';
import { drill } from './dashboard.js';

export default async function reports({ signal, args, biz }) {
  const { audit, el } = await pickAudit(biz, args[0], 'reports');
  if (!audit) return noAudit('Отчёт формируется автоматически в конце аудита.');
  const rebuild = canEdit() && audit.status === 'done' && button('Пересобрать отчёт', async () => { await post(`/audits/${audit.id}/report`); }, { ico: 'repeat', title: 'Учесть решения по карточкам и правки' });
  onEvent((e) => { if (e.audit_id === audit.id && e.type === 'audit.finished') dispatchEvent(new HashChangeEvent('hashchange')); }, signal);
  let r;
  try { r = await api(`/audits/${audit.id}/report`); } catch (e) {
    return [h('div', { class: 'bar' }, h('p', { class: 'mute' }, audit.title), el), h('div', { class: 'empty' }, h('h3', null, 'Отчёта пока нет'), h('p', null, e.message), button('В командный центр', () => go('command'), { kind: 'primary' }))];
  }
  const H = r.head, scope = { ...(H.period_from && { from: H.period_from }), ...(H.period_to && { to: H.period_to }), ...(H.include_unconfirmed && { unconfirmed: 'true' }) };
  const open = (x) => (x.finding ? () => showFinding(x.finding) : x.document ? () => go('document', x.document) : x.metric ? () => drill(biz, x.metric, scope) : x.recommendation ? () => go('profit', audit.id) : null);
  const tab = (t) => { const refs = t.refs || []; const rows = t.rows.map((c, i) => ({ c, ref: refs[i] })); return table(t.columns.map((c, i) => [c, (x) => x.c[i], { cls: i === 0 ? 'first' : '' }]), rows, { label: t.columns.join(', '), onrow: refs.length ? (x) => x.ref && open(x.ref)?.() : null }); };
  const toc = h('nav', { class: 'toc', 'aria-label': 'Разделы отчёта' }, r.sections.map((s) => h('a', { href: `#s${s.n}`, onclick: (e) => { e.preventDefault(); document.getElementById(`s${s.n}`).scrollIntoView({ behavior: 'smooth' }); } }, `${s.n}. ${s.title}`)));
  return [h('div', { class: 'bar' }, h('div', { class: 'row' }, ['pdf', 'docx', 'xlsx', 'json'].map((f) => button({ pdf: 'PDF', docx: 'Word', xlsx: 'Excel', json: 'JSON' }[f], () => download(`/audits/${audit.id}/report/${f}`), { ico: 'down', kind: f === 'pdf' ? 'primary' : '' })), rebuild), el),
    h('div', { class: 'report' }, toc, h('article', { class: 'paper-r' }, h('header', null, H.demo && badge('DEMO: данные вымышлены', 'warn'), h('h2', null, H.title), h('p', { class: 'mute' }, `${H.business} · ${period(H.period_from, H.period_to)} · отчёт от ${when(H.created_at)} · предварительный`), h('p', { class: 'lead-t' }, r.summary), h('small', { class: 'mute' }, r.summary_by === 'claude' ? 'Вывод написан Claude по расчётам программы' : 'Вывод составлен программой по расчётам')),
      facts(['Подтверждённые потери', money(r.totals.confirmed_loss.amount)], ['Расчётные отклонения', money(r.totals.deviation.amount)], ['Операции для проверки', money(r.totals.suspicious.amount)], ['Экономия по документам', `${money(r.saving.confirmed)} в месяц`], ['Прогноз', `до ${money(r.saving.forecast)} в месяц`]),
      r.sections.map((s) => h('section', { id: `s${s.n}` }, h('h3', null, h('span', null, s.n), s.title), s.text.map((t) => h('p', null, t)), s.ai.map((a) => h('div', { class: 'ai' }, h('h4', null, `${a.agent}, анализ Claude`), h('p', null, a.text))), s.tables.map(tab))),
      r.withdrawn.length > 0 && h('section', null, h('h3', null, 'Снятые карточки'), h('ul', { class: 'plain' }, r.withdrawn.map((w) => h('li', null, h('b', null, `${w.number}. `), `${w.title}: ${w.why}`)))),
      h('section', null, h('h3', null, 'Основания выводов'), h('p', { class: 'mute' }, 'Для каждой карточки: формула, записи и первичные документы.'), h('ul', { class: 'mini' }, r.evidence.map((e) => h('li', null, h('button', { type: 'button', onclick: () => showFinding(e.finding) }, h('b', null, e.number), h('span', null, e.title), h('em', null, `${num(e.total_records)} зап.`))))))))];
}
export { state, icon, dur, link, dialog };
