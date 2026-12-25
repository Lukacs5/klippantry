// Every text key used in the code must exist in en.json, and none may be left over.
import { readFileSync, readdirSync } from 'node:fs';

const web = new URL('../ui/src/klippantry/', import.meta.url);
const top = new URL('../', import.meta.url);
const en = JSON.parse(readFileSync(new URL('ui/public/klippantry-i18n/en.json', top)));
const files = ['./', 'views/', 'panels/'].flatMap((d) => readdirSync(new URL(d, web)).filter((f) => f.endsWith('.js')).map((f) => d + f));
const used = new Set(); const patterns = [];
for (const file of files) {
  const code = readFileSync(new URL(file, web), 'utf8');
  // Any quoted "word.word" counts: keys also hide in ?: expressions.
  for (const [, key] of code.matchAll(/'([a-z]+\.[a-z0-9_.]+)'/g)) used.add(key);
  for (const [, key] of code.matchAll(/`([a-z]+\.[a-z0-9_.]*)\$\{[^`]*`/g)) patterns.push(key);
}
const boards = JSON.parse(readFileSync(new URL('catalog/data/boards.json', top)));
for (const board of boards) used.add(board.instructions);
const groups = new Set(Object.keys(en).map((k) => k.split('.')[0]));
const missing = [...used].filter((k) => groups.has(k.split('.')[0]) && !(k in en) && !/\.js$/.test(k));
const unused = Object.keys(en).filter((k) => !used.has(k) && !patterns.some((p) => k.startsWith(p)));
// Keys built from data.
const need = (prefix, names) => names.filter((n) => !(`${prefix}${n}` in en)).forEach((n) => missing.push(prefix + n));
const catalog = readdirSync(new URL('catalog/', top)).filter((f) => f.endsWith('.json')).flatMap((f) => JSON.parse(readFileSync(new URL(`catalog/${f}`, top))));
const uniq = (fn) => [...new Set(catalog.flatMap(fn))];
need('category.', uniq((e) => e.category)); need('risk.', uniq((e) => e.risk)); need('status.', uniq((e) => e.status)); need('touch.', uniq((e) => e.touches));
const python = readdirSync(new URL('klippantry/', top)).filter((f) => f.endsWith('.py')).map((f) => readFileSync(new URL(`klippantry/${f}`, top), 'utf8')).join('\n');
const devices = JSON.parse(readFileSync(new URL('catalog/data/devices.json', top)));
need('boards.next_', devices.flatMap((rule) => (rule.options || [rule]).filter((o) => o.addons.length).map((o) => o.id)));
need('error.', [...new Set([...python.matchAll(/UserError\(\s*"(\w+)"/g)].map((m) => m[1]))]);
if (missing.length) console.log('missing:', missing.join(' '));
if (unused.length) console.log('unused:', unused.join(' '));
process.exit(missing.length || unused.length ? 1 : 0);
