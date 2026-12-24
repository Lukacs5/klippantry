// Accelerometer runs: start one, look at it, compare it, use the result.
import { url, setting, h, put, t, icon, button, api, S, page, note, empty, num, date, prompt, confirm, gcode, copyText, isBusy, hasSection, showError, errorText } from '../core.js';
import { lineChart, spectrogram, COLORS } from '../charts.js';
import { loadUpdates } from '../live.js';
import { parseCsv, total, peaks, readShaperLog, compareBelts, analyseRaw } from '../signal.js';
import { advice } from '../advice.js';
import { accelerometers, chipName, probes } from '../hardware.js';
import { updateOf, versions } from '../updates.js';
import { livePanel } from './scope.js';
import { toolRows, drivers } from './motors.js';
import { review } from './boards.js';
import { ours, commented } from './missing.js';
import { markDone, MECHANICAL } from './care.js';

const TOOLS = ['klippain-shaketune', 'live-belt-tension', 'chordata', 'wobblescope', 'reshelper', 'klipper-shaper-snap'];
const coreXY = () => /corexy|corexz/.test(S.config?.printer?.kinematics || '');
const cache = new Map();       // file contents of runs already opened

async function read(id, name) {
  const key = `${id}/${name}`;
  if (!cache.has(key)) {
    const res = await fetch(url(`measurements/${encodeURIComponent(id)}/${encodeURIComponent(name)}`));
    if (!res.ok) throw new Error(t('vibration.file_gone'));
    if (cache.size > 12) cache.clear();
    cache.set(key, parseCsv(await res.text()));
  }
  return cache.get(key);
}
const axisOf = (name) => (/axis=[\d.]+,-/.test(name) ? 'b' : /axis=/.test(name) ? 'a' : (name.match(/_([xy])_/) || [])[1] || '');
const kindName = (m) => t(`kind.${m.kind}`);

