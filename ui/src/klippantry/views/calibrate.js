// Klipper's calibrations in a sensible order, each with its commands as buttons.
import { h, put, go, t, icon, button, S, setting, set, page, note, ago, confirm, gcode, isBusy, hasSection, showError, toast, num } from '../core.js';
import { boardPanel } from './boards.js';
import { drivers } from './motors.js';
import { trail } from './flow.js';
import { alphaTag, setupLink } from '../probes.js';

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
  const tiles = h('div', { class: 'stack' });
  const draw = () => {
    const no = known() ? all.filter((g) => !usable(g)) : [];
    put(tiles, h('div', { class: 'tiles' }, scanner(), all.filter((g) => !no.includes(g)).map(row)),
      no.length > 0 && h('details', {}, h('summary', {}, t('calibrate.others', { n: no.length })), h('div', { class: 'tiles' }, no.map(row))));
  };
  draw(); ctx.on('config', draw);
  return page(t('nav.calibrate'), t('calibrate.lead'), h('a', { class: 'btn', href: '#/flows' }, t('store.tab_flows')), boardPanel(ctx), tiles);
}

function one(ctx, g) {
  const log = h('div', { class: 'console', role: 'log' });
  const buttons = [];
  const busy = () => { for (const b of buttons) b.disabled = S.klippy !== 'ready' || isBusy() || !!S.measuring; };
  ctx.on('gcode', (line) => { if (/^(B|T\d*):/.test(line)) return; log.append(h('div', { class: line.startsWith('!!') ? 'err' : '' }, line.replace(/^\/\/ /gm, ''))); log.scrollTop = log.scrollHeight; });
  ctx.on('klippy', busy); ctx.on('status', busy);

  function command(c) {
    const inputs = Object.fromEntries(c.params.map((p) => {
      const choices = p.name === 'stepper' ? drivers().map((x) => x.split(' ').slice(1).join(' ')) : p.name === 'axis' ? ['X', 'Y'] : null;
      return [p.name, choices?.length ? h('select', {}, choices.map((v) => h('option', { value: v, selected: v === p.default }, v)))
        : h('input', { type: typeof p.default === 'number' ? 'number' : 'text', value: String(p.default ?? ''), min: p.min, max: p.max, step: 'any' })];
    }));
    const text = () => c.gcode.replace(/\{(\w+)\}/g, (m, n) => inputs[n]?.value.trim() ?? m);
    const shown = h('code', {}, text());
    for (const el of Object.values(inputs)) el.addEventListener('input', () => { shown.textContent = text(); });
    const run = button(t('ui.run'), async () => {
      const wrong = Object.values(inputs).find((el) => !el.value.trim() || (el.validity && !el.validity.valid) || /[\n;]/.test(el.value));
      if (wrong) { wrong.focus(); toast(wrong.validationMessage || t('calibrate.fill'), 'bad'); return; }
      const line = text(); const save = /^(SAVE_CONFIG|RESTART)/.test(line);
      const quiet = /^(GET_POSITION|DUMP_TMC|ACCELEROMETER_QUERY|TESTZ|ACCEPT|ABORT)/.test(line);
      if (!quiet && !await confirm(t(save ? 'calibrate.question_save' : 'calibrate.question', { code: line }), { yes: t('ui.run') })) return;
      log.append(h('div', {}, `> ${line}`)); gcode(line).catch(showError);
    }, { icon: 'play', kind: 'main small' });
    buttons.push(run);
    return h('div', { class: 'row between top' }, h('div', { class: 'grow stack tight' }, h('strong', {}, c.label), h('div', {}, shown),
      c.params.length > 0 && h('div', { class: 'tiles', style: { '--tile': '150px' } }, c.params.map((p) => h('label', { class: 'field' }, h('span', {}, p.label, p.unit && ` (${p.unit === 'C' ? '°C' : p.unit})`), inputs[p.name],
        p.min != null && h('small', {}, t('calibrate.range', { min: num(p.min, p.min % 1 ? 3 : 0), max: num(p.max, p.max % 1 ? 3 : 0) })))))), run);
  }
  const lacks = missing(g);
  const done = button(t('calibrate.done'), () => { set({ calibrated: { ...setting('calibrated'), [g.id]: Date.now() / 1000 } }); toast(t('care.noted'), 'good'); go(S.flow && trail(g.id) ? `#/flow/${S.flow}` : '#/calibrate'); }, { icon: 'check' });
  const commands = g.commands.map(command); busy();
  return page(g.title, g.goal, h('a', { class: 'btn', href: '#/calibrate' }, icon('left', 16), t('calibrate.all')),
    trail(g.id),
    absent(g) && note('', t('calibrate.addon', { name: S.catalog[g.addon].name }), ' ', h('a', { href: `#/addon/${g.addon}` }, t('plan.look_at', { name: S.catalog[g.addon].name }))),
    lacks.length > 0 && S.klippy === 'ready' && note('warn', t('calibrate.missing', { list: lacks.map((x) => `[${x}]`).join(', ') })),
    wrongKind(g) && S.klippy === 'ready' && note('warn', t('calibrate.corexy')),
    g.warnings && note('warn', g.warnings),
    LINKS[g.id] && note('', t('calibrate.better_page'), ' ', h('a', { href: `#/${LINKS[g.id]}` }, t(`nav.${LINKS[g.id]}`))),
    h('div', { class: 'split' }, h('div', { class: 'stack' },
      g.manual_steps.length > 0 && h('section', { class: 'panel' }, h('h2', {}, t('calibrate.steps')), h('ol', { class: 'steps' }, g.manual_steps.map((x) => h('li', {}, h('p', {}, x))))),
      commands.length > 0 && h('section', { class: 'panel' }, h('h2', {}, t('calibrate.commands')), h('p', { class: 'dim' }, t('calibrate.commands_text')), h('div', { class: 'list' }, commands))),
    h('div', { class: 'stack' }, h('section', { class: 'panel' }, h('h2', {}, t('calibrate.result')), h('p', {}, g.read_result), h('div', {}, done)),
      h('section', { class: 'panel' }, h('h2', {}, t('calibrate.console')), log),
      /^https:\/\//.test(g.source || '') && h('a', { href: g.source, target: '_blank', rel: 'noopener noreferrer', class: 'btn' }, icon('link', 16), t('calibrate.source')))));
}
