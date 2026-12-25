// The live connection to the Klippantry service, for the printer Mainsail shows.
import { api, S, emit, on, t, toast, socketUrl, errorText, setPrinter, sameprinter, showError } from './core.js';

let socket;
let watching = false;
let wanted = false;         // some Klippantry page or panel is on screen
let id = null;
let reached;                // the address everything loaded belongs to
let latest;                 // the printer asked for last; slower answers for others are dropped
let timer;

// Two askers at once get the same answer; an older one must not cover what has come in since.
let loading = null;
export function refresh() {
  if (loading?.id === id) return loading.work;
  const mine = loading = { id, late: [] };
  mine.work = load(mine.late).finally(() => { if (loading === mine) loading = null; });
  return mine.work;
}
async function load(late) {
  const mine = id;
  const data = await api('state');
  if (mine !== id) return;
  Object.assign(S, data, {
    catalog: Object.fromEntries(data.catalog.map((e) => [e.id, e])),
    usedBy: data.used_by, online: data.moonraker,
  });
  late.forEach(note);         // came in while the answer was on its way
  await loadConfig();
}

async function loadConfig() {
  const mine = id;
  if (S.klippy === 'disconnected') return;
  try {
    const { settings, config } = (await api('query?o=configfile')).configfile;
    // `settings` has every name in small letters; commands need them as they were written.
    if (mine === id) { S.config = settings || {}; S.sections = Object.keys(config || {}); }
  } catch { /* Klipper may just be restarting; the ready event asks again */ }
}

// Which of Klippantry's printers is the one Mainsail is connected to?
async function find(path) {
  const printers = await api('printers');
  const clean = (p) => (p || '').replace(/^\/+|\/+$/g, '');
  return printers.find((p) => clean(p.path) === clean(path)) || (clean(path) ? null : printers[0]);
}

// Everything is there already: going to another page needs no question to the server.
export const online = (path) => path === latest && path === reached && S.loaded && !S.lost && socket?.readyState === 1;

// Loads everything for one printer and stays connected until `rest` is called.
export async function use(path) {
  wanted = true;
  clearTimeout(timer);
  if (online(path)) return;
  latest = path;
  const found = await find(path);
  if (latest !== path) return;
  if (!found) throw new Error(t('error.no_such_printer'));
  if (found.id !== id) {
    close();
    id = found.id;
    setPrinter(id);
    Object.assign(S, { config: {}, sections: [], status: {}, installed: {}, jobs: [], gcode: [], updates: null, measuring: null });
    S.loaded = false;
  }
  if (!S.loaded || S.lost || !socket) {
    await refresh();
    if (latest !== path) return;
    S.loaded = true;
  }
  reached = path;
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
  S.loaded = S.lost = false;
  if (old) { old.onclose = null; old.close(); }
}

function connect() {
  const mine = socket = new WebSocket(socketUrl('ws'));
  mine.onopen = () => {
    // What is shown is from before the break until everything has been read again.
    if (S.lost) refresh().then(() => { if (mine === socket) { S.lost = false; emit('refreshed'); } }, showError);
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

// What a message changes in `S`, and nothing else.
function note({ type, data }) {
  if (type === 'status') for (const [name, fields] of Object.entries(data)) Object.assign(S.status[name] ||= {}, fields);
  else if (type === 'klippy') { S.klippy = data; if (data === 'disconnected') S.status = {}; }
  else if (type === 'job') S.jobs = [...S.jobs.filter((j) => j.id !== data.id), data];
  else if (type === 'measured') S.measuring = null;
  else if (['objects', 'run', 'shaper', 'measuring'].includes(type)) S[type] = data;
}

function receive({ type, data }) {
  note({ type, data });
  loading?.late.push({ type, data });
  if (type === 'klippy') {
    if (data === 'ready') loadConfig().then(() => emit('config'));
  } else if (type === 'gcode_done' && data.error) toast(data.error, 'bad');
  else if (type === 'job') {
    if (data.state !== 'running') {
      const still = sameprinter();
      api('installed').then((r) => { if (!still()) return; S.installed = r.installed; emit('installed'); }, () => {});
      toast(`${data.title}: ${t(`job.${data.state}`)}`, data.state === 'done' ? 'good' : 'bad');
    }
  } else if (type === 'settings') {
    if (JSON.stringify(data) !== JSON.stringify(S.settings)) { S.settings = data; emit('settings', data); }
    return;
  } else if (type === 'run_point') S.run?.current?.points.push(data);
  else if (type === 'measured') {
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