export default async function vibration(ctx, wanted) {
  const picker = h('div', { class: 'list' });
  const view = h('div', { class: 'stack' });
  const runs = h('section', { class: 'panel' });
  const log = h('div', { class: 'console', hidden: true });
  const next = h('section', { class: 'panel' });
  const sensors = h('section', { class: 'panel' });
  let items = []; let loose = []; let off = null; let open = wanted;
  let sending = false; let failed = '';

  async function load(id) {
    const data = await api('measurements');
    items = data.items.filter((m) => m.kind !== 'mesh'); loose = data.loose; off = data.sensor_off; S.shaperFile = data.shaper_file; S.measuring = data.running;
    open = items.find((m) => m.id === (id || open))?.id || items[0]?.id;
    drawRuns(); drawList(); drawSensors(); drawNext(); await show();
  }

  // ---- start a run
  async function start(kind) {
    if (!await confirm(t(`vibration.question_${kind === 'noise' ? 'noise' : 'move'}`), { yes: t('vibration.start') })) return;
    log.replaceChildren();
    sending = true; failed = ''; drawRuns();
    try { await api('measurements', { action: 'run', kind }, 'POST', 20000); } catch (err) { failed = errorText(err); }
    sending = false; drawRuns();
  }
  function drawRuns() {
    const ready = S.klippy === 'ready' && !isBusy() && !S.measuring && !sending;
    if (!hasSection('resonance_tester')) {
      const gone = !accelerometers().length;
      const plugged = gone && off && S.boards && ours(S.boards, 'off').find((m) => m.connected && (commented(m) ? m.file.endsWith(off.file) : true));
      put(runs, h('h2', {}, t(gone && off ? 'vibration.sensor_off' : 'vibration.no_sensor')),
        h('p', {}, plugged ? t('vibration.sensor_plugged', { file: off.file }) : gone && off ? t('vibration.sensor_off_text', { file: off.file, list: off.sections.map((s) => `[${s}]`).join(', ') }) : t(gone ? 'vibration.no_sensor_text' : 'vibration.no_tester_text')),
        h('div', { class: 'row' }, plugged && button(t('boards.on'), () => review(plugged, 'on'), { kind: 'main' }), h('a', { class: 'btn', href: 'https://www.klipper3d.org/Measuring_Resonances.html', target: '_blank', rel: 'noopener noreferrer' }, icon('link', 16), t('vibration.guide'))));
      return;
    }
    const start1 = (kind, ic, kindClass = '') => button(t(`vibration.run_${kind}`), () => start(kind), { icon: ic, kind: kindClass, disabled: !ready });
    put(runs, h('h2', {}, t('vibration.new')), sending && note('', t('vibration.sending')), failed && note('bad', h('strong', {}, t('vibration.failed')), h('br'), failed),
      S.measuring ? note('', h('strong', {}, t('vibration.running')), h('br'), t('vibration.wait')) : h('p', { class: 'dim' }, t('vibration.before')),
      h('div', { class: 'row' }, start1('shaper', 'play', 'main'), start1('shaper_x', 'play'), start1('shaper_y', 'play'), coreXY() && start1('belts', 'play'), start1('noise', 'info')), log);
  }

  // ---- sensors, and what to do next
  function drawSensors() {
    const chips = accelerometers(); const all = [...probes(), ...chips];
    put(sensors, h('h2', {}, t('sensors.title')), all.length ? h('div', { class: 'list' }, all.map((d) => {
      const e = S.catalog[d.addon]; const u = e && updateOf(e);
      return h('div', { class: 'row between' }, h('div', { class: 'grow' }, h('strong', {}, d.role === 'accel' ? chipName(d) : d.name), h('br'), h('small', {}, t(`sensors.${d.role}`), ' ', h('code', {}, `[${d.section}]`))),
        e && h('a', { href: `#/addon/${e.id}`, class: 'tag' }, u?.waiting ? h('span', { class: 'tag live' }, t('store.update'), ' ', versions(u.info)) : e.name));
    })) : h('p', { class: 'dim' }, t('sensors.none')), !chips.length && all.length > 0 && h('small', {}, t('sensors.no_accel')));
  }
  async function drawNext() {
    const last = (test) => items.find(test);
    const noise1 = last((m) => m.kind === 'noise'); const pair = last((m) => m.kind === 'belts');
    const found = {}; let foundAt = Infinity;
    for (const m of items.filter((x) => x.kind.startsWith('shaper'))) {
      for (const [axis, r] of Object.entries(readShaperLog(m.log))) {
        const best = r.best && r.shapers.find((x) => x.name === r.best.name);
        if (best && !found[axis]) { found[axis] = { ...best, freq: r.best.freq }; foundAt = Math.min(foundAt, m.time); }
      }
    }
    const curves2 = pair && await beltPair(pair).catch(() => null);
    if (!ctx.alive()) return;
    const c = S.config || {}; const middle = (a) => ((c[`stepper_${a}`]?.position_max ?? 200) + Math.max(0, c[`stepper_${a}`]?.position_min ?? 0)) / 2;
    const care = setting('care'); const levels = noise1 ? noiseRows(noise1).flatMap((r) => r.slice(1)) : [];
    const list = S.klippy === 'disconnected' ? [] : advice({
      kinematics: c.printer?.kinematics || '', accelerometers: accelerometers(), probes: probes(), tester: c.resonance_tester, off, shaper: c.input_shaper, maxAccel: c.printer?.max_accel,
      center: [middle('x'), middle('y')], noise: levels.length ? { worst: Math.max(...levels) } : null, belts: curves2 && { time: pair.time, ...compareBelts(...curves2) },
      found, foundAt, repaired: Math.max(0, ...MECHANICAL.filter((id) => id !== 'belt-check').map((id) => care[id]?.time || 0)),
      missing: (id) => !(id in S.installed), drivers: drivers().length > 0 });
    const ready = S.klippy === 'ready' && !isBusy() && !S.measuring;
    put(next, h('h2', {}, t('advice.title')), list.length ? h('div', { class: 'list' }, list.map((a) => h('div', { class: 'row between' },
      h('div', { class: 'grow' }, a.level ? h('span', { class: `tag ${a.level}` }, h('strong', {}, t(`advice.${a.id}`, a.vars))) : h('strong', {}, t(`advice.${a.id}`, a.vars)), h('br'), h('small', {}, t(`advice.${a.id}_why`, a.vars))),
      h('div', { class: 'row' }, a.run && button(t(`vibration.run_${a.run}`), () => start(a.run), { kind: 'small', disabled: !ready }), a.copy && button(t('vibration.copy'), () => copyText(a.copy), { kind: 'small', title: a.copy }),
        a.href && h('a', { class: 'btn small', href: a.href, target: '_blank', rel: 'noopener noreferrer' }, t('vibration.guide_open')),
        (a.addons || []).map((id) => S.catalog[id] && h('a', { class: 'btn small', href: `#/addon/${id}` }, S.catalog[id].name))))))
      : h('p', { class: 'dim' }, t(S.klippy === 'disconnected' ? 'advice.offline' : 'advice.fine')));
  }

  // ---- saved runs
  function drawList() {
    put(picker, items.length ? items.map((m) => h('div', { class: 'row between' },
      h('button', { type: 'button', class: `btn ${m.id === open ? 'main' : 'quiet'} small`, onclick: () => { open = m.id; drawList(); show(); } }, m.label || kindName(m)),
      h('small', {}, date(m.time)))) : h('p', { class: 'dim' }, t('vibration.none_yet')),
    loose.length > 0 && h('details', {}, h('summary', {}, t('vibration.loose', { n: loose.length })), h('p', { class: 'dim' }, t('vibration.loose_text')),
      h('div', { class: 'list' }, loose.slice(0, 20).map((f) => h('div', { class: 'row between' }, h('small', { class: 'grow mono', style: { 'overflow-wrap': 'anywhere' } }, f.name),
        button(t('vibration.open'), async () => { try { load((await api('measurements', { action: 'adopt', name: f.name })).id); } catch (err) { showError(err); } }, { kind: 'small' }))))));
  }

  async function show(other) {
    const m = items.find((x) => x.id === open);
    if (!m) { put(view, empty('vibration', t('vibration.empty'), t('vibration.empty_text'))); return; }
    const alike = items.filter((x) => x.id !== m.id && x.kind.split('_')[0] === m.kind.split('_')[0] && x.files.length);
    const before = alike.find((x) => x.id === other);
    const head = h('header', { class: 'row between' }, h('div', {}, h('h2', {}, m.label || kindName(m)), h('small', {}, `${kindName(m)} · ${date(m.time)}`)),
      h('div', { class: 'row' }, alike.length > 0 && m.kind !== 'noise' && h('select', { style: { width: 'auto' }, 'aria-label': t('vibration.compare'), onchange: (e) => show(e.target.value) },
        h('option', { value: '' }, t('vibration.compare')), alike.map((x) => h('option', { value: x.id, selected: x.id === other }, x.label || date(x.time)))),
      button('', async () => { const v = await prompt(t('vibration.rename'), [{ label: t('vibration.label'), value: m.label, placeholder: t('vibration.label_example') }]); if (v) { await api('measurements', { action: 'label', id: m.id, label: v[0] }).catch(showError); load(); } }, { icon: 'edit', title: t('vibration.rename'), kind: 'quiet' }),
      button('', async () => { if (await confirm(t('vibration.delete_question'), { yes: t('ui.delete'), danger: true })) { await api('measurements', { action: 'delete', id: m.id }).catch(showError); open = null; load(); } }, { icon: 'trash', title: t('ui.delete'), kind: 'quiet' })));
    put(view, h('section', { class: 'panel' }, head, h('p', { class: 'dim' }, t('ui.loading'))));
    let parts;
    try {
      parts = m.kind === 'noise' ? noise(m) : m.kind === 'belts' ? await belts(m, before) : await curves(m, before);
    } catch (err) { parts = [note('bad', errorText(err))]; }
    if (!ctx.alive() || open !== m.id) return;
    put(view, h('section', { class: 'panel' }, head, parts[0]), parts.slice(1),
      m.log?.length > 0 && h('details', {}, h('summary', {}, t('vibration.log')), h('pre', { class: 'console' }, m.log.join('\n').replace(/^\/\/ /gm, ''))));
  }

  ctx.on('measuring', () => { drawRuns(); });
  ctx.on('measured', (d) => { failed = d.error || ''; if (d.id && d.kind.startsWith('shaper')) markDone('input-shaper-rerun'); if (d.id && d.kind === 'belts') markDone('belt-check'); load(d.id).catch(showError); });
  ctx.on('klippy', () => { drawRuns(); drawSensors(); drawNext(); });
  ctx.on('config', () => { api('measurements').then((data) => { off = data.sensor_off; }, () => {}).then(() => { if (ctx.alive()) { drawRuns(); drawSensors(); drawNext(); } }); });
  ctx.on('boardState', drawRuns);
  ctx.on('updates', drawSensors); ctx.on('settings', drawNext);
  if (!S.updates) loadUpdates();
  ctx.on('gcode', (line) => { if (S.measuring) { log.hidden = false; log.append(`${line.replace(/^\/\/ /gm, '')}\n`); log.scrollTop = log.scrollHeight; } });
  await load(wanted);
  return page(t('nav.vibration'), t('vibration.lead'), null, h('div', { class: 'split' }, next, sensors), runs, livePanel(ctx), h('div', { class: 'split' }, view,
    h('div', { class: 'stack' }, h('section', { class: 'panel' }, h('h2', {}, t('vibration.saved')), picker),
      h('section', { class: 'panel' }, h('h2', {}, t('vibration.tools')), h('div', { class: 'list' }, toolRows(TOOLS))))));
}

