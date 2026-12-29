// One USB list for the whole host. A configuration belongs to the selected printer.
import { h, put, t, ct, on, api, url, S, sameprinter, go, button, sureButton, note, errorText, showError, copyText, isBusy, loadLanguage, setRouter, date, toast, emit, update } from '../core.js';
import { commented, deviceRows, occurrence, ours, printing, recovery, restart, running, mark } from './missing.js';
import { use, watchBoards } from '../live.js';
import { updateOf } from '../updates.js';
import { boardPicture, buttonSteps } from '../boardpic.js';
import { terminal, waiting } from '../term.js';
import { alphaTag, setupLink } from '../probes.js';

const choice = (b) => b.device?.options?.find((o) => o.id === b.choice);
const onCan = (b) => b?.bus === 'can';
const kbit = (speed) => speed >= 1e6 ? speed / 1e6 + ' Mbit/s' : speed / 1000 + ' kbit/s';
const label = (b) => onCan(b) ? t('can.board') + ' · ' + t(`boards.state_${b.state}`) : choice(b)?.name || b.device?.name || [b.manufacturer, b.product, b.chip && b.chip !== b.product && b.chip.toUpperCase()]
  .filter(Boolean).join(' ') || t(`boards.state_${b.state}`);
const switchedOff = (data, b) => data.off.some((m) => (b.uuid || b.path)?.endsWith(m.path));
const available = (b) => !!b.device || b.state === 'klipper' || !b.used_by.length;
const BOOT = ['dfu', 'katapult', 'rp2040', 'rp2350'];
const identity = (b) => onCan(b) ? b.interface + ' · ' + b.uuid : b.path || [b.device && b.product, b.usb, b.serial, b.port].filter(Boolean).join(' · ');
const snoozed = new Set();
const later = (key) => {
  snoozed.add(key);
  try { sessionStorage.setItem(`kp-board-${key}`, '1'); } catch { /* private browsing */ }
};
function skipped(key) {
  if (snoozed.has(key)) return true;
  try { return !!sessionStorage.getItem(`kp-board-${key}`); } catch { return false; }
}

// Sensors the probe set-up knows.
const PROBE_STEPS = { cartographer: 'cartographer', beacon: 'beacon', eddy: 'eddy' };
let wizard;
const same = (a, b) => a && b && a.file === b.file && a.line === b.line;
// A Pico is too common to offer CAN for each of them without a CAN network.
const switchable = (data, m) => /^mcu ./i.test(m.section) && (m.can || data.can.length > 0
  || data.types.some((p) => p.can && !p.mcu.startsWith('rp') && m.path.includes(p.mcu)));
const isUp = (data) => data.can.some((i) => i.up);
let scrollToPanel = false;
let announced;
let told;

function link(target, text, click) {
  return h('a', { href: target, onclick: (event) => {
    event.preventDefault();
    if (click) click(); else go(target);
  } }, text);
}

function reminder(key) {
  toast(link('#/calibrate', t(key), () => {
    const panel = document.getElementById('kp-usb');
    if (panel) panel.scrollIntoView();
    else { scrollToPanel = true; go('#/calibrate'); }
  }));
}

function notifyJob() {
  const cut = S.jobs.find((j) => j.interrupted && j.id !== told && !skipped(j.id));
  if (cut) {
    told = cut.id;
    toast(link('#/job/' + cut.id, t('job.interrupted', { name: cut.title })), 'bad', () => { later(cut.id); api('seen', { id: cut.id }).catch(() => {}); });
  }
  const job = S.jobs.find((j) => j.state === 'running' && j.question);
  if (!job) { announced = null; return; }
  if (announced?.id === job.id && announced.question === job.question) return;
  announced = job;
  toast(link('#/job/' + job.id, t('job.answer', { name: job.title })));
}

export function review(m, action) {
  const data = S.boards;
  if (!data || m.printer !== data.printer || wizard || printing(data) || running(data)) return;
  wizard = recovery(data, m, action, (wait) => {
    if (wait && (m.since || commented(m))) later(occurrence(m));
    wizard.close();
    wizard = null;
    if (wait) emit('boardNext');
  });
}

// The adapter, its network and who is on it. Shown in the panel and when an adapter is plugged in.
let canSpeed = null; let speedFor = () => false;        // chosen for this printer, also after the next redraw
function canNetwork(data, redraw, leave, pick) {
  const adapters = data.items.filter((b) => b.state === 'can');
  const down = data.can.filter((i) => !i.up);
  const locked = data.busy || isBusy() || running(data);
  const setUp = (missing) => {
    let speed = speedFor() && data.speeds.includes(canSpeed) ? canSpeed : data.speeds[0];
    const line = h('code', {});
    const command = () => `sudo ${data.setup} ${speed}`;
    const show = () => { line.textContent = command(); };
    show();
    return h('div', { class: 'stack tight' }, note('', t(missing ? 'can.no_network' : 'can.is_down')),
      h('label', { class: 'field' }, h('span', {}, t('can.speed')), h('select', { onchange: (e) => {
        speed = canSpeed = data.speeds[e.target.selectedIndex]; speedFor = sameprinter();
        show();
      } }, data.speeds.map((v) => h('option', { selected: v === speed }, kbit(v))))),
      h('small', {}, t('can.same_speed')), line,
      h('div', { class: 'row' }, button(t('boards.copy'), () => copyText(command())),
        S.terminal && button(t('nav.terminal'), () => { leave?.(); go('#/terminal'); })));
  };
  const search = async (event, name) => {
    const it = event.currentTarget; const still = sameprinter();
    it.disabled = true;
    const before = it.textContent;
    it.textContent = t('can.searching');
    try {
      const answer = await api('boards/search', { interface: name });
      if (!still()) return;
      Object.assign(data, answer);
      S.boards = data;
      emit('boardState');
      const found = data.items.filter((b) => onCan(b) && b.interface === name && !b.used_by.length).length;
      redraw?.();
      toast(t(found ? 'can.found' : 'can.nobody', { n: found }));
    } catch (err) { it.disabled = false; it.textContent = before; showError(err); }
  };
  return [data.can.map((i) => h('div', { class: 'row between' },
    h('div', { class: 'stack tight grow' }, h('strong', {}, i.name),
      h('small', {}, [i.speed && kbit(i.speed), i.bridge && t('can.is_bridge'), t(i.up ? 'can.up' : 'can.down')].filter(Boolean).join(' · ')),
      i.up && i.state && i.state !== 'ERROR-ACTIVE' && note('warn', t('can.bad', { state: i.state })),
      i.up && +i.queue < 128 && h('small', {}, t('can.queue', { n: i.queue }))),
    i.up && button(t('can.search'), (e) => search(e, i.name), { kind: 'small', disabled: locked }))),
  pick && data.items.filter((b) => onCan(b) && !b.used_by.length).map((b) => h('div', { class: 'row between' },
    h('div', { class: 'stack tight grow' }, h('strong', {}, label(b)), h('code', {}, identity(b))),
    button(t('boards.setup'), () => pick(b), { kind: 'small', disabled: locked }))),
  (down.length > 0 || adapters.length > data.can.length) && setUp(!down.length),
  data.can.some((i) => i.up) && h('small', {}, t('can.hint'))];
}

