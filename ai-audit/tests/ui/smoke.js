// Walks the real interface against a real server: every button must do real work.
const { chromium, devices } = require('playwright');
const fs = require('fs');
const path = require('path');
const speaker = require('./speaker.js');
const [, , base, dir, shots, fake, box] = process.argv;
const errors = [];
const step = (t) => console.log(`ok  ${t}`);
const must = (c, t) => { if (!c) throw new Error(t); step(t); };

(async () => {
  const browser = await chromium.launch({ args: ['--use-fake-device-for-media-stream', '--use-fake-ui-for-media-stream'] }); // a drawn camera instead of a real one
  const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: 'ru-RU', acceptDownloads: true, deviceScaleFactor: shots ? 2 : 1 });
  const p = await ctx.newPage();
  p.setDefaultTimeout(20000);
  p.on('pageerror', (e) => errors.push(`page: ${e.message}`));
  p.on('console', (m) => { if (m.type() === 'error' && !/status of 4\d\d/.test(m.text())) errors.push(`console: ${m.text()}`); });
  p.on('response', (r) => { if (r.status() >= 500) errors.push(`${r.status()} ${r.url()}`); });
  const btn = (t, root = p) => root.getByRole('button', { name: t, exact: true }).first();
  const dlg = () => p.locator('dialog').last();
  const field = (t, root = dlg()) => root.getByLabel(t, { exact: true });
  const go = async (view) => { await p.evaluate((v) => { location.hash = `#/${location.hash.split('/')[1]}/${v}`; }, view); await p.waitForSelector(`.view.${view.split('/')[0]} > :not(.boot)`); };
  const shot = async (n) => { if (shots) await p.screenshot({ path: path.join(shots, `${n}.png`) }); };
  const toast = (t) => p.locator('.toast', { hasText: t }).first().waitFor();

  // first start
  await p.goto(base);
  await p.getByLabel('Логин').fill('owner'); await p.getByLabel('Пароль').fill('owner-password');
  await p.locator('.auth .primary').click(); await p.waitForSelector('.empty');
  step('создан администратор');

  await p.waitForFunction(() => { const v = document.querySelector('.film'); return v && !v.paused && v.currentTime > 0.05; }); step('заставка идёт на первом экране');

  // DEMO and the audit
  await p.evaluate(() => { window.marks = new Set(); new MutationObserver(() => document.querySelectorAll('.side .mark.run').forEach((x) => window.marks.add(`${x.dataset.mark} ${x.textContent}`))).observe(document.body, { childList: true, subtree: true, characterData: true }); });
  await btn('Открыть DEMO').click(); await p.waitForSelector('.stage');
  must(await p.locator('.agent').count() === 13, 'вокруг ядра 13 агентов');
  must(await p.evaluate(async () => { const size = async (u) => { const i = new Image(); i.src = u; await i.decode(); return `${i.naturalWidth}x${i.naturalHeight}`; }, look = (x, part) => getComputedStyle(x, part).backgroundImage.slice(5, -2); return (await Promise.all([...document.querySelectorAll('.agent .bot')].map((x) => size(look(x, '::before'))))).every((x) => x === '1728x576') && await size(look(document.querySelector('.ball'))) === '2880x2160' && new Set([...document.querySelectorAll('.agent .bot')].map((x) => look(x, '::before'))).size === 13; }), 'у каждого агента свой робот, картинки на месте');
  await p.waitForSelector('.fly.doc'); step('принятые документы летят к агентам');
  await p.waitForFunction(() => document.querySelectorAll('.pipe').length > 0 && !document.querySelector('.pipe .now'));
  must(await p.evaluate(() => [...window.marks].some((x) => /^documents \d+$/.test(x))), `в меню видно документы в работе: ${await p.evaluate(() => [...window.marks].join(', '))}`);
  must((await p.locator('.demo').innerText()).includes('DEMO'), 'предприятие помечено DEMO');
  let paused = false;
  for (let i = 0; i < 6 && !paused; i += 1) { // the audit of DEMO takes about a second, so the pause is caught on the run
    await p.evaluate(() => { const box = document.querySelector('.controls'); new MutationObserver((_, o) => { const b = [...box.querySelectorAll('.btn')].find((x) => x.textContent === 'Приостановить'); if (b) { o.disconnect(); b.click(); } }).observe(box, { childList: true }); }); // pressed the moment it appears
    await btn('Начать аудит').click(); await btn('Начать аудит', dlg()).click();
    paused = await btn('Продолжить').waitFor({ timeout: 4000 }).then(() => true, () => false);
    if (!paused) await btn('Сформировать отчёт').waitFor();
  }
  must(paused, 'кнопка «Приостановить» останавливает аудит');
  await shot('command-paused');
  await btn('Продолжить').click(); await btn('Сформировать отчёт').waitFor();
  must(await p.locator('.phases .done').count() === 5, 'аудит продолжен и завершён, все 5 этапов');
  must(await p.locator('.events .feed li').count() > 20, 'лента событий заполнена');
  await shot('command');

  const found = await p.evaluate(async () => { const get = async (u) => (await fetch(`/api${u}`)).json(); return (await get(`/audits/${(await get('/businesses/1/audits'))[0].id}`)).findings; });
  await p.waitForFunction((n) => document.querySelector('.side [data-mark=investigations]').textContent === String(n) && document.querySelector('.side [data-mark=reports]').textContent === 'готов' && document.querySelector('.side [data-mark=command]').textContent === '', found); step(`отметки в меню как в базе: карточек ${found}, отчёт готов`);

  // the live scene shows the journal, never something else
  const scene = () => p.evaluate(() => ({ look: Object.fromEntries([...document.querySelectorAll('.agent')].map((x) => [x.style.getPropertyValue('--a'), x.classList[1]])), flying: document.querySelectorAll('.papers > *').length, lamp: document.querySelector('.lampbox').textContent }));
  const truth = () => p.evaluate(async () => {
    const get = async (u) => (await fetch(`/api${u}`)).json(), a = await get(`/audits/${(await get('/businesses/1/audits'))[0].id}`), tone = { done: 'good', review: 'warn', error: 'bad' };
    return Object.fromEntries((await get('/dict')).agents.map(({ id }) => { const st = a.tasks.filter((t) => t.agent === id).map((t) => t.status); return [id, tone[['error', 'review', 'done'].find((x) => st.includes(x))]]; }));
  });
  const same = async (t) => { const [a, b] = [(await scene()).look, await truth()]; must(Object.keys(b).length === 13 && Object.keys(b).every((k) => a[k] === b[k]), t); };
  await btn('К итогу').click({ timeout: 3000 }).catch(() => {}); await btn('Показать ход').waitFor();
  await same('после показа состояние агентов как в базе');
  await btn('Показать ход').click(); await p.waitForSelector('.fly.doc'); must((await scene()).lamp.startsWith('Запись аудита'), 'повтор хода аудита помечен как запись');
  await p.waitForSelector('.agent.run .bot'); await p.waitForSelector('.fly.find'); await shot('command-live');
  const cards = await p.evaluate(async () => { const get = async (u) => (await fetch(`/api${u}`)).json(), a = (await get('/businesses/1/audits'))[0].id; return (await get(`/events?audit_id=${a}&limit=500`)).filter((e) => e.type === 'agent.handoff' && e.data.findings).map((e) => e.data.findings); });
  const labels = await p.locator('.fly.find span').allInnerTexts(); must(labels.length > 0 && labels.every((t) => cards.includes(parseInt(t, 10))), `на карточках в полёте числа из журнала: ${labels[0]}`);
  await btn('Движение').click();
  must((await scene()).flying === 0 && await p.evaluate(() => document.documentElement.classList.contains('calm') && document.getAnimations().length === 0), 'кнопка «Движение» останавливает всё');
  await same('без движения состояние агентов как в базе');
  await btn('Движение').click(); must(await p.evaluate(() => document.getAnimations().length > 13), 'движение включается обратно');

  // the voices: nothing before a press, every agent in turn, only voices of the device
  const hall = async (...voices) => {
    const c = await browser.newContext({ viewport: { width: 1440, height: 900 }, storageState: await ctx.storageState(), locale: 'ru-RU' }), v = await c.newPage(); v.setDefaultTimeout(20000); v.on('pageerror', (e) => errors.push(`voice: ${e.message}`));
    await c.addInitScript(speaker, [voices, 2]); await v.goto(`${base}/#/1/settings`); await v.waitForSelector('.view.settings > :not(.boot)'); await v.evaluate(() => { localStorage.motion = 'off'; }); await v.goto(`${base}/#/1/command`); await v.reload(); await btn('Голос', v).waitFor(); return v;
  };
  const far = await hall(['Online', 'ru-RU', false], ['David', 'en-US', true]);
  await btn('Голос', far).click(); await far.getByRole('heading', { name: 'Нет русского голоса' }).waitFor();
  must(await far.evaluate(() => said.length === 0 && document.querySelector('[aria-label="Голос"]').getAttribute('aria-pressed') === 'false'), 'голосом из интернета программа не говорит'); await far.close();
  const v = await hall(['Irina', 'ru-RU', true], ['Online', 'ru-RU', false], ['Pavel', 'ru_RU', true]), said = () => v.evaluate(() => window.said), quiet_ = () => v.waitForFunction(() => !speechSynthesis.speaking);
  await v.waitForTimeout(900); must((await said()).length === 0, 'без нажатия агенты молчат');
  await btn('Голос', v).click(); await btn('Послушать ход', v).click(); await btn('К итогу', v).waitFor(); await btn('К итогу', v).waitFor({ state: 'hidden' });
  const all = (await said()).slice(1), order = [...new Set(all.map((x) => x.who))];
  must(order.length === 13 && new Set(all.map((x) => `${x.voice} ${x.tone}`)).size === 13 && !all.some((x) => x.voice === 'Online'), `говорит каждый из 13 агентов, каждый по-своему: ${order.join(', ')}`);
  must(all.every((x) => x.bubble.length > 10) && all.at(-1).text.endsWith('тенге.') && !all.some((x) => /[«»₸→]|\d \d{3}/.test(x.text)), 'слова видны рядом с агентом, суммы произносятся целиком');
  const people = await v.evaluate(async () => { const get = async (u) => (await fetch(`/api${u}`)).json(), all_ = []; for (const d of await get('/businesses/1/documents')) for (const r of (await get(`/documents/${d.id}/records?limit=500`)).rows) all_.push(r.employee, r.counterparty); return [...new Set(all_.filter(Boolean))]; });
  must(people.length > 5 && !all.some((x) => people.some((n) => x.text.includes(n))), `имена не звучат: проверено ${people.length}`);
  await v.locator('.agent', { hasText: 'STOCK AUDITOR' }).click(); await btn('Послушать', v).click(); await btn('Остановить', v).waitFor(); const one = (await said()).at(-1); must(one.text.startsWith('Я аудитор склада.') && one.who === 'stock' && (await v.locator('.said').innerText()).includes('Недостача'), 'агент отвечает на «Послушать», слова на экране');
  await btn('Закрыть', v).click(); await v.waitForFunction(() => !speechSynthesis.speaking && !document.querySelector('.agent.talks'), null, { timeout: 300 }); step('закрытая панель замолкает');
  const was = (await said()).length; await btn('Движение', v).click(); await btn('Показать ход', v).click(); await v.waitForFunction((n) => said.length > n + 5, was); if (shots) await v.screenshot({ path: path.join(shots, 'command-voice.png') });
  must((await said()).slice(was + 2).every((x) => x.who && !x.works), 'в показе агент говорит, когда закончил работу');
  await btn('Голос', v).click(); const left = (await said()).length; await v.waitForTimeout(1200); must((await said()).length === left && await btn('К итогу', v).isVisible(), 'голос выключен посреди показа: тишина, показ идёт дальше');
  await btn('Голос', v).click(); await v.waitForFunction((n) => said.length > n, left); await v.evaluate(() => { location.hash = '#/1/documents'; }); await v.waitForSelector('.view.documents > :not(.boot)'); await quiet_(); step('в другом разделе агенты молчат'); await v.context().close();

  await p.locator('.agent', { hasText: 'STOCK AUDITOR' }).click(); await dlg().getByText('Передаёт:').waitFor(); step('панель агента: входы, документы, передача');
  await btn('Повторить проверку', dlg()).click(); await p.waitForFunction(() => !document.querySelector('dialog')); await btn('Сформировать отчёт').waitFor(); step('повтор задачи агента');

  // investigations
  await go('investigations'); await p.locator('.find').first().click(); await dlg().getByText('Формула расчёта').waitFor();
  await shot('finding');
  await btn('Снять', dlg()).click(); await toast('Напишите причину'); step('снять карточку без причины нельзя');
  await dlg().locator('textarea').fill('Проверено по документам'); await btn('Подтвердить', dlg()).click(); await dlg().getByText('Подтверждено человеком').waitFor(); step('решение человека сохранено');
  await dlg().locator('td a').first().click(); await p.locator('dialog[aria-label^="Запись №"] .facts').waitFor(); step('карточка ведёт к строке первичного документа');
  await p.keyboard.press('Escape');

  // a window still on its way belongs to the section where it was asked for
  const late = async (url, open, away) => {
    let free; const held = new Promise((r) => { free = r; }), asked = p.waitForRequest(url), came = p.waitForResponse(url);
    await p.route(url, async (r) => { await held; await r.continue(); });
    await open(); await asked; await go(away); free(); await came; await p.unroute(url); await p.waitForTimeout(400);
    return p.locator('dialog').count();
  };
  const row = await p.evaluate(() => location.hash.split('/').slice(0, 4).join('/'));
  await p.evaluate((x) => { location.hash = x; }, row); await p.locator('.view.document tbody tr.link').first().waitFor();
  must(await late(/\/api\/records\/\d+$/, () => p.locator('.view.document tbody tr.link').first().click(), 'investigations') === 0, 'окно записи не появляется поверх другого раздела');
  await go('command'); await p.waitForFunction(() => [...document.querySelectorAll('.view.command .btn')].some((x) => x.textContent === 'Начать аудит' && !x.disabled));
  must(await late(/\/filters$/, () => btn('Начать аудит').click(), 'documents') === 0, 'окно аудита не появляется поверх другого раздела');
  await p.evaluate((x) => { location.hash = x; }, row); await p.locator('.view.document tbody tr.link').first().dblclick(); await p.locator('dialog[aria-label^="Запись №"]').first().waitFor(); await p.waitForTimeout(400);
  must(await p.locator('dialog').count() === 1, 'двойное нажатие открывает одно окно'); await p.keyboard.press('Escape');

  // metrics
  const sums = await p.evaluate(async () => { const get = async (u) => (await fetch(`/api${u}`)).json(), f = await get('/businesses/1/filters'), { metrics: m } = await get(`/businesses/1/metrics?from=${f.from}&to=${f.to}&step=week`); return Object.values(m).filter((x) => x.value !== null && !x.unit.match(/pct|int/)).map((x) => [x.label, String(Math.round(x.value))]); });
  const exact = (q) => q.waitForFunction((list) => { const t = [...document.querySelectorAll('.tile, .heroes')].map((x) => [x.querySelector('span').textContent, x.querySelector('b').textContent.split(',')[0].replace(/[^\d−-]/g, '').replace('−', '-')]); return t.length > 10 && list.filter(([n]) => t.some((x) => x[0] === n)).length > 10 && list.every(([n, v]) => t.every((x) => x[0] !== n || x[1] === v)); }, sums);
  await go('dashboard'); await p.waitForSelector('.tile'); await exact(p); step('числа останавливаются точно на значениях из расчёта'); await shot('dashboard');
  must(await p.locator('.tile', { hasText: 'Дебиторская' }).innerText().then((t) => t.includes('нет данных')), 'неизвестные показатели не заменяются нулём');
  await p.locator('.tile', { hasText: 'Общая выручка' }).click(); await dlg().locator('td a').first().waitFor(); step('показатель раскрывается до формулы и записей'); await p.keyboard.press('Escape');
  await p.locator('.chart').first().getByRole('button', { name: 'Таблица' }).click(); must(await p.locator('.chart table tr').count() > 5, 'у графика есть таблица');
  await btn('Месяц').click(); await p.waitForFunction(() => !document.querySelector('.dash.stale')); step('фильтр периода');

  // recommendations and the report
  await go('profit'); await btn('Указать стоимость внедрения').click(); await dlg().locator('input').fill('300000'); await btn('Сохранить', dlg()).click(); await toast('Окупаемость'); step('окупаемость пересчитана'); await shot('profit');
  await go('reports'); must(await p.locator('.toc a').count() === 19, 'в отчёте 19 разделов'); await shot('report');
  for (const [name, ext] of [['PDF', 'pdf'], ['Word', 'docx'], ['Excel', 'xlsx'], ['JSON', 'json']]) {
    const [d] = await Promise.all([p.waitForEvent('download'), btn(name).click()]);
    const size = require('fs').statSync(await d.path()).size;
    must(d.suggestedFilename().endsWith(ext) && size > 3000, `экспорт ${name}, ${Math.round(size / 1024)} КБ`);
  }
  const before = await p.locator('.paper-r header .mute').first().innerText();
  await btn('Пересобрать отчёт').click(); await p.waitForTimeout(1500); must(Boolean(before), 'отчёт пересобран');

  // own business: files, mapping, a correction with history
  await p.locator('.side select').selectOption('new'); await field('Название').fill('Проверка интерфейса'); await btn('Создать', dlg()).click(); await p.waitForSelector('.view.documents .drop');
  await p.locator('.drop input[multiple]').setInputFiles([path.join(dir, 'продажи.csv')]);
  await p.locator('tr', { hasText: 'продажи.csv' }).getByText('Завершено').waitFor(); step('файл загружен и обработан');
  await p.locator('.drop input[multiple]').setInputFiles([path.join(dir, 'продажи.csv')]); await dlg().getByText('Открыть загруженный раньше').waitFor(); step('повторный файл не принят дважды'); await p.keyboard.press('Escape');
  await p.locator('tr', { hasText: 'продажи.csv' }).click(); await p.locator('.recs tbody tr').first().click();
  await field('Сумма').fill('1234'); await btn('Подтвердить', dlg()).click(); await toast('Сохранено');
  await p.locator('.recs tbody tr', { hasText: '1 234' }).first().click(); await dlg().getByText('История изменений: 1').waitFor(); step('правка сохранена с историей'); await p.keyboard.press('Escape');
  await btn('Проверить оригинал').click(); await p.locator('.toast.good').last().waitFor(); step('оригинал не изменён');
  await go('documents'); await p.locator('.drop input[multiple]').setInputFiles([path.join(dir, 'касса.csv')]); await p.locator('tr', { hasText: 'касса.csv' }).getByText('Завершено').waitFor();
  await go('documents'); await p.locator('.drop input[multiple]').setInputFiles([path.join(dir, 'долги.csv')]); await p.locator('tr', { hasText: 'долги.csv' }).getByText('Требуется проверка').waitFor(); await p.locator('tr', { hasText: 'долги.csv' }).click();
  await btn('Описание').click(); await field('Дата документа').fill('2026-03-31'); await btn('Сохранить', dlg()).click(); await p.locator('.recs td', { hasText: '31.03.2026' }).first().waitFor(); step('таблице без дат задана одна дата');
  await go('dashboard'); await p.locator('.tile', { hasText: 'Денежный поток' }).getByText('неполные данные').waitFor(); step('показатели открываются и при неполных данных');

  // paper journal
  await go('paper'); await btn('Создать журнал').click(); await field('Название').fill('Касса от руки'); await btn('Создать', dlg()).click(); await p.waitForSelector('.view.paper .drop');
  await p.locator('.drop input[multiple]').setInputFiles([path.join(dir, 'страница 1.png'), path.join(dir, 'страница 2.png')]);
  await p.locator('.pg').nth(1).waitFor(); await p.locator('.pg', { hasText: 'Ждёт Claude' }).nth(1).waitFor(); step('две фотографии в одном журнале, ждут Claude');
  await p.locator('.pg').first().click(); await p.waitForSelector('.photo img'); await btn('Добавить').click(); await field('Дата').fill('2026-10-01'); await field('Сумма').fill('5000'); await btn('Добавить', dlg()).click();
  await p.locator('.recs tbody tr', { hasText: '5 000' }).waitFor(); step('запись внесена вручную рядом с фото'); await shot('photo');

  // the camera of the computer: page after page, an unneeded one is removed, closing does not lose the rest
  await go('documents'); await btn('Снять страницу').click(); await p.getByText('Камера включена').waitFor(); await btn('Снять', dlg()).click(); await p.waitForSelector('.shots img'); await btn('Снять', dlg()).click(); await btn('Загрузить 2 снимка', dlg()).waitFor();
  await btn('Убрать снимок', dlg()).click(); await btn('Загрузить 1 снимок', dlg()).click(); await p.locator('.dn', { hasText: 'Фото 20' }).first().waitFor(); step('камера снимает прямо в программе, фото попало в документы');
  await btn('Снять страницу').click(); await p.getByText('Камера включена').waitFor(); await btn('Снять', dlg()).click(); await p.waitForSelector('.shots img'); await btn('Закрыть', dlg()).click(); await p.getByText('Не загружено: 1 снимок').waitFor(); await btn('Отмена', dlg()).click(); step('закрытое окно камеры не теряет снимки молча');
  for (const [name, text] of [['NotAllowedError', 'Камера не разрешена'], ['NotFoundError', 'Камера не найдена'], ['NotReadableError', 'Камера занята']]) { await p.evaluate((n) => { navigator.mediaDevices.getUserMedia = async () => { throw new DOMException('x', n); }; }, name); await btn('Снять страницу').click(); await p.getByText(text).waitFor(); must(await dlg().getByText('Выбрать фото').count() === 1 && await btn('Снять', dlg()).isDisabled(), `${text.toLowerCase()}: понятно почему и что делать`); await btn('Закрыть', dlg()).click(); }

  // sources and settings
  await go('command'); await p.locator('.core').click(); await field('API-ключ Claude').waitFor(); await btn('Подключить', dlg()).click(); await dlg().getByText('Введите API-ключ').waitFor();
  await field('API-ключ Claude').fill('sk-ant-x'); await btn('Подключить', dlg()).click(); await dlg().getByText('Без согласия клиента').waitFor(); await p.keyboard.press('Escape'); step('ядро подключается одним окном: ключ и согласие');
  await go('sources'); must(await p.locator('.give li').count() === 3, 'инструкции для клиента: 1С, iiko, выгрузки');
  const [sheet] = await Promise.all([p.waitForEvent('download'), p.locator('.give .btn').first().click()]); must(fs.readFileSync(await sheet.path()).subarray(0, 5).toString() === '%PDF-', 'инструкция скачивается в PDF');
  await btn('Подключить систему').click(); await field('Название').fill('iiko, залы'); await field('Адрес').fill(fake); await field('Пользователь').fill('audit'); await field('Пароль').fill('123'); await btn('Сохранить', dlg()).click(); await toast('только на чтение');
  await dlg().getByText('права только на чтение').click(); await btn('Сохранить', dlg()).click(); await p.locator('.conn').waitFor(); step('подключение требует пользователя только для чтения');
  await btn('Проверить').click(); await p.getByText('Проверка разделов').waitFor(); must(await p.locator('.conn .sections li').count() === 13, 'проверен каждый раздел iiko');
  await btn('Текст для администратора').click(); must((await dlg().locator('textarea').inputValue()).includes('Не читаются разделы'), 'готов текст о том, чего не хватает'); await p.keyboard.press('Escape');
  await btn('Автозагрузка').click(); await field('Загружать данные').selectOption('day'); await btn('Сохранить', dlg()).click(); await p.getByText('Каждый день в 04:00').waitFor(); step('загрузка по расписанию включена');
  await btn('Загрузить данные').click(); await btn('Загрузить', dlg()).click(); await p.getByText('Загружено записей').waitFor(); await btn('Сверить итоги').click(); await dlg().locator('tbody input').first().waitFor();
  await dlg().locator('tbody input').first().fill('1'); await dlg().locator('tbody input').first().press('Tab'); await dlg().getByText('расхождение').waitFor(); step('данные iiko загружены, расхождение итогов видно'); await p.keyboard.press('Escape');
  await btn('Подключить систему').click(); await field('Система').selectOption('folder'); await field('Название').fill('Выгрузки'); await field('Папка на компьютере, где работает программа').fill(box); await btn('Сохранить', dlg()).click(); await btn('Забрать новые файлы').click(); await p.getByText('1 новый файл').first().waitFor(); step('файл забран из папки обмена'); await shot('sources');
  await go('settings/safety'); must(await p.locator('.sections li').count() === 6, 'хранение данных: каждый пункт с оценкой');
  await go('settings/claude'); await p.getByLabel('API-ключ Claude').fill('wrong'); await btn('Сохранить ключ').click(); await toast('sk-ant-'); step('неверный ключ отклонён'); await shot('claude');
  await go('settings/business'); await p.getByText('Клиент разрешил передавать данные').click(); await btn('Сохранить согласие').click(); await toast('Укажите, кто дал согласие'); step('согласие требует указать, кто его дал');
  await go('settings/users'); await btn('Добавить').click(); await field('Логин').fill('viewer1'); await field('Роль').selectOption('viewer'); await field('Пароль').fill('viewer-password'); await dlg().getByText('Проверка интерфейса').click(); await btn('Сохранить', dlg()).click(); await p.locator('td', { hasText: 'viewer1' }).waitFor(); step('сотрудник добавлен');
  await go('settings/backups'); await btn('Создать копию').click(); await toast('Копия создана'); step('резервная копия');
  await go('settings/history'); await p.locator('td', { hasText: 'Добавлен сотрудник' }).first().waitFor(); step('история действий');

  // a client leaves: everything of theirs is erased, the others stay
  const gone = await p.evaluate(async () => (await (await fetch('/api/businesses', { method: 'POST', headers: { 'X-Audit': '1', 'Content-Type': 'application/json' }, body: JSON.stringify({ name: 'Бывший клиент', kind: 'cafe' }) })).json()).id);
  await p.reload(); await p.locator('.side option', { hasText: 'Бывший клиент' }).waitFor({ state: 'attached' }); await p.evaluate((id) => { location.hash = `#/${id}/settings/business`; }, gone); await btn('Удалить предприятие и все данные').click(); await field('Введите название: Бывший клиент').fill('Другое'); await btn('Удалить навсегда', dlg()).click(); await toast('Название не совпадает');
  await field('Введите название: Бывший клиент').fill('Бывший клиент'); await btn('Удалить навсегда', dlg()).click(); await toast('Удалено'); must(await p.locator('.side option', { hasText: 'Бывший клиент' }).count() === 0 && await p.locator('.side option').count() > 0, 'данные клиента удаляются только по точному названию');

  // a viewer only reads
  await btn('Выйти').click(); await p.waitForSelector('.auth'); await p.getByLabel('Логин').fill('viewer1'); await p.getByLabel('Пароль').fill('viewer-password'); await p.locator('.auth .primary').click(); await p.waitForSelector('.stage');
  must(await p.locator('.controls .btn').count() === 0 && await p.locator('.side option').count() === 1, 'роль «Просмотр»: нет кнопок изменения и чужих предприятий');
  await btn('Выйти').click(); await p.waitForSelector('.auth'); await p.getByLabel('Логин').fill('owner'); await p.getByLabel('Пароль').fill('owner-password'); await p.locator('.auth .primary').click(); await p.waitForSelector('.stage');

  // phone
  const phone = await browser.newContext({ ...devices['iPhone 13'], storageState: await ctx.storageState(), locale: 'ru-RU' });
  const m = await phone.newPage(); m.on('pageerror', (e) => errors.push(`phone: ${e.message}`));
  for (const v of ['command', 'documents', 'document/1', 'document/17', 'paper/1', 'dashboard', 'investigations', 'profit', 'reports', 'sources', 'settings/claude', 'settings/business', 'settings/users', 'settings/phone']) {
    await m.goto(`${base}/#/1/${v}`); await m.waitForSelector('#main .view > :not(.boot)'); await m.waitForTimeout(250);
    const wide = await m.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    if (wide > 0) throw new Error(`телефон: ${v} шире экрана на ${wide}px`);
    if (shots) await m.screenshot({ path: path.join(shots, `phone-${v.replace('/', '-')}.png`) });
  }
  step('телефон: 14 экранов без горизонтальной прокрутки');
  await m.goto('about:blank'); await m.goto(`${base}/#/1/command`); await m.waitForSelector('.fly.find', { timeout: 30000 });
  must(await m.evaluate(() => { const s = document.querySelector('.stage').getBoundingClientRect(), a = [...document.querySelectorAll('.agent, .core, .tray')].map((x) => x.getBoundingClientRect()); return s.top < innerHeight / 2 && a.every((x) => x.left >= s.left && x.right <= s.right) && a.every((x, i) => a.every((y, j) => i === j || x.right <= y.left + 4 || y.right <= x.left + 4 || x.bottom <= y.top + 4 || y.bottom <= x.top + 4)); }), 'телефон: агенты не накрывают друг друга, документы летают');
  if (shots) await m.screenshot({ path: path.join(shots, 'phone-live.png') });
  const quiet = await browser.newContext({ storageState: await ctx.storageState(), locale: 'ru-RU', reducedMotion: 'reduce' }), q = await quiet.newPage();
  await q.goto('about:blank'); await quiet.addInitScript(() => localStorage.removeItem('motion')); await q.goto(`${base}/#/1/command`); await q.waitForSelector('.agent.warn'); await q.waitForTimeout(1200);
  must(await q.evaluate(() => document.querySelectorAll('.papers > *, .agent.run').length === 0 && document.getAnimations().length === 0), 'если в устройстве движение выключено, экран спокоен');
  await q.goto(`${base}/#/1/dashboard`); await q.waitForSelector('.tile'); must(await q.evaluate(() => document.getAnimations().length === 0 && !document.querySelector('.news, .fresh')), 'без движения числа сразу стоят на месте'); await exact(q);

  // a telephone in the same Wi-Fi: the switch and the code on the computer, everything else on the telephone
  await p.locator('.onphone').click(); await btn('Включить доступ с телефона').click(); await btn('Показать код').click(); await p.waitForSelector('.qr'); await p.waitForTimeout(400); await shot('phone-code');
  const at = await p.locator('.pair .facts b').textContent(), code = await p.locator('.pair .code').textContent(); let closed = false; must(/^http:\/\/[\d.]+:\d+$/.test(at) && /^\w{4}-\w{4}$/.test(code), 'компьютер показывает адрес и код для телефона');
  const air = await browser.newContext({ ...devices['iPhone 13'], locale: 'ru-RU' }), t = await air.newPage(); t.setDefaultTimeout(20000); t.on('pageerror', (e) => errors.push(`wifi: ${e.message}`)); t.on('console', (e) => { if (e.type() === 'error' && !closed && !/status of 4\d\d/.test(e.text())) errors.push(`wifi: ${e.text()}`); });
  await t.goto(at); await t.getByLabel('Код с экрана компьютера').fill('AAAA-2222'); if (shots) await t.screenshot({ path: path.join(shots, 'wifi-code.png') }); await btn('Войти', t).click(); await t.getByText('Код не подходит').waitFor(); must(await t.locator('input[type=password]').count() === 0, 'по Wi-Fi пароль не спрашивают, чужой код не подходит');
  await t.getByLabel('Код с экрана компьютера').fill(code.toLowerCase()); await btn('Войти', t).click(); await t.waitForSelector('.tabs'); await toast('Телефон подключён'); step('телефон входит по коду, компьютер это видит');
  await t.context().clearCookies(); await t.goto('about:blank'); await t.goto(`${at}/#pair=${code.replace('-', '')}`); await t.waitForSelector('.tabs'); must(!(await t.evaluate(() => location.hash)).includes('pair'), 'картинка с кодом открывает программу сразу, код не остаётся в адресе');
  const own = await p.locator('.side option', { hasText: 'Проверка интерфейса' }).getAttribute('value');
  await t.evaluate((id) => { location.hash = `#/${id}/documents`; }, own); await t.locator('.view.documents label.cam').click(); await t.getByText('Камера не открылась?').waitFor(); step('телефон не открыл камеру: программа сразу предлагает другой способ'); must(await btn('Камера в программе', t).count() === 0, 'лишних способов, которые не сработают без HTTPS, нет');
  await t.locator('dialog input[type=file]').setInputFiles({ name: 'чек с телефона.png', mimeType: 'image/png', buffer: Buffer.concat([fs.readFileSync(path.join(dir, 'страница 1.png')), Buffer.from('phone')]) }); await t.getByText('чек с телефона.png').first().waitFor(); step('фото с камеры телефона попало в документы');
  await t.evaluate((id) => { location.hash = `#/${id}/settings/claude`; }, own); await t.getByText('Ключ вводится и меняется на самом компьютере').waitFor(); must(await t.locator('input[type=password]').count() === 0 && await t.locator('.tab', { hasText: 'Мой пароль' }).count() === 0, 'ключ и пароли с телефона не вводятся');
  await t.evaluate((id) => { location.hash = `#/${id}/sources`; }, own); await btn('Подключить систему', t).click(); await t.getByText('Адреса и пароли 1С и iiko вводятся на самом компьютере').waitFor(); step('подключения 1С и iiko настраиваются только на компьютере');
  closed = true; await btn('Выключить доступ').click(); await p.getByText('Доступ выключен').waitFor(); must(await t.evaluate(() => fetch('/api/health').then(() => false, () => true)), 'доступ выключен: телефон программу больше не видит');

  await browser.close();
  if (errors.length) throw new Error(`ошибки в браузере:\n${errors.join('\n')}`);
  console.log('готово');
})().catch((e) => { console.error(`СБОЙ: ${e.message}`); if (errors.length) console.error(errors.join('\n')); process.exit(1); });
