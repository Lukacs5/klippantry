// Guided calibrations that end with the number in the configuration: heaters, extruder, pressure advance.
import { h, t, icon, button, api, S, go, on, set, setting, page, note, num, ago, dialog, confirm, gcode, saveConfig, sameprinter, isBusy, isWorking, showError, errorText, toast, update, put } from '../core.js';
import { lineChart } from '../charts.js';
import { settle, feed } from '../tuning.js';
import { trail } from './flow.js';

const cfgOf = (id) => S.config?.[id.toLowerCase()] || S.config?.[id] || {};
const heaters = () => Object.keys(S.status).filter((id) => /^(extruder\d*$|heater_bed$|heater_generic )/.test(id) && 'target' in S.status[id]).sort((a, b) => a.localeCompare(b));
// An [extruder] can leave its motor to [extruder_stepper ...]; then these numbers are not in its section.
const extruders = () => heaters().filter((id) => id.startsWith('extruder') && cfgOf(id).rotation_distance != null);
const short = (id) => id.split(' ').pop();
const name = (id) => ({ extruder: t('temp.extruder'), heater_bed: t('temp.heater_bed') }[id] || short(id));
const temp = (id) => S.status[id]?.temperature ?? 0;
const locked = () => S.klippy !== 'ready' || isBusy() || isWorking() || !!S.measuring;
// The service runs and watches them, for every page that is open: {kind, id, since, points, error, ...}
const current = () => S.run?.current;
const result = (id, kind) => S.run?.results?.[id]?.[kind];
// `shown`: the run at work has its own line on this page.
const waits = (shown) => !shown && S.klippy === 'ready' && !isBusy() && isWorking() && note('', t('tune.busy'));
const failure = (r) => r?.error && r.error.code !== 'tune_stopped' && note('bad', r.error.code ? t(`error.${r.error.code}`) : r.error.text.split('\n')[0]);
const finished = (id) => set({ calibrated: { ...setting('calibrated'), [id]: Date.now() / 1000 } });
const plain = (v) => String(Math.round(v * 1e4) / 1e4);
const PID = ['pid_kp', 'pid_ki', 'pid_kd'];
const launch = (body) => api('run', body).catch(showError);

// Checks are kept with the settings, once, whichever page sees them first.
function remember() {
  for (const [id, { check }] of Object.entries(S.run?.results || {})) {
    const list = setting('heaterChecks')[id] || [];
    const found = check && !check.error && !list.some((c) => c.time === check.ended) && settle(check.points, check.target);
    if (found && !(list[list.length - 1]?.time > check.ended)) set({ heaterChecks: { ...setting('heaterChecks'), [id]: [...list, { time: check.ended, target: check.target, kp: cfgOf(id).pid_kp ?? null, ...found }].slice(-6) } });
  }
}
on('run', remember);

function watch(ctx, draw) {
  let look = '';
  const changed = () => { const now = [locked(), S.klippy, S.status.configfile?.save_config_pending].join(); if (now !== look) { look = now; draw(); } };
  for (const e of ['config', 'settings', 'run', 'refreshed']) ctx.on(e, draw);
  ctx.on('status', changed); ctx.on('klippy', changed); ctx.on('measuring', changed);
}

// The end of a job, wherever it is told.
const ended = (id) => new Promise((ok) => {
  const look = () => { const j = S.jobs.find((x) => x.id === id); if (j && j.state !== 'running') { stop.forEach((f) => f()); ok(j); } };
  const stop = ['job', 'refreshed'].map((e) => on(e, look));
});
// Shows the lines that change, then writes them. Returns whether it did.
// With `restart` Klipper starts again, and the old lines come back if it does not accept the new ones.
export async function keep(section, values, restart) {
  const still = sameprinter();
  try {
    const { lines, mark, lost } = await api('tune', { section, values, restart });
    if (!still()) return false;
    if (!lines.length) { toast(t('tune.already')); return true; }
    const yes = await dialog(t(restart ? 'tune.save_restart' : 'tune.save'), [h('p', {}, t('tune.save_text')), [...new Set(lines.map((l) => l.file))].map((file) => h('div', {}, h('strong', {}, file),
      h('pre', { class: 'diff' }, lines.filter((l) => l.file === file).map((l) => h('span', { class: l.line[0] === '-' ? 'out' : 'in' }, h('i'), `${l.line[0]} ${l.line.slice(1)}`))))),
      lost?.length > 0 && note('warn', t('tune.lost', { list: lost.map((x) => `[${x}]`).join(', ') }))],
    [{ label: t('ui.cancel'), value: false }, { label: t(restart ? 'tune.save_restart' : 'ui.save'), value: true, kind: 'main' }]);
    if (!yes || !still()) return false;
    const { job } = await api('tune', { section, values, action: 'apply', mark, restart, lost });
    if (job) {
      toast(t('tune.restarting'));
      const end = await ended(job.id);
      if (end.state !== 'done') { if (still()) go(`#/job/${job.id}`); return false; }
    }
    if (still()) toast(t('tune.saved'), 'good');
    return still();
  } catch (err) { showError(err); return false; }
}

