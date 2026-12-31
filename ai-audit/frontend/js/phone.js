// The program on a telephone: the switch and the QR code on the computer, the sign-in screen on the telephone.
import { h, s, fill, api, post, state, button, badge, field, select, panel, isAdmin } from './core.js';

/** A code from the picture is used at once and leaves the address bar. */
export async function pairing() {
  const code = location.hash.match(/^#pair=(\w+)$/)?.[1];
  if (!code) return '';
  history.replaceState(null, '', location.pathname);
  try { await post('/pair', { code }); return ''; } catch (e) { return e.message; }
}
/** Over Wi-Fi people sign in with a code only: a password would go unencrypted. */
export function codeForm(done, why) {
  const code = h('input', { autocomplete: 'one-time-code', autocapitalize: 'characters', spellcheck: false, maxLength: 9, placeholder: 'ABCD-2345', required: true }), err = h('p', { class: 'err', role: 'alert' }, why);
  return h('form', { class: 'auth', onsubmit: async (e) => { e.preventDefault(); err.textContent = ''; try { await post('/pair', { code: code.value }); done(); } catch (x) { err.textContent = x.message; } } },
    h('h1', null, 'Вход с телефона'), h('p', { class: 'mute' }, 'На компьютере откройте «На телефоне» и нажмите «Показать код». Введите его здесь. Телефон запомнит вход на месяц.'), field('Код с экрана компьютера', code), err, h('button', { class: 'btn primary wide' }, 'Войти'));
}
/** Dark squares on white with a margin of four: cameras need both. */
function qr(rows, address) {
  const n = rows.length, d = rows.flatMap((r, y) => [...r].map((c, x) => (c === '1' ? `M${x + 4} ${y + 4}h1v1h-1z` : ''))).join('');
  return s('svg', { viewBox: `0 0 ${n + 8} ${n + 8}`, class: 'qr', role: 'img', 'aria-label': `QR-код: ${address}`, 'shape-rendering': 'crispEdges' }, s('rect', { width: n + 8, height: n + 8, fill: '#fff' }), s('path', { d, fill: '#000' }));
}
const dash = (c) => `${c.slice(0, 4)}-${c.slice(4)}`;

export async function phone(box) {
  const p = await api('/phone'), wifi = p.mode === 'wifi', again = () => phone(box);
  if (state.lan) { fill(box, panel('На телефоне', h('div', { class: 'row' }, badge('Телефон подключён', 'good')), h('p', null, 'Вы работаете с телефона. Документы и расчёты остаются на компьютере: он должен быть включён, программа на нём запущена, а телефон подключён к той же сети Wi-Fi.'), icons(wifi))); return; }
  const turn = (on) => async () => { await api('/phone', { method: 'PUT', body: { on } }); await again(); };
  const people = isAdmin() ? await api('/users') : [state.user], who = select(people.filter((u) => u.active).map((u) => [u.id, u.name || u.login]), state.user.id, { onchange: () => { place.hidden = true; } }), place = h('div', { class: 'pair', hidden: true });
  const show = async () => {
    const c = await post('/phone/code', { user_id: Number(who.value) }), pic = h('div'), addr = h('b'), pick = (i) => { fill(pic, qr(c.items[i].qr, c.items[i].address)); addr.textContent = c.items[i].address; };
    pick(0); place.hidden = false;
    fill(place, pic, h('div', { class: 'plain' }, h('p', null, 'Наведите камеру телефона на картинку и откройте ссылку. Телефон войдёт сам.'),
      h('div', { class: 'facts' }, h('div', null, h('dt', null, 'Адрес'), h('dd', null, addr)), h('div', null, h('dt', null, 'Код'), h('dd', { class: 'code' }, dash(c.code)))), h('small', null, `Код действует ${c.minutes} минут. Не показывайте его посторонним: он открывает программу.`),
      c.items.length > 1 && field('Не открывается? Попробуйте другой адрес компьютера', select(c.items.map((x, i) => [i, x.address]), 0, { onchange: (e) => pick(Number(e.target.value)) }))));
  };
  fill(box,
    panel('На телефоне', h('div', { class: 'row' }, badge(p.on ? (p.addresses.length ? 'Доступ включён' : 'Компьютер не в сети') : 'Доступ выключен', p.on && p.addresses.length ? 'good' : 'warn')),
      h('p', null, 'Телефон станет экраном этой программы: те же предприятия и отчёты, фото чеков сразу с камеры. Документы, ключ Claude и пароли 1С остаются на компьютере.'),
      wifi && !p.on && h('div', { class: 'note' }, h('p', null, 'Включайте только в своей сети Wi-Fi с паролем: данные внутри неё идут без шифрования. В кафе, гостинице и гостевой сети не включайте.')),
      wifi && !p.on && (p.switch ? button('Включить доступ с телефона', turn(true), { kind: 'primary' }) : h('p', { class: 'mute' }, 'Доступ включает администратор.')),
      p.on && !p.addresses.length && h('p', { class: 'err' }, 'Подключите компьютер к Wi-Fi или кабелю и откройте эту страницу снова.'),
      p.on && p.addresses.length > 0 && [people.length > 1 && field('Чей телефон подключаем', who, 'Телефон получит права этого сотрудника'), h('div', { class: 'row' }, button('Показать код', show, { kind: 'primary' }), p.switch && button('Выключить доступ', turn(false))), place]),
    p.on && panel('Иконка на экране телефона', icons(wifi)),
    p.on && wifi && panel('Если телефон не открывает программу', h('ul', null, h('li', null, 'Компьютер и телефон должны быть в одной сети Wi-Fi. Гостевая сеть часто отделяет устройства друг от друга.'), h('li', null, 'Когда Windows или macOS спросит, разрешить ли Python входящие подключения, нажмите «Разрешить». В Windows отметьте «Частные сети».'),
      h('li', null, 'Компьютер должен быть включён и не спать, программа запущена.'), h('li', null, 'Иконка перестала открываться — у компьютера сменился адрес. Снимите новый код и добавьте иконку заново. Чтобы адрес не менялся, закрепите его в настройках роутера.'), h('li', null, 'Телефон потерян — смените свой пароль: все телефоны с вашим входом отключатся.'))));
}
const icons = (wifi) => h('ul', null, h('li', null, h('b', null, 'iPhone: '), 'откройте в Safari, нажмите «Поделиться» → «На экран „Домой“». Программа откроется на весь экран. Если она попросит код, введите тот же: он подходит три раза.'),
  h('li', null, h('b', null, 'Android: '), wifi ? 'откройте в Chrome, меню «⋮» → «Добавить на главный экран». Иконка откроет программу в браузере.' : 'откройте в Chrome, меню «⋮» → «Установить приложение». Программа откроется на весь экран.'));