// Controllers whose firmware is not of Klipper's version, after an update of Klipper.
export function oldBoards(answer) {
  return h('div', { class: 'list' }, answer.boards.map((b) => h('div', { class: 'row between' },
    h('div', { class: 'stack tight grow' }, h('strong', {}, '[' + b.section + ']'), h('small', {}, `${b.version} → ${answer.host}`),
      !b.key && h('small', {}, t('boards.by_hand'))),
    b.key && button(t('boards.update_firmware'), () => {
      const board = S.boards?.items.find((i) => i.key === b.key);
      if (board) open(S.boards, board);
    }, { kind: 'main' }))));
}

export function boardAttention() {
  const data = S.boards;
  if (!data) return [];
  return [deviceRows(data, review), data.items.filter((b) => skipped(b.key) && !b.configured
    && !b.ignored && !b.device?.quiet && !data.off.some((m) => b.path?.endsWith(m.path))).map((b) =>
    button(t('boards.not_setup', { name: label(b) }), () => open(data, b), { kind: 'small', disabled: data.busy || running(data), v: mark(data, b) }))];
}

// Mounted beside the other dialogs in App.vue, including on Mainsail pages.
export function listen(options) {
  let alive = true; let timer; let data; let starting = false; let revision = 0;
  setRouter(options.go);
  watchBoards(true);

  function check(change) {
    if (!data || !alive) return;
    Object.assign(data, change);
    if (change) revision++;
    S.boards = data;
    emit('boardState');
    if (wizard?.recovery) { wizard.update(data); if (wizard) return; }
    if (!wizard && !printing(data) && !running(data)) {
      const missing = ours(data, 'missing').find((m) => !skipped(occurrence(m)));
      if (missing) { review(missing); return; }
      for (const m of [...ours(data, 'back'), ...ours(data, 'off').filter((d) => d.connected)]) {
        if (skipped(occurrence(m))) continue;
        // Just plugged in and already in the configuration: ask at once.
        if (commented(m) && data.items.some((b) => b.prompt && !b.ignored && b.path?.endsWith(m.path))) { review(m, 'on'); return; }
        later(occurrence(m));
        toast(h('span', {}, t(commented(m) ? 'boards.known_title' : 'boards.back', m), ' ', m.marker
          ? button(t('boards.on'), () => review(m, 'on'))
          : S.klippy !== 'ready' && button(t('boards.restart'), () => restart(m))));
      }
    }
    if (isBusy() || data.busy) { wizard?.pause(); return; }
    if (wizard) { wizard.update(data); return; }
    if (running(data)) return;
    const board = data.items.find((b) => b.prompt && !b.configured && !b.ignored && !skipped(b.key)
      && !data.off.some((m) => m.path === b.path || b.path?.endsWith(m.path)));
    if (board) open(data, board, check);
  }

  async function load() {
    const mine = ++revision;
    try {
      const fresh = await api('boards');
      if (!alive || mine !== revision || !fresh.items) return;
      data = fresh;
      notifyJob();
      check();
    } catch { /* the service may be offline */ }
  }

  function disconnected() {
    revision++;
    data = S.boards = null;
    wizard?.close();
    emit('boardState');
  }
  function retry() {
    disconnected();
    clearTimeout(timer);
    timer = setTimeout(start, 10000);
  }
  async function start() {
    if (!alive || starting) return;
    starting = true;
    clearTimeout(timer);
    try {
      const session = await api('session');
      if (!alive) return;
      if (!session.logged_in) { retry(); return; }
      await loadLanguage(options.language);
      if (!alive) return;
      await use(options.path);
      if (alive) await load();
    } catch { if (alive) retry(); } finally { starting = false; }
  }

  const ends = [on('boards', check), on('login', start), on('login_needed', retry),
    on('lost', disconnected), on('connected', load), on('refreshed', load),
    on('installed', () => check()), on('updates', () => check()),
    on('boardNext', () => check()), on('klippy', () => check()),
    on('job', (j) => { notifyJob(); if (j.state === 'running') check(); else load(); }),
    on('status', (d) => { if (d.print_stats?.state) check(); })];
  start();
  return () => {
    alive = false;
    clearTimeout(timer);
    ends.forEach((end) => end());
    disconnected();
    watchBoards(false);
  };
}

