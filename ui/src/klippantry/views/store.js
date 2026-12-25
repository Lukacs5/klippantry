import { h, go, put, t, ct, icon, button, api, S, setting, set, page, note, empty, num, ago, showError, update } from '../core.js';
import { infill } from '../infill.js';
import { needsOf, fits } from '../hardware.js';
import { hasUpdate, loadUpdates } from '../live.js';
import { flowsWith } from './flow.js';
import { runbook, updateLog, updateOf, updateRow, versions, waiting } from '../updates.js';
import { panelLink, panelOf } from '../panel.js';
import { PROBE_SETUP, alphaTag, setupLink } from '../probes.js';

export { installed, job } from './installed.js';
export { flows, default as flow } from './flow.js';

export const CATEGORY_ORDER = ['resonance', 'motors', 'thermal', 'probe-bed', 'calibration', 'filament', 'macros',
  'toolchanger', 'accessories', 'ui', 'remote', 'system', 'firmware'];
const CATEGORY_ICON = { resonance: 'vibration', motors: 'motors', thermal: 'thermal', 'probe-bed': 'probe', filament: 'spools' };
export const categoryIcon = (c) => CATEGORY_ICON[c] || c;
export const isAutomatic = (e) => e.install.method !== 'manual';
const name = (id) => S.catalog[id]?.name || id;
const parts = (id) => id.split('|').map((x) => x.trim());
const present = (id) => parts(id).some((x) => x in S.installed || (x === 'kalico' && S.kalico));

// What the list remembers while you look at one entry.
const filter = { text: '', category: '', show: 'all', sort: 'useful' };

export default function store(ctx) {
  const all = Object.values(S.catalog);
  const grid = h('div', { class: 'goods' });
  const shelf = h('div', { class: 'shelf' });
  const count = h('small', { role: 'status' });
  const more = h('div', { class: 'row' }); const FEW = 30; let everything = false;
  const news = h('div', {});
  const search = h('input', { type: 'search', placeholder: t('store.search'), 'aria-label': t('store.search'), value: filter.text,
    oninput: () => { filter.text = search.value; draw(); } });
  const picks = {};
  const pick = (key, values) => {
    const el = h('select', { 'aria-label': t(`store.${key}`), onchange: () => { filter[key] = el.value; draw(); } },
      values.map((v) => h('option', { value: v, selected: filter[key] === v }, t(`store.${key}.${v}`))));
    picks[key] = el;
    return el;
  };

  function matches(e) {
    if (filter.show === 'auto' && !isAutomatic(e)) return false;
    if (filter.show === 'tested' && !e.tested) return false;
    if (filter.show === 'nohardware' && e.hardware.length) return false;
    if (filter.show === 'favorites' && !setting('favorites').includes(e.id)) return false;
    if (filter.show === 'missing' && e.id in S.installed) return false;
    if (filter.show === 'panel' && !panelOf(e.id) && !PROBE_SETUP[e.id] && !e.page) return false;
    if (filter.show === 'fits' && !fits(e)) return false;
    const text = [e.name, e.id, ct(e, 'summary'), ct(e, 'why'), e.gcode_commands.join(' '), e.hardware.join(' ')].join(' ').toLowerCase();
    return filter.text.toLowerCase().split(/\s+/).every((w) => text.includes(w));
  }
  const rank = {
    // Maintained and installable first, popularity only after that.
    useful: (e) => (e.status === 'active' ? 0 : e.status === 'slow' ? -3 : -8) + (isAutomatic(e) ? 3 : 0) + (e.tested ? 2 : 0)
      + Math.log10((e.builtin ? 500 : e.stars || 0) + 1) - (e.risk === 'high' ? 1 : 0),
    stars: (e) => e.stars || 0, fresh: (e) => Date.parse(e.last_push || 0) || 0,
  };
  function draw() {
    const fresh = waiting();
    news.hidden = !fresh.length;
    update(news, fresh.length > 0 && note('', h('div', { class: 'row between' },
      h('span', {}, h('strong', {}, t('updates.count', { n: fresh.length })), ' ', fresh.slice(0, 5).map((e) => e.name).join(', ')),
      h('a', { class: 'btn small', href: '#/installed' }, t('store.show_updates')))));
    const found = all.filter(matches);
    shelf.classList.toggle('picked', !!filter.category);
    update(shelf, CATEGORY_ORDER.map((c) => [c, found.filter((e) => e.category === c).length]).filter(([, n]) => n).map(([c, n]) =>
      infill(h('button', { class: 'tin', type: 'button', 'aria-pressed': String(filter.category === c), onclick: () => { filter.category = filter.category === c ? '' : c; draw(); } },
        h('span', {}, t(`category.${c}`), h('b', {}, n))), c)));
    const list = found.filter((e) => !filter.category || e.category === filter.category);
    if (filter.sort === 'name') list.sort((a, b) => a.name.localeCompare(b.name));
    else list.sort((a, b) => rank[filter.sort](b) - rank[filter.sort](a));
    update(count, t('store.count', { n: list.length }), filter.category && [' · ', h('a', { href: '#/store', onclick: (e) => { e.preventDefault(); filter.category = ''; draw(); } }, t('store.all'))]);
    // Nobody reads two hundred of them; a search, a category or the button shows the rest.
    const cut = !everything && !filter.text && !filter.category && list.length > FEW + 10;
    update(more, cut && button(t('store.show_all', { n: list.length }), () => { everything = true; draw(); }));
    update(grid, list.length ? (cut ? list.slice(0, FEW) : list).map(packet) : empty('search', t('store.nothing'), t('store.nothing_hint'),
      button(t('store.reset'), () => { Object.assign(filter, { text: '', category: '', show: 'all' }); search.value = ''; picks.show.value = 'all'; draw(); })));
  }
  const bar = h('div', { class: 'searchbar' }, h('label', {}, icon('search'), search),
    pick('show', ['all', 'fits', 'auto', 'tested', 'panel', 'nohardware', 'missing', 'favorites']), pick('sort', ['useful', 'stars', 'fresh', 'name']));
  draw();
  for (const name of ['installed', 'updates', 'config']) ctx.on(name, draw);
  if (!S.updates) loadUpdates();
  return page(t('nav.store'), t('store.lead'), null, tabs(ctx, 'browse'), bar, news,
    shelf, count, grid, more);
}

