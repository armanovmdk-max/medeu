// The browser edition: the program itself runs in the page. claude.ai is replaced by a stand-in.
const { chromium, devices } = require('playwright');
const fs = require('fs'), path = require('path');
const [, , base, dir, out] = process.argv;
const errors = [];
const step = (t) => console.log(`ok  ${t}`);
const must = (c, t) => { if (!c) throw new Error(t); step(t); };

/** Answers by the schema at the end of the request and calls the program's tools on the way. */
function claudeAi() {
  const asks = window.asks = [], saved = window.saved = [];
  const make = (s, root, name) => {
    if (s.$ref) return make(root.$defs[s.$ref.split('/').pop()], root, name);
    if (s.anyOf) return s.anyOf.some((x) => x.type === 'null') ? null : make(s.anyOf[0], root, name);
    if (s.enum) return s.enum[0];
    if ('const' in s) return s.const;
    if (s.type === 'object') return Object.fromEntries(Object.entries(s.properties || {}).map(([k, v]) => [k, make(v, root, k)]));
    return { array: [], boolean: true, integer: s.minimum ?? 0, number: s.minimum ?? 0 }[s.type] ?? `ответ ${name}`;
  };
  const sample = async (prompt, o) => {
    if (window.refuse) throw { code: 'not_granted', message: 'no' };
    if (window.outOfLimit) throw { code: 'rate_limited', reason: 'usage_limit', message: 'limit' };
    const schema = JSON.parse(prompt.slice(prompt.lastIndexOf('\n{') + 1)), ask = { bytes: new Blob([prompt]).size, images: o.images?.length || 0, prompt, tools: [] };
    asks.push(ask);
    const use = async (name, input) => { try { ask.tools.push(await o.tools.find((t) => t.name === name).execute(input, {})); } catch (e) { ask.tools.push(`! ${e.message}`); } };
    if (o.tools?.length) { await use('aggregate', { kind: 'sale', by: 'month' }); await use('query_records', { kind: 'payroll', limit: 20 }); await use('calculate', { expression: '2+2*2' }); await use('calculate', { expression: '__import__("os")' }); await use('aggregate', { kind: 'нет такого' }); }
    return { text: `Ответ:\n\`\`\`json\n${JSON.stringify(make(schema, schema, ''))}\n\`\`\``, truncated: false };
  };
  sample.limits = async () => ({ images: { maxCount: 5 }, tools: { maxCount: 10 } });
  // the voice of Claude; the browser's own voice must stay silent
  const heard = window.heard = [], own = window.own = []; let count = 0, onLine;
  window.SpeechSynthesisUtterance = class {}; Object.defineProperty(window, 'speechSynthesis', { value: { getVoices: () => [{ name: 'x', lang: 'ru-RU', localService: true }], speak: (u) => own.push(u), cancel() {} } });
  const tts = { onLine: (f) => { onLine = f; }, stop: async () => {}, add: async ([x]) => { if (window.mute) throw { code: 'not_granted', message: 'no' }; const line = count; count += 1; heard.push(x); onLine?.({ line, id: x.id }); await new Promise((ok) => { setTimeout(ok, x.text.length); }); return { playedMs: 1 }; } };
  window.claude = { use: async (n) => ({ sample, tts, downloads: { save: async ({ filename, data }) => { saved.push({ filename, data }); return { status: 'saved' }; } } }[n] || null) };
}

