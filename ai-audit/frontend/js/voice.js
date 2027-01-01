// The voices of the agents. Every phrase is also on the screen, and nothing sounds until the person presses «Голос» or «Послушать».
// The installed program speaks with the voices of the device, and only with those that work without the internet: the others send the text to strange servers.
// The page on claude.ai speaks with the voice of Claude and never with another one: the person may have forbidden it there.
import { WEB, state, h, fill, icon, dialog, ask as confirm, toast, agent, plural } from './core.js';
import { connectClaude } from './connect.js';

const SPEAKER = { // the voice and the pace of Claude; the height and the pace on the device
  chief: ['rounded', 1, 0.8, 1], finance: ['buttery', 0.96, 0.95, 0.98], cash: ['glassy', 1.08, 1.2, 1.1], stock: ['rounded', 0.94, 0.7, 0.94], foodcost: ['airy', 1.02, 1.3, 1.02], purchase: ['buttery', 1.08, 1.05, 1.1], hr: ['airy', 0.96, 1.4, 0.96],
  sales: ['glassy', 1.12, 1.25, 1.16], fraud: ['rounded', 0.9, 0.6, 0.9], ocr: ['glassy', 1, 1.5, 1.06], accounting: ['buttery', 0.92, 0.85, 0.92], profit: ['airy', 1.1, 1.15, 1.12], qc: ['glassy', 0.93, 0.75, 1.02],
};
const HOW = [['Windows', 'Параметры → Время и язык → Речь → Добавить голоса → Русский'], ['Mac', 'Системные настройки → Универсальный доступ → Устный контент → Системный голос → Русский'], ['Android', 'Настройки → Специальные возможности → Синтез речи → Русский'], ['iPhone', 'Настройки → Универсальный доступ → Устный контент → Голоса → Русский']];
const sleep = (ms) => new Promise((r) => { setTimeout(r, ms); });
const fail = (code, more) => Object.assign(new Error(code), { code, ...more });

