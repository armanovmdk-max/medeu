// The thirteen workers: one robot each, with the tool of its trade. The parts a, b and c move while the agent works (css/app.css).
import { s } from './core.js';

const box = (cls, x, y, width, height, rx = 2) => ['rect', { class: cls, x, y, width, height, rx }];
const way = (cls, d) => ['path', { class: cls, d }];
const dot = (cls, cx, cy, r) => ['circle', { class: cls, cx, cy, r }];
const lines = (x, w, ...ys) => way('ln', ys.map((y) => `M${x} ${y}h${w}`).join(''));
const person = (cls, x) => ['g', { class: cls }, dot('bl', x, 32, 3.4), way('bl', `M${x - 6} 45a6 7 0 0 1 12 0z`)];

const TOOL = {
  chief: [box('pp', 14, 27, 20, 19), box('or', 20, 25, 8, 4, 1.5), lines(25, 6, 34, 40), way('tk a', 'M17.5 34l1.6 1.6 3-3.4'), way('tk b', 'M17.5 40l1.6 1.6 3-3.4')],
  ocr: [box('pp', 14, 27, 20, 19), lines(17, 14, 32, 36, 40), box('scan a', 11, 28, 26, 2.6, 1.3)],
  cash: [box('yl', 11, 42, 12, 4), box('yl', 11, 37, 12, 4), box('yl', 26, 42, 12, 4), box('yl a', 26, 30, 12, 4)],
  stock: [way('ln', 'M7 45.5h34'), ['g', { class: 'a' }, box('or', 17, 30, 14, 14), box('tape', 22, 30, 4, 14, 0)]],
  foodcost: [way('ln', 'M24 29v16M17 45.5h14'), ['g', { class: 'a' }, way('ln', 'M11 31h26M11 31v5M37 31v5'), way('yl', 'M6 36h10a5 5 0 0 1-10 0z'), way('gr', 'M32 36h10a5 5 0 0 1-10 0z')]],
  purchase: [box('pp', 12, 27, 18, 19), lines(15, 12, 32, 36, 40), ['g', { class: 'a' }, box('or', 32, 26, 4, 7, 1.5), box('bl', 28, 33, 12, 4, 1.5)]],
  hr: [person('a', 16), person('b', 32)],
  sales: [box('bl a', 11, 35, 7, 11, 1.5), box('bl b', 20.5, 31, 7, 15, 1.5), box('gr c', 30, 27, 7, 19, 1.5)],
  accounting: [box('bl', 14, 27, 20, 19, 3), box('pp', 17, 30, 14, 4, 1), dot('key a', 19, 38, 1.6), dot('key b', 24, 38, 1.6), dot('key c', 29, 38, 1.6), dot('key c', 19, 42.5, 1.6), dot('key a', 24, 42.5, 1.6), dot('key b', 29, 42.5, 1.6)],
  finance: [way('ln', 'M11 27v19h27'), ['path', { class: 'gn a', d: 'M14 42l6-6 6 3 10-10', pathLength: 1 }]],
  fraud: [box('pp', 12, 27, 18, 19), lines(15, 12, 32, 36, 40), ['g', { class: 'a' }, dot('lens', 29, 36, 5.5), way('hand', 'M33 40l5 5')]],
  qc: [box('pp', 10, 28, 13, 17), box('pp', 25, 28, 13, 17), lines(12.5, 8, 33, 37), lines(27.5, 8, 33, 37), ['path', { class: 'gn a', d: 'M16 37l6 6 12-13', pathLength: 1 }]],
  profit: [box('yl', 9, 42, 10, 4), box('yl', 9, 37, 10, 4), box('yl', 29, 42, 10, 4), ['g', { class: 'a' }, way('gn', 'M24 45V30M18 35.5l6-6 6 6')]],
};
const part = ([tag, props, ...kids]) => s(tag, props, kids.map(part));

export const bot = (id) => s('svg', { viewBox: '0 0 48 48', class: `bot ${id}`, 'aria-hidden': 'true' },
  s('path', { class: 'ant', d: 'M24 8V3.5' }), s('circle', { class: 'lamp', cx: 24, cy: 3, r: 2 }),
  s('rect', { class: 'hd', x: 11, y: 6, width: 26, height: 18, rx: 7 }), s('rect', { class: 'vz', x: 14.5, y: 10, width: 19, height: 10, rx: 5 }),
  s('g', { class: 'eyes' }, s('circle', { cx: 20, cy: 15, r: 2.2 }), s('circle', { cx: 28, cy: 15, r: 2.2 })), s('g', { class: 'tool' }, (TOOL[id] || TOOL.chief).map(part)));