(async () => {
  const browser = await chromium.launch();
  const ctx = await browser.newContext({ viewport: { width: 1360, height: 850 }, locale: 'ru-RU' });
  await ctx.addInitScript(claudeAi);
  const watch = (p) => { p.setDefaultTimeout(30000); p.on('pageerror', (e) => errors.push(`page: ${e.message}`)); p.on('console', (m) => { if (m.type() === 'error') errors.push(`console: ${m.text()}`); }); return p; };
  let p = watch(await ctx.newPage());
  const btn = (t) => p.getByRole('button', { name: t, exact: true }).first();
  const raw = (url, o) => p.evaluate(async ([u, x]) => { const r = await AUDIT_WEB.fetch(`/api${u}`, x || {}); return { status: r.status, text: await r.text() }; }, [url, o]);
  const api = async (url, method, body) => { const r = await raw(url, method && { method, body: JSON.stringify(body || {}), headers: { 'Content-Type': 'application/json' } }); if (r.status >= 400) throw new Error(`${url}: ${r.status} ${r.text}`); return JSON.parse(r.text); };
  const open = async () => { await p.goto('about:blank'); await p.goto(base); await p.waitForFunction(() => globalThis.AUDIT_WEB?.saved > 0); };
  const settled = async (b) => { for (let i = 0; i < 300; i += 1) { const d = await api(`/businesses/${b}/documents`); if (d.length && !d.some((x) => ['queued', 'processing'].includes(x.status))) return d; await p.waitForTimeout(200); } throw new Error('documents hang'); };
  const audited = async (id) => { for (let i = 0; i < 300; i += 1) { const a = await api(`/audits/${id}`); if (a.status !== 'running') return a; await p.waitForTimeout(200); } throw new Error('the audit hangs'); };
  const file = async (n) => { await p.waitForFunction((k) => saved.length > k, n); const s = await p.evaluate(async (k) => { const b = new Uint8Array(await saved[k].data.arrayBuffer()); let x = ''; for (let i = 0; i < b.length; i += 30000) x += String.fromCharCode(...b.subarray(i, i + 30000)); return [saved[k].filename, btoa(x)]; }, n); return [s[0], Buffer.from(s[1], 'base64')]; };

  await p.goto(base);
  await p.waitForFunction(() => { const v = document.querySelector('.film'); return v && !v.paused && v.currentTime > 0.05; }); step('the film plays while the program is loading');
  await btn('Открыть DEMO').click();
  await p.waitForFunction(() => location.hash.endsWith('/command'));
  const demo = (await api('/businesses'))[0].id;
  must((await settled(demo)).length === 19, 'DEMO: 19 documents without a server');
  await btn('Начать аудит').click(); await p.locator('dialog .btn.primary').click();
  await btn('Экспорт PDF').waitFor();
  const first = (await api(`/businesses/${demo}/audits`))[0].id, result = { files: {}, report: await api(`/audits/${first}/report/json`) };
  step('audit from the screen');
  await btn('Открыть отчёт').click();
  for (const [i, [label, ext]] of [['PDF', 'pdf'], ['Word', 'docx'], ['Excel', 'xlsx']].entries()) { await btn(label).click(); const [name, data] = await file(i); must(name.endsWith(`.${ext}`), `${label}: ${name}, ${data.length}`); fs.writeFileSync(path.join(out, `report.${ext}`), data); }

  // the agents speak with the voice of Claude
  await p.evaluate((b) => { location.hash = `#/${b}/command`; }, demo); await p.waitForSelector('.stage'); await btn('Движение').click();
  must(await p.evaluate(() => heard.length === 0), 'nobody speaks before a press');
  await btn('Голос').click(); await btn('Послушать ход').click(); await btn('К итогу').waitFor(); await btn('К итогу').waitFor({ state: 'hidden' });
  const heard = await p.evaluate(() => window.heard), titles = new Set(heard.map((x) => x.text));
  must(titles.size > 14 && heard.every((x) => ['buttery', 'airy', 'glassy', 'rounded'].includes(x.voice) && x.rate >= 0.7 && x.rate <= 1.5 && x.language === 'ru' && x.text.length <= 2000) && new Set(heard.map((x) => `${x.voice} ${x.rate}`)).size === 13, `13 voices of Claude, ${heard.length} phrases`);
  must(heard.filter((x) => x.gapBeforeMs).length > 10, 'the next phrase is ready in time');
  await btn('Голос').click(); await p.evaluate(() => { mute = true; }); await btn('Голос').click(); await btn('Голос').waitFor({ state: 'hidden' }); await btn('Движение').click();
  must(await p.evaluate(() => own.length === 0), 'the person has forbidden speech: the button is gone, no other voice instead');

  // Claude: one press on the core; nothing leaves the page before it
  await p.evaluate((b) => { location.hash = `#/${b}/command`; }, demo); await p.waitForSelector('.stage');
  must((await p.innerText('#claude')).includes('Подключить Claude') && (await p.innerText('.core')).includes('нажмите, чтобы подключить') && (await p.evaluate(() => asks.length)) === 0, 'nothing is sent to Claude without consent');
  const window1 = p.locator('dialog', { hasText: 'Подключить Claude' });
  await p.evaluate(() => { refuse = true; }); await p.locator('.core').click(); await btn('Подключить').click(); await window1.getByText('Вы не разрешили').waitFor();
  must(!(await api('/businesses'))[0].consent.data, 'claude.ai was refused: the reason is on the screen, no consent is written');
  await p.evaluate(() => { refuse = false; }); await btn('Подключить').click(); await p.locator('dialog', { hasText: 'Ядро работает' }).waitFor();
  await p.locator('.core', { hasText: 'готов к работе' }).waitFor();
  must((await p.innerText('#claude')).includes('Claude подключён') && await p.getByRole('button', { name: 'Подключить Claude' }).count() === 0, 'the core is on after one press');
  must((await api('/businesses'))[0].consent.person === 'DEMO, данные вымышлены' && await p.evaluate(() => asks.length === 1 && asks[0].bytes < 1500), 'the check sends no data of the business');
  const seen = await p.evaluate(() => asks.length);
  await btn('Начать аудит с Claude').click();
  await p.waitForFunction((n) => asks.length > n, seen); await p.locator('.core.busy').waitFor(); step('the audit with Claude starts from the same window');
  const second = (await api(`/businesses/${demo}/audits`))[0];
  await open();
  const ai = await audited(second.id), asks = await p.evaluate(() => asks);
  must(ai.status === 'done' && ai.tasks.every((t) => t.ai?.status === 'ok' || t.agent === 'ocr'), 'closed in the middle of an audit: it goes on by itself, every agent has asked Claude');
  must(Math.max(...asks.map((a) => a.bytes)) < 256 * 1024 && asks.some((a) => a.tools.length), 'requests fit');
  must(asks.filter((a) => a.tools.length).every(({ tools: [sum, pay, six, bad, wrong] }) => sum.includes('групп') && pay.includes('найдено') && /\b6\b/.test(six) && !/module|posix/.test(bad) && /^! kind: ./.test(wrong)), 'tools of the program answer Claude');
  const people = new Set();
  for (const d of await api(`/businesses/${demo}/documents`)) for (const r of (await api(`/documents/${d.id}/records?limit=500`)).rows) if (r.employee) people.add(r.employee);
  const names = [...people];
  must(names.length > 2 && !asks.some((a) => names.some((n) => a.prompt.includes(n) || a.tools.join().includes(n))), `names of ${names.length} people stay here`);
  await p.evaluate(() => { outOfLimit = true; });
  const third = await audited((await api(`/businesses/${demo}/audits`, 'POST', { use_ai: true })).id);
  must(third.status === 'done' && third.findings.length === ai.findings.length, 'limit of the account is over: the program finishes alone');

  // the person's own files
  await p.selectOption('.pick select', 'new'); await p.locator('dialog input').first().fill('Кафе'); await p.locator('dialog .btn.primary').click();
  await p.waitForFunction(() => location.hash.endsWith('/documents'));
  await p.locator('.view input[type=file][multiple]').setInputFiles(fs.readdirSync(dir).sort().map((f) => path.join(dir, f)));
  await p.locator('dialog', { hasText: 'Не загружены' }).waitFor();
  result.rejected = await p.locator('dialog li b').allInnerTexts(); await p.keyboard.press('Escape');
  const mine = (await api('/businesses')).find((b) => b.name === 'Кафе').id;
  for (const d of await settled(mine)) result.files[d.name] = { doc: await api(`/documents/${d.id}`), records: await api(`/documents/${d.id}/records?limit=500`) };
  step(`own files: ${Object.keys(result.files).length}`);
  await p.evaluate((b) => { location.hash = `#/${b}/command`; }, mine); await p.waitForSelector('.stage'); const spoke = await p.evaluate(() => window.heard.length);
  await btn('Голос').click(); await p.locator('dialog', { hasText: 'Нужно согласие клиента' }).waitFor(); await btn('Отмена').click();
  must(await p.evaluate((n) => heard.length === n && own.length === 0, spoke), 'real files: not a word to the voice of Claude without consent');
  await p.evaluate(() => { outOfLimit = false; }); await p.click('#claude a'); await btn('Подключить').click(); await p.locator('dialog .note', { hasText: 'Без согласия клиента' }).waitFor();
  await p.locator('dialog label', { hasText: 'передавать данные документов' }).click(); await btn('Подключить').click(); await p.locator('dialog .note', { hasText: 'Укажите, кто дал согласие' }).waitFor();
  must(!(await api('/businesses')).find((b) => b.id === mine).consent.data, 'real files: no consent, no connection');
  await p.getByLabel('Кто дал согласие').fill('Владелец'); await btn('Подключить').click(); await p.locator('dialog', { hasText: 'Ядро работает' }).waitFor(); await btn('Позже').click();
  const { data, images, person } = (await api('/businesses')).find((b) => b.id === mine).consent; must(data && !images && person === 'Владелец', 'real files: exactly what the client has permitted');
  must((await raw(`/businesses/${mine}/connections`, { method: 'POST', body: '{}' })).status === 409, 'no connection to 1C or iiko from a page');

  // a copy in one file and back, one tab at a time
  await p.evaluate((b) => { location.hash = `#/${b}/settings/copies`; }, mine);
  const had = await p.evaluate(() => saved.length); await btn('Сохранить копию в файл').click();
  const [, zip] = await file(had); fs.writeFileSync(path.join(out, 'copy.zip'), zip);
  await api(`/businesses/${demo}`, 'DELETE');
  const input = p.locator('input[accept=".zip"]');
  await input.setInputFiles(path.join(dir, 'долги.csv')); await p.locator('dialog .btn.danger').click(); await p.getByText('Это не копия AI Audit').first().waitFor();
  must((await api('/businesses')).length === 1, 'a wrong file changes nothing');
  await input.setInputFiles(path.join(out, 'copy.zip')); await p.locator('dialog .btn.danger').click(); await p.getByText('Данные восстановлены').waitFor();
  must((await api('/businesses')).length === 2 && (await api(`/audits/${second.id}`)).status === 'done', 'everything is back from the copy');
  const other = watch(await ctx.newPage()); await other.goto(base); await other.getByText('Программа уже открыта').waitFor(); step('the second tab waits'); await other.close();
  await p.close();

  const phone = await browser.newContext({ ...devices['iPhone 13'], defaultBrowserType: undefined }); await phone.addInitScript(claudeAi);
  p = watch(await phone.newPage()); await p.goto(base); await p.getByText('Открыть DEMO').click(); await p.waitForFunction(() => location.hash.endsWith('/command')); await settled(1);
  for (const v of ['command', 'documents', 'paper', 'dashboard', 'sources', 'settings', 'settings/copies']) { await p.evaluate((x) => { location.hash = `#/1/${x}`; }, v); await p.waitForSelector(`.view.${v.split('/')[0]} > :not(.boot)`); if (await p.evaluate(() => document.documentElement.scrollWidth > innerWidth)) throw new Error(`${v} is wider than a phone`); }
  step('phone');

  fs.writeFileSync(path.join(out, 'result.json'), JSON.stringify(result));
  must(errors.length === 0, `no errors on the pages ${errors.join('; ').slice(0, 2000)}`);
  await browser.close();
})().catch((e) => { console.log(`FAIL ${e.stack}\n${errors.join('\n')}`); process.exit(1); });