// ---- input shaper and other curves -------------------------------------------------------
async function curves(m, before) {
  const found = readShaperLog(m.log); const out = [];
  for (const name of m.files) {
    const data = await read(m.id, name); const axis = axisOf(name);
    const title = axis ? t('vibration.axis', { axis: axis.toUpperCase() }) : name;
    if (data.type === 'raw') { out.push(...raw(data, title)); continue; }
    if (data.type !== 'psd') { out.push(note('warn', t('vibration.unknown_file', { name }))); continue; }
    const result = found[axis]; const best = result?.best;
    const names = { psd_x: 'x', psd_y: 'y', psd_z: 'z' };
    const series = data.names.filter((n) => names[n]).map((n) => ({ name: t('vibration.along', { axis: names[n].toUpperCase() }), color: COLORS[names[n]], points: data.series[n] }));
    const sum = total(data);
    if (data.series.psd_xyz) series.unshift({ name: t('vibration.sum'), color: COLORS.sum, points: sum, area: true });
    // What is left behind the chosen shaper, as Klipper's own graph has it.
    const used = data.shapers.find((x) => x.name === best?.name);
    if (used) series.push({ name: t('vibration.after', { name: used.name.toUpperCase() }), color: 'var(--m4)', dash: true, points: sum.map(([f, v], i) => [f, v * (used.values[i]?.[1] ?? 1)]) });
    if (before) {
      const twin = before.files.find((f) => axisOf(f) === axis);
      const old = twin && await read(before.id, twin);
      if (old?.type === 'psd') { series.splice(1); series[0] = { ...series[0], name: t('vibration.this_run'), color: COLORS.a }; series.push({ name: before.label || date(before.time), color: COLORS.b, points: total(old), dash: true }); }
    }
    const tops = peaks(sum, 0.25).slice(0, 4);
    out.push(h('div', { class: 'stack' }, h('h3', {}, title),
      lineChart({ series, xLabel: t('vibration.freq'), yLabel: t('vibration.power'), xUnit: 'Hz', refs: best ? [{ x: best.freq, label: `${best.name.toUpperCase()} ${num(best.freq, 1)} Hz` }] : [] }),
      verdict(tops, result), shaperCurves(data, best), result && shaperTable(axis, result)));
  }
  const xy = ['x', 'y'].filter((a) => found[a]?.best);
  if (xy.length) {
    const waits = await pending(xy, found);
    out.push(h('section', { class: 'panel' }, h('h3', {}, t('vibration.use')), S.shaperFile ? note('', t('vibration.save_elsewhere', { file: S.shaperFile })) : h('p', { class: 'dim' }, t('vibration.use_text')),
      h('div', { class: 'row' }, button(t('vibration.copy'), () => copyText(`[input_shaper]\n${xy.map((a) => `shaper_type_${a}: ${found[a].best.name}\nshaper_freq_${a}: ${found[a].best.freq}`).join('\n')}`), { icon: 'copy' }),
        !S.shaperFile && button(t('vibration.save'), async () => {
          if (await confirm(t('vibration.save_question'), { yes: t('vibration.save') })) gcode('SAVE_CONFIG').catch(showError);
        }, { icon: 'check', disabled: isBusy() || !waits, title: waits ? null : t('vibration.save_not_pending') }))));
  }
  return out.length ? out : [note('warn', t('vibration.no_curves'))];
}
// Klipper keeps the newest result as an unsaved change; only then SAVE_CONFIG fits.
async function pending(axes, found) {
  const file = await api('query?o=configfile').catch(() => null);
  const waiting = file?.configfile?.save_config_pending_items?.input_shaper || {};
  return axes.some((a) => Math.abs(+waiting[`shaper_freq_${a}`] - found[a].best.freq) < 0.06);
}