// The two halves of the store: everything there is, and what this printer has.
export function tabs(ctx, active) {
  const row = h('nav', { class: 'chips store-tabs' });
  const news = () => Object.values(S.updates?.version_info || {}).filter(hasUpdate).length;     // Klipper and Moonraker too
  const draw = () => update(row, [['browse', '#/store', Object.keys(S.catalog).length], ['flows', '#/flows', (S.flows?.flows || []).length + setting('flows').length], ['installed', '#/installed', Object.keys(S.installed).filter((id) => S.catalog[id]).length]].map(([key, href, n]) =>
    h('a', { class: 'chip', href, 'aria-current': key === active ? 'page' : null }, t(`store.tab_${key}`), h('span', {}, n), key === 'installed' && news() > 0 && h('b', { class: 'tag live' }, t('updates.waiting', { n: news() })))));
  draw(); ctx.on('installed', draw); ctx.on('updates', draw);
  return row;
}

export const stateTag = (e) => (updateOf(e)?.waiting ? h('span', { class: 'tag live' }, icon('download', 13), t('store.update'), ' ', versions(updateOf(e).info))
  : e.id in S.installed ? h('span', { class: 'tag good' }, icon('check', 13), t('store.installed'))
  : e.status === 'abandoned' || e.archived ? h('span', { class: 'tag warn' }, icon('alert', 13), t('store.abandoned'))
    : !isAutomatic(e) ? h('span', { class: 'tag' }, icon('macros', 13), t('store.guide'))
      : e.tested ? h('span', { class: 'tag live' }, icon('flask', 13), t('store.tested')) : null);

// One line for all of an entry's hardware: there, not there, or for you to know.
function hardwareTag(e) {
  const needs = needsOf(e);
  if (!needs.length) return null;
  const title = e.hardware.join(', ');
  const list = (state) => needs.filter((n) => n.state === state);
  if (list('missing').length) return h('span', { class: 'tag warn', title }, t('store.hardware_missing', { names: list('missing').map((n) => t(`hw.${n.short}`)).join(', ') }));
  if (list('here').length === needs.length) return h('span', { class: 'tag good', title }, list('here').flatMap((n) => n.found).slice(0, 2).join(', '));
  return h('span', { class: 'tag', title }, t('store.hardware'));
}

