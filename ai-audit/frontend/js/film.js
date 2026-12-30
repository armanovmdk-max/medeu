// The whole team at work: a short film for the first screens. Its first picture stays when motion is off or the browser does not play it.
// This file needs nothing else: web/page.js shows the film while the program is still loading.
const TYPES = [['webm', 'video/webm'], ['mp4', 'video/mp4']];
export function film(moves) {
  const v = Object.assign(document.createElement('video'), { className: 'film', poster: new URL('../img/team.webp', import.meta.url).href, muted: true, loop: true, playsInline: true, width: 1280, height: 512, tabIndex: -1 });
  v.setAttribute('aria-hidden', 'true');
  if (!moves) return v;
  const left = TYPES.filter(([, t]) => v.canPlayType(t)).map(([x]) => new URL(`../img/team.${x}`, import.meta.url).href);
  let whole = false;
  const next = async () => {
    if (!left.length) { v.removeAttribute('src'); v.load(); return; } // the picture
    if (!whole) { whole = true; v.src = left[0]; } else { // a page may forbid films from files and allow the same bytes
      whole = false;
      const r = await fetch(left.shift()).catch(() => null);
      if (r?.ok) v.src = URL.createObjectURL(await r.blob()); else next();
    }
    v.play().catch(() => {}); // a phone that saves power shows the picture
  };
  v.addEventListener('error', () => v.isConnected && v.hasAttribute('src') && next());
  next();
  return v;
}