function verdict(tops, result) {
  const lines = [];
  if (!tops.length) return null;
  lines.push(tops.length === 1 ? t('verdict.one', { f: num(tops[0][0], 1) }) : t('verdict.many', { n: tops.length, list: tops.map((p) => num(p[0], 1)).join(', ') }));
  const best = result?.shapers.find((x) => x.name === result.best?.name);
  if (best) {
    lines.push(best.vibrations <= 5 ? t('verdict.clean', { v: num(best.vibrations, 1) }) : t('verdict.rest', { v: num(best.vibrations, 1) }));
    if (best.maxAccel) lines.push(t('verdict.accel', { a: num(best.maxAccel) }));
  }
  const bad = best && best.vibrations > 5;
  return note(bad || tops.length > 2 ? 'warn' : 'good', lines.map((x) => h('p', {}, x)), tops.length > 2 && h('p', {}, t('verdict.many_hint')));
}

// How much of the vibration at each frequency gets through each shaper.
const SHAPERS = ['zv', 'mzv', 'ei', '2hump_ei', '3hump_ei'];
function shaperCurves(data, best) {
  const list = data.shapers.filter((x) => SHAPERS.includes(x.name) && x.values.length);
  return list.length > 0 && lineChart({ title: t('vibration.through'), height: 220, xLabel: t('vibration.freq'), yLabel: t('vibration.share'), xUnit: 'Hz', yUnit: '%', yFormat: (v) => num(v),
    refs: best ? [{ x: best.freq, label: `${best.name.toUpperCase()} ${num(best.freq, 1)} Hz` }] : [],
    series: list.map((x) => ({ name: `${x.name.toUpperCase()}${x.freq ? ` ${num(x.freq, 1)} Hz` : ''}`, color: `var(--m${SHAPERS.indexOf(x.name) + 1})`, dash: x.name !== best?.name, points: x.values.map(([f, v]) => [f, v * 100]) })) });
}

