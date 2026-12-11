// Inlines core.js and app.js into one self-contained HTML file: dist/index.html
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
const dir = new URL('.', import.meta.url).pathname;
const read = (f) => readFileSync(dir + 'src/' + f, 'utf8').replace(/<\/script/gi, '<\\/script');
const html = readFileSync(dir + 'src/index.html', 'utf8')
  .replace('/*CORE*/', () => read('core.js'))
  .replace('/*APP*/', () => read('app.js'));
mkdirSync(dir + 'dist', { recursive: true });
writeFileSync(dir + 'dist/index.html', html);
console.log('dist/index.html', (html.length / 1024).toFixed(1) + ' KB');
