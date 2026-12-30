// Charts: one axis, thin marks, crosshair with every series, table view, keyboard access.
import { h, s, fill, num, compact, money, table } from './core.js';

const tip = () => document.getElementById('tip');
export function showTip(x, y, title, rows) {
  const t = tip();
  fill(t, h('b', null, title), rows.map(([color, name, value]) => h('div', { class: 'tr' }, color && h('i', { style: { background: color } }), h('strong', null, value), h('span', null, name))));
  t.hidden = false;
  const w = t.offsetWidth, k = t.offsetHeight;
  t.style.left = `${Math.max(8, Math.min(innerWidth - w - 8, x + 14))}px`;
  t.style.top = `${Math.max(8, y + k + 20 > innerHeight ? y - k - 12 : y + 14)}px`;
}
export const hideTip = () => { tip().hidden = true; };

export function ticks(lo, hi, n = 4) {
  if (lo === hi) { hi = lo + 1; }
  const raw = (hi - lo) / n, p = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 2.5, 5, 10].find((m) => m * p >= raw) * p;
  const out = [];
  for (let v = Math.floor(lo / step) * step; v <= hi + step * 0.999; v += step) out.push(Math.round(v * 1e6) / 1e6);
  return out;
}

/** A frame that redraws on resize and switches between the chart and its table. */
function frame(title, sub, legend, draw, columns, rows, height, still) {
  const box = h('div', { class: 'plot', style: { height: `${height}px` } }), tbl = h('div', { hidden: true });
  const b = h('button', { type: 'button', class: 'btn ghost small', 'aria-pressed': 'false', onclick: () => {
    const on = tbl.hidden; tbl.hidden = !on; box.hidden = on; b.setAttribute('aria-pressed', String(on)); b.textContent = on ? 'График' : 'Таблица';
    if (on && !tbl.firstChild) tbl.append(table(columns, rows, { label: title }));
  } }, 'Таблица');
  let w = 0;
  const ro = new ResizeObserver(() => { const x = Math.round(box.clientWidth); if (x && x !== w) { box.classList.toggle('grows', !w && !still); w = x; fill(box, draw(x, height)); } }); // it draws itself once, not at every resize
  ro.observe(box);
  return h('figure', { class: 'chart' }, h('figcaption', null, h('div', null, h('h3', null, title), sub && h('p', null, sub)), b), legend.length > 1 && h('div', { class: 'legend' }, legend.map(([c, n, kind]) => h('span', null, h('i', { class: kind || 'line', style: { background: c } }), n))), box, tbl);
}

