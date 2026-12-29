// Klipper's calibrations in a sensible order, each with its commands as buttons.
import { h, go, t, icon, button, S, setting, set, page, note, ago, hasSection, toast, update } from '../core.js';
import { boardPanel } from './boards.js';
import { commands } from '../command.js';
import { trail } from './flow.js';
import { alphaTag, setupLink } from '../probes.js';
import { loadCells } from '../hardware.js';

const PROBES = ['probe', 'bltouch', 'smart_effector', 'beacon', 'cartographer', 'scanner', 'probe_eddy_current', 'load_cell_probe'];
const SENSORS = ['adxl345', 'lis2dw', 'lis3dh', 'mpu9250', 'icm20948', 'beacon', 'cartographer', 'scanner'];

// The guides name one typical section; printers have relatives of it.
function present(section) {
  if (section === 'probe') return PROBES.some(hasSection);
  if (section === 'adxl345') return SENSORS.some(hasSection);
  if (section.startsWith('tmc')) return Object.keys(S.config || {}).some((k) => /^tmc\d+ /.test(k));
  return section.toLowerCase() in (S.config || {}) || hasSection(section);
}
export const missing = (g) => g.needs_sections.filter((x) => !present(x));
export const wrongKind = (g) => g.id === 'belt-comparison' && !/corexy/.test(S.config?.printer?.kinematics || '');
const absent = (g) => g.addon && !(g.addon in S.installed);
const usable = (g) => !missing(g).length && !wrongKind(g) && !absent(g);
const LINKS = { 'input-shaper': 'vibration', 'belt-comparison': 'vibration', 'accel-noise': 'vibration', tmc: 'motors', 'thermal-drift': 'thermal' };

export default function calibrate(ctx, id) {
  const guide = S.guides.find((g) => g.id === id);
  if (!guide && /^probe(-|$)/.test(id || '')) return import('./probe.js').then((m) => m.default(ctx, id.slice(6)));
  if (id === 'load-cell') return import('./loadcell.js').then((m) => m.default(ctx));
  const guided = { pid: 'pid', 'extruder-rotation-distance': 'extruder', 'pressure-advance': 'pressure' }[id];
  if (guide && guided) return import('./tune.js').then((m) => m[guided](ctx, guide));
  return guide ? one(ctx, guide) : list(ctx);
}

function list(ctx) {
  const all = [...S.guides].sort((a, b) => a.order - b.order);
  const known = () => S.klippy !== 'disconnected' && Object.keys(S.config || {}).length > 0;
  const row = (g) => {
    const done = setting('calibrated')[g.id];
    return h('a', { class: 'drawer', href: `#/calibrate/${g.id}` }, h('div', { class: 'plate' }, icon(done ? 'check' : 'calibrate', 20), h('h3', {}, g.title)), h('p', {}, g.goal),
      h('div', { class: 'row' }, done && h('span', { class: 'tag good' }, icon('check', 13), ago(done)), g.moves_printer && h('span', { class: 'tag' }, t('calibrate.moves')), g.heats && h('span', { class: 'tag' }, icon('thermal', 13), t('calibrate.heats')),
        known() && !usable(g) && h('span', { class: 'tag' }, t('calibrate.not_here'))));
  };
  const scanner = () => h('a', { class: 'drawer', href: setupLink() }, h('div', { class: 'plate' }, icon('calibrate', 20), h('h3', {}, t('probe.title'))), h('p', {}, t('probe.goal')), h('div', { class: 'row' }, alphaTag()));
  const cell = () => loadCells().length > 0 && h('a', { class: 'drawer', href: '#/calibrate/load-cell' }, h('div', { class: 'plate' }, icon(setting('calibrated')['load-cell'] ? 'check' : 'calibrate', 20), h('h3', {}, t('loadcell.title'))), h('p', {}, t('loadcell.goal')),
    setting('calibrated')['load-cell'] && h('div', { class: 'row' }, h('span', { class: 'tag good' }, icon('check', 13), ago(setting('calibrated')['load-cell']))));
  const tiles = h('div', { class: 'stack' });
  const draw = () => {
    const no = known() ? all.filter((g) => !usable(g)) : [];
    update(tiles, h('div', { class: 'tiles' }, scanner(), cell(), all.filter((g) => !no.includes(g)).map(row)),
      no.length > 0 && h('details', {}, h('summary', {}, t('calibrate.others', { n: no.length })), h('div', { class: 'tiles' }, no.map(row))));
  };
  draw(); ctx.on('config', draw);
  return page(t('nav.calibrate'), t('calibrate.lead'), h('a', { class: 'btn', href: '#/flows' }, t('store.tab_flows')), boardPanel(ctx), tiles);
}

function one(ctx, g) {
  const { command, log } = commands(ctx);
  const lacks = missing(g);
  const done = button(t('calibrate.done'), () => { set({ calibrated: { ...setting('calibrated'), [g.id]: Date.now() / 1000 } }); toast(t('care.noted'), 'good'); go(S.flow && trail(g.id) ? `#/flow/${S.flow}` : '#/calibrate'); }, { icon: 'check' });
  const rows = g.commands.map(command);
  return page(g.title, g.goal, h('a', { class: 'btn', href: '#/calibrate' }, icon('left', 16), t('calibrate.all')),
    trail(g.id),
    absent(g) && note('', t('calibrate.addon', { name: S.catalog[g.addon].name }), ' ', h('a', { href: `#/addon/${g.addon}` }, t('plan.look_at', { name: S.catalog[g.addon].name }))),
    lacks.length > 0 && S.klippy === 'ready' && note('warn', t('calibrate.missing', { list: lacks.map((x) => `[${x}]`).join(', ') })),
    wrongKind(g) && S.klippy === 'ready' && note('warn', t('calibrate.corexy')),
    g.warnings && note('warn', g.warnings),
    LINKS[g.id] && note('', t('calibrate.better_page'), ' ', h('a', { href: `#/${LINKS[g.id]}` }, t(`nav.${LINKS[g.id]}`))),
    h('div', { class: 'split' }, h('div', { class: 'stack' },
      g.manual_steps.length > 0 && h('section', { class: 'panel' }, h('h2', {}, t('calibrate.steps')), h('ol', { class: 'steps' }, g.manual_steps.map((x) => h('li', {}, h('p', {}, x))))),
      rows.length > 0 && h('section', { class: 'panel' }, h('h2', {}, t('calibrate.commands')), h('p', { class: 'dim' }, t('calibrate.commands_text')), h('div', { class: 'list' }, rows))),
    h('div', { class: 'stack' }, h('section', { class: 'panel' }, h('h2', {}, t('calibrate.result')), h('p', {}, g.read_result), h('div', {}, done)),
      h('section', { class: 'panel' }, h('h2', {}, t('calibrate.console')), log),
      /^https:\/\//.test(g.source || '') && h('a', { href: g.source, target: '_blank', rel: 'noopener noreferrer', class: 'btn' }, icon('link', 16), t('calibrate.source')))));
}