const packet = (e) => h('a', { class: 'good-item', href: `#/addon/${e.id}` },
  infill(h('span'), e.category, e.id),
  h('div', {}, h('h3', {}, e.name), h('p', {}, ct(e, 'summary')),
    h('div', { class: 'row' }, stateTag(e), PROBE_SETUP[e.id] && h('span', { class: 'tag' }, t('probe.setup'), ' · ', t('probe.alpha')), panelOf(e.id) && h('span', { class: 'tag' }, t('panel.tag')), e.builtin && h('span', { class: 'tag' }, t(`store.builtin_${e.builtin}`)),
      hardwareTag(e),
      e.stars != null && h('span', { class: 'tag num', title: t('store.stars') }, `★ ${num(e.stars)}`))));

// ---- one add-on ------------------------------------------------------------------------
const nodeFor = (dep, kind) => {
  const ids = parts(dep.id); const known = ids.find((x) => S.catalog[x]);
  const here = present(dep.id);
  const bad = kind === 'conflict' && here;
  const body = [icon(bad ? 'alert' : here ? 'check' : kind === 'conflict' ? 'x' : 'plus', 15), ids.map(name).join(` ${t('ui.or')} `)];
  const cls = `node ${bad ? 'bad' : here ? 'good' : ''}`;
  return known ? h('a', { class: cls, href: `#/addon/${known}`, title: dep.reason }, body) : h('span', { class: cls, title: dep.reason }, body);
};

const hardwareNode = (n) => h('span', { class: `node hw ${{ here: 'good', missing: 'missing' }[n.state] || ''}` },
  icon({ here: 'check', missing: 'alert' }[n.state] || 'info', 15),
  h('span', {}, n.text, h('small', {}, n.state === 'here' ? t('hw.found', { names: n.found.slice(0, 4).join(', ') }) : t(`hw.state_${n.state}`))));

export function relations(e) {
  const users = (S.usedBy[e.id] || []).map((id) => ({ id, reason: '' }));
  const clash = conflictsOf(e);
  const shown = users.slice(0, 8);
  return h('div', { class: 'stack' }, h('div', { class: 'map' },
    h('div', { class: 'col' }, h('small', {}, t('rel.requires')), e.requires.map((d) => nodeFor(d)), needsOf(e).map(hardwareNode),
      !e.requires.length && !e.hardware.length && h('span', { class: 'dim' }, t('ui.nothing'))), h('i', { class: 'wire' }),
    h('div', { class: 'col' }, h('span', { class: 'node me' }, icon(categoryIcon(e.category), 16), e.name)), h('i', { class: 'wire' }),
    h('div', { class: 'col' }, h('small', {}, t('rel.used_by')), shown.length ? shown.map((d) => nodeFor(d)) : h('span', { class: 'dim' }, t('ui.nothing')),
      users.length > 8 && h('small', {}, t('rel.more', { n: users.length - 8 })))),
  e.recommends.length > 0 && h('div', { class: 'stack tight' }, h('small', {}, t('rel.recommends')), h('div', { class: 'row' }, e.recommends.map((d) => nodeFor(d)))),
  clash.length > 0 && h('div', { class: 'stack tight' }, h('small', {}, t('rel.conflicts')), clash.map((d) => h('div', { class: 'row' }, nodeFor(d, 'conflict'), h('small', { class: 'grow' }, d.reason)))),
  e.replaces.length > 0 && h('div', { class: 'stack tight' }, h('small', {}, t('rel.replaces')), h('div', { class: 'row' }, e.replaces.map((d) => nodeFor(d)))));
}

export function conflictsOf(e) {
  const found = new Map(e.conflicts.map((c) => [c.id, c]));
  for (const other of Object.values(S.catalog)) {
    const c = other.conflicts.find((x) => x.id === e.id);
    if (c && !found.has(other.id)) found.set(other.id, { id: other.id, reason: c.reason });
  }
  return [...found.values()];
}