const field = (label, el, hint) => h('label', { class: 'field' }, h('span', {}, label), el, hint && h('small', {}, hint));
// Kept as it was typed; `read` makes a number of it.
const number = (value, opts, oninput) => h('input', { type: 'number', step: 'any', value: String(value ?? ''), ...opts, oninput: (e) => oninput(e.target.value) });
const read = (raw) => (raw === '' || raw == null ? NaN : +raw);
const choice = (ids, value, pick) => ids.length > 1 && field(t('tune.which'), h('select', { onchange: (e) => pick(e.target.value) }, ids.map((id) => h('option', { value: id, selected: id === value }, name(id)))));
const head = (id, title, source, ...content) => page(title, null, h('a', { class: 'btn', href: '#/calibrate' }, icon('left', 16), t('calibrate.all')), trail(id), ...content,
  h('div', {}, h('a', { href: `https://www.klipper3d.org/${source}.html`, target: '_blank', rel: 'noopener noreferrer', class: 'btn' }, icon('link', 16), t('calibrate.source'))));
const facts = (...pairs) => h('div', { class: 'row between' }, pairs.filter(Boolean).map(([label, value, unit]) => h('div', {}, h('div', { class: 'big' }, value, unit && h('small', {}, ` ${unit}`)), h('small', {}, label))));

