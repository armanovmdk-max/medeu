// The live scene: thirteen agents at work and the papers that fly between them.
// It plays only events of the journal, in their order. A quick audit takes a second, so the scene plays it slower and says so.
import { h, s, fill, state, icon, badge, button, STATUS, GLYPH, num, plural, motion, isAdmin, bot } from './core.js';
import { voice } from './voice.js';

// around the core clockwise in the order of work; on a narrow screen css/app.css puts them in three columns
const PLACE = { chief: [50, 10], ocr: [70.5, 10], cash: [89, 28], stock: [90, 49], foodcost: [89, 70], purchase: [81.5, 90], hr: [60.5, 90], sales: [39.5, 90], accounting: [18.5, 90], finance: [11, 70], fraud: [10, 49], qc: [11, 28], profit: [29.5, 10] };
const PRIORITY = ['running', 'error', 'review', 'pending', 'paused', 'stopped', 'done'];
const PLAYED = /^(audit\.(started|finished)|agent\.(started|step|finished|handoff|error|stopped|waiting)|document\.(received|handoff))$/;
const WORK = 1500; // an agent is seen at work at least this long, ms
const ASKS = /^(Анализ Claude|Claude запрашивает)/;
/** What the agent says about an event. The journals written before the voices have only the numbers. */
const words = (e) => e.data?.say || (e.type === 'agent.finished' ? `Готово. Проверено записей: ${num(e.data?.records || 0)}. Карточек: ${e.data?.findings || 0}.` : '');
const line = (e) => (words(e) ? { id: e.agent || 'chief', text: words(e) } : undefined);
const sleep = (ms) => new Promise((r) => { setTimeout(r, ms); });
const tally = ({ records, findings }) => [records ? `${num(records)} зап.` : '', findings ? `${findings} карт.` : ''].filter(Boolean).join(' · ');
export const taskOf = (audit, id) => (audit?.tasks || []).filter((t) => t.agent === id).sort((a, b) => PRIORITY.indexOf(a.status) - PRIORITY.indexOf(b.status))[0];

