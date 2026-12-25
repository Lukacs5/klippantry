// On the History page: which material went through, and how far the axes ran.
import { h, t, locale, api, S, num, date, setting, set, showError, update } from '../core.js';
import { stackedBars } from '../charts.js';

// A color belongs to a material for good, however much of it was used.
const BASES = ['PLA', 'PETG', 'ABS', 'ASA', 'TPU'];
const baseOf = (name) => BASES.find((b) => name.startsWith(b)) || '';
const colorOf = (base) => (base ? `var(--m${BASES.indexOf(base) + 1})` : 'var(--ink-2)');
const PERIODS = ['all', 'year', 'month'];

const weight = (g) => (!g ? '0' : g >= 1000 ? `${num(g / 1000, 2)} kg` : `${num(g, g < 10 ? 1 : 0)} g`);
const length = (mm) => (!mm ? '0' : mm >= 1e6 ? `${num(mm / 1e6, 2)} km` : `${num(mm / 1000, mm < 1e4 ? 1 : 0)} m`);

export default async function usage(ctx) {
  const [left, middle, right] = [0, 1, 2].map(() => h('div', { class: 'stack' }));
  const root = h('div', { class: 'usage' }, left, middle, right);
  let data = null; let period = 'all';
  const today = new Date(); const pad = (n) => String(n).padStart(2, '0');
  const start = { all: '', year: `${today.getFullYear()}`, month: `${today.getFullYear()}-${pad(today.getMonth() + 1)}` };

  function materials() {
    const sum = {};
    for (const [month, rows] of Object.entries(data.months)) {
      if (!month.startsWith(start[period])) continue;
      for (const [name, r] of Object.entries(rows)) {
        const s = sum[name] ||= { mm: 0, g: 0, lost: 0, hours: 0, prints: 0, about: false };
        for (const k of ['mm', 'g', 'lost', 'hours', 'prints']) s[k] += r[k];
        s.about ||= r.about;
      }
    }
    return Object.entries(sum).sort((a, b) => b[1].g - a[1].g);
  }

  function materialTable() {
    const list = materials();
    if (!list.length) return h('p', { class: 'dim' }, t('usage.no_prints'));
    return h('div', { class: 'table-scroll' }, h('table', {},
      h('thead', {}, h('tr', {}, ['material', 'weight', 'length', 'hours', 'prints', 'lost'].map((k) => h('th', {}, t(`usage.${k}`))))),
      h('tbody', {}, list.map(([name, r]) => h('tr', {}, h('td', {}, h('i', { class: 'swatch', style: { background: colorOf(baseOf(name)) } }), h('strong', {}, name || t('usage.unknown'))),
        h('td', { title: r.about ? t('usage.about') : null }, (r.about ? '≈ ' : '') + weight(r.g)), h('td', {}, length(r.mm)), h('td', {}, `${num(r.hours, r.hours < 10 ? 1 : 0)} h`),
        h('td', {}, num(r.prints)), h('td', {}, r.lost ? weight(r.lost) : '–'))))));
  }

  function monthly() {
    const months = Array.from({ length: 12 }, (_, i) => { const d = new Date(today.getFullYear(), today.getMonth() - 11 + i, 1); return `${d.getFullYear()}-${pad(d.getMonth() + 1)}`; });
    const bars = months.map((m) => {
      const parts = {};
      for (const [name, r] of Object.entries(data.months[m] || {})) parts[baseOf(name)] = (parts[baseOf(name)] || 0) + r.g;
      return { label: new Date(`${m}-15`).toLocaleString(locale(), { month: 'short' }), title: m, parts };
    });
    const used = [...BASES, ''].filter((b) => bars.some((x) => x.parts[b]));
    if (!used.length) return null;
    const chart = stackedBars({ title: t('usage.by_month'), bars, format: weight,
      series: used.map((b) => ({ key: b, name: b || t('usage.other'), color: colorOf(b) })) });
    chart.dataset.same = JSON.stringify(bars);
    return chart;
  }

  function travel() {
    const { total, days, since, running, enabled } = data.travel; const sum = {};
    if (period === 'all') Object.assign(sum, total);
    else for (const [day, row] of Object.entries(days)) if (day.startsWith(start[period])) for (const [k, v] of Object.entries(row)) sum[k] = (sum[k] || 0) + v;
    const belts = S.config?.printer?.kinematics?.includes('corexy');
    const rows = ['x', 'y', 'z', ...(belts ? ['a', 'b'] : []), 'e'];
    const most = Math.max(1, ...rows.map((k) => sum[k] || 0));
    return [h('h3', {}, t('usage.travel')),
      h('div', { class: 'ways' }, rows.map((k) => [h('span', {}, t(`axis.${k}`)), h('div', { class: 'way' }, h('i', { style: { width: `${(sum[k] || 0) / most * 100}%` } })), h('b', { class: 'num' }, length(sum[k] || 0))])),
      h('small', {}, t('usage.path', { way: length(sum.path || 0) }), ' · ', t('usage.since', { date: date(since) })),
      enabled && !running && S.klippy === 'ready' && h('small', { class: 'tag warn' }, t('usage.not_counting')),
      h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: setting('travel') !== false, onchange: (e) => set({ travel: e.target.checked }) }), t('usage.count'))];
  }

  function draw() {
    if (!data) return;
    update(left, h('div', { class: 'chips' }, PERIODS.map((p) => h('button', { class: 'chip', type: 'button', 'aria-pressed': String(p === period), onclick: () => { period = p; draw(); } }, t(`usage.${p}`)))),
      data.months ? materialTable() : h('p', { class: 'dim' }, t('usage.no_history')));
    update(middle, data.months && monthly());
    update(right, travel());
  }
  async function load() {
    try { data = await api('usage'); draw(); } catch (err) { if (!data) throw err; showError(err); }
  }
  await load();
  const reload = () => { load(); };
  ctx.on('history_changed', reload); ctx.on('config', draw);
  const timer = setInterval(() => { if (!document.hidden) load(); }, 30000);
  ctx.onLeave(() => clearInterval(timer));
  return root;
}