export function boardPanel(ctx) {
  const panel = h('section', { class: 'panel boards', id: 'kp-usb' });
  async function unignore(key) {
    try {
      snoozed.delete(key);
      try { sessionStorage.removeItem('kp-board-' + key); } catch { /* private browsing */ }
      await api('boards/ignore', { key, ignored: false });
    } catch (err) { showError(err); }
  }
  function draw() {
    const data = S.boards;
    if (!data) { update(panel, h('h2', {}, t('boards.title'))); return; }
    const disabled = data.busy || isBusy() || running(data);
    const items = data.items.filter((b) => !b.ignored);
    const offButton = (m) => button(t('boards.off'), () => review(m, 'off'), { disabled: printing(data) || running(data), kind: 'small' });
    const change = (m) => switchable(data, m) && button(t('can.change'), () => open(data, null, null, m), { kind: 'small', disabled });
    update(panel, h('header', { 'data-v': mark(data) }, h('h2', {}, t('boards.title')),
      button(t('boards.add'), () => open(data), { disabled, kind: 'small' })),
    data.busy && !isBusy() && !data.printing.length && note('', t('boards.silent')),
    h('div', { class: 'list' }, deviceRows(data, review),
      !items.length && h('p', { class: 'dim' }, t('boards.none')),
      items.map((b) => h('div', { class: 'row between', 'data-v': mark(data, b) },
        h('div', { class: 'stack tight grow' }, h('strong', {}, label(b)), h('code', {}, identity(b)),
          h('small', {}, !onCan(b) && (b.detected || t(`boards.state_${b.state}`)), b.used_by.length > 0 && ' · ' + t('boards.used', { names: b.used_by.join(', ') }))),
        // What is set up, or switched off, still gets new firmware here.
        available(b) && (!switchedOff(data, b) || b.path) && button(t(b.path && b.state === 'klipper' && (b.used_by.length || switchedOff(data, b)) ? 'boards.update_firmware' : 'boards.setup'),
          () => open(data, b), { disabled, kind: 'small' }))),
      ours(data, 'managed').filter((m) => !printing(data) || !ours(data, 'missing').some((d) => d.file === m.file))
        .map((m) => h('div', { class: 'row between', 'data-v': mark(data, m) }, h('div', { class: 'stack tight grow' },
        h('strong', {}, '[' + m.section + ']'), h('code', {}, m.path)),
      change(m), ours(data, 'used').some((u) => same(u, m)) && offButton(m), button(t('boards.remove'), () => review(m, 'remove'), { disabled: printing(data) || running(data), kind: 'small' }))),
      ours(data, 'used').filter((m) => !ours(data, 'managed').some((o) => same(o, m))).map((m) => h('div', { class: 'row between', 'data-v': mark(data, m) }, h('div', { class: 'stack tight grow' },
        h('strong', {}, '[' + m.section + ']'), h('small', {}, t('boards.before_unplug'))),
      change(m), offButton(m)))),
    (data.can.length > 0 || data.items.some((b) => b.state === 'can')) && h('div', { class: 'list', 'data-v': mark(data, [data.can, data.speeds, data.setup]) },
      h('h3', {}, t('can.title')), canNetwork(data)),
    data.ignored.length > 0 && h('details', { 'data-id': 'ignored' }, h('summary', {}, t('boards.ignored', { n: data.ignored.length })),
      data.ignored.map((b) => h('div', { class: 'row between', 'data-v': b.key }, h('div', { class: 'stack tight' },
        b.name, h('small', {}, b.key, b.date && ' · ' + date(b.date))),
      button(t('boards.unignore'), () => unignore(b.key), { kind: 'small' })))));
  }
  draw();
  ctx.on('boardState', draw);
  if (scrollToPanel) {
    scrollToPanel = false;
    requestAnimationFrame(() => panel.scrollIntoView());
  }
  return panel;
}

// Firmware for a board of a known type, also when nothing is connected yet.
export function setupBoard(id) {
  if (!S.boards) return false;
  open(S.boards, null, null, null, id);
  return !!wizard;
}

