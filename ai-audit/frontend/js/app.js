// Shell: first start, login, navigation, live connection.
import { h, fill, $, api, post, state, icon, button, field, dialog, toast, live, onEvent, WEB, select, link, badge, isAdmin, canEdit, ApiError, throttle, empty, motion } from './core.js';
import { film } from './film.js';
import { head, mark, look } from './pulse.js';
import { hideTip } from './charts.js';
import { connectClaude } from './connect.js';
import { pairing, codeForm } from './phone.js';

const VIEWS = [
  ['command', 'Командный центр', 'command'], ['documents', 'Документы', 'docs'], ['paper', 'Бумажный аудит', 'paper'], ['dashboard', 'Показатели', 'chart'], ['investigations', 'Расследование', 'search'],
  ['profit', 'Возврат прибыли', 'profit'], ['reports', 'Отчёт', 'report'], ['sources', 'Источники', 'plug'], ['settings', 'Настройки', 'gear'],
];
const MOBILE = ['command', 'documents', 'dashboard', 'investigations'];
const root = $('#app');
let leave = null, turn = 0;

export async function reloadBusinesses() {
  state.businesses = await api('/businesses');
  state.biz = state.businesses.find((b) => b.id === state.biz?.id) || state.businesses[0] || null;
}
export async function refreshClaude() {
  state.claude = await api(`/claude/status${state.biz ? `?business_id=${state.biz.id}` : ''}`);
  const el = $('#claude'), { connected, problem, model } = state.claude, waits = connected && problem;
  if (el) fill(el, h('a', { href: link('settings', 'claude'), onclick: (e) => { if (problem && state.biz) { e.preventDefault(); connectClaude().catch((x) => toast(x.message, 'bad')); } }, title: problem || (WEB ? 'Отвечает через ваш аккаунт claude.ai' : model) }, badge(problem && isAdmin() ? 'Подключить Claude' : waits ? 'Claude: нужно согласие' : connected ? 'Claude подключён' : 'Claude не подключён', problem ? 'warn' : 'good')));
  document.dispatchEvent(new Event('claude'));
}

function auth(info) {
  const login = h('input', { autocomplete: 'username', required: true }), pass = h('input', { type: 'password', autocomplete: info.setup ? 'new-password' : 'current-password', required: true, minLength: info.setup ? 8 : 1 });
  const token = h('input', { autocomplete: 'off' }), err = h('p', { class: 'err', role: 'alert' });
  const form = h('form', { class: 'auth', onsubmit: async (e) => {
    e.preventDefault(); err.textContent = '';
    try {
      const body = { login: login.value, password: pass.value };
      await post(info.setup ? '/setup' : '/login', info.setup ? { ...body, token: token.value } : body);
      start();
    } catch (x) { err.textContent = x.message; }
  } }, h('div', { class: 'brand big' }, h('i', { class: 'orb' }), h('div', null, h('b', null, 'AI Audit'), h('span', null, 'Command Center'))),
    h('h1', null, info.setup ? 'Создайте администратора' : 'Вход'), info.setup && h('p', { class: 'mute' }, 'Это первый запуск. Администратор подключает Claude, источники данных и добавляет сотрудников.'),
    field('Логин', login), field('Пароль', pass, info.setup && 'Не короче 8 символов'), info.setup_token && field('Код установки', token, 'Значение AUDIT_SETUP_TOKEN с сервера'), err, h('button', { class: 'btn primary wide' }, info.setup ? 'Создать и войти' : 'Войти'));
  fill(root, h('main', { id: 'main', class: 'center gate' }, film(motion.on), form));
  login.focus();
}
function phoneAuth(why) { fill(root, h('main', { id: 'main', class: 'center gate' }, film(motion.on), codeForm(start, why))); }