// ---- heaters ---------------------------------------------------------------------------
export async function pid(ctx, guide) {
  if (!heaters().length) return head('pid', guide.title, 'Config_checks', note('warn', t('tune.no_heater')));
  let id = heaters().includes(current()?.id) ? current().id : heaters().find((x) => x === 'extruder') || heaters()[0];
  const wish = {}; let fan = '0';
  const suggested = () => ({ heater_bed: 60 }[id] || (id.startsWith('extruder') ? 210 : 50));
  const target = () => wish[id] ?? suggested();
  const top = () => (cfgOf(id).max_temp || 300) - 10;     // PID_CALIBRATE goes past its target
  const form = h('section', { class: 'panel' }); const curve = h('section', { class: 'panel' }); const found = h('div', { class: 'stack' }); const past = h('section', { class: 'panel' });
  let place = null;       // where the values are; without it nothing can be saved
  async function locate() {
    const asked = id;
    try { const r = await api(`tune?section=${encodeURIComponent(asked)}&options=control,pid_kp,pid_ki,pid_kd`); if (asked === id) place = r; } catch { if (asked === id) place = null; }
    if (ctx.alive()) draw();
  }

  async function start(kind) {
    const goal = read(target()); const on = id;
    if (!(goal <= top() && goal >= 30)) { toast(t('calibrate.range', { min: 30, max: num(top()) }), 'bad'); return; }
    if (!await confirm(t(kind === 'pid' ? 'tune.pid_question' : 'tune.check_question', { name: name(on), temp: num(goal) }), { yes: t('ui.run') }) || locked()) return;
    launch({ kind, id: on, target: goal, fan: on.startsWith('extruder') ? Math.min(100, Math.max(0, read(fan) || 0)) : 0 });
  }
  async function save(values) {
    const on = id; const still = sameprinter();
    try {
      if (place.write) {
        if (await keep(on, { control: 'pid', ...values }, true)) finished('pid');
      } else if (await saveConfig({ [on]: values }, t('calibrate.question_save', { code: 'SAVE_CONFIG' }))) finished('pid');
    } catch (err) { showError(err); }
  }

  function drawForm() {
    const cfg = cfgOf(id); const run = current(); const here = run?.id === id && run.kind !== 'feed';
    update(form, choice(heaters(), id, (x) => { id = x; place = null; draw(); locate(); }) || h('h2', {}, name(id)),
      facts([t('tune.now'), num(temp(id), 1), '°C'], [t('tune.power'), num((S.status[id]?.power || 0) * 100), '%']),
      h('p', { class: 'dim' }, t('tune.control'), ': ', cfg.control === 'watermark' ? t('tune.on_off') : ['PID', cfg.pid_kp != null && `, Kp ${num(cfg.pid_kp, 3)}, Ki ${num(cfg.pid_ki, 3)}, Kd ${num(cfg.pid_kd, 3)}`]),
      h('div', { class: 'tiles', style: { '--tile': '170px', 'row-gap': 'var(--gap)' }, 'data-v': id }, field(t('tune.target'), number(target(), { min: 30, max: top(), disabled: !!run }, (v) => { wish[id] = v; }), t('tune.target_hint')),
        id.startsWith('extruder') && 'fan' in S.status && field(t('tune.fan'), number(fan, { min: 0, max: 100, step: 5, disabled: !!run }, (v) => { fan = v; }), t('tune.fan_hint'))),
      cfg.control === 'watermark' && id !== 'extruder' && note('warn', t('tune.relay')),
      h('div', { class: 'row' }, button(t('tune.check'), () => start('check'), { icon: 'eye', disabled: locked(), v: id }), button(t('tune.pid'), () => start('pid'), { icon: 'play', kind: 'main', disabled: locked(), v: id })),
      h('small', { class: 'dim' }, t('tune.check_text')),
      waits(here), here && note('', t(run.kind === 'pid' ? 'tune.pid_running' : 'tune.check_running'), run.kind === 'check' && h('div', { class: 'row' }, button(t('tune.stop'), () => launch({ action: 'stop' }), { icon: 'stop', kind: 'small' }))));
  }
  let drawn = 0;
  function drawCurve() {
    const run = current(); const here = run?.id === id && run.kind !== 'feed';
    const last = here ? run : ['check', 'pid'].map((k) => result(id, k)).filter(Boolean).sort((a, b) => b.since - a.since)[0];
    curve.hidden = !last || last.points.length < 2;
    if (curve.hidden || (here && Date.now() - drawn < 1800)) return;
    drawn = Date.now();
    const [first] = last.points[0]; const [end] = last.points[last.points.length - 1];
    put(curve, h('header', {}, h('h2', {}, t(last.kind === 'pid' ? 'tune.pid' : 'tune.check')), here && h('span', { class: 'tag live' }, t('job.running'))),
      lineChart({ xLabel: t('tune.time'), yLabel: '°C', xUnit: 's', yUnit: '°C', height: 280, xFormat: (v) => num(v), yFormat: (v) => num(v, 1), series: [
        { name: t('tune.temperature'), color: 'var(--s1)', points: last.points.map(([s, v]) => [s, v]) },
        { name: t('tune.target'), color: 'var(--ink-2)', dash: true, thin: true, points: [[first, last.target], [end, last.target]] },
        { name: t('tune.power'), color: 'var(--s2)', thin: true, share: true, points: last.points.map(([s, , p]) => [s, p]) }] }));
  }
  function drawResult() {
    const tuned = result(id, 'pid'); const cfg = cfgOf(id);
    const used = tuned?.pid && PID.every((k) => Math.abs((cfg[k] ?? NaN) - tuned.pid[k]) < 1e-3);
    const going = current()?.id === id;      // then the last failure is history
    update(found, !going && failure(tuned), !going && failure(result(id, 'check')),
      tuned?.pid && h('section', { class: 'panel' }, h('header', {}, h('h2', {}, t('tune.found')), used && h('span', { class: 'tag good' }, t('tune.in_use'))),
        h('table', {}, h('thead', {}, h('tr', {}, ['', 'Kp', 'Ki', 'Kd'].map((x) => h('th', {}, x)))), h('tbody', {},
          cfg.pid_kp != null && !used && h('tr', {}, h('td', {}, t('tune.old')), ['pid_kp', 'pid_ki', 'pid_kd'].map((k) => h('td', {}, num(cfg[k], 3)))),
          h('tr', {}, h('td', {}, t('tune.new')), ['pid_kp', 'pid_ki', 'pid_kd'].map((k) => h('td', {}, h('strong', {}, num(tuned.pid[k], 3))))))),
        !used && [place?.outside.length > 0 && h('p', { class: 'dim' }, t('tune.outside', { file: place.outside.join(', ') })),
          h('div', { class: 'row' }, button(t('tune.save_restart'), () => save(tuned.pid), { kind: 'main', disabled: locked() || !place, v: `${id} ${JSON.stringify([tuned.pid, place])}` })), h('small', { class: 'dim' }, t('tune.then_check'))]));
    const list = [...(setting('heaterChecks')[id] || [])].reverse();
    past.hidden = !list.length;
    const cell = (v, digits, unit) => h('td', {}, v == null ? '–' : `${num(v, digits)} ${unit}`);
    update(past, h('h2', {}, t('tune.checks')), h('div', { class: 'table-scroll', style: { 'white-space': 'nowrap' } }, h('table', {}, h('thead', {}, h('tr', {}, ['when', 'target', 'rise', 'overshoot', 'swing', 'offset'].map((k) => h('th', { title: t(`tune.${k}_hint`) }, t(`tune.${k}`))), h('th', {}, 'Kp'))),
      h('tbody', {}, list.map((c) => h('tr', {}, h('td', {}, ago(c.time)), cell(c.target, 0, '°C'), cell(c.rise, 0, 's'), cell(c.overshoot, 1, '°C'), h('td', {}, `± ${num(c.swing, 1)} °C`), cell(c.offset, 1, '°C'), h('td', {}, c.kp == null ? '–' : num(c.kp, 1))))))),
    list[0] && h('small', {}, t(list[0].swing > 1 || (list[0].overshoot || 0) > 5 ? 'tune.check_bad' : 'tune.check_good')));
  }
  function draw() { drawForm(); drawCurve(); drawResult(); }
  remember(); watch(ctx, draw); draw(); locate(); ctx.on('config', locate);
  ctx.on('run_point', () => { if (current()?.id === id) drawCurve(); });
  let seen = 0; ctx.on('status', (d) => { if (d[id] && Date.now() - seen > 1000) { seen = Date.now(); drawForm(); } });
  return head('pid', guide.title, 'Config_checks', guide.warnings && note('warn', guide.warnings), h('div', { class: 'split turned' }, form, h('div', { class: 'stack' }, curve, found, past)));
}