const shaperTable = (axis, result) => h('div', { class: 'table-scroll' }, h('table', {},
  h('thead', {}, h('tr', {}, ['shaper', 'freq_short', 'remaining', 'smoothing', 'max_accel'].map((k) => h('th', {}, t(`vibration.${k}`))), h('th', {}))),
  h('tbody', {}, result.shapers.map((x) => h('tr', {}, h('td', {}, h('strong', {}, x.name.toUpperCase()), x.name === result.best?.name && [' ', h('span', { class: 'tag good' }, icon('check', 12), t('vibration.best'))]),
    h('td', {}, `${num(x.freq, 1)} Hz`), h('td', {}, `${num(x.vibrations, 1)}%`), h('td', {}, num(x.smoothing, 3)), h('td', {}, x.maxAccel ? num(x.maxAccel) : ''),
    h('td', {}, button(t('vibration.try'), async () => {
      if (await confirm(t('vibration.try_question', { name: x.name.toUpperCase(), axis: axis.toUpperCase(), f: num(x.freq, 1) }), { yes: t('vibration.try') })) gcode(`SET_INPUT_SHAPER SHAPER_TYPE_${axis.toUpperCase()}=${x.name} SHAPER_FREQ_${axis.toUpperCase()}=${x.freq}`).catch(showError);
    }, { kind: 'small', disabled: isBusy() || S.klippy !== 'ready' })))))));