export function lineChart({ title, sub, points, series, height = 250, onpick, still }) {
  const live = series.filter((q) => points.some((p) => p[q.key] !== null && p[q.key] !== undefined));
  const draw = (W, H) => {
    const L = 62, R = 16, T = 10, B = 28;
    const vals = points.flatMap((p) => live.map((q) => p[q.key]).filter((v) => v !== null && v !== undefined));
    const ys = ticks(Math.min(0, ...vals), Math.max(1, ...vals));
    const lo = ys[0], hi = ys.at(-1), n = points.length;
    const X = (i) => (n === 1 ? (L + W - R) / 2 : L + (i * (W - L - R)) / (n - 1)), Y = (v) => T + ((hi - v) * (H - T - B)) / (hi - lo);
    const svg = s('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': title, tabindex: 0 });
    for (const v of ys) svg.append(s('line', { x1: L, x2: W - R, y1: Y(v), y2: Y(v), class: v === 0 ? 'axis' : 'grid' }), s('text', { x: L - 8, y: Y(v) + 4, class: 'tick', 'text-anchor': 'end' }, compact(v)));
    const every = Math.ceil(n / Math.max(2, Math.floor((W - L - R) / 74)));
    points.forEach((p, i) => { if (i % every === 0) svg.append(s('text', { x: X(i), y: H - 8, class: 'tick', 'text-anchor': i === 0 && n > 1 ? 'start' : 'middle' }, p.label)); });
    for (const q of live) {
      let d = '', pen = false;
      points.forEach((p, i) => { const v = p[q.key]; if (v === null || v === undefined) { pen = false; return; } d += `${pen ? 'L' : 'M'}${X(i).toFixed(1)} ${Y(v).toFixed(1)}`; pen = true; });  // a gap stays a gap
      svg.append(s('path', { d, class: 'ln', stroke: q.color, pathLength: 1 }));
      if (n < 3) points.forEach((p, i) => p[q.key] !== null && svg.append(s('circle', { cx: X(i), cy: Y(p[q.key]), r: 4, fill: q.color, class: 'ring' })));
    }
    const cross = s('line', { y1: T, y2: H - B, class: 'cross', visibility: 'hidden' }), dots = live.map((q) => s('circle', { r: 4.5, fill: q.color, class: 'ring', visibility: 'hidden' }));
    svg.append(cross, ...dots);
    let at = -1;
    const show = (i, x, y) => {
      at = i;
      cross.setAttribute('x1', X(i)); cross.setAttribute('x2', X(i)); cross.setAttribute('visibility', 'visible');
      live.forEach((q, k) => { const v = points[i][q.key], ok = v !== null && v !== undefined; dots[k].setAttribute('visibility', ok ? 'visible' : 'hidden'); if (ok) { dots[k].setAttribute('cx', X(i)); dots[k].setAttribute('cy', Y(v)); } });
      showTip(x, y, points[i].full || points[i].label, live.map((q) => [q.color, q.name, points[i][q.key] === null || points[i][q.key] === undefined ? 'нет данных' : money(points[i][q.key])]));
    };
    const off = () => { hideTip(); cross.setAttribute('visibility', 'hidden'); dots.forEach((d) => d.setAttribute('visibility', 'hidden')); };
    svg.addEventListener('pointermove', (e) => { const r = svg.getBoundingClientRect(); show(Math.max(0, Math.min(n - 1, Math.round(((e.clientX - r.left - L) / (W - L - R)) * (n - 1)))) || 0, e.clientX, e.clientY); });
    svg.addEventListener('pointerleave', off); svg.addEventListener('blur', off);
    svg.addEventListener('keydown', (e) => { const k = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (k) { e.preventDefault(); const i = Math.max(0, Math.min(n - 1, at + k)), r = svg.getBoundingClientRect(); show(i, r.left + X(i), r.top + 40); } else if (e.key === 'Enter' && at >= 0) onpick?.(points[at]); });
    if (onpick) { svg.classList.add('pick'); svg.addEventListener('click', () => at >= 0 && onpick(points[at])); }
    return svg;
  };
  return frame(title, sub, live.map((q) => [q.color, q.name]), draw, [['Период', (p) => p.full || p.label], ...live.map((q) => [q.name, (p) => num(p[q.key]), { num: 1 }])], points, height, still);
}

