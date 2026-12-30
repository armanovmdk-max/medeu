// Read-only connections to 1C and iiko.
import { h, fill, api, post, icon, button, status, dialog, field, select, check, facts, when, day, isAdmin, canEdit, onEvent, throttle, toast, ask, empty, go, plural, state, WEB, numbers, num, waits } from '../core.js';

const SYS = { iiko: 'iikoServer / iikoChain', '1c': '1С:Предприятие (OData)' };
const HELP = {
  iiko: ['В iikoOffice создайте отдельного пользователя с правами только на просмотр отчётов и документов.', 'Адрес сервера выглядит как https://имя.iiko.it или http://адрес:порт. Для iikoChain укажите адрес сервера Chain.', 'Запрос занимает одну лицензию API. Сессия закрывается сразу после загрузки.'],
  '1c': ['Опубликуйте базу на веб-сервере и включите интерфейс OData: Администрирование → Синхронизация данных → Автоматический REST-сервис.', 'Включите в состав OData нужные документы и справочники. Для остатков и задолженности добавьте регистр бухгалтерии и план счетов, в торговых конфигурациях — регистры накопления.', 'Создайте пользователя 1С с профилем «Только просмотр».', 'Адрес базы: https://сервер/имя_базы.'],
};

export default async function sources({ signal, biz }) {
  const list = h('div', { class: 'cards wide' }), origin = h('div'), count = numbers();
  async function load() {
    const [cs, docs] = await Promise.all([api(`/businesses/${biz.id}/connections`), api(`/businesses/${biz.id}/documents`)]);
    if (signal.aborted) return;
    const by = {}; for (const d of docs) { by[d.source] ||= { n: 0, r: 0 }; by[d.source].n += 1; by[d.source].r += d.record_count; }
    fill(origin, Object.keys(by).length ? facts(...Object.entries(by).map(([k, v]) => [state.dict.sources[k] || k, [plural(v.n, 'документ', 'документа', 'документов'), h('br'), count(k, v.r, num), plural(v.r, 'запись', 'записи', 'записей').slice(num(v.r).length)]])) : h('p', { class: 'mute' }, 'Документов нет.'));
    fill(list, cs.length ? cs.map(card) : waits('stock', empty('Прямых подключений нет', WEB ? 'Страница не может соединиться с 1С или iiko напрямую: браузер это запрещает. Загрузите выгрузки Excel, CSV или PDF в «Документы», расчёт будет тем же. Прямое подключение есть в программе, установленной на компьютер.' : 'Можно работать без них: загрузите выгрузки Excel, CSV или PDF в разделе «Документы». Прямое подключение только читает данные.', !WEB && isAdmin() && !biz.demo && button('Подключить', () => edit(null), { kind: 'primary', ico: 'plug' }), canEdit() && button('Загрузить выгрузки', () => go('documents'), { ico: 'upload' }))));
  }
  const card = (c) => h('article', { class: `card conn ${c.status === 'sync' ? 'syncs' : ''}` }, h('header', null, h('h3', null, c.name), status(c.status)), h('p', { class: 'mute' }, SYS[c.system]), c.status_text && h('p', { class: c.status === 'error' ? 'err' : '' }, c.status_text.split('\n')[0]), c.status_text.includes('\n') && h('details', { open: c.status === 'error' }, h('summary', null, 'Почему не загружено'), h('ul', { class: 'plain' }, c.status_text.split('\n').slice(1).map((x) => { const i = x.indexOf(': '); return h('li', null, h('b', null, x.slice(0, i)), h('p', { class: 'mute' }, x.slice(i + 2))); }))), facts(['Адрес', c.base_url], ['Пользователь', c.login], ['Проверено', c.checked_at && when(c.checked_at)], ['Загружено', c.synced_at && when(c.synced_at)]),
    h('div', { class: 'row' }, canEdit() && button('Проверить', async () => { const r = await post(`/connections/${c.id}/test`); toast(r.text, r.status === 'ok' ? 'good' : 'bad'); await load(); }, { ico: 'ok' }), canEdit() && button('Загрузить данные', () => pull(c), { ico: 'down', kind: 'primary', disabled: c.status === 'sync' }), isAdmin() && button('Изменить', () => edit(c), { ico: 'edit' }), isAdmin() && button('Удалить', async () => { if (await ask('Удалить подключение?', 'Адрес и пароль будут стёрты. Загруженные документы останутся. Во внешней системе ничего не изменится.', 'Удалить', 'danger')) { await api(`/connections/${c.id}`, { method: 'DELETE' }); await load(); } }, { ico: 'close' })));
  function edit(c) {
    const sys = select(Object.entries(SYS), c?.system || 'iiko', { disabled: Boolean(c) }), name = h('input', { value: c?.name || '', maxLength: 200 }), url = h('input', { type: 'url', value: c?.base_url || '', placeholder: 'https://…' }), login = h('input', { value: c?.login || '', autocomplete: 'off' }), pass = h('input', { type: 'password', autocomplete: 'new-password', placeholder: c ? 'Сохранён. Введите, чтобы заменить' : '' }), conf = h('textarea', { rows: 5, value: Object.keys(c?.config || {}).length ? JSON.stringify(c.config, null, 2) : '', spellcheck: false }), ro = check('У этого пользователя права только на чтение'), help = h('ul');
    const show = () => fill(help, HELP[sys.value].map((t) => h('li', null, t))); sys.addEventListener('change', show); show();
    const d = dialog(c ? 'Подключение' : 'Новое подключение', [field('Система', sys), h('div', { class: 'note' }, help), field('Название', name, 'Например: iikoChain, все рестораны'), field('Адрес', url), h('div', { class: 'two' }, field('Пользователь', login), field('Пароль', pass, 'Хранится на сервере в зашифрованном виде')), !c && ro, h('details', null, h('summary', null, 'Свои имена отчётов и документов'), field('Соответствие, JSON', conf, 'Нужно, если в вашей конфигурации другие имена. Пример для iiko: {"olap": {"sales": {…}}}. Для 1С: {"entities": {…}, "fields": {…}}, подробности в README'))], { wide: true, actions: [button('Сохранить', async () => {
      let config = {}; if (conf.value.trim()) try { config = JSON.parse(conf.value); } catch { throw new Error('Соответствие: это не JSON'); }
      if (!name.value.trim() || !url.value.trim()) throw new Error('Заполните название и адрес');
      const body = { name: name.value.trim(), base_url: url.value.trim(), login: login.value, config };
      if (c) await api(`/connections/${c.id}`, { method: 'PATCH', body: { ...body, ...(pass.value && { password: pass.value }) } }); else await post(`/businesses/${biz.id}/connections`, { ...body, system: sys.value, password: pass.value, read_only_user: ro.input.checked });
      d.close(); toast('Сохранено. Теперь проверьте подключение', 'good'); await load();
    }, { kind: 'primary' })] });
  }
  function pull(c) {
    const now = new Date(), iso = (x) => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`, from = h('input', { type: 'date', value: iso(new Date(now.getFullYear(), now.getMonth() - 3, 1)) }), to = h('input', { type: 'date', value: iso(now) }), ds = Object.entries(c.datasets).map(([k, t]) => check(t, { value: k, checked: true }));
    const d = dialog(`Загрузка: ${c.name}`, [h('p', { class: 'note' }, icon('lock'), 'Система отправляет только запросы на чтение. Повторная загрузка заменяет месяц целиком и не создаёт дублей.', ' Остатки и задолженность берутся на конец каждого месяца, за текущий месяц — на сегодня.'), h('div', { class: 'two' }, field('С', from), field('По', to)), h('fieldset', null, h('legend', null, 'Разделы'), ds)], { actions: [button('Загрузить', async () => {
      const on = ds.filter((x) => x.input.checked).map((x) => x.input.value); if (!on.length) throw new Error('Отметьте хотя бы один раздел');
      await post(`/connections/${c.id}/sync`, { period_from: from.value, period_to: to.value, datasets: on }); d.close(); toast(`Загрузка началась: ${day(from.value)} — ${day(to.value)}`); await load();
    }, { kind: 'primary', ico: 'down' })] });
  }
  const slow = throttle(load, 500);
  onEvent((e) => { if (e.business_id === biz.id && /^(sync|connection)\./.test(e.type)) slow(); }, signal);
  await load();
  return [h('div', { class: 'bar' }, h('p', { class: 'mute' }, icon('lock'), WEB ? ' Программа только читает документы и ничего не меняет в ваших системах' : ' Запись во внешние системы заблокирована в программе: разрешены только перечисленные адреса чтения'), !WEB && isAdmin() && button('Подключить систему', () => edit(null), { ico: 'plug', disabled: biz.demo, title: biz.demo ? 'В DEMO-предприятии реальные системы не подключаются' : '' })), list,
    h('section', { class: 'panel' }, h('header', { class: 'ph' }, h('h2', null, 'Откуда сейчас данные')), origin)];
}
