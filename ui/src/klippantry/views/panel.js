// The page of an add-on, drawn from catalog/panels/<add-on>.json.
import { h, t, pt, icon, button, api, url, S, page, note, num, ago, date, hasSection, showError, toast, update } from '../core.js';
import { lineChart } from '../charts.js';
import { commands, inputFor, fieldFor, refused, idle } from '../command.js';
import { panelOf, panelName } from '../panel.js';
import { keep } from './tune.js';

// Drawn by hand, for what blocks cannot show: panels/<view>.js, default (ctx, tools) => element.
const VIEWS = import.meta.glob('../panels/*.js');
const COLORS = ['var(--s1)', 'var(--s2)', 'var(--s3)', 'var(--m4)', 'var(--m5)'];

const pick = (object, field) => field.split('.').reduce((v, k) => v?.[k], S.status[object]);
const shown = (item, v) => (v == null ? '–' : typeof v === 'boolean' ? t(v ? 'ui.on' : 'ui.off') : typeof v === 'number' ? num(v * (item.scale ?? 1), item.digits ?? 0) : String(v));

export default async function panel(ctx, id) {
  const p = panelOf(id); const e = S.catalog[id];
  if (!p || !e) return page(t('store.unknown'), null, null);
  const links = [h('a', { class: 'btn', href: `#/addon/${id}` }, t('panel.addon')),
    p.source && h('a', { class: 'btn', href: p.source, target: '_blank', rel: 'noopener noreferrer' }, icon('link', 16), t('calibrate.source'))];
  const name = panelName(id);
  if (!(id in S.installed)) {
    return page(name, null, links, note('', t('panel.not_installed', { name: e.name }), h('div', { class: 'row' }, h('a', { class: 'btn small', href: `#/addon/${id}` }, t('plan.look_at', { name: e.name })))));
  }
  const say = (text) => text && pt(id, text);
  const shared = commands(ctx);
  let files = 0; let asks = false;

  // `one` is the rest of the section's name when a block stands for each [led_effect ...].
  const TYPES = {
    values(b, one) {
      const box = h('div', { class: 'row between' });
      const draw = () => update(box, b.items.map((x) => h('div', {}, h('div', { class: 'big' }, shown(x, pick(fill(x.object, one), x.field)), x.unit && h('small', {}, ` ${x.unit}`)), h('small', {}, say(x.label)))));
      draw(); ctx.on('status', draw); ctx.on('refreshed', draw);
      return box;
    },
    chart(b, one) {
      const box = h('div', {}); const span = (b.minutes || 10) * 60; const start = Date.now() / 1000;
      const lines = b.items.map((x, i) => ({ name: say(x.label), color: COLORS[i % COLORS.length], points: [] }));
      const step = () => {
        const s = Date.now() / 1000 - start;
        b.items.forEach((x, i) => { const v = pick(fill(x.object, one), x.field); if (typeof v === 'number') lines[i].points.push([s / 60, v * (x.scale ?? 1)]); while (lines[i].points[0]?.[0] < (s - span) / 60) lines[i].points.shift(); });
        if (lines.some((l) => l.points.length > 1)) box.replaceChildren(lineChart({ series: lines, xLabel: t('panel.minutes'), yLabel: b.unit || '', xUnit: 'min', yUnit: b.unit || '', height: 260 }));
        else update(box, h('p', { class: 'dim' }, t('panel.collecting')));
      };
      step(); const clock = setInterval(step, 2000); ctx.onLeave(() => clearInterval(clock));
      return box;
    },
    run(b, one) {
      asks = true;
      const warn = [b.moves && t('calibrate.moves'), b.heats && t('calibrate.heats')].filter(Boolean);
      return shared.command({ label: say(b.label), gcode: fill(b.gcode, one), always: b.always, params: (b.params || []).map((x) => ({ ...x, label: say(x.label), hint: say(x.hint) })),
        more: warn.length > 0 && h('div', { class: 'row' }, warn.map((x) => h('span', { class: 'tag' }, x))) });
    },
    // Many add-ons only answer in the console: their lines become a table.
    readout(b, one) {
      const table = h('div', { class: 'table-scroll' }); const code = fill(b.gcode, one); const match = new RegExp(b.match);
      let rows = []; let open = false;
      const draw = () => update(table, rows.length > 0 && h('table', {}, h('thead', {}, h('tr', {}, Object.values(b.columns).map((x) => h('th', {}, say(x))))),
        h('tbody', {}, rows.map((r) => h('tr', {}, Object.keys(b.columns).map((n) => h('td', {}, /^-?\d+\.\d+$/.test(r[n]) ? num(r[n], 1) : r[n] ?? '')))))));
      const ask = () => { rows = []; open = true; shared.send(code); };
      ctx.on('gcode', (line) => { if (!open) return; for (const l of line.replace(/^\/\/ /gm, '').split('\n')) { const m = match.exec(l); if (m) rows.push(m); } draw(); });
      ctx.on('gcode_done', (r) => { if (r.script === code) { open = false; if (!rows.length && !r.error) toast(t('panel.nothing')); } });
      asks = true;
      return h('div', { class: 'stack tight' }, h('div', {}, shared.guard(button(say(b.label), ask, { icon: 'refresh', kind: 'small' }))), table);
    },
    settings(b, one) {
      const section = fill(b.section, one); const box = h('div', { class: 'stack' });
      const plain = (o, v) => (o.switch ? (['true', '1', 'yes', 'on'].includes(String(v).toLowerCase()) ? '1' : '0') : String(v ?? ''));
      let last;
      function draw() {
        const now = S.config?.[section.toLowerCase()]; const state = JSON.stringify(now ?? !!S.sections.length);
        if (state === last) return;             // what is typed stays
        last = state;
        if (!now) { box.replaceChildren(none(section)); return; }
        const inputs = b.options.map((o) => inputFor(o.choices && now[o.name] == null ? { ...o, choices: ['', ...o.choices] } : o, o.switch ? plain(o, now[o.name]) : now[o.name]));
        const save = async () => {
          const changed = b.options.map((o, i) => [o, inputs[i]]).filter(([o, el]) => el.value.trim() !== plain(o, now[o.name]));
          if (!changed.length) { toast(t('tune.already')); return; }
          if (refused(changed.map(([, el]) => el))) return;
          const values = Object.fromEntries(changed.map(([o, el]) => [o.name, o.switch ? (el.value === '1' ? 'True' : 'False') : o.choices ? el.value : +el.value]));
          await keep(section, values, true);
        };
        box.replaceChildren(h('code', {}, `[${section}]`), h('div', { class: 'tiles', style: { '--tile': '170px' } }, b.options.map((o, i) => fieldFor({ ...o, label: say(o.label), hint: say(o.hint) }, inputs[i]))),
          h('div', {}, shared.guard(button(t('tune.save'), save, { kind: 'small', icon: 'check' }))));
      }
      draw(); ctx.on('config', draw);
      return box;
    },
    // Pictures the add-on has drawn, newest first, two of them side by side if wanted.
    files(b) {
      const at = `panels/${id}/${files++}`; const box = h('div', { class: 'stack' }); let items = []; let left = null; let right = ''; let look = null;
      const address = (n) => url(`${at}?name=${encodeURIComponent(n)}&t=${items.find((f) => f.name === n)?.time}`);
      const picture = (n) => h('figure', { class: 'shot' }, h('a', { href: address(n), target: '_blank', rel: 'noopener' }, h('img', { src: address(n), alt: n, loading: 'lazy' })), h('figcaption', {}, h('small', {}, n)));
      const choose = (value, onpick, label, none) => h('label', { class: 'field grow' }, h('span', {}, label), h('select', { onchange: (ev) => { onpick(ev.target.value); draw(); } }, none && h('option', { value: '' }, none),
        items.map((f) => h('option', { value: f.name, selected: f.name === value }, `${date(f.time)} · ${f.name}`))));
      function draw() {
        if (!items.length) { update(box, h('p', { class: 'dim' }, t('panel.no_files', { folder: b.folder }))); return; }
        const first = items.some((f) => f.name === left) ? left : items[0].name; if (!items.some((f) => f.name === right)) right = '';
        update(box, h('div', { class: 'row top' }, choose(first, (v) => { left = v; }, t('panel.picture')), items.length > 1 && choose(right, (v) => { right = v; }, t('vibration.compare'), t('ui.nothing'))),
          h('small', {}, t('panel.newest', { when: ago(items[0].time) })), h('div', { class: right ? 'pair' : '' }, picture(first), right && picture(right)));
      }
      async function load() {
        try { const r = await api(at); if (!ctx.alive()) return; if (items[0] && r.items[0]?.name !== items[0].name) left = null; items = r.items; draw(); } catch (err) { if (ctx.alive() && !items.length) showError(err); }
      }
      // Drawing starts when the measurement is over, and nothing says when it ends but the console.
      const later = () => { clearTimeout(look); look = setTimeout(load, 2500); };
      load(); ctx.on('gcode', later); ctx.on('gcode_done', later); ctx.on('refreshed', load); ctx.onLeave(() => clearTimeout(look));
      return box;
    },
    steps: (b, one) => h('ol', { class: 'steps' }, b.steps.map((s) => h('li', { class: 'live' }, h('div', { class: 'stack tight' }, h('h3', {}, say(s.title)), s.text && h('p', {}, say(s.text)), (s.blocks || []).map((x) => draw(x, one)))))),
  };
  const fill = (text, one) => (one == null ? text : text.replaceAll('{name}', one));

  const draw = (b, one) => h('div', { class: 'stack tight' }, b.text && h('p', {}, say(b.text)), TYPES[b.type](b, one));
  // Blocks of the same title share a panel; with `each`, one box for every such section.
  const groups = [];
  for (const b of p.blocks) {
    const last = groups[groups.length - 1];
    if (last && b.title && last.title === b.title) last.blocks.push(b); else groups.push({ title: b.title, each: b.each, wide: b.type === 'files' || b.type === 'chart', blocks: [b] });
  }
  const names = (each) => S.sections.filter((k) => k.startsWith(each)).map((k) => k.slice(each.length)).sort();
  const none = (name) => h('p', { class: 'dim' }, S.sections.length ? t('panel.no_section', { name }) : t('advice.offline'));
  // Sections come and go with Klipper's restarts.
  const every = (g) => {
    const box = h('div', { class: 'list' }); let last;
    const fresh = () => {
      const list = names(g.each); const now = JSON.stringify([list, !!S.sections.length]);
      if (now === last) return;
      last = now;
      box.replaceChildren(...(list.length ? list.map((n) => h('div', { class: 'stack tight' }, h('h3', {}, n), g.blocks.map((b) => draw(b, n)))) : [none(`${g.each}…`)]));
    };
    fresh(); ctx.on('config', fresh); ctx.on('refreshed', fresh);
    return box;
  };
  const card = (g) => h('section', { class: 'panel' }, g.title && h('h2', {}, say(g.title)), g.each ? every(g) : g.blocks.length > 1 ? h('div', { class: 'list' }, g.blocks.map((b) => draw(b))) : draw(g.blocks[0]));
  const own = p.view && await (await VIEWS[`../panels/${p.view}.js`]()).default(ctx, { ...shared, idle });
  const cards = groups.map((g) => [g.wide, card(g)]);
  const missing = () => (p.needs || []).filter((x) => !hasSection(x));
  const lacks = h('div', { class: 'stack' });
  const check = () => { const list = S.klippy === 'ready' ? missing() : []; lacks.hidden = !list.length; update(lacks, list.length > 0 && note('warn', t('calibrate.missing', { list: list.map((x) => `[${x}]`).join(', ') }))); };
  check(); ctx.on('config', check); ctx.on('klippy', check);
  const guides = S.guides.filter((g) => g.addon === id);
  const console_ = (asks || own) && h('section', { class: 'panel' }, h('h2', {}, t('calibrate.console')), shared.log);
  const more = guides.length > 0 && h('section', { class: 'panel' }, h('h2', {}, t('nav.calibrate')), h('div', { class: 'list' }, guides.map((g) => h('a', { class: 'row', href: `#/calibrate/${g.id}` }, icon('calibrate', 16), g.title))));
  return page(name, null, links, lacks, own,
    h('div', { class: 'split addon-panel' }, h('div', { class: 'stack' }, cards.filter(([wide]) => wide).map(([, el]) => el), cards.filter(([wide]) => !wide).map(([, el]) => el)), h('div', { class: 'stack' }, console_, more)));
}