export function addon(ctx, id) {
  const e = S.catalog[id];
  if (!e) return page(t('store.unknown'), null, button(t('ui.back'), () => history.back(), { icon: 'left' }));
  const here = () => e.id in S.installed;
  const favorite = () => setting('favorites').includes(id);
  const star = button('', () => {
    set({ favorites: favorite() ? setting('favorites').filter((x) => x !== id) : [...setting('favorites'), id] });
    star.classList.toggle('main', favorite());
  }, { icon: 'star', title: t('store.favorite'), kind: favorite() ? 'main' : '' });
  const link = (href, label, ic = 'link') => h('a', { class: 'btn', href, target: '_blank', rel: 'noopener noreferrer' }, icon(ic, 16), label);
  const safe = (url) => /^https:\/\//.test(url || '');
  const inFlows = flowsWith(id);
  const fit = h('section', { class: 'panel' });
  const drawFit = () => update(fit, h('h2', {}, t('rel.title')), relations(e),
    inFlows.length > 0 && h('div', { class: 'stack tight' }, h('small', {}, t('flow.in')), h('div', { class: 'row' }, inFlows.map((f) => h('a', { class: 'node', href: `#/flow/${f.id}` }, f.title)))));
  const versionBox = h('section', { class: 'panel', hidden: !here() });
  const log = updateLog(ctx);
  const drawUpdate = () => {
    const u = updateOf(e);
    update(versionBox, h('h2', {}, t('updates.title')), u ? updateRow(u.id, u.info) : h('p', { class: 'dim' }, t(e.builtin ? 'store.updates_with' : S.updates ? 'store.not_listed' : 'updates.unavailable')), log);
  };
  const box = h('section', { class: 'panel' });
  const drawBox = async () => { try { update(box, contentsView(e, await api(`contents?id=${encodeURIComponent(id)}`))); } catch (err) { showError(err); } };
  drawFit(); drawUpdate(); drawBox();
  if (here() && !S.updates) loadUpdates();
  ctx.on('config', drawFit); ctx.on('updates', drawUpdate); ctx.on('installed', () => { drawBox(); drawActions(); versionBox.hidden = !here(); drawUpdate(); if (here()) loadUpdates(); });
  const actions = h('div', { class: 'row' });
  const drawActions = () => update(actions, star, here() && e.page && h('a', { class: 'btn', href: `/embed/${slug(e.page.title)}` }, t('store.open_page')), safe(e.repo) && link(e.repo, t('store.project')),
    here() && panelOf(id) && h('a', { class: 'btn main', href: panelLink(id) }, icon('ui', 16), t('panel.open')),
    PROBE_SETUP[id] && [alphaTag(), h('a', { class: 'btn main', href: setupLink(PROBE_SETUP[id]) }, icon('calibrate', 16), t('probe.setup'))],
    here() ? h('a', { class: 'btn', href: '#/installed' }, icon('check', 16), t('store.installed'))
      : isAutomatic(e) ? h('a', { class: PROBE_SETUP[id] ? 'btn' : 'btn main', href: `#/plan/${id}` }, icon('download', 16), t('store.install'))
        : safe(e.install.guide) && h('a', { class: PROBE_SETUP[id] ? 'btn' : 'btn main', href: e.install.guide, target: '_blank', rel: 'noopener noreferrer' }, icon('macros', 16), t('store.open_guide')));
  drawActions();
  const view = page(e.name, ct(e, 'summary'), actions,
  h('div', { class: 'split' },
    h('div', { class: 'stack' },
      h('section', { class: 'panel' }, h('h2', {}, t('store.why')), h('p', {}, ct(e, 'why')),
        !isAutomatic(e) && note('', t('store.manual_hint'))),
      fit, versionBox, box,
      e.caveats && h('section', { class: 'panel' }, h('h2', {}, t('store.caveats')), h('p', {}, ct(e, 'caveats'))),
      e.runbook && h('section', { class: 'panel' }, h('h2', {}, t('updates.runbook')), ['before', 'after', 'trouble'].filter((k) => e.runbook[k]).map((k) => h('div', {}, h('h3', {}, t(`updates.${{ before: 'before', after: 'after_page', trouble: 'help' }[k]}`)), runbook(e.runbook[k])))),
      e.printer_cfg && h('section', { class: 'panel' }, h('h2', {}, t('store.config')), h('p', { class: 'dim' }, t('store.config_hint')), h('pre', { class: 'console' }, e.printer_cfg))),
    h('div', { class: 'stack' }, h('section', { class: 'panel' }, h('h2', {}, t('store.facts')), h('dl', { class: 'facts' },
      fact('store.category', t(`category.${e.category}`)),
      fact('store.status', t(`status.${e.archived ? 'abandoned' : e.status}`) + (e.last_push && !e.builtin ? `, ${ago(Date.parse(e.last_push) / 1000)}` : '')),
      e.stars != null && fact('store.stars', num(e.stars)),
      fact('store.risk', riskTag(e.risk)), fact('store.license', e.license || t('store.no_license')),
      fact('store.firmware', firmware(e)), fact('store.checked', e.tested ? t('store.tested_long', { date: e.tested }) : t('store.untested_long')))),
    e.touches.length > 0 && h('section', { class: 'panel' }, h('h2', {}, t('store.touches')), h('ul', { class: 'plain' }, e.touches.map((x) => {
      const key = `touch.${x}`; const text = t(key); return h('li', {}, text === key ? x : text);
    }))))));
  view.prepend(infill(h('div', { class: 'cover' }), e.category));
  return view;
}

