// Claude, permission of the client, business profile, people, history, backups.
import { h, fill, api, post, WEB, download, state, icon, button, badge, field, select, check, facts, table, panel, when, num, money, dur, isAdmin, canEdit, toast, ask, dialog, size, label, agent, forWindow } from '../core.js';
import { reloadBusinesses, refreshClaude } from '../app.js';
import { connectClaude } from '../connect.js';
import { phone } from '../phone.js';

// The page version has one owner, no password and no API key.
const TABS = WEB ? [['claude', 'Claude'], ['business', 'Предприятие'], ['copies', 'Копия данных'], ['history', 'История действий']] : [['claude', 'Claude API', true], ['business', 'Предприятие', false], ['phone', 'На телефоне', false], ['users', 'Сотрудники', true], ['history', 'История действий', true], ['backups', 'Резервные копии', true], ['safety', 'Безопасность', true], ['account', 'Мой пароль', false]];
const HOME = ['users', 'account']; // passwords are typed on the computer only
const ROLES = { viewer: 'Просмотр', auditor: 'Аудитор', admin: 'Администратор' };

export default async function settings({ signal, args, biz }) {
  const tabs = TABS.filter((t) => (!t[2] || isAdmin()) && !(state.lan && HOME.includes(t[0]))), cur = tabs.find((t) => t[0] === args[0]) || tabs[0], body = h('div', { class: 'set' });
  const view = { claude: WEB ? webClaude : claude, business, users, history, backups, safety, account, copies, phone }[cur[0]];
  await view(body, biz, signal);
  return [h('nav', { class: 'tabset', 'aria-label': 'Настройки' }, tabs.map(([k, t]) => h('a', { class: `tab ${k === cur[0] ? 'on' : ''}`, href: `#/${biz.id}/settings/${k}` }, t))), body];
}

