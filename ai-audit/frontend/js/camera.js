// Photos of paper: the camera of the telephone, a camera window inside the program, and another way when neither opens.
import { h, fill, WEB, icon, button, dialog, select, ask, plural } from './core.js';

const LIVE = Boolean(navigator.mediaDevices?.getUserMedia); // browsers give it over HTTPS and on this very computer
const PHONE = matchMedia('(pointer: coarse)').matches;
const ALLOW = WEB ? 'Приложение Claude на телефоне камеру страницам не даёт: откройте страницу в Safari или Chrome и на вопрос о камере нажмите «Разрешить».' : 'Проверьте, что браузеру разрешена камера: в настройках телефона или по значку слева от адреса.';
const WHY = {
  NotAllowedError: `Камера не разрешена. ${WEB ? `Если страница спросила разрешение и открылась заново, нажмите «Снять страницу» ещё раз. ${ALLOW}` : ALLOW}`,
  NotFoundError: 'Камера не найдена. Подключите её или снимите страницу телефоном и загрузите фото.',
  NotReadableError: 'Камера занята другой программой, например Zoom или Teams. Закройте её и попробуйте ещё раз.',
};
const pick = (text, props, onfiles, kind = '') => {
  const input = h('input', { type: 'file', accept: 'image/*', class: 'vh', ...props, onchange: () => { const files = [...input.files]; input.value = ''; if (files.length) onfiles(files); } });
  return [h('label', { class: `btn ${kind}` }, icon(props.capture ? 'camera' : 'docs'), text, input), input];
};

/** "Take a page": a telephone opens its own camera, it is sharper; a computer opens the window below. */
export function cameraButton(onfiles) {
  if (!PHONE) return LIVE ? button('Снять страницу', () => shoot(onfiles), { ico: 'camera', kind: 'cam' }) : null;
  let other = null;
  const [label, input] = pick('Снять страницу', { capture: 'environment' }, (files) => { other?.close(); onfiles(files); }, 'cam');
  input.addEventListener('click', () => { // an application that ignores the request says nothing, so the page looks whether the camera has covered it
    let left = false;
    const gone = () => { left = true; };
    addEventListener('blur', gone); document.addEventListener('visibilitychange', gone); input.addEventListener('change', gone, { once: true });
    setTimeout(() => { removeEventListener('blur', gone); document.removeEventListener('visibilitychange', gone); if (!left && label.isConnected) other = ways(onfiles); }, 1500);
  });
  return label;
}
function ways(onfiles) {
  const d = dialog('Камера не открылась?', [h('p', null, 'Попробуйте другой способ. Фото попадёт туда же.'), h('div', { class: 'row' }, pick('Снять или выбрать фото', { multiple: true }, (files) => { d.close(); onfiles(files); }, 'primary')[0], LIVE && button('Камера в программе', () => { d.close(); shoot(onfiles); }, { ico: 'camera' })), h('small', null, ALLOW)]);
  return d;
}
const stamp = (t = new Date()) => { const p = (n) => String(n).padStart(2, '0'); return `${t.getFullYear()}-${p(t.getMonth() + 1)}-${p(t.getDate())} ${p(t.getHours())}-${p(t.getMinutes())}-${p(t.getSeconds())}`; };

/** The camera inside the program: page after page, then everything is sent together. */
export function shoot(onfiles) {
  const video = h('video', { class: 'finder', playsInline: true, muted: true, autoplay: true, 'aria-label': 'Изображение с камеры' }), say = h('p', { class: 'mute', role: 'status' }, 'Включаю камеру…'), strip = h('div', { class: 'shots' }), extra = h('div', { class: 'row' }), shots = [], urls = [];
  let stream = null, closed = false, sent = false;
  const count = () => plural(shots.length, 'снимок', 'снимка', 'снимков');
  const stop = () => { stream?.getTracks().forEach((t) => t.stop()); stream = null; video.srcObject = null; };
  const draw = () => { fill(strip, shots.map((x) => h('figure', null, h('img', { src: x.url, alt: x.file.name }), button('', () => { shots.splice(shots.indexOf(x), 1); draw(); }, { ico: 'close', kind: 'small', title: 'Убрать снимок' })))); send.disabled = !shots.length; send.lastChild.textContent = shots.length ? `Загрузить ${count()}` : 'Загрузить'; };
  const snap = button('Снять', async () => {
    const c = h('canvas', { width: video.videoWidth, height: video.videoHeight });
    c.getContext('2d').drawImage(video, 0, 0);
    const b = await new Promise((ok) => { c.toBlob(ok, 'image/jpeg', 0.93); });
    if (!b) throw new Error('Снимок не получился. Попробуйте ещё раз');
    const url = URL.createObjectURL(b); urls.push(url);
    shots.push({ url, file: new File([b], `Фото ${stamp()}${shots.length ? ` (${shots.length + 1})` : ''}.jpg`, { type: 'image/jpeg' }) }); draw();
  }, { kind: 'primary', ico: 'camera', disabled: true });
  const send = button('Загрузить', async () => { sent = true; d.close(); await onfiles(shots.map((x) => x.file)); }, { ico: 'upload', disabled: true });
  const d = dialog('Снять страницу', [video, say, strip, extra], { wide: true, actions: [send, snap], onclose: async () => {
    closed = true; stop();
    if (!sent && shots.length && await ask('Загрузить снимки?', `Не загружено: ${count()}. Без загрузки они пропадут.`, 'Загрузить')) await onfiles(shots.map((x) => x.file));
    urls.forEach((u) => URL.revokeObjectURL(u));
  } });
  const open = async (deviceId) => {
    stop(); snap.disabled = true; video.hidden = false;
    try {
      const got = await navigator.mediaDevices.getUserMedia({ audio: false, video: { ...(deviceId ? { deviceId: { exact: deviceId } } : { facingMode: { ideal: 'environment' } }), width: { ideal: 3840 }, height: { ideal: 2160 } } });
      if (closed) { got.getTracks().forEach((t) => t.stop()); return; }
      stream = got; video.srcObject = got; await video.play();
      got.getVideoTracks()[0].addEventListener('ended', () => { if (stream === got) { snap.disabled = true; say.textContent = 'Камера отключилась. Закройте окно и откройте его снова.'; } });
      snap.disabled = false; say.textContent = 'Камера включена. Положите страницу ровно, при хорошем свете, и снимайте каждую отдельно.';
      const all = (await navigator.mediaDevices.enumerateDevices()).filter((x) => x.kind === 'videoinput'), now = got.getVideoTracks()[0].getSettings().deviceId;
      fill(extra, all.length > 1 && select(all.map((x, i) => [x.deviceId, x.label || `Камера ${i + 1}`]), now, { 'aria-label': 'Камера', onchange: (e) => open(e.target.value) }));
    } catch (e) {
      if (closed) return;
      video.hidden = true; say.textContent = WHY[e.name] || `Камера не включилась: ${e.message}`;
      fill(extra, pick('Выбрать фото', { multiple: true }, async (files) => { sent = true; d.close(); await onfiles([...shots.map((x) => x.file), ...files]); }, 'primary')[0], button('Попробовать ещё раз', () => open(), { ico: 'repeat' }));
    }
  };
  open();
}