// What the package puts on the printer, file by file; with a mark at what is there.
function contentsView(e, c) {
  const line = (here, text, more) => h('li', { class: here ? 'here' : here === false ? 'gone' : '' }, h('code', {}, text), more && h('small', {}, ` ${more}`));
  const part = (key, list) => list.length > 0 && [h('dt', {}, t(`contents.${key}`)), h('dd', {}, h('ul', { class: 'parts' }, list))];
  const updater = (e.update_manager || '').match(/\[update_manager\s+[^\]]+\]/)?.[0];
  const file = (x) => x.file.split('/').pop();
  return [h('h2', {}, t('contents.title')),
    h('dl', { class: 'facts' },
      part('folder', c.folder ? [line(c.here, c.folder, c.version || '')] : []),
      part('files', c.files.map((f) => line(f.here, f.path))),
      part('config', c.sections.map((s) => line(s.places.length > 0, `[${s.name}]`, s.places.map((x) => `${file(x)}:${x.line}`).join(', ')))),
      part('page', [e.page && line(null, e.page.title, t('contents.page_text')), panelOf(e.id) && line(null, 'Klippantry', t('panel.in', { places: (panelOf(e.id).places || ['store']).map((x) => t(`nav.${x}`)).join(', ') }))].filter(Boolean)),
      part('services', c.services.map((s) => line(s.state === 'active', s.name, s.state || ''))),
      part('updater', updater ? [line(!!updateOf(e), updater)] : []),
      part('commands', e.gcode_commands.map((x) => line(null, x)))),
    e.install.method === 'script' && h('small', {}, t('contents.script', { script: e.install.script }))];
}

// The address Mainsail gives an embedded page of its side menu.
const slug = (title) => title.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');
const fact = (key, value) => [h('dt', {}, t(key)), h('dd', {}, value)];
export const riskTag = (risk) => h('span', { class: `tag ${{ low: 'good', medium: 'warn', high: 'bad' }[risk] || ''}` }, icon(risk === 'low' ? 'check' : 'alert', 13), t(`risk.${risk || 'unknown'}`));
const firmware = (e) => ['klipper', 'kalico'].map((k) => `${k === 'klipper' ? 'Klipper' : 'Kalico'}: ${t(`support.${e.firmware_support?.[k] ?? 'null'}`)}`).join(', ');