export function newBusiness() {
  const name = h('input', { required: true, maxLength: 200 }), kind = select(Object.entries(state.dict.business_kinds), 'cafe'), cur = select([['₸', 'Тенге, ₸'], ['₽', 'Рубль, ₽'], ['сом', 'Сом'], ['сум', 'Сум'], ['$', 'Доллар, $'], ['€', 'Евро, €']], '₸');
  const about = h('textarea', { rows: 3, maxLength: 2000 });
  const d = dialog('Новое предприятие', [field('Название', name), h('div', { class: 'two' }, field('Вид бизнеса', kind), field('Валюта', cur)), field('Описание', about, 'Режим работы, число залов, сезонность. Описание попадёт в отчёт')], { actions: [button('Создать', async () => {
    if (!name.value.trim()) throw new Error('Введите название');
    const b = await post('/businesses', { name: name.value, kind: kind.value, currency: cur.value, about: about.value });
    state.biz = b; await reloadBusinesses(); d.close(); location.hash = `#/${b.id}/documents`; route();
  }, { kind: 'primary' })] });
}
export async function demo() {
  toast('Создаю DEMO-предприятие и загружаю 19 документов');
  const { id } = await post('/demo');
  state.biz = { id }; await reloadBusinesses(); location.hash = `#/${id}/command`; route();
}

function shell(view, body) {
  const pick = select([...(state.biz ? [] : [['', 'Предприятий пока нет']]), ...state.businesses.map((b) => [b.id, b.name]), ...(canEdit() ? [['new', '+ Новое предприятие']] : [])], state.biz?.id, { 'aria-label': 'Предприятие', onchange: (e) => {
    if (e.target.value === 'new') { e.target.value = state.biz?.id ?? ''; newBusiness(); } else location.hash = `#/${e.target.value}/${view === 'document' ? 'documents' : view}`;
  } });
  const item = ([id, title, ico]) => h('a', { href: link(id), class: `nav ${id === view || (view === 'document' && id === 'documents') ? 'on' : ''}`, 'aria-current': id === view ? 'page' : null }, icon(ico), h('span', null, title), mark(id));
  const title = VIEWS.find((v) => v[0] === view)?.[1] || (view === 'document' ? 'Документ' : '');
  const bead = h('i', { class: 'bead', 'aria-hidden': 'true' });
  const more = () => { const d = dialog('Разделы', h('nav', { class: 'sheet', onclick: () => d.close() }, VIEWS.filter((v) => !MOBILE.includes(v[0])).map(item), !WEB && h('button', { type: 'button', class: 'nav', onclick: logout }, icon('back'), h('span', null, 'Выйти'))), { drawer: true }); look(view); };
  fill(root,
    h('aside', { class: 'side' }, h('a', { class: 'brand', href: link('command') }, h('i', { class: 'orb' }), h('div', null, h('b', null, 'AI Audit'), h('span', null, 'Command Center'))), h('div', { class: 'pick' }, pick), h('nav', { 'aria-label': 'Разделы' }, bead, VIEWS.map(item)),
      !WEB && h('a', { class: 'nav onphone', href: link('settings', 'phone') }, icon('phone'), h('span', null, 'На телефоне')), !WEB && h('div', { class: 'who' }, h('span', null, icon('user'), state.user.name || state.user.login), button('Выйти', logout, { kind: 'ghost small' })), h('p', { class: 'ro' }, icon('lock'), WEB ? 'Файлы и расчёты хранятся в этом браузере' : 'Данные 1С и iiko система только читает')),
    h('div', { class: 'page' }, h('header', { class: 'top' }, head(title), h('div', { class: 'mpick' }), h('div', { class: 'row' }, h('span', { id: 'claude' }), h('span', { id: 'live' }))),
      WEB && (!WEB.keeps || WEB.trouble) && h('p', { class: 'demo' }, h('b', null, 'Данные не сохраняются'), 'Браузер не даёт места. Перед закрытием страницы сохраните копию в «Настройках»'),
      state.biz?.demo && h('p', { class: 'demo' }, h('b', null, 'DEMO'), 'Предприятие и все цифры вымышлены'), h('main', { id: 'main', tabIndex: -1 }, body)),
    h('nav', { class: 'tabs', 'aria-label': 'Основные разделы' }, VIEWS.filter((v) => MOBILE.includes(v[0])).map(item), h('button', { type: 'button', class: 'nav', onclick: more }, icon('more'), h('span', null, 'Ещё'))));
  if (matchMedia('(max-width: 900px)').matches) $('.mpick').append(pick);
  slide(bead); look(view);
  showLive();
  document.title = `${title} · AI Audit`;
  refreshClaude().catch(() => {});
}
let spot = null;
/** The mark of the open section moves in the menu from the section before. */
function slide(bead) {
  const on = $('.side .nav.on'), was = spot;
  spot = on?.offsetHeight ? [on.offsetTop, on.offsetHeight] : null;
  bead.hidden = !spot;
  if (!spot) return;
  Object.assign(bead.style, { top: `${spot[0]}px`, height: `${spot[1]}px` });
  if (was && was[0] !== spot[0] && motion.on) bead.animate([{ transform: `translateY(${was[0] - spot[0]}px)` }, { transform: 'none' }], { duration: 260, easing: 'cubic-bezier(.3, .8, .3, 1)' });
}
let online = false;
function showLive() {
  const d = $('#live');
  if (d) { d.className = `dot ${online ? 'on' : ''}`; d.title = WEB ? 'Программа работает в этом браузере' : online ? 'Связь с сервером есть' : 'Связь с сервером потеряна. Восстанавливаю'; }
}
async function logout() { await post('/logout'); location.hash = ''; location.reload(); }