// `moving` is the [mcu] whose cable is being changed.
function open(data, first, next, moving, preset) {
  if (wizard || data.busy || isBusy() || running(data)) return;
  const box = h('dialog', { class: 'kp dialog boards', 'aria-labelledby': 'kp-board-title' });
  const title = h('h2', { id: 'kp-board-title' });
  const body = h('div', { class: 'stack' });
  const error = h('div', {});
  const actions = h('div', { class: 'row end' });
  const initial = new Set(data.items.map((b) => b.key));
  let board = first; let type; let job; let pending = false;
  let name = moving?.name || 'toolhead'; let accel = false;
  let term;
  let onBus;      // flashed for CAN, not found there yet
  let dispose = () => {};
  const nameOK = () => /^[A-Za-z][A-Za-z0-9_]{0,30}$/.test(name) && name.toLowerCase() !== 'mcu';
  const finish = () => {
    if (board) {
      later(board.key);
      emit('boardState');
      if (!job) reminder('boards.later_link');
    }
    close();
    next?.();
  };
  function close() {
    dispose();
    off();
    box.close();
    box.remove();
    wizard = null;
  }
  async function ignore() {
    try {
      await api('boards/ignore', { key: board.key, ignored: true });
      reminder('boards.ignore_link');
      if (box.isConnected) {
        board.ignored = true;
        close();
        next?.();
      }
    } catch (err) { put(error, note('bad', errorText(err))); }
  }

  let types = data.types;
  let lastItems = data.items;
  let chips;
  let filter = '';
  let settings = {};
  let info = {};      // what the board itself says about its firmware
  let picked = false; // from here on the type is the user's word, also "none"
  const known = () => types.find((p) => p.id === (preset || board?.suggested));
  type = known();
  const mcu = () => type?.mcu || board?.chip || settings.mcu;
  const fits = (p, b) => {
    const chip = p.mcu || (p === type && settings.mcu);
    const models = chip ? [chip] : p.chips?.map((c) => c.toLowerCase()) || [];
    if (!models.length) return true;
    return b?.state === 'dfu' ? models.some((c) => c.startsWith('stm32')) : !b?.chip || models.includes(b.chip);
  };

  function picker() {
    const list = types.filter((p) => fits(p, board));
    const pick = (id) => {
      picked = true;
      type = list.find((p) => p.id === id);
      filter = '';
      settings = {};
      accel = false;
      put(error);
      update(data, true);
      body.querySelector('.board-select')?.focus();
    };
    const select = h('select', { class: 'board-select', 'aria-label': t('boards.which'), onchange: (e) => pick(e.target.value) });
    function search() {
      const words = filter.toLowerCase().trim().split(/\s+/);
      const matches = list.filter((p) => words.every((word) =>
        [p.name, p.file, p.mcu, ...(p.chips || [])].join(' ').toLowerCase().includes(word)));
      put(select, h('option', { value: '' }, words[0] ? t(matches.length === 1 ? 'boards.match' : 'boards.matches', { n: matches.length, name: matches[0]?.name })
        : t(board?.state === 'klipper' ? 'boards.only' : 'boards.select')),
        matches.map((p) => h('option', { value: p.id, selected: p.id === type?.id }, p.name, p.id === p.file && ' · ' + p.file)));
      return matches;
    }
    search();
    return [h('label', { class: 'field' }, h('span', {}, t('boards.which')),
      h('input', { type: 'search', placeholder: t('boards.filter'), value: filter,
        oninput: (e) => {
          filter = e.target.value;
          if (!type) { search(); return; }
          picked = true;
          type = null;
          settings = {};
          accel = false;
          draw();
          body.querySelector('input[type=search]').focus();
        },
        onkeydown: (e) => {
          if (e.key === 'ArrowDown') { e.preventDefault(); select.focus(); }
          if (e.key === 'Enter' && search().length === 1) pick(select.options[1].value);
        } })), select, type && !picked && !preset && type.id === board?.suggested && h('small', {}, t('boards.suggested')), type?.text && h('details', {}, h('summary', {}, type.file),
      h('pre', { class: 'console' }, type.text))];
  }

  function example() {
    if (!type?.file) return null;
    const file = type.file;
    const content = h('div', { class: 'stack tight' });
    return h('details', { ontoggle: async (e) => {
      if (!e.target.open || content.childElementCount) return;
      try {
        const { text } = await api('boards/files?file=' + encodeURIComponent(file));
        put(content, h('small', {}, t('boards.prefix')),
          button(t('boards.copy_config'), () => copyText(text)), h('pre', { class: 'console' }, text));
      } catch (err) { put(error, note('bad', errorText(err))); }
    } }, h('summary', {}, t('boards.example', { file })), content);
  }

  const field = (change) => h('label', { class: 'field' }, h('span', {}, t('boards.name')),
    h('input', { value: name, maxlength: 31, oninput: (e) => { name = e.target.value; change(); } }),
    h('small', {}, t('boards.name_hint')));

  // An [mcu] this board can take over: only its address changes.
  const mine = () => {
    const lost = ours(data, 'missing').filter((m) => !m.protected);
    const all = [...lost, ...[...ours(data, 'used'), ...ours(data, 'managed')].filter((m) => m.can || m.section === moving?.section)];
    return all.filter((m, i) => /^mcu ./i.test(m.section) && m.path !== (board?.uuid || board?.path) && all.findIndex((o) => same(o, m)) === i);
  };
  let target;     // null: a new section
  let chosen;     // the board the user picked the target for

  // Version and bootloader, once for each board that answers here.
  async function look(here) {
    if (here?.state !== 'klipper' || !here.path || onCan(here) || info.key === here.key) return;
    const mine = info = { key: here.key, busy: true };
    try { Object.assign(mine, await api('boards/look', { key: here.key })); } catch { /* then the user has to know */ }
    mine.busy = false;
    if (box.isConnected && info === mine) draw();
  }

  async function start(action) {
    if (pending) return;
    pending = true;
    body.inert = true;
    put(error, h('p', { class: 'dim', role: 'status' }, t('ui.loading')));
    const params = { key: board?.key, type: type?.id, name };
    if (onCan(board)) settings.connection = 'can';
    if (action === 'connect') Object.assign(params, target, { action, key: board.key });
    else if (action === 'config') params.sections = accel ? Object.keys(type.config) : [];
    else {
      const asked = action !== 'update' && settings.bootloader === 'read';
      Object.assign(params, { action, mcu: mcu(), settings: asked ? { ...settings, bootloader: info.offset } : settings });
    }
    try {
      const result = await api(action === 'connect' ? 'boards/switch' : action === 'config' ? 'boards/config' : 'boards/firmware', params);
      if (!box.isConnected) return;
      body.inert = pending = false;
      put(error);
      job = S.jobs.find((j) => j.id === result.id) || result;
      info = {};
      progress();
      if (job?.state === 'running') {
        const id = job.id;
        const ctx = { alive: () => box.isConnected && job?.id === id && job.state === 'running',
          onLeave: (fn) => { dispose = fn; } };
        term = await terminal(ctx, `pty/job/${id}`);
        if (ctx.alive()) { body.append(term.box); progress(); }
      }
    } catch (err) {
      body.inert = pending = false;
      if (err.code === 'board_tools') err.info.missing = err.info.missing.join(' ');
      put(error, note('bad', errorText(err)));
    }
  }

  const changed = (j) => {
    if (j && job?.id === j.id) { job = j; progress(); }
  };
  const events = on('job', changed);
  const refreshed = on('refreshed', () => changed(S.jobs.find((j) => j.id === job?.id)));
  const off = () => { events(); refreshed(); };
  function progress() {
    if (job.state === 'running') {
      if (!body.querySelector('[role=status]')) {
        const id = job.id;
        put(body, h('strong', { role: 'status' }), h('div', { class: 'question' }));
        put(actions, sureButton(t('job.cancel'), t(job.kind === 'firmware' ? 'boards.stop' : 'job.cancel_question'),
          () => api('cancel', { id }).catch(showError), { danger: true }), button(t('ui.close'), finish));
      }
      put(body.querySelector('.question'), waiting(job, term));
      body.querySelector('[role=status]').textContent = job.step || t('job.running');
      return;
    }
    dispose();
    term = null;
    dispose = () => {};
    if (job.kind === 'firmware' && job.state === 'done' && !job.result) {
      // No serial device to wait for: carry on with the search in this window.
      if (board) { later(board.key); initial.add(board.key); }
      onBus = settings.connection;
      settings = {};
      board = job = null;
      draw();
      return;
    }
    if (job.kind === 'firmware' && job.state === 'done') {
      const found = job.result && data.items.find((b) => b.path === job.result || b.uuid === job.result);
      if (found?.state === 'katapult') settings.bootloader = type.katapult || chips[mcu()].katapult;
      if (found && (onCan(found) || found.chip === mcu()) && !found.used_by.length) {
        if (board) later(board.key);
        board = found;
        job = null;
        draw();
        return;
      }
    }
    if (job.kind === 'build' && job.state === 'done') {
      put(body, note('good', t('job.done_build')),
        h('a', { class: 'btn main', download: job.result, href: url('boards/file?job=' + job.id) },
          t('boards.download', { file: job.result })), type.text && h('pre', { class: 'console' }, type.text));
    } else put(body, note(job.state === 'done' ? 'good' : 'warn', t(job.state === 'done' ? `job.done_${job.kind}` : `job.${job.state}`),
      job.message && h('pre', {}, job.message), job.result && h('code', {}, job.result)));
    put(actions, button(t('boards.log'), () => { const id = job.id; finish(); go(`#/job/${id}`); }), button(t('ui.close'), finish, { kind: 'main' }));
  }

  function config() {
    const list = mine();
    if (chosen !== board.key || target && !list.some((m) => same(m, target))) {
      target = list.find((m) => m.section === moving?.section) || (list.length === 1 && !list[0].can ? list[0] : null);
    }
    const which = list.length > 0 && h('label', { class: 'field' }, h('span', {}, t('can.use_for')),
      h('select', { name: 'target', onchange: (e) => { target = list[e.target.selectedIndex - 1] || null; chosen = board.key; draw(); } },
        h('option', { selected: !target }, t('can.new_mcu')),
        list.map((m) => h('option', { selected: same(m, target) }, t('can.keep_mcu', { name: '[' + m.section + ']' })))));
    if (target) {
      const line = onCan(board) ? data.can_base.split('\n')[1].replace('{uuid}', () => board.uuid)
        .replace('{interface}', () => board.interface === 'can0' ? '' : '\ncanbus_interface: ' + board.interface) : 'serial: ' + board.path;
      return [h('h3', {}, t('boards.preview', { name: data.name })), which,
        h('pre', { class: 'console' }, `[${target.section}]\n- ${target.can ? 'canbus_uuid' : 'serial'}: ${target.path}\n+ ${line.replace('\n', '\n+ ')}`),
        h('small', {}, t('can.kept')), button(t('can.save'), () => start('connect'), { kind: 'main' })];
    }
    const preview = h('pre', { class: 'console' });
    const save = button(t('boards.save'), () => start('config'), { kind: 'main' });
    const change = () => {
      save.disabled = !nameOK();
      const parts = [onCan(board) ? data.can_base : data.base, ...(accel ? Object.entries(type.config).flatMap(([chip, text]) => [text, data.hint.replace('{chip}', chip)]) : [])];
      preview.textContent = (data.header + parts.join('\n\n') + '\n').replaceAll('{name}', () => name).replace('{path}', () => board.path)
        .replace('{uuid}', () => board.uuid).replace('{interface}', () => board.interface === 'can0' ? '' : '\ncanbus_interface: ' + board.interface);
    };
    change();
    return [h('h3', {}, t('boards.preview', { name: data.name })), which, field(change),
      type?.config && h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: accel,
        onchange: (e) => { accel = e.target.checked; change(); } }), t('boards.accel', { chip: Object.keys(type.config).join(', ').toUpperCase() })),
      example(), preview, h('small', {}, t('boards.backup')), save];
  }

  const buttons = () => [type.picture && boardPicture(type.picture),
    !BOOT.includes(board?.state) && type.flash !== 'sd' && !onCan(board) && buttonSteps(type, mcu() || '')];

  function instructions() {
    const chip = mcu() || '';
    const key = type.instructions || (chip.startsWith('stm32') ? 'boards.boot'
      : chip.startsWith('rp') ? 'boards.pico' : 'boards.maker');
    const pages = type.pages || [{ name: t('boards.search'),
      url: 'https://duckduckgo.com/?q=' + encodeURIComponent((type.id === 'other' ? chip : type.name) + ' pinout boot button') }];
    return [type.check && note('', t('boards.check')), !onCan(board) && h('p', {}, t(key)),
      type.can && (onCan(board) || settings.connection === 'can') && note('', t('can.wiring')),
      h('div', { class: 'row' }, pages.map((p) => h('a', { class: 'btn small',
        href: p.url, target: '_blank', rel: 'noopener noreferrer' }, p.name)))];
  }

  function firmware(here) {
    if (!chips) return null;
    const chip = mcu();
    const spec = chips[chip];
    const fields = [];
    let complete = true;
    let unsupported = false;
    function ask(key, options, value, format = String) {
      const label = t(['can', 'can_rx', 'can_tx', 'speed'].includes(key) ? `can.${{ can: 'pins' }[key] || key}` : `boards.${key}`);
      if (value != null) {
        if (!options.includes(value)) unsupported = true;
        fields.push(h('small', {}, label, ' · ', format(value)));
        return;
      }
      // A wrong offset stops a board that runs now. Ask it, or the user, and never suggest one.
      const fallback = key === 'bootloader' && state === 'klipper' ? undefined : spec?.defaults?.[key];
      const hint = options.includes(fallback) && !(key === 'serial' && type.serial?.length);
      const marked = hint && t('boards.default', { value: format(fallback) });
      if (hint) options = [fallback, ...options.filter((v) => v !== fallback)];
      if (!options.length) unsupported = true;
      if (!options.includes(settings[key])) complete = false;
      fields.push(h('label', { class: 'field' }, h('span', {}, label), type.file && hint && h('small', {}, t('boards.not_in_file')),
        h('select', { name: key, onchange: (e) => {
          if (key === 'mcu') settings = {};
          settings[key] = options[e.target.selectedIndex - 1];
          draw();
          body.querySelector(`select[name="${key}"]`)?.focus();
        } }, h('option', { value: '', hidden: hint, disabled: true, selected: settings[key] == null },
          marked ? t('boards.choose_default', { value: marked }) : t('boards.unstated')),
        options.map((v) => h('option', { selected: settings[key] === v }, hint && v === fallback ? marked : format(v))))));
    }
    const state = here?.state;
    const models = Object.keys(chips).filter((c) => (!type.chips?.length || type.chips.includes(c.toUpperCase()))
      && (state !== 'dfu' || c.startsWith('stm32')));
    if (!type.mcu && !board?.chip) ask('mcu', models, null, (c) => c.toUpperCase());
    else fields.push(h('strong', {}, chip.toUpperCase()));
    if (type.manual) return [fields, note('', t('boards.extra'))];
    if (!spec) return [fields, (chip || !models.length) && note('', t('boards.unsupported'))];

    // Over the bus Katapult writes, also when Klipper answers now.
    const bus = onCan(here);
    // Without known pins a finished board with an RP2040 is a USB board.
    const usbOnly = spec.can === 'gpio' && !type.can && !type.bus && type.id !== type.mcu && data.types.some((p) => p.id === type.id);
    const links = usbOnly ? ['usb'] : ['usb', ...(spec.can?.length ? ['can'] : []), ...(spec.bridge?.length ? ['bridge'] : [])];
    // A board in use stays on its cable here. "USB / CAN" in the list changes the configuration too.
    const used = here?.used_by.length > 0;
    if (used && !bus) settings.connection = 'usb';
    const link = bus ? 'can' : links.includes(settings.connection) ? settings.connection : 'usb';
    const reset = (connection) => {
      const { mcu: picked, bootloader, crystal } = settings;
      settings = JSON.parse(JSON.stringify({ mcu: picked, bootloader, crystal, connection }));
      draw();
    };
    if (type.can && !bus && !used) {
      // This board can do both. Ask, never assume.
      const asked = settings.connection;
      fields.push(h('strong', {}, t('can.ask')), h('div', { class: 'row' }, ['usb', 'can'].map((v) =>
        Object.assign(button(t(`can.link_${v}`), () => reset(v), { kind: asked === v ? 'main' : '' }), { ariaPressed: String(asked === v) }))));
      if (!asked) return [fields, h('small', {}, t('can.ask_hint'))];
    } else if (links.length > 1 && !bus && !used) {
      fields.push(h('label', { class: 'field' }, h('span', {}, t('can.connection')),
        h('select', { name: 'connection', onchange: (e) => {
          reset(links[e.target.selectedIndex]);
          body.querySelector('select[name=connection]')?.focus();
        } }, links.map((v) => h('option', { selected: v === link }, t(`can.link_${v}`))))));
    }
    const boot = bus || state === 'katapult' ? type.katapult : type[state] ?? type.bootloader;
    const kib = (v) => v === 'read' ? t('boards.read_offset') : v ? v + ' KiB' : t('boards.zero');
    // The board knows best where its firmware starts. While Klipper uses it, it is asked during the update.
    const says = state === 'klipper' && !bus && spec.bootloader && info.key === here.key;
    const reads = says && (info.offset != null || here.used_by.length > 0) && spec.update.length > 0;
    if (boot != null) delete settings.bootloader;
    if (reads && info.offset != null) {
      settings.bootloader = 'read';
      fields.push(h('small', {}, t('boards.bootloader'), ' · ', kib(info.offset), ' · ', t('boards.read')));
      if (!spec.update.includes(info.offset)) unsupported = true;
    } else if (reads) {
      settings.bootloader ??= 'read';
      ask('bootloader', ['read', ...spec.update], null, kib);
    } else if (spec.bootloader) ask('bootloader', spec.bootloader, boot, kib);
    const offset = settings.bootloader === 'read' ? info.offset ?? spec.update[0] : boot ?? settings.bootloader;
    const before = complete;
    complete = true;
    if (spec.crystal) ask('crystal', spec.crystal, type.crystal, (v) => v === 'internal' ? t('boards.internal') : v + ' MHz');
    const uart = link === 'usb' && (type.serial?.length || spec.usb?.length === 0);
    if (link !== 'usb') {
      const network = data.can.find((i) => i.name === here?.interface);
      if (!network?.bridge) settings.speed ??= network?.speed || data.speeds[0];
      else fields.push(h('small', {}, t('can.bridge_speed')));
      const pins = spec.can === 'gpio';
      if (type.can) fields.push(h('small', {}, t('can.pins'), ' · ', type.can));
      else if (pins) for (const key of ['can_rx', 'can_tx']) ask(key, Array.from({ length: 30 }, (_, i) => i), null, (v) => 'gpio' + v);
      else ask('can', spec[link], null);
      if (pins && settings.can_rx != null && settings.can_rx === settings.can_tx) complete = false;
      ask('speed', data.speeds, null, kbit);
    } else if (uart) ask('serial', (spec.serial || []).filter((v) => !type.serial?.length || type.serial.includes(v)));
    else if (spec.usb) ask('usb', spec.usb, type.usb);
    const others = complete;
    complete &&= before;
    if (unsupported) return [fields, note('', t('boards.unsupported'))];
    const sd = type.flash === 'sd';
    const update = state === 'klipper' && chip === here.chip && here.path && !type.no_make && !sd
      && spec.update.includes(offset ?? null);
    const dfu = state === 'dfu';
    const katapult = state === 'katapult' || bus;
    const pico = state?.startsWith('rp');
    const mode = (b) => b.state.startsWith('rp') ? 'pico' : b.state;
    const many = !bus && (dfu || katapult || pico) && data.items.filter((b) => mode(b) === mode(here)).length > 1;
    const adapter = bus && data.can.some((i) => i.bridge === here.uuid);
    const direct = !uart && !many && !adapter && (update || !used) && !here?.missing.length
      && (update || dfu || (pico && offset === 0)
      || (katapult && (here.path || bus) && offset && here.flashtool));
    const build = button(t(sd && type.filename ? 'boards.sd' : 'boards.build'), () => start('download'),
      { disabled: !complete || settings.bootloader === 'read' && info.offset == null });
    const flash = button(t(update ? 'boards.upgrade' : 'boards.flash'), () => start(update ? 'update' : 'flash'),
      { kind: 'main', disabled: !complete || !nameOK() });
    const warning = bus ? t('can.flash', { offset }) : dfu && offset ? t('boards.keep', { address: '0x' + (0x8000000 + offset * 1024).toString(16) })
      : t(update ? used ? 'boards.replace_used' : settings.bootloader === 'read' ? 'boards.replace_read' : 'boards.replace' : katapult ? 'boards.katapult' : dfu ? 'boards.dfu' : 'boards.bootsel', { offset });
    const missing = here?.missing || [];
    // Katapult has its own place in the flash, so the offset asked above does not matter here.
    const ready = complete || (spec.katapult && spec.bootloader && settings.bootloader == null && boot == null && others);
    const first = (dfu || pico) && !uart && !many && !sd && spec.katapult && !here.used_by.length && !missing.length;
    const cmd = 'sudo apt install ' + missing.join(' ');
    return [fields, type.file && h('small', {}, t('boards.method'), ' · ', type.flash || t('boards.unstated'),
      sd && ' · ' + (type.filename || t('boards.unstated'))),
    !here && !sd && !uart && note('', t('boards.wait')), many && note('warn', t('error.board_many')),
    katapult && !here.flashtool && note('warn', t('error.board_flashtool')),
    missing.length > 0 && note('', t('boards.tools'), h('code', {}, cmd), h('div', { class: 'row' },
      button(t('boards.copy'), () => copyText(cmd)),
      S.terminal && button(t('nav.terminal'), () => { finish(); go('#/terminal'); }))),
    direct && complete && note('warn', warning),
    link !== 'usb' && direct && complete && !bus && note('', t(link === 'bridge' ? 'can.bridge' : 'can.after')),
    link !== 'usb' && !bus && !isUp(data) && link !== 'bridge' && note('', t('can.none_yet')),
    first && [h('small', {}, t('can.katapult')), button(t('can.katapult_first'), () => start('katapult'), { disabled: !ready || !nameOK() })],
    adapter && note('', t('error.can_bridge')),
    bus && !offset && settings.bootloader === 0 && note('warn', t('error.can_offset')),
    direct && !update && field(() => { flash.disabled = !complete || !nameOK(); }),
    h('div', { class: 'row' }, direct && flash, build)];
  }

  async function identify(event) {
    const option = event.target.value;
    event.target.disabled = true;
    try {
      await api('boards/identify', { key: board.key, option });
      if (!box.isConnected) return;
      if (option !== 'mcu') { type = null; settings = {}; accel = false; }
      board.choice = option;
      draw();
    } catch (err) {
      put(error, note('bad', errorText(err)));
      draw();
    }
  }

  function addonRow(id, text) {
    const e = S.catalog[id];
    if (!e) return null;
    const installed = id in S.installed;
    const manual = e.install.method === 'manual';
    const state = installed ? (updateOf(e)?.waiting ? 'boards.update' : 'store.installed') : 'store.install';
    const visit = () => {
      later(board.key);
      close();
      if (installed) go('#/installed');
      else if (manual) go(`#/addon/${id}`);
      else {
        S.devicePlan = text ? { id, text } : null;
        go(`#/plan/${id}`);
      }
    };
    return h('div', { class: 'row between top' },
      h('div', { class: 'stack tight grow' }, h('strong', {}, e.name), ct(e, 'summary'),
        e.hardware?.length > 0 && h('small', {}, e.hardware.join(' · ')),
        e.install.guide && h('a', { href: e.install.guide, target: '_blank', rel: 'noopener noreferrer' }, t('store.open_guide'))),
      button(t(manual && !installed ? 'boards.manual' : state), visit, { kind: 'small' }));
  }

  function device() {
    const rule = board.device;
    const selected = choice(board);
    const select = rule.ask && h('label', { class: 'field' }, h('span', {}, t('boards.what')),
      h('select', { onchange: identify },
        h('option', { value: '', disabled: true, selected: !selected }, t('boards.select_device')),
        rule.options.map((o) => h('option', { value: o.id, selected: o === selected }, o.name))));
    const info = [board.detected && !board.detected.startsWith('usb-') && h('small', {}, t('boards.recognized', { by: board.detected })), select];
    if (rule.ask && !selected) return info;
    if (selected?.id === 'mcu') return info;
    const offer = selected || rule;
    const network = rule.id === 'can' && canNetwork(data, () => update(data, true), finish,
      (b) => { later(board.key); close(); open(data, b, next, moving); });
    const text = offer.config?.replaceAll('{name}', () => name).replaceAll('{path}', () => board.path || '<path>');
    const step = selected?.id || rule.id;
    const rows = offer.addons.map((id) => addonRow(id, id === offer.plan && text)).filter(Boolean);
    return [info, network, rule.id === 'nfc' && note('warn', t('boards.reader')),
      rule.id === 'nevermore' && !board.path && note('warn', t('boards.nevermore')),
      text && [h('pre', { class: 'console' }, text), button(t('boards.copy_config'), () => copyText(text)),
        h('small', {}, t(offer.addons.length ? 'boards.fill' : 'boards.main'))],
      selected?.id === 'printer' && [picker(), type && [buttons(), instructions(), firmware(board)]],
      PROBE_STEPS[step] && h('div', { class: 'row' }, button(t('probe.setup'), () => { later(board.key); close(); go(setupLink(PROBE_STEPS[step])); }, { kind: 'main' }), alphaTag()),
      rows.length > 0 && [h('p', {}, t(`boards.next_${step}`)), h('div', { class: 'list' }, rows.slice(0, 3)),
        rows.length > 3 && h('details', {}, h('summary', {}, t('nav.more')), h('div', { class: 'list' }, rows.slice(3)))]];
  }

  function draw() {
    if (job || pending) return;
    const chip = board?.chip?.toUpperCase();
    const known = board?.state === 'klipper' && chip ? t('boards.running', { chip })
      : board?.device?.name || (board && t(`boards.state_${board.state}`));
    title.title = board ? identity(board) : '';
    put(title, type?.name || known || t('boards.add'));
    put(actions, h('div', { class: 'stack tight' }, board && h('small', {}, t('boards.defer')),
      h('div', { class: 'row end' }, board && !board.ignored && button(t('boards.ignore'), ignore), button(t('boards.later'), finish))));
    const here = data.items.find((b) => b.key === board?.key);
    if (board?.device && choice(board)?.id !== 'mcu') {
      put(body, device());
      return;
    }
    if (onBus && !board) {
      put(body, note('good', t('can.flashed')), h('p', {}, t(onBus === 'bridge' ? 'can.next_bridge' : 'can.next')),
        !data.can.length && note('', t('can.none_yet')),
        canNetwork(data, () => update(data, true), finish, (b) => { board = b; onBus = null; draw(); }));
      return;
    }
    const status = !type && moving ? note('', t('can.change_how', { name: '[' + moving.section + ']' })) : type && known && h('small', {}, known, onCan(board) && ' · ' + identity(board));
    if (board?.state === 'klipper') {
      look(here);
      const expanded = body.querySelector('.firmware')?.open;
      const used = here?.used_by.length > 0;
      const settled = () => used ? [note('', t('boards.used', { names: here.used_by.join(', ') })), example()]
        : here && switchedOff(data, here) ? note('', t('boards.is_off'))
        : here?.path || (onCan(here) && here.state === 'klipper') ? config() : note('', t('boards.wait_serial'));
      if (info.busy) {
        put(body, board.device && device(), status, picker(), h('p', { class: 'dim', role: 'status' }, t('boards.asking')));
        return;
      }
      if (info.old) {
        // Firmware first. The configuration can wait behind it.
        const kept = body.querySelector('.keep')?.open;
        put(body, board.device && device(), status, picker(),
          note('warn', h('strong', {}, t('boards.old', { version: info.version, host: info.host })), ' ', t(type ? 'boards.old_update' : 'boards.old_pick')),
          type && firmware(here),
          used ? note('', t('boards.used', { names: here.used_by.join(', ') }))
            : h('details', { class: 'keep', open: kept }, h('summary', {}, t('boards.keep_firmware')), h('div', { class: 'stack' }, settled())));
        return;
      }
      put(body, board.device && device(), status, picker(), info.version && h('small', {}, t('boards.current', { version: info.version })), settled(),
        type && h('details', { class: 'firmware', open: expanded },
          h('summary', {}, t('boards.firmware')), h('div', { class: 'stack' }, firmware(here))));
      return;
    }
    put(body, status, type ? h('div', { class: 'two' }, h('div', { class: 'stack' }, picker(), buttons()),
      h('div', { class: 'stack' }, instructions(), firmware(here))) : picker());
  }

  function update(fresh, force = false) {
    data = fresh;
    if (!box.open) box.showModal();
    if (job || pending || (!force && data.items === lastItems)) return;
    lastItems = data.items;
    const here = data.items.find((b) => b.key === board?.key);
    if (board?.device && !here) { close(); next?.(); return; }
    if (here && (!available(here) || (here.ignored && !board.ignored))) { close(); next?.(); return; }
    if (here) {
      board = here;
      if (type && !fits(type, here)) { type = null; accel = false; settings = {}; }
    }
    // DFU has a different serial. Show the new identity before asking to flash.
    // While waiting for a board on the bus, only the user can say which one it is.
    if (type && !here && !onBus && (!board || ['unknown', 'katapult'].includes(board.state))) {
      const found = data.items.filter((b) => !b.device && !initial.has(b.key) && !b.used_by.length && !b.ignored
        && b.state !== 'unknown' && fits(type, b));
      if (found.length === 1) board = found[0];
    }
    if (!type && !picked) type = known();
    draw();
  }

  if (!board?.device || ['mcu', 'serial'].includes(board.device.kind)) {
    api('boards/files').then((r) => {
      if (!box.isConnected) return;
      chips = r.chips;
      const files = r.files.map((f) => ({ ...f, id: f.file, mcu: f.chip?.toLowerCase() }));
      types = data.types.map((p) => {
        const sample = files.find((f) => f.file === p.source);
        return sample ? { ...p, file: sample.file, text: sample.text } : p;
      });
      types.push(...files, { id: 'other', name: t('boards.other') });
      type = type ? types.find((p) => p.id === type.id) : picked ? type : known();
      draw();
    }, (err) => put(error, note('bad', errorText(err))));
  }
  wizard = { close, update, pause: () => { if (!pending && !job) box.close(); } };
  box.addEventListener('cancel', (e) => { e.preventDefault(); finish(); });
  put(box, h('div', { class: 'stack' }, title, body, error, actions));
  document.body.append(box);
  draw();
  box.showModal();
}
