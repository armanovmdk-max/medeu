// Read-only connections to 1C and iiko, the exchange folder, automatic loads, sheets for the client.
import { h, fill, api, post, icon, button, badge, status, dialog, field, select, check, facts, panel, table, when, day, isAdmin, canEdit, onEvent, throttle, toast, ask, empty, go, link, plural, state, WEB, numbers, num, waits, forWindow, download } from '../core.js';

const SYS = { iiko: 'iikoServer / iikoChain', '1c': '1С:Предприятие (OData)', folder: 'Папка обмена: выгрузки, сканы, фото' };
const EVERY = { '': 'Выключена', hour: 'Каждый час', day: 'Каждый день', week: 'Каждую неделю, в понедельник' };
const SECTION = { ok: ['читается', 'good'], empty: ['записей нет', 'mute'], error: ['не читается', 'bad'] };
const MONTH = ['январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь', 'декабрь'];
const month = (m) => `${MONTH[Number(m.slice(5)) - 1]} ${m.slice(0, 4)}`;
const DEMO = 'В DEMO-предприятии реальные системы не подключаются';

export default async function sources({ signal, biz }) {
  const list = h('div', { class: 'cards wide conns' }), origin = h('div'), count = numbers(), guides = await api('/guides');
  async function load() {
    const [cs, docs] = await Promise.all([api(`/businesses/${biz.id}/connections`), api(`/businesses/${biz.id}/documents`)]);
    if (signal.aborted) return;
    const by = {}; for (const d of docs) { by[d.source] ||= { n: 0, r: 0 }; by[d.source].n += 1; by[d.source].r += d.record_count; }
    fill(origin, Object.keys(by).length ? facts(...Object.entries(by).map(([k, v]) => [state.dict.sources[k] || k, [plural(v.n, 'документ', 'документа', 'документов'), h('br'), count(k, v.r, num), plural(v.r, 'запись', 'записи', 'записей').slice(num(v.r).length)]])) : h('p', { class: 'mute' }, 'Документов нет.'));
    fill(list, cs.length ? cs.map(card) : waits('stock', empty('Прямых подключений нет', WEB ? 'Страница не может соединиться с 1С или iiko напрямую: браузер это запрещает. Загрузите выгрузки Excel, CSV или PDF в «Документы», расчёт будет тем же. Прямое подключение и автозагрузка есть в программе, установленной на компьютер или сервер.' : 'Подключите 1С, iiko или папку с выгрузками. Можно работать и без них: загрузите Excel, CSV, PDF или фото в разделе «Документы».', !WEB && isAdmin() && !biz.demo && button('Подключить', () => edit(null), { kind: 'primary', ico: 'plug' }), canEdit() && button('Загрузить выгрузки', () => go('documents'), { ico: 'upload' }))));
  }

  // ---------- a connection ----------
  const why = (c) => c.status_text.includes('\n') && h('details', { open: c.status === 'error' }, h('summary', null, 'Почему не загружено'), h('ul', { class: 'plain' }, c.status_text.split('\n').slice(1).map((x) => { const i = x.indexOf(': '); return h('li', null, h('b', null, x.slice(0, i)), h('p', { class: 'mute' }, x.slice(i + 2))); })));
  const auto = (c) => {
    const p = c.plan, l = p?.last || {};
    return [['Автозагрузка', p?.every ? `${EVERY[p.every]}${p.every === 'hour' ? '' : ` в ${p.at}`}${p.audit ? ', затем аудит' : ''}` : 'выключена'], ['Следующая', p?.next_at && when(p.next_at)], ['Последний итог', p?.waiting ? 'документы обрабатываются' : l.audit_id ? h('a', { href: link('command') }, `автоаудит запущен ${when(l.at)}`) : l.note || (l.auto && !l.documents && l.ok && `${when(l.at)}: нового нет`)]];
  };
  const access = (c) => c.access?.items?.length ? h('details', { open: c.access.items.some((i) => i.state === 'error') && !c.synced_at }, h('summary', null, `Проверка разделов ${when(c.access.at)}: отвечает ${c.access.items.filter((i) => i.state !== 'error').length} из ${c.access.items.length}`),
    h('ul', { class: 'plain sections' }, c.access.items.map((i) => h('li', null, badge(SECTION[i.state][0], SECTION[i.state][1]), h('div', null, h('b', null, i.title), i.state === 'ok' ? h('small', null, plural(i.records, 'запись', 'записи', 'записей'), ' за 14 дней') : h('small', null, i.text), i.state === 'error' && i.use && h('small', null, `Без этого не проверить: ${i.use[0].toLowerCase()}${i.use.slice(1)}`))))),
    c.access.items.some((i) => i.state === 'error') && button('Текст для администратора', () => lacks(c), { ico: 'docs' })) : null;
  const card = (c) => {
    const busy = c.status === 'sync', box = c.system === 'folder';
    return h('article', { class: `card conn ${busy ? 'syncs' : ''}` }, h('header', null, h('h3', null, c.name), status(c.status)), h('p', { class: 'mute' }, SYS[c.system]), c.status_text && h('p', { class: c.status === 'error' ? 'err' : '' }, c.status_text.split('\n')[0]), why(c),
      facts([box ? 'Папка' : 'Адрес', c.base_url], ['Пользователь', c.login], ['Проверено', c.checked_at && when(c.checked_at)], ['Загружено', c.synced_at && when(c.synced_at)], ...auto(c)), access(c),
      h('div', { class: 'row' }, canEdit() && button(box ? 'Забрать новые файлы' : 'Загрузить данные', () => (box ? take(c) : pull(c)), { ico: 'down', kind: 'primary', disabled: busy }), canEdit() && button('Проверить', () => test(c), { ico: 'ok', disabled: busy }), !box && button('Сверить итоги', () => compare(c), { ico: 'chart' }), isAdmin() && button('Автозагрузка', () => plan(c), { ico: 'clock' }),
        isAdmin() && button('Изменить', () => edit(c), { ico: 'edit' }), isAdmin() && button('Удалить', async () => { if (await ask('Удалить подключение?', `${box ? 'Папка и файлы в ней останутся.' : 'Адрес и пароль будут стёрты. Во внешней системе ничего не изменится.'} Загруженные документы останутся в программе.`, 'Удалить', 'danger')) { await api(`/connections/${c.id}`, { method: 'DELETE' }); await load(); } }, { ico: 'close' })));
  };
  async function test(c) {
    const r = await post(`/connections/${c.id}/test`);
    if (r.status !== 'ok') toast(r.text, 'bad');
    else if (c.system === 'folder') toast(r.text, 'good');
    else { await post(`/connections/${c.id}/probe`); toast('Вход выполнен. Проверяю каждый раздел, данные не сохраняются', 'good'); }
    await load();
  }
  function lacks(c) {
    const bad = c.access.items.filter((i) => i.state === 'error'), text = h('textarea', { rows: 14, readOnly: true, value: [`Здравствуйте! Для финансового аудита подключаем ${c.system === '1c' ? '1С' : 'iiko'} только для чтения.`, `Пользователь: ${c.login}. Не читаются разделы:`, '', ...bad.map((i, n) => `${n + 1}. ${i.title}. Ответ системы: ${i.text}`), '', 'Нужны только права на просмотр. Права на запись, пожалуйста, не давайте.'].join('\n') });
    dialog('Что передать администратору', [h('p', null, 'Отправьте этот текст тому, кто настраивает доступ.'), text], { wide: true, actions: [button('Скопировать', async () => { text.select(); await navigator.clipboard.writeText(text.value); toast('Скопировано', 'good'); }, { kind: 'primary' })] });
  }

  // ---------- settings of a connection ----------
  function edit(c) {
    if (state.lan) { dialog('Подключение', h('p', null, 'Адреса и пароли 1С и iiko вводятся на самом компьютере: по Wi-Fi они пошли бы без шифрования. Загружать данные можно и с телефона.')); return; }
    const sys = select(Object.entries(SYS), c?.system || 'iiko', { disabled: Boolean(c) }), name = h('input', { value: c?.name || '', maxLength: 200 }), url = h('input', { value: c?.base_url || '', spellcheck: false }), login = h('input', { value: c?.login || '', autocomplete: 'off' }), pass = h('input', { type: 'password', autocomplete: 'new-password', placeholder: c ? 'Сохранён. Введите, чтобы заменить' : '' }), conf = h('textarea', { rows: 5, value: Object.keys(c?.config || {}).length ? JSON.stringify(c.config, null, 2) : '', spellcheck: false }), ro = check('У этого пользователя права только на чтение'), help = h('div', { class: 'note' }), where = h('div'), who = h('div', { class: 'sub plain' });
    const show = () => {
      const box = sys.value === 'folder'; url.type = box ? 'text' : 'url'; url.placeholder = box ? 'C:\\Обмен' : 'https://…'; name.placeholder = { iiko: 'Например: iikoChain, все рестораны', '1c': 'Например: Бухгалтерия', folder: 'Например: Выгрузки от бухгалтера' }[sys.value];
      fill(help, h('div', { class: 'plain' }, h('ul', null, guides[sys.value].brief.map((t) => h('li', null, t))), button('Инструкция для клиента, PDF', () => download(`/guides/${sys.value}/pdf`), { ico: 'down' })));
      fill(where, field(box ? 'Папка на компьютере, где работает программа' : 'Адрес', url));
      fill(who, box ? null : [h('div', { class: 'two' }, field('Пользователь', login), field('Пароль', pass, 'Хранится в зашифрованном виде')), !c && ro, h('details', null, h('summary', null, 'Свои имена отчётов и документов'), field('Соответствие, JSON', conf, 'Нужно, если в вашей конфигурации другие имена. Пример для iiko: {"olap": {"sales": {…}}}. Для 1С: {"entities": {…}, "fields": {…}}, подробности в README'))]);
    };
    sys.addEventListener('change', show); show();
    const d = dialog(c ? 'Подключение' : 'Новое подключение', [field('Система', sys), help, field('Название', name), where, who], { wide: true, actions: [button('Сохранить', async () => {
      const box = sys.value === 'folder'; let config = {}; if (conf.value.trim()) try { config = JSON.parse(conf.value); } catch { throw new Error('Соответствие: это не JSON'); }
      if (!name.value.trim() || !url.value.trim()) throw new Error(box ? 'Заполните название и папку' : 'Заполните название и адрес');
      const body = { name: name.value.trim(), base_url: url.value.trim(), ...(!box && { login: login.value, config }) };
      if (c) await api(`/connections/${c.id}`, { method: 'PATCH', body: { ...body, ...(pass.value && { password: pass.value }) } }); else await post(`/businesses/${biz.id}/connections`, { ...body, system: sys.value, ...(!box && { password: pass.value, read_only_user: ro.input.checked }) });
      d.close(); toast('Сохранено. Теперь нажмите «Проверить»', 'good'); await load();
    }, { kind: 'primary' })] });
  }
  function plan(c) {
    const p = c.plan || {}, box = c.system === 'folder', every = select(Object.entries(EVERY), p.every || '', {}), at = h('input', { type: 'time', value: p.at || '04:00', required: true }), n = select([1, 2, 3, 6, 12].map((x) => [x, plural(x, 'месяц', 'месяца', 'месяцев')]), p.months || 3, {}), audit = check('После загрузки новых данных запускать аудит', { checked: p.audit ?? true }), ai = check('Подключать к автоаудиту Claude. Каждый запуск расходует ваш лимит', { checked: Boolean(p.use_ai) }), time = field('Время', at, 'По часам компьютера, где работает программа'), rest = h('div', { class: 'plain sub' }, field(box ? 'Период автоаудита' : 'Перечитывать и проверять', n, box ? 'Текущий месяц и предыдущие' : 'Текущий месяц и предыдущие: исправления задним числом тоже попадут в аудит'), audit, ai);
    const show = () => { time.hidden = !['day', 'week'].includes(every.value); rest.hidden = !every.value; ai.hidden = !audit.input.checked; }; every.addEventListener('change', show); audit.input.addEventListener('change', show); show();
    const d = dialog(`Автозагрузка: ${c.name}`, [h('div', { class: 'two' }, field(box ? 'Просматривать папку' : 'Загружать данные', every), time), rest, h('p', { class: 'note' }, icon('clock'), 'Программа должна быть запущена. Если компьютер был выключен, пропущенная загрузка начнётся сразу после запуска. Если сервер недоступен, программа повторит попытку через час, до пяти раз подряд.')], { actions: [button('Сохранить', async () => {
      if (!at.value) throw new Error('Укажите время');
      const r = await api(`/connections/${c.id}/plan`, { method: 'PUT', body: { every: every.value, at: at.value.slice(0, 5), months: Number(n.value), audit: audit.input.checked, use_ai: audit.input.checked && ai.input.checked } });
      d.close(); toast(r.plan.next_at ? `Следующая загрузка: ${when(r.plan.next_at)}` : 'Автозагрузка выключена', 'good'); await load();
    }, { kind: 'primary' })] });
  }

  // ---------- loading ----------
  const iso = (x) => `${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}-${String(x.getDate()).padStart(2, '0')}`;
  async function take(c) { const t = iso(new Date()); await post(`/connections/${c.id}/sync`, { period_from: t, period_to: t }); toast('Просматриваю папку'); await load(); }
  function pull(c) {
    const now = new Date(), from = h('input', { type: 'date', value: iso(new Date(now.getFullYear(), now.getMonth() - 3, 1)) }), to = h('input', { type: 'date', value: iso(now) }), ds = Object.entries(c.datasets).map(([k, t]) => check(t, { value: k, checked: true }));
    const d = dialog(`Загрузка: ${c.name}`, [h('p', { class: 'note' }, icon('lock'), 'Программа отправляет только запросы на чтение. Повторная загрузка заменяет месяц целиком и не создаёт дублей.', ' Остатки и задолженность берутся на конец каждого месяца, за текущий месяц — на сегодня.'), h('div', { class: 'two' }, field('С', from), field('По', to)), h('fieldset', null, h('legend', null, 'Разделы'), ds)], { actions: [button('Загрузить', async () => {
      const on = ds.filter((x) => x.input.checked).map((x) => x.input.value); if (!on.length) throw new Error('Отметьте хотя бы один раздел');
      await post(`/connections/${c.id}/sync`, { period_from: from.value, period_to: to.value, datasets: on }); d.close(); toast(`Загрузка началась: ${day(from.value)} — ${day(to.value)}`); await load();
    }, { kind: 'primary', ico: 'down' })] });
  }

  // ---------- the same number in both programs ----------
  async function compare(c) {
    let t = await forWindow(api(`/connections/${c.id}/control`));
    if (!t) return;
    const months = [...new Set(t.rows.map((r) => r.month))], now = iso(new Date()).slice(0, 7), pick = select(months.map((m) => [m, month(m)]), months.find((m) => m < now) || months[0], {}), box = h('div', { class: 'plain' });
    const draw = () => {
      const rows = t.rows.filter((r) => r.month === pick.value), done = rows.filter((r) => r.state), same = done.filter((r) => r.state === 'same').length;
      fill(box, h('p', { class: done.length && same === done.length ? 'okline' : 'mute' }, done.length ? `Сошлось ${same} из ${done.length} проверенных` : 'Впишите итоги из своей программы за этот месяц'),
        table([['Раздел', (r) => h('span', null, r.label, h('small', null, r.where || 'Итог того же раздела за месяц')), { cls: 'main' }], ['Записей', (r) => num(r.rows), { num: 1 }], ['Загружено', (r) => num(r.amount), { num: 1 }], ['В вашей программе', (r) => given(r), {}], ['Итог', (r) => (r.state ? h('span', null, badge(r.state === 'same' ? 'сходится' : 'расхождение', r.state === 'same' ? 'good' : 'bad'), r.state !== 'same' && h('small', null, `${r.difference > 0 ? 'у нас больше на' : 'у нас меньше на'} ${num(Math.abs(r.difference))}`)) : '—'), {}]], rows, { label: 'Сверка итогов', cards: true }));
    };
    const given = (r) => {
      const i = h('input', { inputMode: 'decimal', value: r.expected === null ? '' : num(r.expected), disabled: !canEdit(), 'aria-label': `${r.label}: итог в вашей программе` });
      i.addEventListener('change', async () => {
        const v = i.value.replace(/[\s\u00a0\u202f]/g, '').replace(',', '.');
        if (v && !/^-?\d+(\.\d+)?$/.test(v)) { toast('Введите число', 'bad'); return; }
        try { t = await api(`/connections/${c.id}/control`, { method: 'PUT', body: { month: r.month, kind: r.kind, value: v || null } }); draw(); } catch (e) { toast(e.message, 'bad'); }
      });
      return i;
    };
    pick.addEventListener('change', draw);
    dialog(`Сверка: ${c.name}`, months.length ? [h('p', { class: 'note' }, icon('ok'), 'Так проверяют, что загрузка верна: один и тот же итог должен стоять в обеих программах. Возьмите закрытый месяц и сравните выручку, закупки, списания и остатки. Если есть расхождение, сначала найдите причину, а потом доверяйте выводам аудита.'), field('Месяц', pick), box] : h('p', null, 'Сверять пока нечего: сначала загрузите данные из этой системы.'), { wide: true });
    if (months.length) draw();
  }

  const slow = throttle(load, 500);
  onEvent((e) => { if (e.business_id === biz.id && /^(sync|connection)\.|^audit\.started/.test(e.type)) slow(); }, signal);
  await load();
  return [h('div', { class: 'bar' }, h('p', { class: 'mute' }, icon('lock'), WEB ? ' Программа только читает документы и ничего не меняет в ваших системах' : ' Запись во внешние системы заблокирована в программе: разрешены только перечисленные адреса чтения'), !WEB && isAdmin() && button('Подключить систему', () => edit(null), { ico: 'plug', disabled: biz.demo, title: biz.demo ? DEMO : '' })), list,
    panel('Откуда сейчас данные', origin),
    panel('Инструкции для клиента', h('p', { class: 'mute' }, 'Отправьте нужный файл клиенту или его администратору: в нём шаги, права и список того, что подготовить.'), h('ul', { class: 'plain give' }, Object.values(guides).map((g) => h('li', null, h('div', null, h('b', null, g.title), h('small', null, g.for)), button('PDF', () => download(`/guides/${g.system}/pdf`), { ico: 'down', title: `${g.title}, PDF` })))))];
}