async function route() {
  if (!state.user) return;
  const [, biz, view = 'command', ...args] = location.hash.split('/');
  const my = ++turn;
  state.visit = my;
  leave?.abort(); leave = new AbortController(); hideTip();
  document.querySelectorAll('dialog').forEach((d) => d.close());
  const signal = leave.signal, b = state.businesses.find((x) => x.id === Number(biz));
  if (b) state.biz = b;
  if (!state.biz) {
    const first = empty('Начните с предприятия', 'Создайте своё предприятие и загрузите документы. Или посмотрите, как работает аудит, на вымышленных данных DEMO.', canEdit() && button('Создать предприятие', newBusiness, { kind: 'primary' }), canEdit() && button('Открыть DEMO', demo));
    first.classList.add('first'); first.prepend(film(motion.on)); shell('command', first);
    return;
  }
  const name = view === 'document' ? 'document' : VIEWS.some((v) => v[0] === view) ? view : 'command';
  const body = h('div', { class: `view ${name}` }, h('p', { class: 'boot' }, 'Загрузка…'));
  shell(name, body);
  try {
    const mod = await import(`./views/${name}.js`);
    const el = await mod.default({ signal, args, biz: state.biz });
    if (my === turn) fill(body, el);
  } catch (e) {
    if (my !== turn) return;
    if (!(e instanceof ApiError)) console.error(e);
    fill(body, empty('Раздел не открылся', e.message, button('Повторить', route, { kind: 'primary' })));
  }
}

async function start() {
  const why = await pairing(), info = await api('/session');
  state.user = info.user; state.lan = info.lan;
  if (!info.user) { if (info.lan && !info.setup) phoneAuth(why); else auth(info); return; }
  state.dict = await api('/dict');
  const id = Number(location.hash.split('/')[1]);
  state.biz = id ? { id } : null;
  await reloadBusinesses();
  live((ok) => { online = ok; showLive(); });
  route();
}
addEventListener('hashchange', route);
const names = throttle(async () => { await reloadBusinesses(); }, 3000);
onEvent((e) => { if (e.type === 'claude.status') refreshClaude().catch(() => {}); if (e.type === 'audit.finished') names(); if (e.type === 'phone.login' && !state.lan) toast(e.message, 'good'); if (e.level === 'error' && e.business_id === state.biz?.id) toast(e.message, 'bad'); });
start().catch((e) => fill(root, h('main', { class: 'center' }, empty('Сервер не отвечает', e.message, button('Повторить', () => location.reload(), { kind: 'primary' })))));
export { isAdmin };