export function scene({ signal, onAgent, onCore, onReplay, docsLink, reportLink }) {
  const agents = state.dict.agents, nodes = {}, wires = {}, seen = {}, keys = {}, since = {}, landing = {}, asking = new Set();
  let at = {}, queue = [], turn = 0, writing = false, playing = false, record = '', stale = false, heard = 0, real = { audit: null, docs: [], claude: '', sub: '' };

  const net = s('svg', { class: 'wires', 'aria-hidden': 'true' }), trails = s('svg', { class: 'trails', 'aria-hidden': 'true' }), papers = h('div', { class: 'papers', 'aria-hidden': 'true' });
  const coreText = h('span', { class: 'cs' }), coreSub = h('small'), ripples = h('i', { class: 'ripples' });
  const core = h('button', { type: 'button', class: 'core', onclick: onCore }, h('i', { class: 'ball' }), ripples, h('span', { class: 'ct' }, h('b', null, 'CLAUDE AI CORE'), coreText, coreSub));
  const inN = h('b'), outN = h('b'), docs = h('a', { class: 'tray tin', href: docsLink }, icon('docs'), h('span', null, 'Документы'), inN), report = h('a', { class: 'tray tout' }, icon('report'), h('span', null, 'Отчёт'), outN);
  const stage = h('div', { class: 'stage' }, net, core, docs, report);
  agents.forEach((a, i) => {
    wires[a.id] = s('path'); net.append(wires[a.id]);
    const [x, y] = PLACE[a.id];
    nodes[a.id] = h('button', { type: 'button', class: 'agent', style: { '--x': `${x}%`, '--y': `${y}%`, '--a': a.id, '--i': i }, onclick: () => onAgent(a.id) }, bot(a.id), h('span', { class: 'as' }), h('span', { class: 'in' }), h('b', null, a.name), h('span', { class: 'at' }, a.title), h('span', { class: 'an' }));
    stage.append(nodes[a.id]);
  });
  const bubble = h('p', { class: 'bubble', 'aria-hidden': 'true', hidden: true });
  stage.append(trails, papers, bubble);

  const lamp = h('span', { class: 'lampbox' }), say = h('p', { class: 'say' });
  const skip = button('К итогу', () => flush(), { ico: 'close', kind: 'small', title: 'Не показывать ход, сразу итог' }), again = button('Показать ход', () => onReplay(), { ico: 'play', kind: 'small', title: 'Как документы и карточки переходили между агентами в этом аудите' });
  const move = h('button', { type: 'button', class: 'btn small tgl', 'aria-label': 'Движение', onclick: () => { motion.on = !motion.on; if (!motion.on) flush(); caption(); } });
  const sound = button('Голос', () => voice.turn(!voice.on), { ico: 'silent', kind: 'small tgl' });
  sound.setAttribute('aria-label', 'Голос');
  const el = h('section', { class: 'scene', 'aria-label': 'Агенты за работой' }, h('header', { class: 'cap' }, lamp, say, h('div', { class: 'row' }, skip, again, sound, move)), stage);

  // ---------- geometry: from the real boxes, so it is the same on a phone ----------
  function measure() {
    const r = stage.getBoundingClientRect();
    if (!r.width) return;
    at = {};
    for (const [id, x] of [...Object.entries(nodes), ['core', core], ['docs', docs], ['report', report]]) { const b = x.getBoundingClientRect(); at[id] = [b.left - r.left + b.width / 2, b.top - r.top + b.height / 2]; }
    const [cx, cy] = at.core;
    for (const a of agents) { const [x, y] = at[a.id]; wires[a.id].setAttribute('d', `M${cx} ${cy}Q${x + (cx - x) * 0.35} ${y + (cy - y) * 0.75} ${x} ${y}`); }
    if (voice.now) talker();
  }
  const sizes = new ResizeObserver(measure), sight = new IntersectionObserver(([x]) => stage.classList.toggle('rest', !x.isIntersecting));
  sizes.observe(stage); sight.observe(stage);

  const haste = () => (record ? 1 : Math.min(5, Math.max(1, queue.length / 50))); // two hundred files must not fly for minutes
  /** Moves `thing` along `path`; resolves when it is there. */
  function travel(thing, path, time, { delay = 0, back = false, small = 0.45, sway = 0 } = {}) {
    const len = path.getTotalLength(), frames = [];
    for (let i = 0; i <= 14; i += 1) {
      const k = i / 14, p = path.getPointAtLength(len * (back ? 1 - k : k)), size = small + (1 - small) * Math.min(1, Math.min(k, 1 - k) * 5);
      frames.push({ transform: `translate(${p.x.toFixed(1)}px, ${p.y.toFixed(1)}px) rotate(${(Math.sin(k * 9) * sway).toFixed(1)}deg) scale(${size.toFixed(2)})`, opacity: i === 0 ? 0 : 1 });
    }
    papers.append(thing);
    thing.animate(frames, { duration: time, delay, fill: 'both', easing: 'cubic-bezier(.45, .05, .35, 1)' });
    return sleep(time + delay).then(() => thing.remove()); // a timer, because a hidden tab gives no animation events
  }
  function fly(from, to, { kind = 'doc', ext = '', text = '', count = 1 }) {
    const a = at[from], b = at[to], my = turn;
    if (!a || !b || papers.childElementCount > 70) return;
    const [cx, cy] = at.core, mx = (a[0] + b[0]) / 2, my2 = (a[1] + b[1]) / 2, speed = haste(), time = Math.min(1700, 800 + Math.hypot(a[0] - b[0], a[1] - b[1]) * 1.2) / speed;
    const path = s('path', { class: `trail ${kind}`, d: `M${a}Q${mx + (cx - mx) * 0.4} ${my2 + (cy - my2) * 0.4} ${b}`, pathLength: 1 });
    trails.append(path);
    path.animate([{ strokeDashoffset: 0.3 }, { strokeDashoffset: -0.7 }], { duration: time, fill: 'both', easing: 'cubic-bezier(.45, .05, .35, 1)' });
    path.animate([{ opacity: 0.75 }, { opacity: 0 }], { duration: 260, delay: time, fill: 'forwards' });
    const all = Array.from({ length: count }, (_, i) => travel(h('i', { class: `fly ${kind}` }, h('b', null, ext), text && i === 0 && h('span', null, text)), path, time, { delay: (i * 130) / speed, sway: 7 }));
    landing[to] = Promise.all([landing[to], all[0].then(() => my === turn && land(to, kind)), ...all]);
    sleep(time + 300).then(() => path.remove());
  }
  function land(to, kind) {
    const x = { ...nodes, docs, report }[to];
    x.animate({ scale: ['1', '1.07', '1'] }, { duration: 340, easing: 'ease-out' });
    if (to === 'report') { writing = false; caption(); }
    const tray = nodes[to]?.querySelector('.in');
    if (tray && seen[to]?.status !== 'running' && tray.childElementCount < 6) tray.append(h('i', { class: kind }));
  }
  function ripple() {
    const x = h('i'); ripples.append(x);
    x.animate([{ transform: 'scale(.8)', opacity: 0.7 }, { transform: 'scale(1.9)', opacity: 0 }], { duration: 1100, easing: 'ease-out', fill: 'both' });
    setTimeout(() => x.remove(), 1100);
  }
  /** A question to Claude goes to the core, the answer comes back. */
  async function talk(id) {
    if (!at.core || !motion.on || document.hidden) return;
    const my = turn;
    await travel(h('i', { class: 'bit' }), wires[id], 620, { back: true, small: 0.7 });
    if (my !== turn) return;
    ripple(); await sleep(200);
    if (my === turn) await travel(h('i', { class: 'bit answer' }), wires[id], 620, { small: 0.7 });
  }
  const talks = setInterval(() => asking.forEach((id) => talk(id)), 1700);

  // ---------- what is on the screen ----------
  function set(id, st, note = '') {
    const [text, tone] = STATUS[st] || STATUS.pending, x = nodes[id], changed = seen[id]?.status !== st;
    seen[id] = { status: st, note };
    if (changed) {
      x.className = `agent ${tone}`;
      fill(x.querySelector('.as'), icon(GLYPH[tone]), h('span', null, st === 'running' ? 'Работает' : text));
      wires[id].setAttribute('class', st === 'pending' ? '' : `on ${tone}`);
      if (st !== 'pending') x.querySelector('.in').replaceChildren();
      if (st !== 'running') asking.delete(id);
      const a = agents.find((q) => q.id === id);
      x.setAttribute('aria-label', `${a.title}: ${text}. ${a.duty}`);
    }
    x.querySelector('.an').textContent = note;
    drawCore();
  }
  function drawCore() {
    const n = Object.values(seen).filter((x) => x.status === 'running').length;
    core.classList.toggle('busy', n > 0); core.classList.toggle('off', Boolean(real.claude));
    coreText.textContent = real.claude ? 'не подключён' : n ? `работает: ${plural(n, 'задача', 'задачи', 'задач')}` : 'готов к работе';
    coreSub.textContent = real.claude ? (isAdmin() ? 'нажмите, чтобы подключить' : 'считает только программа') : real.sub;
    core.title = real.claude ? `${real.claude} Нажмите, чтобы подключить` : 'Настройки Claude';
  }
  function caption() {
    const { audit } = real, late = playing && !record && (queue.length > 12 || (audit && audit.status !== 'running' && since.audit));
    fill(lamp, record ? badge(record, 'warn') : late ? badge('Замедленный показ', 'warn') : playing || audit?.status === 'running' ? badge('В реальном времени', 'run') : badge(...(STATUS[audit?.status] || STATUS.pending)));
    lamp.title = record ? 'Запись из журнала событий: так документы и карточки передавались в этом аудите' : late ? 'Программа уже посчитала быстрее. События показаны по порядку, но медленнее, чтобы их было видно' : 'Движутся только настоящие события';
    if (!playing) say.textContent = !motion.on ? 'Движение выключено. Состояние агентов обновляется без анимации' : audit?.status === 'done' ? 'Аудит завершён. Можно посмотреть, кто и что кому передал' : audit?.status === 'running' ? 'Агенты работают' : real.docs.length ? 'Документы у агентов. Можно начинать аудит' : 'Загрузите документы, и агенты начнут их разбирать';
    again.lastChild.textContent = motion.on ? 'Показать ход' : 'Послушать ход'; skip.hidden = !playing; again.hidden = playing || !(motion.on || voice.on) || !['done', 'stopped', 'error'].includes(audit?.status);
    outN.textContent = playing && writing ? 'готовится' : audit?.report_at ? 'готов' : 'ещё нет';
    move.setAttribute('aria-pressed', motion.on); move.title = motion.on ? 'Выключить движение' : 'Включить движение'; move.classList.toggle('on', motion.on); fill(move, icon(motion.on ? 'pause' : 'play'), h('span', null, 'Движение'));
  }
  /** The bubble stands at the one who is heard now, with the same words. */
  function talker() {
    const x = voice.now, box = x && at[x.id];
    for (const a of agents) nodes[a.id].classList.toggle('talks', a.id === x?.id);
    bubble.hidden = !box;
    if (box) {
      bubble.textContent = x.text;
      const up = box[1] - nodes[x.id].offsetHeight / 2 - bubble.offsetHeight - 10, left = Math.max(8, Math.min(stage.clientWidth - bubble.offsetWidth - 8, box[0] - bubble.offsetWidth / 2));
      bubble.classList.toggle('under', up < 6);
      Object.assign(bubble.style, { left: `${left}px`, top: `${up < 6 ? box[1] + nodes[x.id].offsetHeight / 2 + 10 : up}px` });
      bubble.style.setProperty('--tip', `${Math.max(18, Math.min(bubble.offsetWidth - 18, box[0] - left))}px`);
    }
    sound.hidden = voice.forbidden; sound.setAttribute('aria-pressed', voice.on); sound.title = voice.on ? 'Выключить голос' : 'Агенты расскажут вслух, что нашли'; sound.classList.toggle('on', voice.on); fill(sound, icon(voice.on ? 'sound' : 'silent'), h('span', null, 'Голос'));
  }
  const heardNow = () => { talker(); caption(); };
  document.addEventListener('voice', heardNow, { signal });
  function sync() {
    for (const a of agents) {
      const t = taskOf(real.audit, a.id);
      set(a.id, t?.status || 'pending', !t ? '' : t.status === 'running' ? t.step || 'Работает' : tally(t));
      asking[t?.status === 'running' && ASKS.test(t.step || '') ? 'add' : 'delete'](a.id);
    }
    const n = real.docs.filter((d) => ['queued', 'processing'].includes(d.status)).length;
    if (n && seen.ocr.status !== 'running') set('ocr', 'running', `Документов в работе: ${n}`);
  }

  // ---------- the journal, played at a pace the eye can follow ----------
  const speak = (e) => { const x = line(e); return x && voice.on ? voice.tell(x.id, x.text, line(queue.find((q) => /finished$/.test(q.type) && words(q)) || {})) : null; };
  async function beat(e, my) {
    const d = e.data || {}, id = e.agent, rest = (ms) => sleep(ms / haste()), stays = () => my === turn;
    if (e.type !== 'agent.step') { say.textContent = e.message; say.title = e.message; }
    if (e.type === 'audit.started') {
      await Promise.all(Object.values(landing));
      if (!stays()) return;
      since.audit = Date.now(); writing = true; caption(); agents.forEach((a) => { set(a.id, 'pending'); nodes[a.id].querySelector('.in').replaceChildren(); }); ripple(); speak(e); await rest(500);
    } else if (e.type === 'audit.finished') { await Promise.all(Object.values(landing)); if (stays()) { ripple(); await speak(e); await rest(900); }
    } else if (e.type === 'document.received') {
      if (seen.ocr.status !== 'running') set('ocr', 'running', 'Принимает документы');
      fly('docs', 'ocr', { ext: d.fmt }); await rest(120);
    } else if (e.type === 'document.handoff') {
      fly('ocr', d.to_agent, { ext: real.docs.find((x) => x.id === e.document_id)?.fmt, text: `${num(d.records)} зап.` }); await rest(170);
    } else if (e.type === 'agent.started') {
      await landing[id];
      if (!stays()) return;
      since[id] = Date.now(); keys[id] = d.key; set(id, 'running', e.message.split(': ').slice(1).join(': '));
      const calls = record ? Math.min(2, real.audit?.tasks.find((t) => t.id === d.task_id)?.ai?.calls || 0) : 0;
      for (let i = 0; i < calls; i += 1) setTimeout(() => stays() && talk(id), 150 + i * 500);
      await rest(150);
    } else if (e.type === 'agent.step') {
      if (seen[id]?.status === 'running') { set(id, 'running', e.message); asking[ASKS.test(e.message) ? 'add' : 'delete'](id); }
    } else if (e.type === 'agent.handoff') {
      fly(d.from_agent, d.to_agent, d.findings ? { kind: 'find', ext: '!', text: plural(d.findings, 'карточка', 'карточки', 'карточек'), count: Math.min(4, d.findings) } : { ext: '123', kind: 'data', text: `${num(d.records)} зап.` }); await rest(100);
    } else { // finished, error, stopped or waiting
      await sleep(Math.max(0, (since[id] || 0) + WORK / haste() - Date.now()));
      if (!stays()) return;
      set(id, { 'agent.error': 'error', 'agent.stopped': 'stopped', 'agent.waiting': 'pending' }[e.type] || d.status || 'done', e.type === 'agent.finished' ? tally(d) : '');
      nodes[id].animate({ scale: ['1', '1.05', '1'] }, { duration: 380 });
      await speak(e);
      if (!stays()) return;
      if (e.type === 'agent.finished' && keys[id] === 'report') fly('chief', 'report', { kind: 'final', ext: 'PDF' });
      await rest(180);
    }
  }
  async function play() {
    if (playing) return;
    const my = turn;
    playing = true; caption();
    if (!at.core) measure();
    while (my === turn) {
      while (queue.length && my === turn) await beat(queue.shift(), my);
      await Promise.all(Object.values(landing));
      if (my !== turn || !queue.length) break;
    }
    if (my !== turn) return;
    settle();
  }
  /** Without movement the team can still be heard one after another. */
  async function read(events, title) {
    const my = turn;
    playing = true; record = title; caption();
    for (const [i, e] of events.entries()) { say.textContent = e.message; await voice.tell(line(e).id, line(e).text, line(events[i + 1] || {})); if (my !== turn) return; }
    settle();
  }
  function settle() { playing = false; record = ''; since.audit = 0; writing = false; if (!stale) sync(); caption(); }
  /** Straight to the state in the database. */
  function flush() {
    turn += 1; queue = []; voice.hush(); asking.clear(); papers.replaceChildren(); trails.replaceChildren(); ripples.replaceChildren();
    stage.getAnimations({ subtree: true }).forEach((a) => { if (!(a instanceof CSSAnimation || a instanceof CSSTransition)) a.cancel(); });
    Object.keys(landing).forEach((k) => delete landing[k]);
    stale = false; settle();
  }
  const hidden = () => { if (document.hidden) { if (playing) flush(); else voice.hush(); } };
  document.addEventListener('visibilitychange', hidden);
  signal.addEventListener('abort', () => { turn += 1; queue = []; voice.hush(); clearInterval(talks); sizes.disconnect(); sight.disconnect(); document.removeEventListener('visibilitychange', hidden); });

  sync(); caption(); talker();
  return {
    el,
    /** New state from the database; `asked` is when it was requested. */
    show(next, asked) {
      real = next;
      inN.textContent = next.docs.length || 'нет';
      if (next.audit?.report_at) report.href = reportLink(next.audit.id); else report.removeAttribute('href');
      if (asked >= heard) stale = false;
      if (!playing && (!stale || !motion.on || document.hidden)) sync(); else drawCore();
      caption();
    },
    event(e) {
      if (!PLAYED.test(e.type) || document.hidden) return;
      if (!motion.on) { if (playing && /^(audit|agent)\./.test(e.type)) flush(); if (words(e)) speak(e); return; }
      if (/^(audit|agent)\./.test(e.type) && e.type !== 'agent.step') { heard = Date.now(); stale = true; }
      if (record) flush(); // something real is going on
      queue.push(e); play();
    },
    replay(events, title) {
      if (playing || document.hidden) return;
      if (!motion.on) { if (voice.on) read(events.filter((e) => /finished$/.test(e.type) && words(e)), title); return; }
      queue = events.filter((e) => PLAYED.test(e.type)); record = title; play();
    },
    get playing() { return playing; },
  };
}