/** Steps from revenue to profit, top to bottom. rows: {name, value, total?, key?}; subtractions are negative. */
export function waterfall({ title, sub, rows, onpick, still }) {
  let run = 0;
  const steps = rows.map((r) => { const a = r.total ? 0 : run; run = r.total ? r.value : run + r.value; return { ...r, a, b: run }; });
  const draw = (W, H) => {
    const L = Math.min(150, W * 0.32), R = 84, T = 4, B = 24, slot = (H - T - B) / steps.length, bh = Math.min(22, slot * 0.62);
    const xs = ticks(Math.min(0, ...steps.map((x) => Math.min(x.a, x.b))), Math.max(1, ...steps.map((x) => Math.max(x.a, x.b))), W < 460 ? 2 : 4), lo = xs[0], hi = xs.at(-1), X = (v) => L + ((v - lo) * (W - L - R)) / (hi - lo);
    const svg = s('svg', { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: 'group', 'aria-label': title });
    for (const v of xs) svg.append(s('line', { x1: X(v), x2: X(v), y1: T, y2: H - B, class: v === 0 ? 'axis' : 'grid' }), s('text', { x: X(v), y: H - 6, class: 'tick', 'text-anchor': 'middle' }, compact(v)));
    steps.forEach((x, i) => {
      const cy = T + slot * (i + 0.5), l = Math.min(X(x.a), X(x.b)), w = Math.max(2, Math.abs(X(x.a) - X(x.b))), y = cy - bh / 2, z = cy + bh / 2, q = l + w, r = Math.min(4, w), color = x.total ? 'var(--c1)' : x.value < 0 ? 'var(--c2)' : 'var(--c3)';
      if (i < steps.length - 1) svg.append(s('line', { x1: X(x.b), x2: X(x.b), y1: z, y2: z + slot - bh, class: 'step' }));
      const d = x.b < x.a ? `M${q} ${y}V${z}H${l + r}Q${l} ${z} ${l} ${z - r}V${y + r}Q${l} ${y} ${l + r} ${y}Z` : `M${l} ${y}H${q - r}Q${q} ${y} ${q} ${y + r}V${z - r}Q${q} ${z} ${q - r} ${z}H${l}Z`;  // rounded only at the data end
      const g = s('g', { class: `bar ${x.b < x.a ? 'neg' : ''}`, style: { '--i': i }, tabindex: 0, role: onpick && x.key ? 'button' : 'img', 'aria-label': `${x.name}: ${money(x.value)}` }, s('rect', { x: 0, y: cy - slot / 2, width: W, height: slot, fill: 'transparent' }), s('text', { x: L - 10, y: cy + 4, class: x.total ? 'val' : 'tick', 'text-anchor': 'end' }, x.name), s('path', { d, fill: color, class: 'body' }), s('text', { x: q + 7, y: cy + 4, class: 'val' }, compact(x.value)));
      const say = (e) => { const b = g.getBoundingClientRect(); showTip(e.clientX || b.left + b.width / 2, e.clientY || b.top, x.name, [[color, x.total ? 'итог' : x.value < 0 ? 'вычитается' : 'добавляется', money(x.value)]]); };
      g.addEventListener('pointermove', say); g.addEventListener('focus', say); g.addEventListener('pointerleave', hideTip); g.addEventListener('blur', hideTip);
      if (onpick && x.key) { g.classList.add('pick'); g.addEventListener('click', () => onpick(x)); g.addEventListener('keydown', (e) => e.key === 'Enter' && onpick(x)); }
      svg.append(g);
    });
    return svg;
  };
  return frame(title, sub, [['var(--c1)', 'Итог', 'box'], ['var(--c2)', 'Уменьшает', 'box'], ...(steps.some((x) => !x.total && x.value > 0) ? [['var(--c3)', 'Увеличивает', 'box']] : [])], draw, [['Показатель', (r) => r.name], ['Сумма', (r) => num(r.value), { num: 1 }]], rows, Math.max(210, rows.length * 32 + 28));
}

/** Ranked horizontal bars. rows: {name, value, key} */
/** `was` keeps the widths between redraws: a bar moves from the old one to the new one. */
export function bars({ title, sub, rows, onpick, format = money, was = new Map() }) {
  const max = Math.max(1, ...rows.map((r) => Math.abs(r.value)));
  return h('figure', { class: 'chart' }, h('figcaption', null, h('div', null, h('h3', null, title), sub && h('p', null, sub))), rows.length ? h('ul', { class: 'hbars' }, rows.map((r, i) => {
    const pick = onpick && r.key, wide = Math.max(0.6, (Math.abs(r.value) / max) * 100), id = `${title}|${r.name}`, from = (was.get(id) || 0) / wide;
    was.set(id, wide);
    return h('li', { style: { '--i': i, '--from': from.toFixed(3) } }, h(pick ? 'button' : 'div', { class: 'hb', type: pick ? 'button' : null, title: r.hint || null, onclick: pick ? () => onpick(r) : null }, h('span', { class: 'n' }, r.name), h('span', { class: 'v' }, format(r.value)), h('span', { class: 't' }, h('i', { style: { width: `${wide}%` } }))));
  })) : h('p', { class: 'mute' }, 'Нет данных за выбранный период.'));
}