// ---- the plan before an installation ------------------------------------------------------
export async function plan(ctx, idList) {
  const ids = idList.split(',');
  const root = h('div', { class: 'stack' });
  const texts = {}; const skip = new Set();
  const back = S.devicePlan?.id === idList && S.devicePlan.back;
  if (S.devicePlan?.id === idList && S.devicePlan.text) texts[idList] = S.devicePlan.text;
  if (S.devicePlan?.id === idList && S.devicePlan.skip) skip.add(idList);
  S.devicePlan = null;
  let accepted = false;

  async function load() {
    const p = await api('plan', { ids });
    const names = p.steps.map((s) => s.name);
    const blocked = p.blockers.length > 0 || p.choices.length > 0;
    const start = button(t('plan.start'), async () => {
      try {
        const job = await api('install', { ids, config: texts, skip_config: [...skip] });
        if (back) S.jobBack = { id: job.id, href: back };
        go(`#/job/${job.id}`);
      } catch (err) { showError(err); }
    }, { kind: 'main', icon: 'download' });
    const blanks = () => p.steps.filter((s) => (s.has_blanks || s.id in texts) && !s.already_configured.length && !skip.has(s.id) && /<[^>\n]+>|^\s*\w+:\s*$(?!\n\s+\S)/m.test(
      (texts[s.id] ?? s.printer_cfg).split('\n').filter((l) => !l.trimStart().startsWith('#')).join('\n')));
    const hint = h('span', { class: 'dim' });
    const check = () => {
      const open = blanks();
      start.disabled = blocked || !accepted || open.length > 0;
      hint.textContent = blocked ? t('plan.blocked') : open.length ? t('plan.fill', { name: open[0].name }) : !accepted ? t('plan.accept_first') : '';
    };
    put(root,
      p.choices.map((c) => note('warn', h('strong', {}, t('plan.choose', { name: name(c.needed_by) })), c.reason && h('p', {}, c.reason),
        h('div', { class: 'row' }, c.options.map((o) => button(name(o), () => { ids.unshift(o); load().catch(showError); }))))),
      p.blockers.map((b) => note('bad', h('strong', {}, t(`blocker.${b.code}`, { name: name(b.id), other: name(b.other), parent: name(b.needed_by) })),
        b.reason && h('p', {}, b.reason), h('p', {}, h('a', { href: `#/addon/${b.other || b.id}` }, t('plan.look_at', { name: name(b.other || b.id) }))))),
      p.warnings.map((w) => (w.code === 'recommends'
        ? note('', t('warning.recommends', { name: name(w.id) }), h('div', { class: 'row' }, w.items.map((d) => {
          const option = parts(d.id).find((x) => S.catalog[x]);
          return isAutomatic(S.catalog[option]) ? button(t('plan.add', { name: name(option) }), () => { ids.push(option); load().catch(showError); }, { kind: 'small', icon: 'plus', title: d.reason })
            : h('a', { href: `#/addon/${option}` }, name(option));
        })))
        : note('warn', t(`warning.${w.code}`, { name: name(w.id), other: name(w.other), command: w.command, items: (w.items || []).map(name).join(', ') })))),
      p.steps.length > 0 && h('section', { class: 'panel' }, h('h2', {}, t('plan.order', { n: p.steps.length })),
        h('ol', { class: 'steps' }, p.steps.map((s) => stepView(s, texts, skip, check)))),
      p.steps.length > 0 && h('section', { class: 'panel' }, h('h2', {}, t('plan.safety')), h('ul', { class: 'plain' },
        ['backup', 'idle', 'check', 'undo', 'limits'].map((k) => h('li', {}, t(`plan.safety_${k}`)))),
      h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: accepted, onchange: (e) => { accepted = e.target.checked; check(); } }), t('plan.accept', { names: names.join(', ') })),
      h('div', { class: 'row' }, start, button(t('ui.cancel'), () => history.back()), hint)));
    check();
  }
  await load();
  return page(t('plan.title', { name: ids.map(name).join(', ') }), t('plan.lead'), null, root);
}

function stepView(s, texts, skip, changed) {
  const actions = [
    s.method !== 'config-only' && s.method !== 'moonraker-only' && t('step.download', { repo: s.repo.replace('https://', ''), dir: s.clone_dir }),
    s.method === 'script' && h('span', {}, t('step.script'), ' ', h('code', {}, s.script), (s.interactive || s.needs_sudo) && h('br'), s.interactive && ` ${t('step.interactive')}`, s.needs_sudo && ` ${t('step.sudo')}`),
    s.method === 'link' && s.links.map((l) => h('span', {}, t('step.link'), ' ', h('code', {}, l.dst))),
    s.copies.map((c) => h('span', {}, t('step.copy'), ' ', h('code', {}, c.dst))),
    (s.update_manager && !s.updates_known) || s.moonraker_cfg ? t('step.moonraker') : null,
  ].flat().filter(Boolean);
  const taken = s.already_configured;
  const area = h('textarea', { rows: Math.min(16, s.printer_cfg.split('\n').length + 1), spellcheck: false, value: texts[s.id] ?? s.printer_cfg,
    hidden: skip.has(s.id), 'aria-label': t('plan.config'), oninput: () => { texts[s.id] = area.value; changed(); } });
  return h('li', {}, h('div', { class: 'stack tight' }, h('div', { class: 'row' }, h('h3', {}, s.name), riskTag(s.risk)),
    h('ul', { class: 'plain' }, actions.map((a) => h('li', {}, a))),
    s.hardware.length > 0 && h('p', {}, h('strong', {}, `${t('store.needs_hardware')}: `), s.hardware.join(', ')),
    s.caveats && h('details', {}, h('summary', {}, t('store.caveats')), h('p', {}, s.caveats)),
    s.printer_cfg && (taken.length ? note('', t('plan.config_taken', { sections: taken.map((x) => `[${x.section}]`).join(', ') }))
      : h('div', { class: 'stack tight' }, h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: !skip.has(s.id), onchange: (e) => {
        if (e.target.checked) skip.delete(s.id); else skip.add(s.id);
        area.hidden = !e.target.checked; changed();
      } }), h('span', {}, t('plan.config'), h('br'), h('small', {}, t(s.has_blanks ? 'plan.config_blanks' : 'plan.config_hint', { file: `klippantry/${s.id}.cfg` })))), area))));
}