/** The same words for the ear: sums without gaps, signs as words. */
export const aloud = (text) => text.replace(/(?<!\d)\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?!\d)/g, (x) => x.replace(/\D/g, '')).replace(/(?<![\d,.])(\d{4,}),(\d{1,2})(?!\d)/g, (_, a, b) => Math.round(`${a}.${b}`)).replace(/([А-Яа-яё])-(\d)/g, '$1 $2').replace(/(\d+) дн\./g, (_, n) => plural(Number(n), 'день', 'дня', 'дней'))
  .replace(/₸/g, 'тенге').replace(/₽/g, 'рублей').replace(/\$/g, 'долларов').replace(/€/g, 'евро').replace(/Σ/g, 'сумма').replace(/№/g, 'номер ').replace(/Claude/g, 'Клод').replace(/1[СC]/g, 'один эс').replace(/iiko(chain)?/gi, (_, chain) => (chain ? 'айко чейн' : 'айко')).replace(/DEMO/g, 'демо')
  .replace(/[«»"„“*#_`[\]]/g, '').replace(/\s+[—–→-]\s+/g, ', ').replace(/\s+/g, ' ').trim();
/** Long utterances are cut off by some browsers, so a phrase is said by sentences. */
const sentences = (text) => (text.match(/[^.!?;]+(?:[.!?;]+(?=\s|$)|[.!?;]+|$)/g) || []).reduce((all, x) => { if (all.length && (all.at(-1).length + x.length < 90 || !/[.!?;]$/.test(all.at(-1)) || /^\S/.test(x))) all[all.length - 1] += x; else all.push(x); return all; }, []).map((x) => x.trim()).filter(Boolean);

function device() {
  const synth = globalThis.speechSynthesis;
  let mine = [], cut = 0, held; // some browsers lose an utterance nobody holds
  return {
    grace: 5000,
    /** Why it cannot speak; null when it can. The list of voices comes late. */
    async problem() {
      if (!synth || !globalThis.SpeechSynthesisUtterance) return 'browser';
      for (let i = 0; i < 20 && !synth.getVoices().length; i += 1) await sleep(100);
      mine = synth.getVoices().filter((v) => v.localService && /^ru/i.test(v.lang));
      return mine.length ? null : 'voice';
    },
    /** Safari lets a page speak only after something was said during a press. */
    wake() { try { synth?.speak(new SpeechSynthesisUtterance('')); } catch { /* it will say why later */ } },
    async say(id, text, begin, alive) {
      if (!mine.length && await this.problem()) throw fail('unavailable');
      const [, , pitch, rate] = SPEAKER[id] || SPEAKER.chief, voice = mine[Math.max(0, state.dict.agents.findIndex((a) => a.id === id)) % mine.length];
      await sleep(Math.max(0, 80 - (performance.now() - cut))); // words said right after a stop are lost
      begin();
      for (const part of sentences(aloud(text))) {
        if (!alive()) throw fail('stopped');
        await new Promise((ok, no) => {
          held = Object.assign(new SpeechSynthesisUtterance(part), { voice, lang: voice.lang, pitch, rate, onend: ok, onerror: (e) => no(fail({ 'not-allowed': 'no_gesture', canceled: 'stopped', interrupted: 'stopped' }[e.error] || 'upstream_error')) });
          synth.speak(held);
        });
      }
    },
    stop() { cut = performance.now(); synth?.cancel(); },
  };
}

function claude() {
  let t = null, lines = new Map(), count = 0, muted = false;
  const give = (id, text, begin, gap) => {
    const [voice, rate] = SPEAKER[id] || SPEAKER.chief, key = `${id} ${text}`, line = `${count += 1}`;
    if (lines.has(key)) return lines.get(key);
    const x = { line, begin, done: t.add([{ text: aloud(text).slice(0, 1990), voice, rate, language: 'ru', id: line, ...(gap && { gapBeforeMs: gap }) }]) };
    lines.set(key, x); x.done.catch(() => {});
    return x;
  };
  return {
    grace: 35000, // on a phone claude.ai may first wait for a press of its own sound button
    async problem() {
      if (t) return null;
      t = await WEB.tts();
      t?.onLine(({ id }) => [...lines.values()].find((x) => x.line === id)?.begin());
      t?.onSound?.(({ drawn, on: loud }) => { muted = drawn && !loud; }); // on a phone and in Safari the sound button belongs to claude.ai
      return t ? null : 'page';
    },
    wake() {},
    async say(id, text, begin, alive, next) {
      if (await this.problem()) throw fail('unavailable');
      if (!alive()) throw fail('stopped');
      if (muted) toast('Включите звук кнопкой, которую показал claude.ai');
      const x = give(id, text, begin);
      if (next) give(next.id, next.text, next.begin, 1300); // the next phrase is made ready, so many short phrases are one reading
      try { await x.done; } finally { lines.delete(`${id} ${text}`); }
    },
    stop() { lines = new Map(); t?.stop().catch(() => {}); },
  };
}

const engine = WEB ? claude() : device();
let on = false, allowed = true, forbidden = false, now = null, turn = 0, last = Promise.resolve(), rest = 0, told = false;
try { on = localStorage.getItem('voice') === 'on'; } catch { /* a page without storage: until it is closed */ }
const changed = () => document.dispatchEvent(new Event('voice'));
const hear = (x) => { now = x; changed(); };
function choose(yes) { on = yes; try { localStorage.setItem('voice', yes ? 'on' : 'off'); } catch { /* until the page is closed */ } changed(); }

function trouble(x) {
  if (x.code === 'not_granted') { forbidden = true; choose(false); }
  else if (x.code === 'stopped' && x.reason === 'viewer_stopped') choose(false); // the person has asked for silence with the button of claude.ai
  else if (x.code === 'rate_limited') { rest = Date.now() + (x.retryAfterMs || 60000); toast('Claude сейчас не может говорить: лимит речи. Текст остаётся на экране'); }
  else if (!['stopped', 'no_gesture', 'busy'].includes(x.code) && !told) { told = true; toast('Голос не отвечает. Текст остаётся на экране'); }
}
/** Resolves when the phrase was heard or cannot be: the show never waits for a voice that is silent. */
async function speak(id, text, next) {
  const my = turn, alive = () => my === turn, me = { id, text };
  if (!text || forbidden || !allowed || Date.now() < rest) return;
  let timer;
  try {
    const late = new Promise((_, no) => { timer = setTimeout(() => { engine.stop(); no(fail('late')); }, engine.grace + text.length * 160); });
    await Promise.race([engine.say(id, text, () => alive() && hear(me), alive, next && { ...next, begin: () => alive() && hear(next) }), late]);
  } catch (x) { if (alive()) trouble(x); } finally { clearTimeout(timer); if (alive() && now?.id === id && now.text === text) hear(null); }
}

export const voice = {
  get on() { return on && !forbidden; },
  /** Not offered at all: the person has forbidden it in claude.ai. */
  get forbidden() { return forbidden; },
  /** Who is heard now: { id, text } or null. */
  get now() { return now; },
  /** The words of the page go to Claude, so they need the same permission of the client as the documents. */
  may(yes) { allowed = !WEB || Boolean(yes); },
  /** The person switches the voices of the team. */
  async turn(yes) {
    if (!yes) { this.hush(); choose(false); return; }
    engine.wake();
    if (await blocked()) return;
    choose(true); this.answer('chief', 'Голос включён. Теперь каждый из нас расскажет, что нашёл.');
  },
  /** In the show: after what is being said. */
  tell(id, text, next) { const my = turn; last = last.then(() => (my === turn && on ? speak(id, text, next) : null)); return last; },
  /** The person wants to hear this one, at once. */
  answer(id, text) { this.hush(); last = speak(id, text); return last; },
  hush() { turn += 1; last = Promise.resolve(); engine.stop(); if (now) hear(null); },
};

/** Explains what is in the way and says whether something is. */
async function blocked() {
  const why = await engine.problem();
  if (why === 'page') dialog('Голос здесь не работает', h('p', null, 'claude.ai не даёт странице говорить в этом браузере или приложении. Попробуйте Chrome или Edge на компьютере. В программе, установленной на компьютер, агенты говорят голосом самого устройства. Всё, что они сказали бы здесь, есть на экране.'));
  else if (why) dialog('Нет русского голоса', [h('p', null, why === 'voice' ? 'На этом устройстве нет русского голоса, который работает без интернета. Голоса из интернета программа не использует: они отправляют текст на чужие серверы.' : 'Этот браузер не умеет говорить. Подойдут новые Chrome, Edge или Safari.'),
    why === 'voice' && h('p', null, 'Добавьте голос в настройках устройства и откройте браузер заново:'), why === 'voice' && h('ul', null, HOW.map(([k, v]) => h('li', null, h('b', null, `${k}: `), v)))]);
  else if (!allowed) { if (await confirm('Нужно согласие клиента', 'На этой странице агенты говорят голосом Claude: их фразы с итогами и суммами уходят в Anthropic, имена скрыты. Для этого нужно то же согласие клиента, что и для Claude.', 'Дать согласие')) await connectClaude(); }
  return Boolean(why) || !allowed;
}

/** «Послушать»: this agent answers aloud. The words appear next to the button. */
export function listen(id, text, signal) {
  const words = h('p', { class: 'said', hidden: true }), say = h('button', { type: 'button', class: 'btn small' });
  const mine = () => now?.id === id && now.text === text;
  const draw = () => { fill(say, icon(mine() ? 'stop' : 'sound'), h('span', null, mine() ? 'Остановить' : 'Послушать')); say.classList.toggle('on', mine()); say.hidden = forbidden; if (mine()) { words.hidden = false; words.textContent = text; } };
  say.addEventListener('click', async () => { if (mine()) { voice.hush(); return; } engine.wake(); if (!await blocked()) voice.answer(id, text); });
  document.addEventListener('voice', draw, { signal }); signal.addEventListener('abort', () => mine() && voice.hush()); draw();
  return h('div', { class: 'talk' }, say, words);
}
export const who = (id) => { const { title } = agent(id); return `Я ${title[0].toLowerCase()}${title.slice(1)}.`; };
