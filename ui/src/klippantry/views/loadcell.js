// A load cell at work: touches, creep and noise, its calibration, and whether Klipper would still probe.
import { h, t, icon, button, S, set, setting, page, note, empty, num, confirm, isBusy, socketUrl, toast, update } from '../core.js';
import { commands, idle } from '../command.js';
import { ticks } from '../charts.js';
import { loadCells } from '../hardware.js';
import { FRESH, Force, reading, steady, calibration, safety, accuracy } from '../force.js';
import { keep } from './tune.js';
import { toolRows } from './motors.js';

const SHOWN = 20;           // seconds in the graph
const TOUCHES = 8;
const signed = (v, digits = 0) => { const text = num(Math.abs(v), digits); return !/[1-9]/.test(text) ? text : v > 0 ? `+${text}` : `-${text}`; };

export default function loadcell(ctx) {
  const head = h('a', { class: 'btn', href: '#/calibrate' }, icon('left', 16), t('calibrate.all'));
  const body = h('div', { class: 'stack' });
  let chosen = ''; let known = ''; let inner = null;
  function choose() {
    const cells = loadCells();
    if (!cells.some((c) => c === chosen)) chosen = cells[0] || '';
    const cfg = S.config[chosen.toLowerCase()] || {};
    const now = JSON.stringify([cells, chosen, cfg]);
    if (now === known) return;
    if (!chosen && S.klippy !== 'ready') return;      // Klipper is only restarting
    known = now;
    inner?.end();
    if (!chosen) { inner = null; body.replaceChildren(h('section', { class: 'panel' }, empty('calibrate', t('loadcell.none'), t('loadcell.none_text')))); return; }
    const pick = cells.length > 1 && h('select', { style: { width: 'auto' }, 'aria-label': t('live.sensor'), onchange: (e) => { chosen = e.target.value; choose(); } },
      cells.map((c) => h('option', { value: c, selected: c === chosen }, `[${c}]`)));
    inner = one(ctx, chosen, cfg, pick);
    body.replaceChildren(...inner.parts);
  }
  choose();
  // After a lost connection only `refreshed` tells that the configuration was read again.
  for (const e of ['config', 'refreshed']) ctx.on(e, choose);
  ctx.onLeave(() => inner?.end());
  const tools = toolRows(['autopa']);
  return page(t('loadcell.title'), null, head, body, tools.length > 0 && h('section', { class: 'panel', style: { 'max-width': '50rem' } }, h('h2', {}, t('loadcell.tools')), h('div', { class: 'list' }, tools)));
}