// ---- how far the extruder really feeds ----------------------------------------------------
// Set while Klipper runs, so its configuration does not show it before the next start.
let turned = null;
const distance = (id) => (turned?.still() && turned.config === S.config && turned[id]) || cfgOf(id).rotation_distance || 0;
export function extruder(ctx, guide) {
  const list = extruders();
  if (!list.length) return head(guide.id, guide.title, 'Rotation_Distance', note('warn', t(heaters().length ? 'error.tune_no_stepper' : 'tune.no_heater')));
  let id = list.includes(current()?.id) ? current().id : list[0];
  let heat = '210'; let before = '70'; let after = '';
  const asked = () => Math.min(50, Math.floor(cfgOf(id).max_extrude_only_distance ?? 50));
  const warm = () => S.status[id]?.can_extrude && S.status[id].target > 0 && temp(id) >= S.status[id].target - 4;
  const box = h('ol', { class: 'steps' }); const bar = h('i'); const meter = h('div', { class: 'meter' }, bar); const answer = h('div', { class: 'stack' });
  // Only a feed that ended well can be measured, with the distance Klipper used for it.
  const last = () => { const r = result(id, 'feed'); return r && !r.error && r.since > setting('fed') ? r : null; };

  async function push() {
    const on = id;
    if (!await confirm(t('tune.feed_question', { mm: asked() }), { yes: t('ui.run') }) || locked() || !warm()) return;
    after = ''; launch({ kind: 'feed', id: on });
  }
  const use = async (on, r, v) => {
    const still = sameprinter();
    try { await gcode(`SET_EXTRUDER_ROTATION_DISTANCE EXTRUDER=${on} DISTANCE=${plain(v)}`); } catch (err) { showError(err); return; }
    if (still()) { turned = { still, config: S.config, [on]: v }; done(r); }
  };
  const done = (r) => { set({ fed: r.since }); after = ''; draw(); };       // the next sum needs a new feed
  async function save(on, r, v) {
    if (!await keep(on, { rotation_distance: +plain(v) })) return;
    finished(guide.id); await use(on, r, v);
  }

  function drawAnswer() {
    const r = last(); const on = id;
    const sum = r && feed({ before: read(before), after: read(after), asked: r.asked, distance: r.distance });
    update(answer, sum && facts([t('tune.fed'), num(sum.real, 1), 'mm'], [t('tune.error'), `${sum.error > 0 ? '+' : ''}${num(sum.error * 100, 1)}`, '%'], [t('tune.new_distance'), num(sum.distance, 4)]),
      sum?.odd && note('warn', t('tune.odd')),
      sum && Math.abs(sum.error) < 0.01 && note('good', t('tune.feed_good')),
      sum && h('div', { class: 'row' }, button(t('tune.try'), () => use(on, r, sum.distance), { disabled: locked(), v: `${on} ${sum.distance}` }), button(t('tune.save'), () => save(on, r, sum.distance), { kind: 'main', disabled: locked(), v: `${on} ${sum.distance}` })),
      h('small', { class: 'dim' }, t('tune.old_distance', { value: num(r?.distance ?? distance(id), 4) })));
  }
  function draw() {
    const run = current(); const feeding = run?.kind === 'feed' && run.id === id;
    bar.style.width = `${feeding ? Math.min(1, (Date.now() / 1000 - run.since) / run.asked) * 100 : 0}%`;
    const step = (key, vars, ...content) => h('li', { class: 'live', 'data-step': key }, h('div', { class: 'stack tight live' }, h('h3', {}, t(`tune.${key}`)), h('p', {}, t(`tune.${key}_text`, vars)), content));
    update(box,
      step('heat', {}, choice(list, id, (x) => { id = x; after = ''; draw(); }), field(`${t('tune.target')} (°C)`, number(heat, { min: 150, max: (cfgOf(id).max_temp || 300) - 5 }, (v) => { heat = v; })),
        h('div', { class: 'row' }, button(t('tune.heat_on'), () => { if (read(heat) > 0) gcode(`SET_HEATER_TEMPERATURE HEATER=${short(id)} TARGET=${read(heat)}`).catch(showError); }, { icon: 'thermal', disabled: locked(), v: id }),
          S.status[id]?.target > 0 && button(t('tune.heat_off'), () => gcode(`SET_HEATER_TEMPERATURE HEATER=${short(id)} TARGET=0`).catch(showError), { disabled: feeding || S.klippy !== 'ready', v: id }),
          h('span', { class: `tag ${warm() ? 'good' : ''}` }, `${num(temp(id))} / ${num(S.status[id]?.target || 0)} °C`)), waits(feeding)),
      step('mark', { mm: asked() + 20 }, field(t('tune.before'), number(before, { min: 1, max: 500 }, (v) => { before = v; drawAnswer(); }))),
      step('feed', { mm: asked() }, h('div', { class: 'row' }, button(t('tune.feed_now', { mm: asked() }), push, { icon: 'play', kind: 'main', disabled: locked() || !warm(), v: id }), !warm() && h('small', {}, t('tune.cold'))), feeding && meter, !feeding && failure(result(id, 'feed'))),
      step('measure', {}, last() ? field(t('tune.after'), number(after, { min: 0, max: 500 }, (v) => { after = v; drawAnswer(); })) : h('small', {}, t('tune.feed_first'))));
    drawAnswer();
  }
  watch(ctx, draw); draw();
  let seen = 0; ctx.on('status', (d) => { if (d[id] && Date.now() - seen > 1000) { seen = Date.now(); draw(); } });
  ctx.on('run_point', draw);
  const clock = setInterval(() => { if (current()?.kind === 'feed') draw(); }, 1000); ctx.onLeave(() => clearInterval(clock));
  return head(guide.id, guide.title, 'Rotation_Distance', h('div', { class: 'split' }, h('section', { class: 'panel' }, box), h('section', { class: 'panel' }, h('h2', {}, t('calibrate.result')), answer)));
}

