// Live command center. Everything on the screen comes from the database and the event stream.
import { h, s, fill, api, post, state, icon, button, badge, status, STATUS, dialog, onEvent, throttle, agent, clock, dur, money, num, plural, link, go, canEdit, panel, facts, label, toast, ask, check, field, download, empty, period, WEB } from '../core.js';
import { uploadDialog } from './documents.js';
import { showFinding, MANY } from './investigations.js';

// around the core clockwise in the order of work
const PLACE = { chief: [50, 10], ocr: [70.5, 10], cash: [89, 27], stock: [90, 48], foodcost: [89, 69], purchase: [81.5, 89], hr: [60.5, 90], sales: [39.5, 90], accounting: [18.5, 89], finance: [11, 69], fraud: [10, 48], qc: [11, 27], profit: [29.5, 10] };
const PRIORITY = ['running', 'error', 'review', 'pending', 'paused', 'stopped', 'done'];
const STAGES = ['received', 'stored', 'ocr', 'extract', 'table', 'arithmetic', 'handoff', 'match', 'deviations', 'conclusion'];
const calm = matchMedia('(prefers-reduced-motion: reduce)');

export default async function command({ signal, biz }) {
  let audits = await api(`/businesses/${biz.id}/audits`), audit = audits[0] ? await api(`/audits/${audits[0].id}`) : null, at = Date.now();
  let docs = await api(`/businesses/${biz.id}/documents`);
  const events = await api(`/events?business_id=${biz.id}&limit=60`);

  const controls = h('div', { class: 'row controls' }), phases = h('ol', { class: 'phases' }), clockEl = h('div', { class: 'elapsed' }), sums = h('div', { class: 'sums' }), left = h('p', { class: 'mute left' });
  const nodes = {}, links = {}, wires = s('svg', { viewBox: '0 0 100 100', preserveAspectRatio: 'none', class: 'wires', 'aria-hidden': 'true' }), sparks = h('div', { class: 'sparks', 'aria-hidden': 'true' });
  const coreText = h('span', { class: 'cs' }), coreSub = h('small'), core = h('button', { type: 'button', class: 'core', onclick: () => (location.hash = link('settings', 'claude')) }, h('i', { class: 'ring r1' }), h('i', { class: 'ring r2' }), h('i', { class: 'ball' }), h('span', { class: 'ct' }, h('b', null, 'CLAUDE AI CORE'), coreText, coreSub));
  const stage = h('div', { class: 'stage' }, wires, sparks, core);
  for (const a of state.dict.agents) {
    const [x, y] = PLACE[a.id], dx = 50 - x, dy = 48 - y;
    links[a.id] = s('path', { d: `M50 48Q${50 - dx * 0.35} ${48 - dy * 0.75} ${x} ${y}`, 'vector-effect': 'non-scaling-stroke' });
    wires.append(links[a.id]);
    nodes[a.id] = h('button', { type: 'button', class: 'agent', style: { '--x': `${x}%`, '--y': `${y}%` }, onclick: () => openAgent(a.id) }, h('b', null, a.name), h('span', { class: 'at' }, a.title), h('span', { class: 'as' }), h('span', { class: 'an' }));
    stage.append(nodes[a.id]);
  }
  const feed = h('ol', { class: 'feed', 'aria-label': 'Лента событий' }), line = h('div', { class: 'pipes' });

  const taskOf = (id) => (audit?.tasks || []).filter((t) => t.agent === id).sort((a, b) => PRIORITY.indexOf(a.status) - PRIORITY.indexOf(b.status))[0];
  const elapsed = () => (audit ? audit.progress.active_ms + (audit.status === 'running' ? Date.now() - at : 0) : 0);

  function drawControls() {
    const st = audit?.status, live = st === 'running', kids = [];
    if (canEdit()) {
      kids.push(button('Загрузить документы', () => uploadDialog(biz, reloadDocs), { ico: 'upload', kind: docs.length ? '' : 'primary' }));
      if (live) kids.push(button('Приостановить', () => act('pause'), { ico: 'pause' }));
      if (st === 'paused') kids.push(button('Продолжить', () => act('resume'), { ico: 'play', kind: 'primary' }));
      if (live || st === 'paused') kids.push(button('Остановить', async () => { if (await ask('Остановить аудит?', 'Результаты завершённых задач сохранятся. Продолжить этот аудит можно будет повторной проверкой.', 'Остановить', 'danger')) await act('stop'); }, { ico: 'stop' }));
      if (!live && st !== 'paused') kids.push(button('Начать аудит', startDialog, { ico: 'play', kind: docs.length ? 'primary' : '', disabled: !docs.length, title: docs.length ? '' : 'Сначала загрузите документы' }));
      if (['done', 'stopped', 'error'].includes(st)) kids.push(button('Повторить проверку', async () => { if (await ask('Повторить проверку?', 'Все 13 агентов проверят данные заново. Ваши решения по карточкам сохранятся.', 'Повторить')) await act('retry'); }, { ico: 'repeat' }));
      if (st === 'done') kids.push(button('Сформировать отчёт', () => act('report'), { ico: 'report', title: 'Пересобрать отчёт с учётом ваших решений' }));
    }
    if (audit?.report_at) kids.push(button('Открыть отчёт', () => go('reports', audit.id), { ico: 'report' }), button('Экспорт PDF', () => download(`/audits/${audit.id}/report/pdf`), { ico: 'down' }));
    fill(controls, kids);
  }
  async function act(what) { await post(`/audits/${audit.id}/${what}`); await reload(); }

  function drawAudit() {
    drawControls();
    const claude = state.claude?.problem ?? audit?.claude.problem, busy = (audit?.tasks || []).filter((t) => t.status === 'running').length;
    core.classList.toggle('busy', busy > 0 || docs.some((d) => d.status === 'processing')); core.classList.toggle('off', Boolean(claude));
    coreText.textContent = claude ? 'не подключён' : busy ? `работает: ${plural(busy, 'задача', 'задачи', 'задач')}` : 'готов к работе';
    coreSub.textContent = claude ? 'считает только программа' : audit?.claude.calls ? `${plural(audit.claude.calls, 'запрос', 'запроса', 'запросов')}${WEB ? '' : ` · ${num(audit.claude.cost_usd, 2)} $`}` : WEB ? 'ваш аккаунт claude.ai' : state.claude?.model || '';
    core.title = claude || 'Настройки Claude';
    for (const a of state.dict.agents) {
      const t = taskOf(a.id), el = nodes[a.id], [text, tone] = STATUS[t?.status || 'pending'];
      el.className = `agent ${tone}`;
      fill(el.querySelector('.as'), h('i'), text);
      el.querySelector('.an').textContent = !t ? '' : t.status === 'running' ? t.step || 'Работает' : [t.records ? `${num(t.records)} зап.` : '', t.findings ? `${t.findings} карт.` : ''].filter(Boolean).join(' · ');
      el.setAttribute('aria-label', `${a.title}: ${text}. ${a.duty}`);
      links[a.id].setAttribute('class', t ? `on ${tone}` : '');
    }
    const p = audit?.progress;
    fill(phases, (p?.phases || Object.entries(state.dict.phases).map(([n, x]) => ({ n, name: x.name, target_from: x.from, target_to: x.to, status: 'pending' }))).map((x) => h('li', { class: x.status, style: { flexGrow: x.target_to - x.target_from } }, h('i', null, h('b', { style: { width: `${x.tasks ? (x.done / x.tasks) * 100 : 0}%` } })), h('span', null, x.name), h('small', null, `${x.target_from}–${x.target_to} мин${x.tasks ? ` · ${x.done} из ${x.tasks}` : ''}`))));
    left.textContent = p && p.left.length ? `Осталось: ${p.left.slice(0, 4).join('; ')}${p.left.length > 4 ? ` и ещё ${p.left.length - 4}` : ''}` : '';
    if (audit) {
      const T = audit.totals, box = (k, tone) => h('a', { href: link('investigations', audit.id, k), class: `sum ${tone}` }, h('span', null, MANY[k]), h('b', null, money(T[k].amount)), h('small', null, plural(T[k].count, 'карточка', 'карточки', 'карточек')));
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
  const addEvent = (e) => {
    if (!e.id) return;
    const who = e.agent ? agent(e.agent).title : '';
    feed.prepend(h('li', { class: e.level }, h('time', null, clock(e.at)), h('div', null, h('p', null, e.message), who && !e.message.startsWith(who) && h('small', null, who))));
    while (feed.children.length > 120) feed.lastChild.remove();
  };
  function spark(from, to) { // a real hand-off: agent → core → agent
    if (calm.matches || !PLACE[from] || !PLACE[to] || document.hidden || sparks.children.length > 12) return;
    const p = [PLACE[from], [50, 48], PLACE[to]].map(([x, y]) => ({ left: `${x}%`, top: `${y}%` })), dot = h('i');
    sparks.append(dot);
    dot.animate([{ ...p[0], opacity: 0 }, { ...p[0], opacity: 1, offset: 0.06 }, { ...p[1], opacity: 1, offset: 0.5 }, { ...p[2], opacity: 1, offset: 0.94 }, { ...p[2], opacity: 0 }], { duration: 1500, easing: 'ease-in-out' }).onfinish = () => dot.remove();
    nodes[to].animate([{ filter: 'brightness(1)' }, { filter: 'brightness(1.6)' }, { filter: 'brightness(1)' }], { duration: 700, delay: 1300 });
  }

  async function openAgent(id) {
    const list = (audit?.tasks || []).filter((t) => t.agent === id), a = agent(id);
    if (!list.length) { dialog(a.title, [h('p', { class: 'code' }, a.name), h('p', null, a.duty), h('p', { class: 'mute' }, 'Задача появится после запуска аудита.')], { drawer: true }); return; }
    const body = h('div'), d = dialog(a.title, body, { drawer: true });
    const parts = await Promise.all(list.map((t) => api(`/tasks/${t.id}`)));
    fill(body, h('p', { class: 'code' }, a.name), parts.map((t) => taskView(t, audit, async (what) => { await post(`/tasks/${t.id}/${what}`); d.close(); await reload(); })));
  }

  async function startDialog() {
    const f = await api(`/businesses/${biz.id}/filters`), from = h('input', { type: 'date', value: f.from || '' }), to = h('input', { type: 'date', value: f.to || '' });
    const waiting = docs.reduce((n, d) => n + d.to_review, 0), un = check('Учитывать неподтверждённые записи', { disabled: !waiting }), ai = check('Использовать Claude', { checked: !state.claude?.problem, disabled: Boolean(state.claude?.problem) });
    const branch = f.branches.map((b) => check(b, { value: b })), src = f.sources.map((x) => check(label('sources', x), { value: x, checked: true }));
    const d = dialog('Новый аудит', [h('div', { class: 'two' }, field('Начало периода', from), field('Конец периода', to)), h('fieldset', null, h('legend', null, 'Источники'), src), branch.length > 1 && h('fieldset', null, h('legend', null, 'Подразделения'), branch, h('small', null, 'Ничего не отмечено — проверяются все')),
      h('fieldset', null, h('legend', null, 'Условия'), un, waiting ? h('small', null, `Ждут проверки: ${plural(waiting, 'запись', 'записи', 'записей')}. С такими данными вывод не станет подтверждённой потерей`) : null, ai, state.claude?.problem && h('small', null, `${state.claude.problem} Расчёты выполнит программа.`))], { actions: [button('Начать аудит', async () => {
      const sources = src.filter((x) => x.input.checked).map((x) => x.input.value);
      if (!sources.length) throw new Error('Отметьте хотя бы один источник');
      await post(`/businesses/${biz.id}/audits`, { period_from: from.value || null, period_to: to.value || null, sources: sources.length === src.length ? [] : sources, branches: branch.filter((x) => x.input.checked).map((x) => x.input.value), include_unconfirmed: un.input.checked, use_ai: ai.input.checked });
      d.close(); await reload();
    }, { kind: 'primary', ico: 'play' })] });
  }

  async function reload() {
    audits = await api(`/businesses/${biz.id}/audits`);
    audit = audits[0] ? await api(`/audits/${audits[0].id}`) : null; at = Date.now();
    if (!signal.aborted) drawAudit();
  }
  async function reloadDocs() { docs = await api(`/businesses/${biz.id}/documents`); if (!signal.aborted) { drawDocs(); drawAudit(); } }
  const slow = throttle(reload, 350), slowDocs = throttle(reloadDocs, 500);
  onEvent((e) => {
    if (e.business_id !== biz.id) return;
    addEvent(e);
    if (e.type === 'agent.step') { const t = audit?.tasks.find((x) => x.id === e.data.task_id); if (t) { t.step = e.message; if (e.data.records) t.records = e.data.records; drawAudit(); } }
    else if (/^(audit|agent|finding)\./.test(e.type)) slow();
    if (e.type.startsWith('document.') || e.type.startsWith('sync.')) slowDocs();
    if (e.type === 'agent.handoff' || e.type === 'document.handoff') spark(e.data.from_agent, e.data.to_agent);
  }, signal);
  const timer = setInterval(() => audit?.status === 'running' && tick(), 1000);
  signal.addEventListener('abort', () => clearInterval(timer));

  events.forEach(addEvent); drawDocs(); drawAudit();
  if (!state.claude) setTimeout(() => !signal.aborted && drawAudit(), 600);
  return [
    h('div', { class: 'bar' }, controls, clockEl), phases, left,
    h('div', { class: 'deck' }, stage, h('section', { class: 'panel events' }, h('header', { class: 'ph' }, h('h2', null, 'События'), badge('в реальном времени', 'run')), feed)),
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