async function claude(box, biz) {
  const c = await api('/claude'), s = c.settings, again = () => claude(box, biz);
  const key = h('input', { type: 'password', autocomplete: 'off', placeholder: 'sk-ant-…', spellcheck: false });
  const model = h('div', { class: 'row' }), nums = (v, min, max, step = 1) => h('input', { type: 'number', value: v, min, max, step });
  const f = { effort: select([['low', 'Низкая'], ['medium', 'Средняя'], ['high', 'Высокая'], ['xhigh', 'Очень высокая'], ['max', 'Максимальная']], s.effort, { disabled: !s.supports_effort }), month_budget_usd: nums(s.month_budget_usd, 0, 100000, 0.5), audit_budget_usd: nums(s.audit_budget_usd, 0, 100000, 0.5), requests_per_minute: nums(s.requests_per_minute, 1, 2000), max_parallel: nums(s.max_parallel, 1, 32), max_output_tokens: nums(s.max_output_tokens, 4000, 128000, 1000), agent_turns: nums(s.agent_turns, 1, 20) };
  const anon = check('Обезличивать имена, телефоны, ИИН, счета и карты перед отправкой', { checked: s.anonymize }), fb = check('Разрешить резервную модель Claude, если основная отклонит запрос', { checked: s.fallback });
  const used = c.month.budget_usd ? Math.min(1, c.month.cost_usd / c.month.budget_usd) : 0;
  const calls = await api('/claude/calls?limit=60');
  fill(model, h('b', null, s.model), h('small', null, ` ${num(c.price.input)} $ за 1 млн входных токенов, ${num(c.price.output)} $ за 1 млн выходных`), button('Выбрать модель', async () => {
    const list = await forWindow(api('/claude/models'));
    if (!list) return;
    const d = dialog('Модели Claude, доступные вашему ключу', table([['Модель', (m) => h('span', null, m.name, h('small', null, m.id)), { cls: 'main' }], ['Фото', (m) => (m.images ? 'да' : 'нет'), {}], ['Вход, $/млн', (m) => num(m.price[0]), { num: 1 }], ['Выход, $/млн', (m) => num(m.price[1]), { num: 1 }], ['', (m) => (m.id === s.model ? 'выбрана' : m.usable ? button('Выбрать', async () => { await api('/claude', { method: 'PATCH', body: { model: m.id } }); d.close(); await again(); refreshClaude(); }) : 'не подходит')]], list, { label: 'Модели' }), { wide: true });
  }, { disabled: !c.key.set, title: c.key.set ? '' : 'Сначала введите ключ' }));
  fill(box,
    panel('Подключение', h('div', { class: 'row' }, badge(c.key.set ? 'Ключ сохранён' : 'Ключа нет', c.key.set ? 'good' : 'warn'), c.key.set && h('small', null, `отпечаток ${c.key.fingerprint}, источник: ${c.key.source === 'env' ? 'переменная окружения сервера' : 'хранилище сервера'}`)), c.key.problem && h('p', { class: 'err' }, c.key.problem),
      state.lan ? h('p', { class: 'mute' }, 'Ключ вводится и меняется на самом компьютере: по Wi-Fi он пошёл бы без шифрования.') : field('API-ключ Claude', key, 'Ключ создаётся на platform.claude.com. Он хранится на сервере в зашифрованном виде и обратно в браузер не передаётся'), h('div', { class: 'row' }, !state.lan && button(c.key.set ? 'Заменить ключ' : 'Сохранить ключ', async () => { if (!key.value.trim()) throw new Error('Введите ключ'); await api('/claude/key', { method: 'PUT', body: { key: key.value.trim() } }); key.value = ''; toast('Ключ сохранён. Проверьте подключение', 'good'); await again(); refreshClaude(); }, { kind: 'primary' }),
        button('Проверить подключение', async () => { const r = await post('/claude/test'); if (!r.ok) { await again(); throw new Error(r.error); } toast(`Claude ответил за ${dur(r.ms)}. Запрос стоил ${num(r.cost_usd, 4)} $`, 'good'); await again(); }, { ico: 'ok', disabled: !c.key.set }), c.key.set && c.key.source !== 'env' && button('Удалить ключ', async () => { if (await ask('Удалить ключ?', 'Агенты продолжат считать без Claude. Фотографии распознаваться не будут.', 'Удалить', 'danger')) { await api('/claude/key', { method: 'DELETE' }); await again(); refreshClaude(); } })),
      c.last_test && h('p', { class: c.last_test.status === 'ok' ? 'mute' : 'err' }, `Последняя проверка ${when(c.last_test.at)}: ${c.last_test.status === 'ok' ? 'успешно' : c.last_test.error}`),
      h('div', { class: 'note' }, h('ul', null, h('li', null, 'Claude Code и Claude API — разные продукты. Подписка Claude или Claude Code не оплачивает запросы этой системы: нужен отдельный ключ API и баланс.'), h('li', null, 'Модель claude-opus-5-6 доступна организациям, где разрешено хранение данных Anthropic до 30 дней.')))),
    panel('Модель и расходы', model, h('div', { class: 'meter' }, h('div', null, h('span', null, 'Израсходовано в этом месяце'), h('b', null, `${num(c.month.cost_usd)} $ из ${num(c.month.budget_usd)} $`)), h('span', { class: `t ${used > 0.9 ? 'bad' : used > 0.7 ? 'warn' : ''}` }, h('i', { style: { width: `${used * 100}%` } }))),
      facts(['Запросов', num(c.month.calls)], ['Входных токенов', num(c.month.input_tokens)], ['Из кэша', num(c.month.cache_read_tokens)], ['Выходных токенов', num(c.month.output_tokens)], ['Ошибок', num(c.month.errors)]),
      h('div', { class: 'three' }, field('Лимит на месяц, $', f.month_budget_usd, 'При достижении запросы останавливаются'), field('Лимит на аудит, $', f.audit_budget_usd), field('Глубина анализа', f.effort, 'Выше — точнее и дороже'), field('Запросов в минуту', f.requests_per_minute), field('Одновременных запросов', f.max_parallel), field('Токенов в ответе, не больше', f.max_output_tokens), field('Шагов агента', f.agent_turns, 'Сколько раз агент может запросить данные')), anon, h('small', null, 'Фотографии обезличить нельзя: для них нужно отдельное согласие.'), fb, h('small', null, 'Резервная модель — тоже Claude. Её расход учитывается в журнале.'),
      button('Сохранить', async () => { const b = Object.fromEntries(Object.entries(f).map(([k, el]) => [k, k === 'effort' ? el.value : Number(el.value)])); await api('/claude', { method: 'PATCH', body: { ...b, anonymize: anon.input.checked, fallback: fb.input.checked } }); toast('Сохранено', 'good'); await again(); refreshClaude(); }, { kind: 'primary' })),
    panel('Журнал запросов', calls.length ? table([['Время', (x) => when(x.at)], ['Задача', (x) => h('span', null, PURPOSE[x.purpose.split(':')[0]] || x.purpose, x.agent && h('small', null, agent(x.agent).title)), { cls: 'main' }], ['Модель', (x) => x.model], ['Вход', (x) => num(x.input_tokens + x.cache_read_tokens + x.cache_write_tokens), { num: 1 }], ['Выход', (x) => num(x.output_tokens), { num: 1 }], ['Цена, $', (x) => num(x.cost_usd, 4), { num: 1 }], ['Время ответа', (x) => dur(x.ms), { num: 1 }], ['Итог', (x) => (x.status === 'ok' ? 'успешно' : x.status === 'cached' ? 'из сохранённых' : h('span', { class: 'err' }, x.error || x.status))]], calls, { label: 'Журнал запросов к Claude' }) : h('p', { class: 'mute' }, 'Запросов ещё не было.'), h('small', null, 'В журнале нет текста документов и ключа.')));
}
/** The page version: Claude answers on the viewer's own account, so there is no key and no price per request. */
async function webClaude(box, biz) {
  const c = await api('/claude'), s = c.settings, again = () => webClaude(box, biz), st = await api('/claude/status'), calls = await api('/claude/calls?limit=60');
  const tier = select([['default', 'Обычная'], ['complex', 'Самая сильная']], s.model === 'complex' ? 'complex' : 'default'), effort = select([['low', 'Низкая'], ['medium', 'Средняя'], ['high', 'Высокая']], ['low', 'medium'].includes(s.effort) ? s.effort : 'high');
  const anon = check('Обезличивать имена, телефоны, ИИН, счета и карты перед отправкой', { checked: s.anonymize });
  fill(box,
    panel('Подключение', h('div', { class: 'row' }, badge(st.problem ? 'Claude не подключён' : 'Claude подключён', st.problem ? 'warn' : 'good')), st.problem && h('p', { class: 'err' }, st.problem), h('p', null, 'Claude отвечает через ваш аккаунт claude.ai. Ключ и отдельная оплата не нужны, запросы идут в счёт лимитов вашего тарифа. При первом запросе claude.ai спросит разрешение.'),
      h('div', { class: 'row' }, (state.claude?.problem || st.problem) && button('Подключить Claude', connectClaude, { ico: 'plug', kind: 'primary' }), button('Проверить подключение', async () => { const r = await post('/claude/test'); await again(); refreshClaude(); if (!r.ok) throw new Error(r.error); toast(`Claude ответил за ${dur(r.ms)}`, 'good'); }, { ico: 'ok' }), button('Согласие клиента', () => { location.hash = `#/${biz.id}/settings/business`; }))),
    panel('Модель', h('div', { class: 'three' }, field('Модель Claude', tier, 'Самая сильная точнее читает почерк, но быстрее расходует лимит'), field('Глубина анализа', effort, 'Выше — точнее и дольше')), anon, h('small', null, 'Фотографии обезличить нельзя: для них нужно отдельное согласие.'),
      button('Сохранить', async () => { await api('/claude', { method: 'PATCH', body: { model: tier.value, effort: effort.value, anonymize: anon.input.checked } }); toast('Сохранено', 'good'); await again(); }, { kind: 'primary' })),
    panel('Журнал запросов', facts(['Запросов в этом месяце', num(c.month.calls)], ['Ошибок', num(c.month.errors)]), calls.length ? table([['Время', (x) => when(x.at)], ['Задача', (x) => h('span', null, PURPOSE[x.purpose.split(':')[0]] || x.purpose, x.agent && h('small', null, agent(x.agent).title)), { cls: 'main' }], ['Время ответа', (x) => dur(x.ms), { num: 1 }], ['Итог', (x) => (x.status === 'ok' ? 'успешно' : x.status === 'cached' ? 'из сохранённых' : h('span', { class: 'err' }, x.error || x.status))]], calls, { label: 'Журнал запросов к Claude' }) : h('p', { class: 'mute' }, 'Запросов ещё не было.'), h('small', null, 'В журнале нет текста документов. Число токенов claude.ai странице не сообщает.')));
}
/** The page version: everything in one file, and back. */
function copies(box) {
  const file = h('input', { type: 'file', accept: '.zip', class: 'vh', onchange: () => { if (file.files[0]) back.click(); } });
  const back = button('Загрузить копию', async () => {
    if (!file.files[0]) { file.click(); return; }
    const f = file.files[0]; file.value = '';
    if (!(await ask('Заменить все данные копией?', `Предприятия, документы и аудиты в этом браузере будут заменены содержимым файла «${f.name}».`, 'Заменить', 'danger'))) return;
    await api('/web/restore', { method: 'POST', form: f });
    state.biz = null; await reloadBusinesses(); toast('Данные восстановлены из копии', 'good'); location.hash = '';
  }, { ico: 'upload' });
  fill(box, panel('Копия данных', h('p', null, WEB.keeps ? 'Данные лежат в этом браузере и открываются только здесь. Если очистить данные браузера, они исчезнут. Поэтому сохраняйте копию в файл: из неё всё восстановится здесь или на другом устройстве.' : 'Этот браузер не хранит данные после закрытия страницы. Сохраните копию в файл и загрузите её в следующий раз.'),
    h('div', { class: 'row' }, button('Сохранить копию в файл', () => download('/web/copy'), { kind: 'primary', ico: 'down' }), back, file), h('small', null, 'В копии база и все оригиналы документов. Храните файл как бухгалтерские документы: он не зашифрован.')));
}
const PURPOSE = { connection_test: 'Проверка подключения', ocr: 'Распознавание', agent: 'Работа агента', table_mapping: 'Столбцы таблицы' };