function one(outer, section, cfg, pick) {
  // The configuration changes with every calibration; then all of this is built anew.
  const ends = []; let alive = true;
  const ctx = { ...outer, on: (name, fn) => outer.on(name, (...args) => { if (alive) fn(...args); }) };
  const probing = section.toLowerCase() === 'load_cell_probe';
  const perGram = cfg.counts_per_gram || 0;
  const unit = perGram ? 'g' : t('loadcell.counts');
  const trigger = probing ? cfg.trigger_force || 75 : 0;
  const force = new Force({ perGram, sign: cfg.sensor_orientation === 'inverted' ? -1 : 1, trigger: trigger || 75 }, touched);
  let socket = null; let wanted = !isBusy(); let raw = []; let touches = []; let arrived = 0;
  let faults = null; let newFaults = 0; let first = {}; let retry;

  // ---- the signal
  function stop() {
    clearTimeout(retry);
    if (socket) { socket.onclose = null; socket.close(); }
    socket = null; raw = [];
  }
  async function start(asked) {
    if (asked && isBusy() && !await confirm(t('live.question'), { yes: t('live.start') })) return;
    if (!alive || socket) return;
    wanted = true; faults = null; newFaults = 0; raw = []; force.reset(); arrived = 0;
    first = {};             // what crept meanwhile must not count as weight
    const mine = socket = new WebSocket(socketUrl(`live?sensor=${encodeURIComponent(section)}`));
    mine.onmessage = (event) => {
      const { q, params, error } = JSON.parse(event.data);
      if (error) { toast(error.message || String(error), 'bad'); wanted = false; stop(); drawLive(); } else if (q === 'force') take(params);
    };
    mine.onclose = (e) => {
      if (mine !== socket) return;
      socket = null; raw = [];
      if (e.code === 4009) { wanted = false; toast(t('live.too_many'), 'bad'); } else if (wanted && S.klippy === 'ready') retry = setTimeout(() => { if (wanted && S.klippy === 'ready') start(); }, 3000);
      drawLive();
    };
    drawLive();
  }
  function take({ data = [], errors = 0, overflows = 0 }) {
    arrived = performance.now();
    const sum = errors + overflows;
    if (faults != null && sum > faults) newFaults += sum - faults;
    faults = sum;
    raw.push(...data);
    const end = raw[raw.length - 1]?.[0];
    raw = raw.filter((r) => r[0] > end - 3 && r[0] <= end);
    const { ready: had, lost } = force;
    force.add(data);
    if (force.lost !== lost) {          // data is missing: nothing from before it may count
      raw = raw.filter((r) => r[0] >= force.rows[0][0]);
      first = {};
    }
    if (!had && force.ready) force.zero();
  }
  function touched(x) { touches = [{ ...x, at: Date.now() }, ...touches].slice(0, TOUCHES); drawTouches(); }

  // ---- the live panel
  const live = h('section', { class: 'panel' });
  const facts = h('div', { class: 'row readouts' });
  const canvas = h('canvas', { class: 'scope forces', role: 'img', 'aria-label': t('loadcell.graph') });
  const remarks = h('div', { class: 'stack tight' }); const list = h('div', {});
  const digits = perGram ? 1 : 0;
  const box = (value, u, label) => h('div', {}, h('div', { class: 'big' }, value, h('small', {}, ` ${u}`)), h('small', {}, label));
  const silent = () => !!socket && performance.now() - (arrived || opened) > 2500;
  let opened = performance.now();
  // The last second, but never one from before the live view stopped.
  const present = () => (socket && !silent() ? reading(raw) : null);
  const missing = () => toast(t(socket && !silent() ? 'loadcell.unsteady' : 'loadcell.needs_live'), 'bad');
  const calm = (now, span) => steady(now, force.noise * (perGram || 1), span);

  function drawLive() {
    if (!alive) return;
    opened = performance.now();
    update(live, h('header', {}, h('h2', {}, t('live.title')), h('div', { class: 'row' }, pick,
      socket && button(t('loadcell.zero'), () => { force.zero(); touches = []; drawTouches(); }, { icon: 'reset' }),
      socket ? button(t('live.stop'), () => { wanted = false; stop(); drawLive(); }, { icon: 'stop' }) : button(t('live.start'), () => start(true), { icon: 'play', kind: 'main', disabled: S.klippy !== 'ready' }))),
    socket || force.rows.length ? [facts, canvas, h('small', {}, t(trigger && perGram ? 'loadcell.graph_probe' : 'loadcell.graph_text', { s: SHOWN, g: num(trigger) })), remarks, list]
      : h('p', { class: 'dim' }, t('loadcell.about')));
    drawTouches(); drawFacts(); drawZero(); drawSteps();
  }
  function drawFacts() {
    const last = touches.find((x) => x.kind === 'touch'); const { creep } = force;
    update(facts, box(force.ready ? signed(force.load, digits) : '–', unit, t(force.touch ? 'loadcell.pressed' : 'loadcell.load')),
      box(last ? signed(last.peak) : '–', unit, t('loadcell.last')),
      box(force.ready ? signed(force.now, digits) : '–', unit, t('loadcell.since')),
      box(creep == null ? '–' : signed(creep, digits), `${unit}/min`, t('loadcell.creep')),
      box(force.ready ? `±${num(force.noise, digits)}` : '–', unit, t('loadcell.noise')));
    update(remarks, !perGram && note('warn', t('loadcell.raw')),
      silent() && note('bad', t('loadcell.silent')),
      newFaults > 0 && note('warn', t('loadcell.faults', { n: num(newFaults) })),
      touches.some((x) => x.kind !== 'touch') && note('warn', t('loadcell.jumped')),
      perGram > 0 && Math.abs(creep) > 5 && note('', t(probing ? 'loadcell.creeps_probe' : 'loadcell.creeps')));
  }
  function drawTouches() {
    update(list, touches.length > 0 && h('div', { class: 'table-scroll' }, h('table', {}, h('thead', {}, h('tr', {}, ['time', 'peak', 'held', 'seconds', 'left'].map((k) => h('th', {}, t(`loadcell.col_${k}`))))),
      h('tbody', {}, touches.map((x) => h('tr', {}, h('td', {}, new Date(x.at).toLocaleTimeString(), x.kind !== 'touch' && [' ', h('span', { class: 'tag warn' }, t(`loadcell.kind_${x.kind}`))]),
        h('td', {}, `${signed(x.peak)} ${unit}`), h('td', {}, `${signed(x.held)} ${unit}`), h('td', {}, `${num(x.seconds, 2)} s`), h('td', {}, `${signed(x.left, digits)} ${unit}`)))))));
  }
  function paint() {
    const w = canvas.clientWidth; const hgt = canvas.clientHeight; const dpr = devicePixelRatio || 1;
    const { rows } = force;
    if (!w || rows.length < 2) return;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(hgt * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(hgt * dpr); }
    const c = canvas.getContext('2d'); const css = getComputedStyle(canvas);
    const color = (name) => css.getPropertyValue(name);
    c.setTransform(dpr, 0, 0, dpr, 0, 0); c.clearRect(0, 0, w, hgt); c.font = `12px ${css.fontFamily}`;
    const end = rows[rows.length - 1][0]; const seen = rows.filter((r) => r[0] >= end - SHOWN);
    const zero = force.zeroAt ?? 0; const base = (force.touch ? force.touch.base : force.base) - zero;
    const reach = trigger && perGram ? trigger * 1.2 : force.limit * 2;
    let low = base - reach; let high = base + reach;
    // One lone wild reading must not flatten all the rest: it runs out of the picture.
    for (let i = 1; i < seen.length; i++) {
      const [a, b] = [seen[i - 1][1] - zero, seen[i][1] - zero];
      low = Math.min(low, Math.max(a, b)); high = Math.max(high, Math.min(a, b));
    }
    const spare = (high - low) * 0.06; low -= spare; high += spare;
    const left = 56; const px = (time) => left + (1 - (end - time) / SHOWN) * (w - left); const py = (v) => (1 - (v - low) / (high - low)) * (hgt - 4) + 2;
    const across = (v, stroke, dash) => { c.strokeStyle = stroke; c.lineWidth = 1; c.setLineDash(dash); c.beginPath(); c.moveTo(left, py(v)); c.lineTo(w, py(v)); c.stroke(); c.setLineDash([]); };
    c.fillStyle = color('--ink-2'); c.textAlign = 'right'; c.textBaseline = 'middle';
    for (const v of ticks(low, high, 5)) { across(v, color('--line-soft'), []); if (py(v) > 8 && py(v) < hgt - 8) c.fillText(num(v), left - 8, py(v)); }
    across(base, color('--ink-2'), [2, 4]);
    if (trigger && perGram) for (const side of [-1, 1]) across(base + side * trigger, color('--s2'), [6, 4]);
    c.strokeStyle = color('--s1'); c.lineWidth = 2; c.lineJoin = 'round'; c.beginPath();
    seen.forEach(([time, v], i) => c[i ? 'lineTo' : 'moveTo'](px(time), py(v - zero)));
    c.stroke();
  }
  let frame; let painted = 0;
  const loop = (now) => {
    frame = requestAnimationFrame(loop);
    if (!socket || now - painted < 60) return;
    if (Math.floor(now / 250) !== Math.floor(painted / 250)) { drawFacts(); drawZero(); drawSteps(); }
    painted = now;
    paint();
  };

  // ---- the zero Klipper measures its safety limit from
  const zeroPanel = h('section', { class: 'panel' });
  const locked = () => !idle();
  function drawZero() {
    if (!probing || !perGram) { zeroPanel.hidden = true; return; }
    const now = force.touch ? null : present();
    const far = now && safety(now.counts, cfg);
    const heat = S.status.extruder?.temperature;
    const state = !far ? '' : far.share >= 1 ? 'bad' : far.share > 0.6 ? 'warn' : 'good';
    update(zeroPanel, h('h2', {}, t('loadcell.zero_title')), h('p', { class: 'dim' }, t('loadcell.zero_text')),
      far && [h('div', { class: 'row between' }, h('strong', {}, t('loadcell.zero_away', { g: signed(far.grams) })), h('span', {}, t('loadcell.zero_limit', { g: num(far.limit) }))),
        h('div', { class: `meter ${state}` }, h('i', { style: { width: `${Math.min(100, far.share * 100).toFixed(0)}%` } })),
        note(state, t(`loadcell.zero_${state}`))],
      !far && h('p', { class: 'dim' }, t('loadcell.needs_live')),
      heat != null && h('p', {}, t('loadcell.zero_heat', { c: num(heat) })),
      h('div', { class: 'live' }, button(t('loadcell.zero_save'), saveZero, { kind: 'main', icon: 'check', disabled: !far || locked() })));
  }
  async function saveZero() {
    const now = present();
    if (!now) { missing(); return; }
    // A touch that has just ended is still in this second.
    if (force.touch || !calm(now)) { toast(t('loadcell.unsteady'), 'bad'); return; }
    await keep(section, { reference_tare_counts: Math.round(now.counts) }, true);
  }

  // ---- calibration with a known weight
  const steps = h('section', { class: 'panel' });
  const grams = h('input', { type: 'number', min: '10', max: '25000', step: 'any', placeholder: '500', oninput: () => drawSteps() });
  const field = h('label', { class: 'field' }, h('span', {}, t('loadcell.weight')), grams, h('small', {}, t('loadcell.weight_hint')));
  const partOne = h('div', { class: 'stack tight' }); const partTwo = h('div', { class: 'stack tight' }); const partThree = h('div', { class: 'stack tight' });
  steps.append(h('h2', {}, t('loadcell.calibrate')), h('ol', { class: 'steps' }, h('li', {}, partOne), h('li', {}, h('div', { class: 'stack tight' }, h('p', {}, t('loadcell.step_load')), field, partTwo)), h('li', {}, partThree)));
  const measure = (name) => {
    const now = present();
    if (!now) { missing(); return; }
    // A hand still pushing, or a weight that swings: worse than one part in twenty of the load.
    const span = name === 'loaded' && first.empty ? Math.abs(now.counts - first.empty.counts) * 0.05 : 0;
    if (!calm(now, span)) { toast(t('loadcell.unsteady'), 'bad'); return; }
    first = name === 'empty' ? { empty: now } : { ...first, loaded: now };
    drawSteps();
  };
  const taken = (x) => x && h('span', { class: 'tag good' }, icon('check', 13), t('loadcell.taken', { n: num(x.counts) }));
  function drawSteps() {
    const ready = !!socket && raw.length > 5;
    // Too long ago to put a weight on now. A pair that was read in time stays good.
    const old = !!first.empty && ready && raw[raw.length - 1][0] - first.empty.time > FRESH;
    update(partOne, h('p', {}, t('loadcell.step_empty')), h('div', { class: 'row' }, button(t('loadcell.take_empty'), () => measure('empty'), { kind: first.empty && (!old || first.loaded) ? 'small' : 'main small', disabled: !ready }), taken(first.empty)),
      old && !first.loaded && note('warn', t('loadcell.wrong_old')));
    update(partTwo, h('div', { class: 'row' }, button(t('loadcell.take_loaded'), () => measure('loaded'), { kind: first.empty && !first.loaded ? 'main small' : 'small', disabled: !ready || !first.empty || old }), taken(first.loaded)));
    const got = first.loaded && calibration(first.empty, first.loaded, parseFloat(grams.value));
    const inverted = got && !got.error && got.down !== (cfg.sensor_orientation === 'inverted');
    update(partThree, h('p', {}, t('loadcell.step_save')), got && (got.error ? note('warn', t(`loadcell.wrong_${got.error}`)) : [
      h('div', { class: 'row readouts' }, box(num(got.perGram, 2), '', t('loadcell.per_gram')), perGram > 0 && box(num(perGram, 2), '', t('loadcell.per_gram_now'))),
      inverted && note('', t(probing ? 'loadcell.inverted_probe' : 'loadcell.inverted'))]),
    h('div', { class: 'live' }, button(t('tune.save_restart'), save, { kind: 'main small', icon: 'check', disabled: !got || !!got.error || locked(), title: '' })));
  }
  async function save() {
    const got = calibration(first.empty, first.loaded, parseFloat(grams.value));
    if (got.error) return;
    const values = { counts_per_gram: +got.perGram.toFixed(4) };
    // A zero saved with a hot nozzle must survive a calibration done cold.
    if (cfg.reference_tare_counts == null) values.reference_tare_counts = Math.round(first.empty.counts);
    if (await keep(section, values, true)) set({ calibrated: { ...setting('calibrated'), 'load-cell': Date.now() / 1000 } });
  }

  // ---- checks by Klipper itself
  const { command, log } = commands(ctx);
  const name = section.split(' ').slice(1).join(' ');
  const verdict = h('div', {});
  const checks = [{ label: t('loadcell.diagnose'), gcode: `LOAD_CELL_DIAGNOSTIC${name && ` LOAD_CELL="${name}"`}`, params: [] },
    ...(probing ? [{ label: t('loadcell.test_tap'), gcode: 'LOAD_CELL_TEST_TAP', params: [] }, { label: t('loadcell.home'), gcode: 'G28', params: [] },
      { label: t('loadcell.accuracy'), gcode: 'PROBE_ACCURACY SAMPLES={n}', params: [{ name: 'n', label: t('loadcell.samples'), default: 10, min: 3, max: 50, whole: true }], ask: t('loadcell.accuracy_question') }] : [])];
  ctx.on('gcode', (line) => {
    const a = accuracy(line); if (!a) return;
    const kind = a.range <= 0.01 ? 'good' : a.range <= 0.025 ? '' : 'warn';
    update(verdict, note(kind, t(`loadcell.accuracy_${kind || 'fair'}`, { range: num(a.range, 4), deviation: num(a.deviation, 4) })));
  });
  const checkPanel = h('section', { class: 'panel' }, h('h2', {}, t('loadcell.checks')), h('div', { class: 'list' }, checks.map(command)), verdict, h('h3', {}, t('calibrate.console')), log);

  ctx.on('klippy', (state) => {
    if (state !== 'ready') { stop(); drawLive(); } else if (wanted && !socket) start(); else drawLive();
  });
  for (const e of ['status', 'run', 'refreshed']) ctx.on(e, () => { if (!socket) { drawZero(); drawSteps(); } });
  ends.push(() => { cancelAnimationFrame(frame); stop(); });
  drawLive();
  if (wanted && S.klippy === 'ready') start();
  frame = requestAnimationFrame(loop);
  return { parts: [live, h('div', { class: 'split' }, h('div', { class: 'stack' }, steps), h('div', { class: 'stack' }, zeroPanel, checkPanel))], end: () => { alive = false; ends.forEach((f) => f()); } };
}
