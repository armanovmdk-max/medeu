// Live command center. Everything on the screen comes from the database and the event stream.
import { h, fill, api, post, state, icon, button, badge, status, dialog, onEvent, throttle, agent, clock, dur, money, num, plural, link, go, canEdit, isAdmin, panel, facts, label, toast, ask, check, field, download, empty, period, when, motion, WEB, numbers, forWindow } from '../core.js';
import { uploadDialog } from './documents.js';
import { showFinding, MANY } from './investigations.js';
import { scene } from '../scene.js';
import { connectClaude } from '../connect.js';
import { voice, listen, who } from '../voice.js';

const STAGES = ['received', 'stored', 'ocr', 'extract', 'table', 'arithmetic', 'handoff', 'match', 'deviations', 'conclusion'];
const watched = new Set(); // audits whose course was already shown on this visit

export default async function command({ signal, biz }) {
  let audits = await api(`/businesses/${biz.id}/audits`), audit = audits[0] ? await api(`/audits/${audits[0].id}`) : null, at = Date.now(), asked = at;
  let docs = await api(`/businesses/${biz.id}/documents`);
  const events = await api(`/events?business_id=${biz.id}&limit=250`), newest = events.at(-1)?.id || 0;

  const controls = h('div', { class: 'row controls' }), phases = h('ol', { class: 'phases' }), clockEl = h('div', { class: 'elapsed' }), sums = h('div', { class: 'sums' }), left = h('p', { class: 'mute left' });
  const live = scene({ signal, onAgent: openAgent, onReplay: replay, onCore: () => (state.claude?.problem ? connectClaude().catch((x) => toast(x.message, 'bad')) : (location.hash = link('settings', 'claude'))), docsLink: link('documents'), reportLink: (id) => link('reports', id) });
  const count = numbers(), feed = h('ol', { class: 'feed', 'aria-label': 'Лента событий' }), line = h('div', { class: 'pipes' });

  const elapsed = () => (audit ? audit.progress.active_ms + (audit.status === 'running' ? Date.now() - at : 0) : 0);

  function drawControls() {
    const st = audit?.status, runs = st === 'running', kids = [];
    if (canEdit()) {
      kids.push(button('Загрузить документы', () => uploadDialog(biz, reloadDocs), { ico: 'upload', kind: docs.length ? '' : 'primary' }));
      if (runs) kids.push(button('Приостановить', () => act('pause'), { ico: 'pause' }));
      if (st === 'paused') kids.push(button('Продолжить', () => act('resume'), { ico: 'play', kind: 'primary' }));
      if (runs || st === 'paused') kids.push(button('Остановить', async () => { if (await ask('Остановить аудит?', 'Результаты завершённых задач сохранятся. Продолжить этот аудит можно будет повторной проверкой.', 'Остановить', 'danger')) await act('stop'); }, { ico: 'stop' }));
      if (!runs && st !== 'paused') kids.push(button('Начать аудит', startDialog, { ico: 'play', kind: docs.length ? 'primary' : '', disabled: !docs.length, title: docs.length ? '' : 'Сначала загрузите документы' }));
      if (['done', 'stopped', 'error'].includes(st)) kids.push(button('Повторить проверку', async () => { if (await ask('Повторить проверку?', 'Все 13 агентов проверят данные заново. Ваши решения по карточкам сохранятся.', 'Повторить')) await act('retry'); }, { ico: 'repeat' }));
      if (st === 'done') kids.push(button('Сформировать отчёт', () => act('report'), { ico: 'report', title: 'Пересобрать отчёт с учётом ваших решений' }));
    }
    if (state.claude?.problem && isAdmin()) kids.push(button('Подключить Claude', connectClaude, { ico: 'plug', kind: 'glow' }));
    if (audit?.report_at) kids.push(button('Открыть отчёт', () => go('reports', audit.id), { ico: 'report' }), button('Экспорт PDF', () => download(`/audits/${audit.id}/report/pdf`), { ico: 'down' }));
    fill(controls, kids);
  }
  async function act(what) { await post(`/audits/${audit.id}/${what}`); await reload(); }

  function drawAudit() {
    voice.may(state.biz.consent?.data || (biz.demo && docs.every((d) => d.name.startsWith('DEMO')))); // DEMO is invented, nobody has to permit it
    drawControls();
    const claude = state.claude?.problem || (audit?.status === 'running' && audit.claude.problem); // what stopped Claude in a finished audit may be gone
    live.show({ audit, docs, claude: claude || '', sub: audit?.claude.calls ? `${plural(audit.claude.calls, 'запрос', 'запроса', 'запросов')}${WEB ? '' : ` · ${num(audit.claude.cost_usd, 2)} $`}` : WEB ? 'ваш аккаунт claude.ai' : state.claude?.model || '' }, asked);
    const p = audit?.progress;
    fill(phases, (p?.phases || Object.entries(state.dict.phases).map(([n, x]) => ({ n, name: x.name, target_from: x.from, target_to: x.to, status: 'pending' }))).map((x) => h('li', { class: x.status, style: { flexGrow: x.target_to - x.target_from } }, h('i', null, h('b', { style: { width: `${x.tasks ? (x.done / x.tasks) * 100 : 0}%` } })), h('span', null, x.name), h('small', null, `${x.target_from}–${x.target_to} мин${x.tasks ? ` · ${x.done} из ${x.tasks}` : ''}`))));
    left.textContent = p && p.left.length ? `Осталось: ${p.left.slice(0, 4).join('; ')}${p.left.length > 4 ? ` и ещё ${p.left.length - 4}` : ''}` : '';
    if (audit) {
      const T = audit.totals, box = (k, tone) => h('a', { href: link('investigations', audit.id, k), class: `sum ${tone}` }, h('span', null, MANY[k]), count(`${audit.id}${k}`, T[k].amount), h('small', null, plural(T[k].count, 'карточка', 'карточки', 'карточек')));
      fill(sums, box('confirmed_loss', 'bad'), box('deviation', 'warn'), box('suspicious', 'mute'));
    } else fill(sums);
    tick();
  }
  function tick() {
    if (!audit) { fill(clockEl, h('span', null, 'Аудит ещё не запускался'), h('small', null, 'Цель первичного аудита — 60 минут')); return; }
    const ms = elapsed();
    fill(clockEl, status(audit.status), h('b', null, dur(ms)), h('small', null, ms > 3.6e6 ? 'дольше цели в 60 минут' : 'цель — до 60 минут'));
  }

  // ---------- documents on the move ----------
  function drawDocs() {
    const active = docs.filter((d) => ['queued', 'processing'].includes(d.status)), shown = (active.length ? active : docs.filter((d) => d.processed_at).sort((a, b) => b.processed_at.localeCompare(a.processed_at))).slice(0, 4);
    fill(line, shown.length ? shown.map((d) => {
      const n = d.status === 'queued' && !d.processed_at ? 1 : STAGES.indexOf(d.stage), photo = d.source === 'paper';
      return h('a', { class: 'pipe', href: link('document', d.id) }, h('div', null, h('b', null, d.name), status(d.status)), h('ol', null, STAGES.filter((x) => photo || x !== 'ocr').map((x) => { const i = STAGES.indexOf(x), waits = d.status === 'waiting_ai' && !d.record_count; return h('li', { class: waits ? (i < 2 ? 'done' : i === 2 ? 'hold' : '') : d.status === 'waiting_ai' && x === 'ocr' ? 'hold' : i < n || d.stage === 'conclusion' ? 'done' : i === n ? 'now' : '', title: state.dict.stages[x] }); })), h('small', null, d.status === 'processing' || d.status === 'queued' ? state.dict.stages[d.stage] || 'В очереди' : d.error || d.conclusion || d.problems[0] || state.dict.stages[d.stage]));
    }) : h('p', { class: 'mute' }, 'Документов пока нет. Загрузите выгрузки из 1С и iiko, выписку банка или фотографии журнала.'));
  }
  const addEvent = (e, fresh) => {
    if (!e.id) return;
    const who = e.agent ? agent(e.agent).title : '';
    feed.prepend(h('li', { class: `${e.level} ${fresh === true ? 'new' : ''}` }, h('time', null, clock(e.at)), h('div', null, h('p', null, e.message), who && !e.message.startsWith(who) && h('small', null, who))));
    while (feed.children.length > 120) feed.lastChild.remove();
  };
  /** The course of the last audit from the journal: first the documents, then the agents. */
  async function replay() {
    const id = audit.id, [run, before] = await Promise.all([api(`/events?audit_id=${id}&limit=500`), api(`/events?business_id=${biz.id}&limit=500`)]);
    if (signal.aborted || !run.length || audit.id !== id) return;
    const start = run.findLastIndex((e) => e.type === 'audit.started'), first = run[Math.max(0, start)];
    watched.add(id);
    live.replay([...before.filter((e) => e.id < first.id && /^document\.(received|handoff)$/.test(e.type)).slice(-48), ...run.slice(Math.max(0, start))], `Запись аудита: ${when(audit.started_at || first.at)}`);
  }

  async function openAgent(id) {
    const list = (audit?.tasks || []).filter((t) => t.agent === id), a = agent(id);
    const shut = new AbortController(), onclose = () => shut.abort();
    if (!list.length) { dialog(a.title, [h('p', { class: 'code' }, a.name), listen(id, `${who(id)} Моя работа: ${a.duty}. Жду запуска аудита.`, shut.signal), h('p', null, a.duty), h('p', { class: 'mute' }, 'Задача появится после запуска аудита.')], { drawer: true, onclose }); return; }
    const body = h('div'), d = dialog(a.title, body, { drawer: true, onclose });
    const parts = await Promise.all(list.map((t) => api(`/tasks/${t.id}`)));
    fill(body, h('p', { class: 'code' }, a.name), listen(id, [who(id), ...parts.map((t) => t.say)].join(' '), shut.signal), parts.map((t) => taskView(t, audit, async (what) => { await post(`/tasks/${t.id}/${what}`); d.close(); await reload(); })));
  }

  /** Brings the agents on the screen of a phone, where the buttons are above them. */
  const look = () => live.el.scrollIntoView({ block: innerWidth > 900 ? 'nearest' : 'start', behavior: motion.on ? 'smooth' : 'auto' });
  const lookFirst = () => { if (live.playing && innerWidth <= 900 && scrollY < 5) look(); }; // only while the person has not moved the page

  async function startDialog() {
    const f = await forWindow(api(`/businesses/${biz.id}/filters`));
    if (!f) return;
    const from = h('input', { type: 'date', value: f.from || '' }), to = h('input', { type: 'date', value: f.to || '' });
    const waiting = docs.reduce((n, d) => n + d.to_review, 0), un = check('Учитывать неподтверждённые записи', { disabled: !waiting }), ai = check('Использовать Claude', { checked: !state.claude?.problem, disabled: Boolean(state.claude?.problem) });
    const branch = f.branches.map((b) => check(b, { value: b })), src = f.sources.map((x) => check(label('sources', x), { value: x, checked: true }));
    const d = dialog('Новый аудит', [h('div', { class: 'two' }, field('Начало периода', from), field('Конец периода', to)), h('fieldset', null, h('legend', null, 'Источники'), src), branch.length > 1 && h('fieldset', null, h('legend', null, 'Подразделения'), branch, h('small', null, 'Ничего не отмечено — проверяются все')),
      h('fieldset', null, h('legend', null, 'Условия'), un, waiting ? h('small', null, `Ждут проверки: ${plural(waiting, 'запись', 'записи', 'записей')}. С такими данными вывод не станет подтверждённой потерей`) : null, ai, state.claude?.problem && h('small', null, `${state.claude.problem} Расчёты выполнит программа.`), state.claude?.problem && isAdmin() && button('Подключить Claude', () => { d.close(); return connectClaude(); }, { ico: 'plug', kind: 'small' }))], { actions: [button('Начать аудит', async () => {
      const sources = src.filter((x) => x.input.checked).map((x) => x.input.value);
      if (!sources.length) throw new Error('Отметьте хотя бы один источник');
      await post(`/businesses/${biz.id}/audits`, { period_from: from.value || null, period_to: to.value || null, sources: sources.length === src.length ? [] : sources, branches: branch.filter((x) => x.input.checked).map((x) => x.input.value), include_unconfirmed: un.input.checked, use_ai: ai.input.checked });
      d.close(); look(); await reload();
    }, { kind: 'primary', ico: 'play' })] });
  }

  async function reload() {
    const from = Date.now();
    audits = await api(`/businesses/${biz.id}/audits`);
    audit = audits[0] ? await api(`/audits/${audits[0].id}`) : null; at = Date.now(); asked = from;
    if (!signal.aborted) drawAudit();
  }
  async function reloadDocs() { docs = await api(`/businesses/${biz.id}/documents`); if (!signal.aborted) { drawDocs(); drawAudit(); } }
  const slow = throttle(reload, 350), slowDocs = throttle(reloadDocs, 500);
  onEvent((e) => {
    if (e.business_id !== biz.id || (e.id && e.id <= newest)) return;
    addEvent(e, true); live.event(e);
    if (e.type === 'audit.started') watched.add(e.audit_id);
    if (e.type === 'agent.step') { const t = audit?.tasks.find((x) => x.id === e.data.task_id); if (t) { t.step = e.message; if (e.data.records) t.records = e.data.records; drawAudit(); } }
    else if (/^(audit|agent|finding)\./.test(e.type)) slow();
    if (e.type.startsWith('document.') || e.type.startsWith('sync.')) slowDocs();
  }, signal);
  const timer = setInterval(() => audit?.status === 'running' && tick(), 1000);
  signal.addEventListener('abort', () => clearInterval(timer));

  events.slice(-60).forEach((e) => addEvent(e)); drawDocs(); drawAudit();
  if (!audit) { events.filter((e) => Date.now() - Date.parse(e.at) < 20000).forEach(live.event); setTimeout(() => !signal.aborted && lookFirst(), 500); } // the documents came while the screen was opening
  if (audit?.status === 'done' && motion.on && !watched.has(audit.id)) setTimeout(() => !signal.aborted && replay().then(lookFirst, () => {}), 700);
  document.addEventListener('claude', drawAudit, { signal });
  return [
    h('div', { class: 'bar' }, controls, clockEl), phases, left,
    h('div', { class: 'deck' }, live.el, h('section', { class: 'panel events' }, h('header', { class: 'ph' }, h('h2', null, 'События'), badge('в реальном времени', 'run')), feed)),
    sums, panel(h('h2', null, 'Обработка документов'), line),
  ];
}