// ---- pressure advance ------------------------------------------------------------------------
const limits = () => { const p = cfgOf('printer'); return p.max_velocity ? `SET_VELOCITY_LIMIT SQUARE_CORNER_VELOCITY=${p.square_corner_velocity ?? 5} ACCEL=${p.max_accel}` : null; };
// The answer counts on any page: the next step is on the page with the files.
let sent = null;
on('gcode_done', (e) => {
  if (!sent || e.script !== sent.script) return;
  const { still, tower } = sent;
  sent = null;
  if (!still()) return;
  if (!e.error) set({ tower: { ...tower, time: Date.now() / 1000 } });
  else if (limits()) gcode(limits()).catch(showError);
});
export function pressure(ctx, guide) {
  const list = extruders();
  if (!list.length) return head(guide.id, guide.title, 'Pressure_Advance', note('warn', t(heaters().length ? 'error.tune_no_stepper' : 'tune.no_heater')));
  let height = '';
  // `tower` is what Klipper was told; `next` is what the next tower would get.
  const tower = () => setting('tower'); const next = { id: list.includes(tower()?.id) ? tower().id : list[0], factor: tower()?.factor || 0.005 };
  const made = () => (tower()?.time && (tower().id || next.id) === next.id ? tower() : null);
  const box = h('ol', { class: 'steps' }); const answer = h('div', { class: 'stack' });
  const value = () => { const v = made() && read(height); return Number.isFinite(v) && v !== null ? Math.round((made().start + v * made().factor) * 1e4) / 1e4 : null; };
  const apply = (on, v) => gcode([`SET_PRESSURE_ADVANCE EXTRUDER=${on} ADVANCE=${plain(v)}`, limits()].filter(Boolean).join('\n')).catch(showError);
  async function prepare() {
    const { id, factor } = next;
    const script = `SET_VELOCITY_LIMIT SQUARE_CORNER_VELOCITY=1 ACCEL=500\nTUNING_TOWER COMMAND="SET_PRESSURE_ADVANCE EXTRUDER=${id}" PARAMETER=ADVANCE START=0 FACTOR=${factor}`;
    if (!await confirm(t('tune.tower_question'), { yes: t('ui.run') }) || locked()) return;
    sent = { script, still: sameprinter(), tower: { id, start: 0, factor } }; height = '';
    gcode(script).catch((err) => { sent = null; showError(err); });
  }
  function drawAnswer() {
    const v = value(); const on = next.id;
    update(answer, facts([t('tune.pa_now'), num(S.status[on]?.pressure_advance ?? 0, 4)], v != null && [t('tune.new'), num(v, 4)]),
      v > 1 && note('warn', t('tune.pa_high')),
      h('div', { class: 'row' }, button(t('tune.try'), () => apply(on, v), { disabled: locked() || v == null, v: `${on} ${v}` }),
        button(t('tune.save'), async () => { if (await keep(on, { pressure_advance: v })) { finished(guide.id); apply(on, v); } }, { kind: 'main', disabled: locked() || v == null, v: `${on} ${v}` })),
      h('small', { class: 'dim' }, t('tune.pa_slicer')));
  }
  function draw() {
    const step = (key, ...content) => h('li', { class: 'live', 'data-step': key }, h('div', { class: 'stack tight live' }, h('h3', {}, t(`tune.${key}`)), h('p', {}, t(`tune.${key}_text`)), content));
    update(box,
      step('slice', h('div', {}, h('a', { class: 'btn small', href: 'https://www.klipper3d.org/prints/square_tower.stl', target: '_blank', rel: 'noopener noreferrer' }, icon('download', 14), 'square_tower.stl'))),
      step('prepare', choice(list, next.id, (x) => { next.id = x; height = ''; draw(); }), field(t('tune.drive'), h('select', { onchange: (e) => { next.factor = +e.target.value; draw(); } }, [[0.005, 'tune.direct'], [0.02, 'tune.bowden']].map(([f, k]) => h('option', { value: String(f), selected: f === next.factor }, t(k))))),
        h('div', { class: 'row' }, button(t('tune.prepare_now'), prepare, { icon: 'play', kind: 'main', disabled: locked(), v: next.id }), made() && h('small', {}, t('tune.prepared', { when: ago(made().time), factor: num(made().factor, 3) }))), waits()),
      step('print', h('div', {}, h('a', { class: 'btn small', href: '/files' }, t('tune.files')))),
      step('height', made() ? field(t('tune.best'), number(height, { min: 0, max: 400 }, (v) => { height = v; drawAnswer(); })) : h('small', {}, t('tune.prepare_first'))));
    drawAnswer();
  }
  watch(ctx, draw); draw();
  let last; ctx.on('status', () => { const now = S.status[next.id]?.pressure_advance; if (now !== last) { last = now; drawAnswer(); } });
  return head(guide.id, guide.title, 'Pressure_Advance', h('div', { class: 'split' }, h('section', { class: 'panel' }, box), h('section', { class: 'panel' }, h('h2', {}, t('calibrate.result')), answer)));
}