async function business(box, biz) {
  const b = state.businesses.find((x) => x.id === biz.id), c = b.consent, D = state.dict, dis = !canEdit();
  const name = h('input', { value: b.name, maxLength: 200, disabled: dis }), kind = select(Object.entries(D.business_kinds), b.kind, { disabled: dis }), cur = h('input', { value: b.currency, maxLength: 8, disabled: dis }), about = h('textarea', { rows: 3, value: b.about, maxLength: 2000, disabled: dis });
  const noCogs = check('Товаров и закупок нет: себестоимость не считать', { checked: b.no_cogs, disabled: dis }), th = Object.entries(D.thresholds).map(([k, t]) => [k, field(t.label, h('input', { type: 'number', step: 'any', min: 0, value: b.thresholds[k] ?? t.value, disabled: dis }))]), fixed = new Set(b.fixed_categories || D.fixed_default), fx = Object.entries(D.expense_categories).map(([k, t]) => check(t, { value: k, checked: fixed.has(k), disabled: dis }));
  const pr = b.sales_priority.map((v) => select(b.sales_priority.map((k) => [k, label('sources', k)]), v, { disabled: dis }));
  const data = check('Клиент разрешил передавать данные документов в Claude (Anthropic) для анализа', { checked: c.data, disabled: !isAdmin() }), img = check('Клиент разрешил передавать фотографии и сканы. Имена на фото обезличить нельзя', { checked: c.images, disabled: !isAdmin() }), person = h('input', { value: c.person || '', maxLength: 200, disabled: !isAdmin(), placeholder: 'Например: владелец, договор № 12' });
  const save = async (body) => { await api(`/businesses/${b.id}`, { method: 'PATCH', body }); await reloadBusinesses(); toast('Сохранено', 'good'); };
  fill(box,
    panel('Согласие клиента', h('p', null, `Без согласия данные этого предприятия не покидают ${WEB ? 'этот браузер' : 'сервер'}. Расчёты и карточки работают и без Claude.`), h('ul', null, h('li', null, 'Отправляются строки таблиц, текст документов и результаты расчётов, нужные для конкретной задачи.'), h('li', null, 'Имена, телефоны, ИИН, счета и карты заменяются метками, если включено обезличивание.'), h('li', null, WEB ? 'Claude отвечает через ваш аккаунт claude.ai: действуют условия и настройки этого аккаунта.' : 'Anthropic обрабатывает данные по условиям вашего договора API. Для модели claude-opus-5-6 запросы и ответы хранятся до 30 дней.')), data, img, field('Кто дал согласие', person), c.at && h('p', { class: 'mute' }, `Записано ${when(c.at)}, ${c.by}`), isAdmin() ? button('Сохранить согласие', async () => { await api(`/businesses/${b.id}/consent`, { method: 'PUT', body: { data: data.input.checked, images: img.input.checked, person: person.value } }); await reloadBusinesses(); toast('Согласие записано', 'good'); refreshClaude(); await business(box, biz); }, { kind: 'primary' }) : h('small', null, 'Согласие отмечает администратор.')),
    panel('Предприятие', h('div', { class: 'three' }, field('Название', name), field('Вид бизнеса', kind), field('Валюта', cur)), field('Описание', about), noCogs, canEdit() && button('Сохранить', async () => { await save({ name: name.value, kind: kind.value, currency: cur.value, about: about.value, no_cogs: noCogs.input.checked }); }, { kind: 'primary' })),
    panel('Правила расчёта', h('p', null, 'Если одна продажа есть в нескольких источниках, в расчёт за день берётся первый по списку. Остальные нужны для сверки.'), h('div', { class: 'three' }, pr.map((el, i) => field(`${i + 1}-й источник`, el))), h('fieldset', null, h('legend', null, 'Постоянные расходы'), fx), h('h4', null, 'Пороги проверок'), h('div', { class: 'three' }, th.map((x) => x[1])), canEdit() && button('Сохранить правила', async () => {
      const order = pr.map((el) => el.value); if (new Set(order).size !== order.length) throw new Error('Источники в списке повторяются');
      await save({ sales_priority: order, fixed_categories: fx.filter((x) => x.input.checked).map((x) => x.input.value), thresholds: Object.fromEntries(th.map(([k, el]) => [k, Number(el.querySelector('input').value)])) });
    }, { kind: 'primary' })),
    b.demo && isAdmin() && panel('DEMO', h('p', null, 'Удаляется только вымышленное предприятие со всеми его данными.'), button('Удалить DEMO', async () => { if (await ask('Удалить DEMO-предприятие?', 'Вымышленные документы, аудиты и карточки будут стёрты. Реальные предприятия не затрагиваются.', 'Удалить', 'danger')) { await api(`/businesses/${b.id}`, { method: 'DELETE' }); state.biz = null; await reloadBusinesses(); location.hash = ''; } }, { kind: 'danger' })),
    !b.demo && isAdmin() && panel('Удаление данных клиента', h('p', null, 'Когда работа закончена и клиент просит удалить свои данные. Стираются документы, оригиналы, фотографии, аудиты, отчёты и пароли подключений этого предприятия. В 1С, iiko и папках клиента ничего не меняется.'), button('Удалить предприятие и все данные', () => erase(b), { kind: 'danger' })));
}
/** Deleting for good: the name must be typed. */
function erase(b) {
  const name = h('input', { autocomplete: 'off', placeholder: b.name }), copies = check('Стереть и из резервных копий: старые копии всех предприятий заменит одна новая', { checked: true });
  const d = dialog('Удалить данные клиента', [h('p', null, 'Восстановить их будет нельзя. Если отчёты ещё нужны, сначала сохраните их в разделе «Отчёты».'), field(`Введите название: ${b.name}`, name), !WEB && copies], { actions: [button('Отмена', () => d.close()), button('Удалить навсегда', async () => {
    const r = await post(`/businesses/${b.id}/erase`, { name: name.value, copies: !WEB && copies.input.checked });
    d.close(); state.biz = null; await reloadBusinesses(); location.hash = ''; toast(`Удалено документов: ${r.documents}, записей: ${r.records}`, 'good');
  }, { kind: 'danger' })] });
}

