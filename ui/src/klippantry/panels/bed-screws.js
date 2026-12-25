// The bed from above, and how far to turn each screw. Klipper: [screws_tilt_adjust]
import { h, t, button, S, confirm, num, update } from '../core.js';

const NS = 'http://www.w3.org/2000/svg';
const s = (tag, props, ...kids) => { const el = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(props)) el.setAttribute(k, v); el.append(...kids); return el; };
const FINE = 3;         // minutes of a turn nobody can set better by hand

// "01:20" is one turn and 20 minutes, a third of a turn.
export const minutes = (adjust) => { const [turns, min] = String(adjust).split(':').map(Number); return turns * 60 + min; };
export function screwsOf(config) {
  const list = [];
  for (let i = 1; Array.isArray(config?.[`screw${i}`]); i += 1) list.push({ id: `screw${i}`, at: config[`screw${i}`], name: config[`screw${i}_name`] || String(i) });
  return list;
}

export default function view(ctx, { guard, send, idle }) {
  const picture = h('div', { class: 'grow', style: { flex: '1 1 min(100%, 360px)', 'max-width': '420px', margin: '0 auto' } }); const facts = h('div', { class: 'stack' });
  let way = ''; let before = null; let last = '';
  const results = () => S.status.screws_tilt_adjust?.results || {};
  const spread = (r) => { const z = Object.values(r).map((x) => x.z); return z.length > 1 ? Math.max(...z) - Math.min(...z) : null; };

  async function measure() {
    const homed = ['x', 'y', 'z'].every((a) => (S.status.toolhead?.homed_axes || '').includes(a));
    if (!await confirm(t(homed ? 'screws.question' : 'screws.question_home'), { yes: t('ui.run') }) || !idle()) return;
    before = spread(results());
    send(`${homed ? '' : 'G28\n'}SCREWS_TILT_CALCULATE${way ? ` DIRECTION=${way}` : ''}`);
  }
  function draw() {
    const screws = screwsOf(S.config?.screws_tilt_adjust); const found = results();
    const now = JSON.stringify([screws, found, !!S.config?.printer]);
    if (now === last) return;
    last = now;
    if (!screws.length) { picture.replaceChildren(h('p', { class: 'dim' }, Object.keys(S.config || {}).length ? t('panel.no_section', { name: 'screws_tilt_adjust' }) : t('advice.offline'))); return; }
    const c = S.config; const xs = screws.map((x) => x.at[0]); const ys = screws.map((x) => x.at[1]);
    const x0 = Math.min(0, ...xs); const y0 = Math.min(0, ...ys);
    const x1 = Math.max(c.stepper_x?.position_max ?? 0, ...xs); const y1 = Math.max(c.stepper_y?.position_max ?? 0, ...ys);
    const W = 520; const pad = 62; const k = (W - 2 * pad) / (x1 - x0); const H = (y1 - y0) * k + 2 * pad;
    const at = ([x, y]) => [pad + (x - x0) * k, H - pad - (y - y0) * k];
    const svg = s('svg', { viewBox: `0 0 ${W} ${H}`, width: '100%', role: 'img', 'aria-label': t('screws.bed'), style: 'display:block' },
      s('rect', { x: 24, y: 24, width: W - 48, height: H - 48, rx: 10, fill: 'var(--raised)', stroke: 'var(--line)' }));
    for (const w of screws) {
      const [x, y] = at(w.at); const r = found[w.id]; const min = r && minutes(r.adjust);
      const good = r && (r.is_base || min <= FINE); const color = !r ? 'var(--ink-2)' : good ? 'var(--good)' : 'var(--warn)';
      svg.append(s('circle', { cx: x, cy: y, r: 30, fill: 'var(--bg)', stroke: color, 'stroke-width': good || !r ? 3 : 1 }));
      if (r && !good) {        // the arc is as long as the turn, seen from above
        const part = Math.min(0.92, min / 60); const sign = r.sign === 'CW' ? 1 : -1; const end = -Math.PI / 2 + sign * part * 2 * Math.PI;
        const px = x + 30 * Math.cos(end); const py = y + 30 * Math.sin(end); const dir = end + sign * Math.PI / 2;
        svg.append(s('path', { d: `M${x} ${y - 30}A30 30 0 ${part > 0.5 ? 1 : 0} ${sign > 0 ? 1 : 0} ${px} ${py}`, fill: 'none', stroke: color, 'stroke-width': 6 }),
          s('path', { d: `M${px + 13 * Math.cos(dir)} ${py + 13 * Math.sin(dir)}L${px + 9 * Math.cos(end)} ${py + 9 * Math.sin(end)}L${px - 9 * Math.cos(end)} ${py - 9 * Math.sin(end)}Z`, fill: color }));
      }
      const text = (dy, size, value, fill = 'var(--ink)') => s('text', { x, y: y + dy, 'text-anchor': 'middle', 'font-size': size, 'font-weight': 600, fill }, value);
      svg.append(text(6, 18, !r ? '?' : r.is_base ? '0' : good ? '✓' : num(min / 60, 2)), text(51, 17, w.name, 'var(--ink-2)'));
    }
    picture.replaceChildren(svg);
    const off = spread(found);
    const todo = screws.filter((w) => found[w.id] && !found[w.id].is_base && minutes(found[w.id].adjust) > FINE);
    update(facts, off != null && h('div', { class: 'row between' }, h('div', {}, h('div', { class: 'big' }, num(off, 3), h('small', {}, ' mm')), h('small', {}, t('screws.spread'))),
      before != null && h('div', {}, h('div', { class: 'big' }, num(before, 3), h('small', {}, ' mm')), h('small', {}, t('screws.before')))),
    Object.keys(found).length > 0 && (todo.length ? h('div', { class: 'list' }, todo.map((w) => h('div', { class: 'row between' }, h('strong', {}, w.name),
      h('span', {}, t(found[w.id].sign === 'CW' ? 'screws.cw' : 'screws.ccw', { turns: num(minutes(found[w.id].adjust) / 60, 2) }))))) : h('p', {}, h('span', { class: 'tag good' }, t('screws.level')))));
  }
  const choice = h('label', { class: 'field' }, h('span', {}, t('screws.way')), h('select', { onchange: (e) => { way = e.target.value; } },
    [['', 'screws.any'], ['CW', 'screws.only_cw'], ['CCW', 'screws.only_ccw']].map(([v, k]) => h('option', { value: v }, t(k)))));
  draw(); ctx.on('status', draw); ctx.on('config', draw); ctx.on('refreshed', draw);
  return h('section', { class: 'panel' }, h('div', { class: 'row top' }, picture, h('div', { class: 'stack', style: { flex: '1 1 260px' } },
    choice, h('div', {}, guard(button(t('screws.measure'), measure, { icon: 'play', kind: 'main' }))), facts)));
}
