// One window that makes the Claude core work: the key (only the installed program), the permission of the client, a real answer of Claude.
import { h, fill, api, post, state, WEB, button, dialog, field, check, icon, toast, dur, go, isAdmin } from './core.js';
import { reloadBusinesses, refreshClaude } from './app.js';

const WHAT = 'Claude объяснит отклонения, проверит версии по записям и прочитает фотографии. Суммы по-прежнему считает программа.';

export async function connectClaude() {
  if (!isAdmin()) { dialog('Подключить Claude', h('p', null, 'Claude подключает администратор: он вводит ключ и записывает согласие клиента.')); return; }
  if (state.lan && !(await api('/claude')).key.set) { dialog('Подключить Claude', h('p', null, 'Ключ Claude вводится на самом компьютере: по Wi-Fi он пошёл бы без шифрования. После этого Claude будет работать и на телефоне.')); return; }
  const id = state.biz.id, [c, docs] = await Promise.all([api('/claude'), api(`/businesses/${id}/documents`)]), agreed = state.businesses.find((b) => b.id === id).consent;
  // DEMO is invented, so nobody has to permit it; the person's own files in it are another matter
  const invented = state.biz.demo && docs.every((d) => d.name.startsWith('DEMO')), needKey = !WEB && !c.key.set, needConsent = !agreed.data;
  const key = h('input', { type: 'password', autocomplete: 'off', placeholder: 'sk-ant-…', spellcheck: false }), person = h('input', { maxLength: 200, placeholder: 'Например: владелец, договор № 12' });
  const data = check('Клиент разрешил передавать данные документов в Claude (Anthropic)'), img = check('И фотографии со сканами. Имена на фото скрыть нельзя');
  const say = h('p', { class: 'note', role: 'status', hidden: true });
  const tell = (text, bad) => { say.hidden = false; say.className = `note ${bad ? 'warn' : ''}`; fill(say, icon(bad ? 'warn' : 'clock'), h('span', null, text)); };

  const d = dialog('Подключить Claude', [h('p', null, WHAT),
    needKey && field('API-ключ Claude', key, 'Ключ создаётся на platform.claude.com и оплачивается отдельно от подписки. Он хранится на сервере в зашифрованном виде'),
    needConsent && (invented ? h('p', { class: 'mute' }, 'Это DEMO: все данные вымышлены, согласие клиента не требуется. Свои документы загружайте в своё предприятие.')
      : h('fieldset', null, h('legend', null, 'Согласие клиента'), data, img, field('Кто дал согласие', person), h('small', null, c.settings.anonymize ? 'Имена, телефоны, ИИН, счета и карты в таблицах и тексте заменяются метками' : 'Обезличивание выключено в настройках: имена и счета уйдут как есть'))),
    WEB && h('p', null, 'Следом claude.ai спросит на английском: «Give this artifact access?». Нажмите «Allow». Claude отвечает через ваш аккаунт, запросы идут в счёт лимитов тарифа.'), say], { actions: [button('Подключить', async () => {
    if (needKey && !key.value.trim()) { tell('Введите API-ключ', true); return; }
    if (needConsent && !invented && !data.input.checked) { tell('Без согласия клиента данные передавать нельзя: отметьте его', true); return; }
    if (needConsent && !invented && !person.value.trim()) { tell('Укажите, кто дал согласие', true); return; }
    if (needKey) await api('/claude/key', { method: 'PUT', body: { key: key.value.trim() } });
    tell(WEB ? 'Жду ответа Claude. Если claude.ai спрашивает разрешение, нажмите «Allow»' : 'Жду ответа Claude');
    const r = await post('/claude/test');
    if (!r.ok) { tell(r.error, true); refreshClaude(); return; }
    // the consent is written last, so a refused connection leaves no trace of it
    if (needConsent) { await api(`/businesses/${id}/consent`, { method: 'PUT', body: invented ? { data: true, images: true, person: 'DEMO, данные вымышлены' } : { data: true, images: img.input.checked, person: person.value } }); await reloadBusinesses(); }
    await refreshClaude(); d.close(); ready(id, docs.length, r.ms);
  }, { kind: 'primary', ico: 'plug' })] });
}
function ready(id, docs, ms) {
  if (!location.hash.includes('/command')) dispatchEvent(new HashChangeEvent('hashchange')); // the open section shows the new state
  if (!docs) { toast(`Claude подключён и ответил за ${dur(ms)}`, 'good'); return; }
  const d = dialog('Claude подключён', h('p', null, `Ядро работает: Claude ответил за ${dur(ms)}. Проверить документы вместе с ним?`), { actions: [button('Позже', () => d.close()), button('Начать аудит с Claude', async () => {
    await post(`/businesses/${id}/audits`, { use_ai: true }); d.close(); go('command');
  }, { kind: 'primary', ico: 'play' })] });
}
