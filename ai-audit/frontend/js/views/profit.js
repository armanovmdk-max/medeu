// Recommendations: savings proven by documents are kept apart from forecasts.
import { h, fill, api, icon, badge, button, field, facts, money, link, plural, canEdit, toast, dialog, num, numbers } from '../core.js';
import { pickAudit, noAudit, showFinding } from './investigations.js';

export default async function profit({ signal, args, biz }) {
  const { audit, el } = await pickAudit(biz, args[0], 'profit');
  if (!audit) return noAudit('Рекомендации строятся по данным аудита.');
  const list = h('div', { class: 'recs-l' }), top = h('div', { class: 'sums' }), count = numbers();
  async function load() {
    const rs = await api(`/audits/${audit.id}/recommendations`);
    if (signal.aborted) return;
    const sum = (kind, k) => rs.filter((r) => r.saving_kind === kind).reduce((n, r) => n + (r[k] || 0), 0);
    fill(top, h('div', { class: 'sum good' }, h('span', null, 'Экономия по документам'), count('saved', sum('confirmed', 'saving_month'), (v) => `${money(v)} в месяц`), h('small', null, 'переплаты и потери, видимые в загруженных документах')), h('div', { class: 'sum warn' }, h('span', null, 'Прогноз'), count('forecast', sum('forecast', 'saving_month') + sum('forecast', 'profit_month'), (v) => `до ${money(v)} в месяц`), h('small', null, 'если выполнятся допущения; эффекты могут пересекаться')), h('div', { class: 'sum mute' }, h('span', null, 'Можно вернуть разово'), count('once', rs.reduce((n, r) => n + (r.once || 0), 0)), h('small', null, 'после подтверждения документами')));
    fill(list, rs.length ? rs.map((r) => h('article', { class: 'rec' }, h('div', { class: 'pr' }, h('b', null, r.priority), h('small', null, 'приоритет')), h('div', { class: 'rb' }, h('header', null, h('h3', null, r.title), badge(r.saving_kind === 'confirmed' ? 'По документам' : 'Прогноз', r.saving_kind === 'confirmed' ? 'good' : 'warn')),
      h('div', { class: 'two' }, h('div', null, h('h4', null, 'Проблема'), h('p', null, r.problem), h('h4', null, 'Причина'), h('p', null, r.cause)), h('div', null, h('h4', null, 'Решение'), h('p', null, r.solution), r.ai_comment && [h('h4', null, 'Комментарий Claude'), h('p', null, r.ai_comment)])),
      h('div', { class: 'formula' }, h('span', null, 'Расчёт'), h('code', null, r.formula)),
      facts(['Экономия в месяц', r.saving_month && money(r.saving_month)], ['Прибыль в месяц', r.profit_month && `+${money(r.profit_month)}`], ['Разово', r.once && money(r.once)], ['Срок внедрения', r.days ? plural(r.days, 'день', 'дня', 'дней') : '—'], ['Стоимость', r.cost === null ? 'нужна оценка' : r.cost === 0 ? 'без вложений' : money(r.cost)], ['Окупаемость', r.payback]),
      r.details.length > 0 && h('details', null, h('summary', null, `Расшифровка: ${r.details.length}`), h('ul', { class: 'plain' }, r.details.map((x) => h('li', null, typeof x === 'string' ? x : Object.values(x).filter((v) => v !== null && typeof v !== 'object').map((v) => (typeof v === 'number' ? num(v) : v)).join(' · '))))),
      h('p', { class: 'src' }, 'Источники: ', r.findings.map((f) => [h('button', { type: 'button', class: 'lnk', onclick: () => showFinding(f.id) }, f.number), ' ']), r.documents.map((d, i) => [i > 0 && ', ', h('a', { href: link('document', d.id) }, d.name)])),
      canEdit() && h('div', { class: 'row' }, button('Указать стоимость внедрения', () => cost(r), { ico: 'edit' }))))) : h('p', { class: 'mute' }, 'Для рекомендаций не хватает данных. Загрузите закупки, себестоимость и расходы.'));
  }
  function cost(r) {
    const i = h('input', { type: 'number', min: 0, step: 'any', value: r.cost ?? '' });
    const d = dialog('Стоимость внедрения', [h('p', null, r.title), field(`Сумма, ${biz.currency}`, i, 'Оставьте пустым, если оценки пока нет. Окупаемость пересчитается')], { actions: [button('Сохранить', async () => { const x = await api(`/recommendations/${r.id}`, { method: 'PATCH', body: { cost: i.value === '' ? null : Number(i.value) } }); d.close(); toast(`Окупаемость: ${x.payback}`, 'good'); await load(); }, { kind: 'primary' })] });
  }
  await load();
  return [h('div', { class: 'bar' }, h('p', { class: 'mute' }, `По аудиту «${audit.title}»`), el), audit.status !== 'done' && h('p', { class: 'note warn' }, icon('warn'), 'Аудит не завершён: рекомендации появятся в конце.'), top, list];
}