// ---- belts --------------------------------------------------------------------------------
async function beltPair(run) {
  const file = (which) => run.files.find((f) => axisOf(f) === which);
  if (!file('a') || !file('b')) return null;
  return Promise.all(['a', 'b'].map(async (w) => total(await read(run.id, file(w)))));
}
async function belts(m, before) {
  const now = await beltPair(m);
  if (!now) return [note('warn', t('belts.half'))];
  const [a, b] = now; const c = compareBelts(a, b);
  const series = [{ name: t('belts.a'), color: COLORS.a, points: a }, { name: t('belts.b'), color: COLORS.b, points: b }];
  let old = null;
  if (before) { const p = await beltPair(before); if (p) old = compareBelts(...p); }
  const level = c.similarity >= 90 && Math.abs(c.shift) <= 3 ? 'good' : c.similarity >= 70 && Math.abs(c.shift) <= 8 ? '' : 'warn';
  return [h('div', { class: 'stack' },
    h('div', { class: 'row between' }, h('div', {}, h('div', { class: 'big' }, `${num(c.similarity)}%`), h('small', {}, t('belts.similar'), old && ` (${t('belts.was', { v: num(old.similarity) })})`)),
      h('div', {}, h('div', { class: 'big' }, `${num(c.peakA[0], 1)} / ${num(c.peakB[0], 1)}`, h('small', {}, ' Hz')), h('small', {}, t('belts.peaks'))),
      h('div', {}, h('div', { class: 'big' }, `${num(c.strength, 1)}×`), h('small', {}, t('belts.strength')))),
    lineChart({ series, xLabel: t('vibration.freq'), yLabel: t('vibration.power'), xUnit: 'Hz' }),
    note(level, h('p', {}, t(level === 'good' ? 'belts.good' : level === '' ? 'belts.ok' : 'belts.bad')),
      Math.abs(c.shift) > 3 && h('p', {}, t(c.shift > 0 ? 'belts.a_looser' : 'belts.b_looser', { f: num(Math.abs(c.shift), 1) })), h('p', {}, h('small', {}, t('belts.limits')))))];
}

// ---- raw samples and noise ---------------------------------------------------------------
function raw(data, title) {
  const r = data.rows.length > 100 && analyseRaw(data.rows);
  if (!r) return [note('warn', t('vibration.too_short'))];
  const top = Math.min(200, r.rate / 2); const cut = (p) => p.filter(([f]) => f <= top);
  return [h('div', { class: 'stack' }, h('h3', {}, title), h('small', {}, t('vibration.rate', { r: num(r.rate) })),
    lineChart({ series: ['x', 'y', 'z'].map((k) => ({ name: t('vibration.along', { axis: k.toUpperCase() }), color: COLORS[k], points: cut(r[k]) })), xLabel: t('vibration.freq'), yLabel: t('vibration.power'), xUnit: 'Hz' }),
    spectrogram({ rows: r.slices, binHz: r.binHz, maxFreq: top }))];
}

function noiseRows(m) {
  const text = (m.log || []).join('\n'); const rows = [];
  for (const [, name, x, y, z] of text.matchAll(/Axes noise for (\S+)-axis accelerometer: ([\d.]+) \(x\), ([\d.]+) \(y\), ([\d.]+) \(z\)/g)) rows.push([name, +x, +y, +z]);
  return rows;
}
function noise(m) {
  const rows = noiseRows(m);
  if (!rows.length) return [h('pre', { class: 'console' }, (m.log || []).join('\n') || t('ui.nothing'))];
  const worst = Math.max(...rows.flatMap((r) => r.slice(1)));
  return [h('div', { class: 'stack' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, t('vibration.sensor')), ['X', 'Y', 'Z'].map((a) => h('th', {}, a)))),
    h('tbody', {}, rows.map((r) => h('tr', {}, h('td', {}, r[0].toUpperCase()), r.slice(1).map((v) => h('td', {}, num(v, 1))))))),
  note(worst < 100 ? 'good' : 'warn', t(worst < 100 ? 'noise.good' : worst < 1000 ? 'noise.high' : 'noise.bad')))];
}