async function users(box) {
  const list = await api('/users'), again = () => users(box);
  const form = (u) => {
    const login = h('input', { value: u?.login || '', disabled: Boolean(u), autocomplete: 'off' }), name = h('input', { value: u?.name || '' }), role = select(Object.entries(ROLES), u?.role || 'auditor'), pass = h('input', { type: 'password', autocomplete: 'new-password', placeholder: u ? 'Без изменений' : '' }), act = check('Вход разрешён', { checked: u ? u.active : true }), bs = state.businesses.map((b) => check(b.name, { value: b.id, checked: u?.businesses.includes(b.id) }));
    const d = dialog(u ? u.login : 'Новый сотрудник', [h('div', { class: 'two' }, field('Логин', login), field('Имя', name), field('Роль', role, 'Просмотр — только чтение. Аудитор — загрузка, проверка, решения. Администратор — всё, включая ключи и согласия'), field('Пароль', pass, 'Не короче 8 символов')), u && act, h('fieldset', null, h('legend', null, 'Доступные предприятия'), bs, h('small', null, 'Администратор видит все'))], { actions: [button('Сохранить', async () => {
      const businesses = bs.filter((x) => x.input.checked).map((x) => Number(x.input.value)), body = { name: name.value, role: role.value, businesses };
      if (u) await api(`/users/${u.id}`, { method: 'PATCH', body: { ...body, active: act.input.checked, ...(pass.value && { password: pass.value }) } }); else await post('/users', { ...body, login: login.value, password: pass.value });
      d.close(); await again();
    }, { kind: 'primary' })] });
  };
  fill(box, panel(null, h('div', { class: 'bar' }, h('h2', null, 'Сотрудники'), button('Добавить', () => form(null), { kind: 'primary', ico: 'user' })), table([['Логин', (u) => u.login, { cls: 'main' }], ['Имя', (u) => u.name || '—'], ['Роль', (u) => ROLES[u.role]], ['Предприятия', (u) => (u.role === 'admin' ? 'все' : u.businesses.map((i) => state.businesses.find((b) => b.id === i)?.name).filter(Boolean).join(', ') || 'нет')], ['Вход', (u) => badge(u.active ? 'разрешён' : 'закрыт', u.active ? 'good' : 'mute')]], list, { onrow: form, label: 'Сотрудники' })));
}
async function history(box) {
  const rows = await api('/actions?limit=200'), names = Object.fromEntries(state.businesses.map((b) => [b.id, b.name]));
  fill(box, panel('История действий', table([['Время', (a) => when(a.at)], ['Кто', (a) => a.user], ['Действие', (a) => ACTIONS[a.action] || a.action, { cls: 'main' }], ['Предприятие', (a) => names[a.business_id] || '—'], ['Подробности', (a) => Object.entries(a.details || {}).filter(([, v]) => v !== null && v !== '').map(([k, v]) => `${k}: ${Array.isArray(v) ? v.join(', ') : v}`).join('; ')]], rows, { label: 'История действий' })));
}
const ACTIONS = { setup: 'Создан администратор', login: 'Вход', 'phone.on': 'Включён доступ с телефона', 'phone.off': 'Выключен доступ с телефона', 'phone.code': 'Показан код для телефона', 'phone.login': 'Вход с телефона', password: 'Смена пароля', 'business.add': 'Добавлено предприятие', 'business.edit': 'Изменены настройки предприятия', consent: 'Согласие на передачу данных', demo: 'Создано DEMO', 'demo.delete': 'Удалено DEMO', 'audit.start': 'Запуск аудита', 'audit.pause': 'Аудит приостановлен', 'audit.resume': 'Аудит продолжен', 'audit.stop': 'Аудит остановлен', 'audit.retry': 'Повторная проверка', 'audit.report': 'Пересборка отчёта', 'task.stop': 'Остановка задачи', 'task.retry': 'Повтор задачи', 'finding.decision': 'Решение по карточке', 'report.export': 'Экспорт отчёта', 'connection.add': 'Добавлено подключение', 'connection.edit': 'Изменено подключение', 'connection.delete': 'Удалено подключение', 'connection.sync': 'Загрузка из системы', 'connection.probe': 'Проверка доступа', 'connection.plan': 'Изменена автозагрузка', 'connection.control': 'Сверка итогов', 'business.erase': 'Удалены данные клиента', 'claude.key': 'Сохранён ключ Claude', 'claude.key.delete': 'Удалён ключ Claude', 'claude.settings': 'Настройки Claude', 'claude.test': 'Проверка Claude', 'journal.add': 'Создан журнал', 'journal.edit': 'Изменён журнал', 'user.add': 'Добавлен сотрудник', 'user.edit': 'Изменён сотрудник', backup: 'Резервная копия', 'document.upload': 'Загрузка документов', 'document.edit': 'Изменено описание документа', 'document.mapping': 'Соответствие столбцов', 'document.process': 'Повторное чтение документа', 'document.reject': 'Документ исключён', 'document.restore': 'Документ возвращён', 'document.confirm': 'Подтверждены записи документа', 'record.add': 'Добавлена запись', 'record.edit': 'Изменена запись' };
async function backups(box) {
  const b = await api('/backups');
  fill(box, panel(null, h('div', { class: 'bar' }, h('h2', null, 'Резервные копии'), button('Создать копию', async () => { await post('/backups'); toast('Копия создана', 'good'); await backups(box); }, { kind: 'primary' })), h('p', null, b.every_hours ? `Автоматически каждые ${b.every_hours} ч, хранится копий: ${b.keep}.` : 'Автоматическое копирование выключено.'), h('p', { class: 'mute' }, `Папка на сервере: ${b.folder}. Ключ шифрования в копию не входит: храните его отдельно.`), b.items.length ? table([['Копия', (x) => x.name, { cls: 'main' }], ['Создана', (x) => when(x.at || x.created_at)], ['Размер', (x) => (x.size ? size(x.size) : '—'), { num: 1 }]], b.items, { label: 'Копии' }) : h('p', { class: 'mute' }, 'Копий пока нет.'), h('small', null, 'Восстановление: остановите сервер и выполните «python -m audit restore имя-копии».')));
}
async function safety(box) {
  const rows = await api('/safety'), tone = { good: ['в порядке', 'good'], warn: ['исправьте', 'warn'], bad: ['опасно', 'bad'], info: ['совет', 'mute'] };
  fill(box, panel('Как хранятся данные клиентов', h('ul', { class: 'plain sections' }, rows.map((x) => h('li', null, badge(...tone[x.state]), h('div', null, h('b', null, x.title), h('p', null, x.text)))))));
}
async function account(box) {
  const old = h('input', { type: 'password', autocomplete: 'current-password' }), n = h('input', { type: 'password', autocomplete: 'new-password' });
  fill(box, panel('Смена пароля', field('Текущий пароль', old), field('Новый пароль', n, 'Не короче 8 символов. На других устройствах потребуется войти заново'), button('Сменить пароль', async () => { await post('/password', { old: old.value, new: n.value }); old.value = n.value = ''; toast('Пароль изменён', 'good'); }, { kind: 'primary' })));
}
export { icon, money };