export function taskView(t, audit, act) {
  const r = t.result || {}, ai = t.ai || {}, open = ['pending', 'running', 'paused'].includes(t.status);
  const aiText = { ok: `Claude: ${plural(ai.calls || 0, 'запрос', 'запроса', 'запросов')}${WEB ? '' : `, ${num(ai.cost_usd, 3)} $`}`, off: `Без Claude. ${ai.reason || ''}`, error: `Claude не ответил: ${ai.reason || ''}` }[ai.status];
  return h('article', { class: 'task' }, h('header', null, h('h3', null, t.title), status(t.status)), t.step && h('p', null, t.step), t.summary && h('p', null, t.summary), t.error && h('p', { class: 'err' }, t.error),
    facts(['Записей обработано', num(t.records)], ['Документов', t.document_list.length], ['Карточек', t.findings], ['Время', dur(t.ms)], ['Попыток', t.attempts > 1 && t.attempts]),
    aiText && h('p', { class: 'mute' }, aiText), ai.unverified?.length > 0 && h('p', { class: 'note warn' }, icon('warn'), `В тексте Claude есть числа, которых нет в данных: ${ai.unverified.join(', ')}. Не используйте их.`),
    r.limits?.length > 0 && h('div', null, h('h4', null, 'Ограничения'), h('ul', null, r.limits.map((x) => h('li', null, x)))), r.missing_data?.length > 0 && h('div', null, h('h4', null, 'Не хватает данных'), h('ul', null, r.missing_data.map((x) => h('li', null, x)))),
    r.unread?.length > 0 && h('div', null, h('h4', null, 'Не прочитано'), h('ul', null, r.unread.map((x) => h('li', null, h('a', { href: link('document', x.id) }, x.name), ` — ${x.why || ''}`)))),
    t.received_from.length > 0 && h('p', { class: 'flow' }, 'Получил от: ', t.received_from.map((x) => x.title).join(', ')), t.handed_to.length > 0 && h('p', { class: 'flow' }, 'Передаёт: ', t.handed_to.map((x) => x.title).join(', ')),
    t.cards.length > 0 && h('div', null, h('h4', null, 'Карточки'), h('ul', { class: 'mini' }, t.cards.map((f) => h('li', null, h('button', { type: 'button', onclick: () => showFinding(f.id) }, h('b', null, f.number), h('span', null, f.title), h('em', null, f.amount === null ? '' : money(f.amount))))))),
    t.document_list.length > 0 && h('details', null, h('summary', null, `Документы: ${t.document_list.length}`), h('ul', null, t.document_list.map((d) => h('li', null, h('a', { href: link('document', d.id) }, d.name), ` · ${num(d.records)} зап.`)))),
    canEdit() && h('div', { class: 'row' }, open && ['running', 'paused'].includes(audit.status) && button('Остановить задачу', () => act('stop'), { ico: 'stop' }), !open && audit.status !== 'paused' && button('Повторить проверку', () => act('retry'), { ico: 'repeat', title: 'Повторить эту задачу и всё, что от неё зависит' })));
}
export { empty, toast, period };
