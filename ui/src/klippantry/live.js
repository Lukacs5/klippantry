// The live connection to the Klippantry service, for the printer Mainsail shows.
import { api, S, emit, on, t, toast, socketUrl, errorText, setPrinter, showError } from './core.js';

let socket;
let watching = false;
let wanted = false;         // some Klippantry page or panel is on screen
let id = null;
let latest;                 // the printer asked for last; slower answers for others are dropped
let timer;

export async function refresh() {
  const mine = id;
  const data = await api('state');
  if (mine !== id) return;
  Object.assign(S, data, {
    catalog: Object.fromEntries(data.catalog.map((e) => [e.id, e])),
    usedBy: data.used_by, online: data.moonraker,
  });
  S.config = {};
  await loadConfig();
}

async function loadConfig() {
  if (S.klippy === 'disconnected') return;
  const mine = id;
  try {
    const config = (await api('query?o=configfile')).configfile.settings || {};
    if (mine === id) S.config = config;
  } catch { /* Klipper may just be restarting; the ready event asks again */ }
}

// Which of Klippantry's printers is the one Mainsail is connected to?
async function find(path) {
  const printers = await api('printers');
  const clean = (p) => (p || '').replace(/^\/+|\/+$/g, '');
  return printers.find((p) => clean(p.path) === clean(path)) || (clean(path) ? null : printers[0]);
}

// Loads everything for one printer and stays connected until `rest` is called.
export async function use(path) {
  wanted = true;
  latest = path;
  clearTimeout(timer);
  const found = await find(path);
  if (latest !== path) return;
  if (!found) throw new Error(t('error.no_such_printer'));
  if (found.id !== id) {
    close();
    id = found.id;
    setPrinter(id);
    Object.assign(S, { status: {}, installed: {}, jobs: [], gcode: [], updates: null, measuring: null });
    S.loaded = false;
  }
  if (!S.loaded || !socket) {
    await refresh();
    if (latest !== path) return;
    S.loaded = true;
  }
  if (!socket) { connect(); loadUpdates(); }
}

// The board dialog shares the page socket, also on Mainsail's own pages.
export function watchBoards(active) {
  watching = active;
  if (!active) rest();
}

export function rest() {
  wanted = false;
  clearTimeout(timer);
  timer = setTimeout(() => {
    if (wanted || watching) return;
    if (S.jobs.some((j) => j.state === 'running') || S.measuring) rest(); else close();
  }, 20000);
}

function close() {
  const old = socket;
  socket = null;
  S.loaded = false;
  if (old) { old.onclose = null; old.close(); }
}

function connect() {
  const mine = socket = new WebSocket(socketUrl('ws'));
  mine.onopen = () => {
    if (S.lost) refresh().then(() => emit('refreshed'), showError);
    S.lost = false;
    emit('connected');
  };
  mine.onclose = (event) => {
    if (mine !== socket) return;
    emit('lost');
    if (event.code === 4001) { emit('login_needed'); return; }
    S.lost = true;
    setTimeout(() => { if (mine === socket) connect(); }, 3000);
  };
  mine.onmessage = (event) => { if (mine === socket) receive(JSON.parse(event.data)); };
}

function receive({ type, data }) {
  if (type === 'status') {
    for (const [name, fields] of Object.entries(data)) Object.assign(S.status[name] ||= {}, fields);
  } else if (type === 'klippy') {
    S.klippy = data;
    if (data === 'ready') loadConfig().then(() => emit('config'));
    if (data === 'disconnected') S.status = {};
  } else if (type === 'objects') S.objects = data;
  else if (type === 'gcode_done' && data.error) toast(data.error, 'bad');
  else if (type === 'job') {
    S.jobs = [...S.jobs.filter((j) => j.id !== data.id), data];
    if (data.state !== 'running') {
      api('installed').then((r) => { S.installed = r.installed; emit('installed'); }, () => {});
      toast(`${data.title}: ${t(`job.${data.state}`)}`, data.state === 'done' ? 'good' : 'bad');
    }
  } else if (type === 'settings') {
    if (JSON.stringify(data) !== JSON.stringify(S.settings)) { S.settings = data; emit('settings', data); }
    return;
  } else if (type === 'shaper') S.shaper = data;
  else if (type === 'measuring') S.measuring = data;
  else if (type === 'measured') {
    S.measuring = null;
    toast(data.error || t('vibration.done'), data.error ? 'bad' : 'good');
  }
  emit(type, data);
}

export const hasUpdate = (u) => (u.name === 'system' || u.package_count != null ? u.package_count > 0
  : u.commits_behind_count > 0 || (u.commits_behind || []).length > 0
    || (u.remote_version && u.remote_version !== '?' && u.version !== u.remote_version));

export async function loadUpdates() {
  const mine = id;
  let updates = null; let error = null;
  try {
    updates = (await api('ask', { method: 'machine.update.status' })).result;
  } catch (err) { error = errorText(err); }
  if (mine !== id) return;
  S.updates = updates;
  S.updatesError = error;
  emit('updates');
}

on('login_needed', close);
