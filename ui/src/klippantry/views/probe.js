// Cartographer, BTT Eddy and Beacon on one page: software, wiring, configuration, calibration.
import { h, go, t, url, icon, button, S, page, note, api, confirm, gcode, isBusy, hasSection, showError, errorText, toast, update } from '../core.js';
import { alphaTag, setupLink } from '../probes.js';
import { setupBoard } from './boards.js';

const forms = {};       // by printer: typed but not applied yet; survives a visit to the store
const outside = (href, text) => h('a', { href, target: '_blank', rel: 'noopener noreferrer' }, text);
const fill = (text, values) => text.replace(/\{(\w+)\}/g, (m, key) => values[key] ?? m);
const numeric = (text) => (String(text ?? '').trim() === '' ? null : Number(String(text).replace(',', '.')));
const pair = (list) => (list || []).join(', ');
const unpair = (text) => (String(text || '').trim() ? String(text).split(/[,;\s]+/).filter(Boolean).map(Number) : undefined);

export default async function probe(ctx, wish) {
  const printer = url('');
  let d = await api('probe');
  if (!ctx.alive()) return null;
  let preview = null; let failed = null; let pending = false;
  const ran = {};         // step id → true or what went wrong
  const sensor = () => d.sensors.find((s) => s.id === form.sensor);
  const solution = () => d.solutions[form.solution];
  const best = (s) => s.solutions.find((id) => d.solutions[id].recommended) || s.solutions[0];

  let form = forms[printer];
  // What a sensor needs is its own: nothing typed for one goes to another.
  function pick(id, wanted) {
    const now = d.setup?.sensor === id ? d.setup : null;
    const s = d.sensors.find((x) => x.id === id);
    form = forms[printer] = { sensor: id, solution: wanted || now?.solution || best(s), typed: false, custom: false, values: {} };
    if (now) {
      const v = now.values;
      Object.assign(form.values, v, { home: '', mesh_min: '', mesh_max: '', address: v.canbus_uuid || v.serial || '' });
      for (const key of now.given || []) form.values[key] = pair(v[key]);
      form.auto = v;
    }
  }
  if (!form || form.sent) pick(form?.sensor || d.setup?.sensor || d.sensors[0].id);
  if (d.solutions[wish] && form.solution !== wish) {
    if (sensor().solutions.includes(wish)) form.solution = wish;
    else pick(d.sensors.find((s) => s.solutions.includes(wish)).id, wish);
  }

  // ---- 1: sensor and software ----------------------------------------------------------
  const changed = () => { preview = null; failed = null; draw(); };
  function software() {
    const s = sensor();
    return [h('label', { class: 'field' }, h('span', {}, t('probe.sensor')), h('select', { name: 'sensor', onchange: (e) => {
      pick(e.target.value); changed();
    } }, d.sensors.map((x) => h('option', { value: x.id, selected: x === s }, x.name)))),
    h('div', { class: 'list', role: 'radiogroup', 'aria-label': t('probe.software') }, s.solutions.map((id) => {
      const x = d.solutions[id]; const entry = S.catalog[x.addon || x.info];
      const install = () => { S.devicePlan = { id: x.addon, skip: true, back: setupLink(id) }; go(`#/plan/${x.addon}`); };
      return h('div', { class: 'row between top' }, h('label', { class: 'check grow' },
        h('input', { type: 'radio', name: 'solution', value: id, checked: id === form.solution, onchange: () => { form.solution = id; changed(); } }),
        h('span', { class: 'stack tight' }, h('span', { class: 'row' }, h('strong', {}, x.name), x.recommended && s.solutions.length > 1 && h('span', { class: 'tag good' }, t('probe.recommended'))),
          h('span', {}, x.text), h('span', { class: 'row' }, outside(x.source, t('probe.manual')), entry && h('a', { href: `#/addon/${entry.id}` }, t('probe.about'))))),
      d.modules[id] ? h('span', { class: 'tag good' }, t(x.addon ? 'store.installed' : 'probe.builtin'))
        : x.addon ? button(t('store.install'), install, { kind: id === form.solution ? 'main small' : 'small', icon: 'download', disabled: isBusy() })
          : h('span', { class: 'tag warn' }, t('probe.old_klipper')));
    }))];
  }

  // ---- 2: mount and connection -----------------------------------------------------------
  const found = () => (S.boards?.items || []).filter((b) => (sensor().can && b.uuid) || (b.path
    && (sensor().devices.includes(b.device?.id) || (sensor().profile && b.state === 'klipper' && b.chip === 'rp2040'))));
  const field = (name, label, more = {}) => h('label', { class: 'field' }, h('span', {}, label),
    h('input', { name, type: 'text', value: String(form.values[name] ?? ''), autocomplete: 'off', spellcheck: false, ...more,
      oninput: (e) => { form.values[name] = e.target.value; preview = null; drawConfig(); } }));
  function connection() {
    const s = sensor(); const parts = [h('p', {}, h('strong', {}, t('probe.mount')), ' ', s.mount)];
    if (s.ask) {
      const boards = d.boards.map((b) => b.split(' ').slice(1).join(' ') || 'mcu');
      form.values.i2c_mcu ||= boards.find((b) => b !== 'mcu') || 'mcu';
      parts.push(h('div', { class: 'tiles', style: { '--tile': '180px' } }, h('label', { class: 'field' }, h('span', {}, t('probe.i2c_mcu')),
        h('select', { name: 'i2c_mcu', onchange: (e) => { form.values.i2c_mcu = e.target.value; preview = null; drawConfig(); } },
          boards.map((b) => h('option', { selected: b === form.values.i2c_mcu }, b)))),
      field('i2c_bus', t('probe.i2c_bus'), { placeholder: 'i2c1_PB6_PB7' })), h('small', {}, t('probe.i2c_hint')));
    } else {
      const list = found(); const address = (b) => b.uuid || b.path;
      const sure = list.filter((b) => sensor().devices.includes(b.device?.id) && !sensor().profile && !b.used_by?.length);
      if (!form.values.address && !form.typed && sure.length === 1 && list.length === 1) form.values.address = address(sure[0]);
      const other = form.typed || (form.values.address && !list.some((b) => address(b) === form.values.address));
      parts.push(h('label', { class: 'field' }, h('span', {}, t('probe.connection')),
        h('select', { name: 'address', onchange: (e) => {
          form.typed = e.target.value === '*'; form.values.address = form.typed ? '' : e.target.value; changed();
        } }, h('option', { value: '', selected: !form.values.address && !other }, t(list.length ? 'probe.choose' : 'probe.not_found')),
        list.map((b) => h('option', { value: address(b), selected: address(b) === form.values.address }, (b.device?.name || b.chip || t('can.board')) + ' · ' + (b.uuid || b.path.split('/').pop()) + (b.used_by?.length ? ` (${t('boards.used', { names: b.used_by.join(', ') })})` : ''))),
        h('option', { value: '*', selected: other }, t('probe.type_it')))),
      other && field('address', t(s.can ? 'probe.address' : 'probe.serial'), { placeholder: '/dev/serial/by-id/usb-…' }));
    }
    parts.push(h('p', {}, h('strong', {}, t('probe.firmware')), ' ', s.firmware.text, ' ', s.firmware.url && outside(s.firmware.url, t('probe.manual'))));
    if (s.profile) parts.push(h('div', {}, button(t('probe.flash'), () => { if (!setupBoard(s.profile)) toast(t('error.job_running'), 'bad'); }, { kind: 'small', disabled: !d.modules[form.solution] || isBusy() })));
    return parts;
  }

  // ---- 3: place --------------------------------------------------------------------------
  // Left empty, the value is worked out from offsets and axis limits.
  const area = (key) => field(key, t(`probe.${key}`), { placeholder: form.auto?.[key] ? pair(form.auto[key]) : t('probe.auto') });
  const places = () => [h('div', { class: 'tiles', style: { 'grid-template-columns': 'repeat(auto-fit, minmax(min(100%, 150px), 1fr))', 'row-gap': 'var(--gap)' } },
    field('x_offset', t('probe.x_offset'), { inputmode: 'decimal' }), field('y_offset', t('probe.y_offset'), { inputmode: 'decimal' })),
  h('small', {}, t('probe.offset_hint')),
  h('details', { open: form.custom, ontoggle: (e) => { form.custom = e.target.open; } }, h('summary', {}, t('probe.area')),
    h('div', { class: 'tiles', style: { '--tile': '150px' } }, area('home'),
      area('mesh_min'), area('mesh_max')),
    h('small', {}, t('probe.area_hint', { x: d.limits ? d.limits.x.join(' … ') : '?', y: d.limits ? d.limits.y.join(' … ') : '?' })))];

  // ---- 4: configuration --------------------------------------------------------------------
  function request(action) {
    const v = form.values; const s = sensor();
    const values = { x_offset: numeric(v.x_offset), y_offset: numeric(v.y_offset), home: unpair(v.home), mesh_min: unpair(v.mesh_min), mesh_max: unpair(v.mesh_max) };
    if (s.ask) for (const key of s.ask) values[key] = String(v[key] || '').trim();
    else {
      const address = String(v.address || '').trim();
      const board = (S.boards?.items || []).find((b) => b.uuid === address);
      if (s.can && /^[0-9a-f]{12}$/i.test(address)) Object.assign(values, { canbus_uuid: address.toLowerCase(), canbus_interface: board?.interface || v.canbus_interface });
      else values.serial = address;
    }
    return { action, sensor: form.sensor, solution: form.solution, values, revision: preview?.revision };
  }
  async function send(action) {
    if (pending) return;
    pending = true;
    const undo = action.endsWith('undo');
    try {
      const result = await api('probe', undo ? { action, revision: preview?.revision } : request(action));
      failed = null;
      if (action === 'apply' || action === 'undo') {
        S.jobBack = { id: result.id, href: setupLink(form.solution) };
        form.sent = true;       // read again from the printer, whatever comes of it
        go(`#/job/${result.id}`);
        return;
      }
      preview = { ...result, undo };
      if (!undo) { form.auto = result.values; form.custom ||= result.problems.some((p) => ['home', 'mesh'].includes(p.code)); }
    } catch (err) { failed = err; preview = null; } finally { pending = false; }
    if (ctx.alive() && !form.sent) { update(place, places()); drawConfig(); }
  }
  const reason = (err) => {
    if (err.code === 'probe_value') err.info.name = t(`probe.${{ canbus_uuid: 'address', canbus_interface: 'address' }[err.info.name] || err.info.name}`);
    return errorText(err);
  };
  function configuration() {
    const locked = isBusy() || pending || !!S.jobs.find((j) => j.state === 'running');
    const parts = [
      h('div', { class: 'row' }, button(t('probe.review'), () => send('preview'), { kind: preview ? '' : 'main', disabled: pending || !d.modules[form.solution] }),
        d.exists && button(t('probe.undo'), () => send('preview_undo'), { icon: 'undo', disabled: pending })),
      !d.modules[form.solution] && h('small', {}, t('probe.install_first')),
      failed && note('bad', reason(failed))];
    if (preview) {
      const blocked = preview.problems.length > 0;
      parts.push(preview.problems.map((p) => note('bad', t(`probe.problem_${p.code}`, p))),
        preview.warnings.map((w) => note('warn', t(`probe.warning_${w.code}`, w))),
        preview.removed.length > 0 && note('', t('probe.replaces', { names: preview.removed.join(', ') })),
        !preview.files.length && h('p', {}, t('probe.no_changes')),
        preview.files.map((f) => h('div', { class: 'stack tight' }, h('strong', {}, f.file, f.new && ` (${t('probe.new_file')})`, f.gone && ` (${t('probe.gone_file')})`),
          h('pre', { class: 'console' }, f.diff.map((line) => h('div', { class: { '+': 'ins', '-': 'err' }[line[0]] || '' }, line || ' '))))),
        preview.files.length > 0 && [h('small', {}, t('probe.apply_hint')),
          h('div', {}, button(t(preview.undo ? 'probe.undo_now' : 'probe.apply'), () => send(preview.undo ? 'undo' : 'apply'), { kind: preview.undo ? 'danger' : 'main', disabled: blocked || locked }))]);
    }
    return parts;
  }

  // ---- 5: calibration ----------------------------------------------------------------------
  const log = h('div', { class: 'console', role: 'log' });
  const answers = h('section', { class: 'panel', hidden: true }, h('h2', {}, t('calibrate.console')), log);
  let running = null;
  let before = false;     // was something waiting to be saved already?
  let active = null;      // the step that was started last
  const run = async (step, script) => {
    const text = t(step.save ? 'calibrate.question_save' : step.contact ? 'probe.question_contact' : step.moves ? 'calibrate.question' : 'probe.question', { code: script.replace(/\n/g, ' · ') });
    if (!await confirm(text, { yes: t('ui.run'), danger: step.contact })) return;
    delete ran[step.id];
    answers.hidden = false;
    log.append(h('div', {}, `> ${script}`));
    running = { id: step.id, script }; active = step.id; before = !!S.status.configfile?.save_config_pending;
    drawSteps();
    gcode(script).catch((err) => { running = null; ran[step.id] = errorText(err); drawSteps(); });
  };
  const paper = () => !!S.status.manual_probe?.is_active;
  let fresh = true;       // false from a restart until the configuration was read again
  const locked = () => !fresh || S.klippy !== 'ready' || isBusy() || !!running || !!S.measuring || paper();
  const jog = (distance) => button((distance > 0 ? '+' : '') + distance, async () => {
    if (distance < -1 && !await confirm(t('probe.jog_down', { mm: -distance }), { danger: true })) return;
    if (locked() || active !== 'free') return;
    running = { id: 'free', script: `G91\nG1 Z${distance} F300\nG90` };
    gcode(running.script).catch((err) => { running = null; showError(err); drawSteps(); }); drawSteps();
  }, { kind: 'small', disabled: locked() || ran.free !== true || active !== 'free' });
  function steps() {
    const x = d.solutions[d.setup.solution]; const v = d.setup.values;
    const values = { home_x: v.home[0], home_y: v.home[1], free_z: Math.min(Math.round((d.limits?.z[1] || 100) / 2), 150) };
    const off = locked();
    const met = (mark) => { const [section, option] = mark.split(':'); return section in d.saved && (!option || d.saved[section].includes(option)); };
    const list = [...x.steps];
    const level = [['quad_gantry_level', 'QUAD_GANTRY_LEVEL'], ['z_tilt', 'Z_TILT_ADJUST'], ['z_tilt_ng', 'Z_TILT_ADJUST']].find(([name]) => hasSection(name));
    const mesh = list.findIndex((step) => step.id === 'mesh');
    if (level) list.splice(mesh, 0, { id: 'level', title: t('probe.level'), text: t('probe.level_text', { name: level[0] }), gcode: `G28\n${level[1]}\nG28`, moves: true, needs: list[mesh].needs });
    const waits = S.status.configfile?.save_config_pending;
    return list.map((step) => {
      const early = step.needs && !met(step.needs);
      const script = fill(step.gcode, values); const saved = (step.done || []).some(met);
      return h('li', {}, h('div', { class: 'stack tight' }, h('div', { class: 'row between top' }, h('div', { class: 'grow stack tight' },
        h('div', { class: 'row' }, h('h3', {}, step.title), saved && h('span', { class: 'tag good' }, t('probe.saved')),
          !saved && ran[step.id] === true && !step.save && !(paper() && active === step.id) && (!step.paper || (waits && !before)) && h('span', { class: 'tag' }, t('probe.ran')),
          (running?.id === step.id || (paper() && active === step.id)) && h('span', { class: 'tag live' }, t('job.running')),
          step.contact && h('span', { class: 'tag warn' }, t('probe.contact')), step.moves && !step.contact && h('span', { class: 'tag' }, t('calibrate.moves'))),
        h('p', {}, step.text), h('code', {}, script.split('\n').map((line, i) => [i > 0 && h('br'), line]))),
      button(t('ui.run'), () => run(step, script), { icon: 'play', kind: saved || step.optional ? 'small' : 'main small', disabled: off || early || (step.save && waits === false), title: early ? t('probe.early') : null })),
      step.jog && h('div', { class: 'row' }, h('span', {}, 'Z'), [-5, -1, 1, 5, 20].map(jog), h('small', {}, t('probe.jog'))),
      typeof ran[step.id] === 'string' && note('bad', ran[step.id])));
    });
  }

  const first = h('div', { class: 'stack' }); const plug = h('div', { class: 'stack' }); const place = h('div', { class: 'stack' });
  const config = h('div', { class: 'stack' }); const calibration = h('section', { class: 'panel' }); const facts = h('section', { class: 'panel' });
  function drawConfig() { update(config, configuration()); }
  function drawSteps() {
    const mine = d.setup && d.setup.solution === form.solution && d.setup.sensor === form.sensor;
    update(calibration, h('h2', {}, t('probe.calibrate')), mine && d.stale ? note('warn', t('probe.edited')) : mine
      ? [S.klippy !== 'ready' && note('warn', t('probe.not_ready')), h('p', {}, t('probe.order')), h('ol', { class: 'steps' }, steps()), note('', d.solutions[d.setup.solution].after)]
      : h('p', { class: 'dim' }, t('probe.apply_first')));
  }
  function draw() {
    update(first, software()); update(plug, connection()); update(place, places()); drawConfig(); drawSteps();
    update(facts, h('h2', {}, t('probe.now')), h('ul', { class: 'plain' }, d.probes.length ? d.probes.map((p) => h('li', {}, h('code', {}, `[${p.section}]`), h('small', {}, ` ${p.file}`))) : h('li', { class: 'dim' }, t('ui.nothing'))));
  }
  async function reload() {
    if (!ctx.alive()) return;
    try { const now = await api('probe'); if (ctx.alive() && S.klippy === 'ready') { d = now; fresh = true; draw(); } } catch { if (ctx.alive() && S.klippy === 'ready') setTimeout(reload, 3000); }
  }
  ctx.on('gcode', (line) => { if (/^(B|T\d*):/.test(line)) return; answers.hidden = false; log.append(h('div', { class: line.startsWith('!!') ? 'err' : '' }, line.replace(/^\/\/ /gm, ''))); log.scrollTop = log.scrollHeight; });
  ctx.on('gcode_done', (e) => {
    if (!running || e.script !== running.script) return;
    const { id } = running; running = null;
    // The connection ends with the restart; that is no mistake. A paper test goes on after its command.
    if (e.error) ran[id] = /^SAVE_CONFIG/.test(e.script) && S.klippy !== 'ready' ? false : e.error;
    else ran[id] = true;
    drawSteps();
  });
  let state = S.klippy; let busy = isBusy(); let look = '';
  ctx.on('klippy', () => {
    if (state === S.klippy) return;
    state = S.klippy;
    if (state !== 'ready') { fresh = false; running = active = null; for (const id of Object.keys(ran)) if (ran[id] === true) delete ran[id]; } else reload();
    drawSteps();
  });
  ctx.on('status', () => {
    if (busy !== isBusy()) { busy = isBusy(); draw(); }
    const now = [paper(), S.status.configfile?.save_config_pending].join();
    if (now !== look) { look = now; drawSteps(); }
  });
  let seen = '';
  ctx.on('boardState', () => { const now = found().map((b) => b.key).join(); if (now !== seen && !sensor().ask) { seen = now; if (!plug.contains(document.activeElement)) update(plug, connection()); } });
  let job = null;
  const jobs = () => { const now = S.jobs.some((j) => j.state === 'running'); if (now !== job) { job = now; draw(); } };
  ctx.on('job', jobs); ctx.on('refreshed', jobs);
  draw();
  const part = (key, box) => h('li', {}, h('div', { class: 'stack' }, h('h2', {}, t(key)), box));
  return page(t('probe.title'), null, [alphaTag(), h('a', { class: 'btn', href: '#/calibrate' }, icon('left', 16), t('calibrate.all'))],
    note('warn', t('probe.alpha_text')),
    h('div', { class: 'split' }, h('div', { class: 'stack' },
      h('section', { class: 'panel' }, h('ol', { class: 'steps' }, part('probe.step_software', first), part('probe.step_connection', plug), part('probe.step_place', place), part('probe.step_config', config))),
      calibration),
    h('div', { class: 'stack' }, facts, answers)));
}
