// Puts one Klippantry view into an element of Mainsail.
import './klippantry.css';
import { h, put, t, api, on, emit, page, note, empty, button, icon, errorText, loadLanguage, setRouter } from './core.js';
import { use, rest, online } from './live.js';
import { placeTabs } from './panel.js';

export { listen } from './views/boards.js';
export { search } from './views/search.js';
export { infill, patterns, pattern } from './infill.js';

// After an update an open page asks for files that are gone: load the new page, once.
globalThis.window?.addEventListener?.('vite:preloadError', (event) => {
  try {
    if (Date.now() - (+sessionStorage.getItem('kp-reloaded') || 0) < 60000) return;
    sessionStorage.setItem('kp-reloaded', Date.now());
  } catch { return; }
  event.preventDefault();
  location.reload();
});
// The texts themselves may still be on their way.
const say = (key, plain) => { const text = t(key); return text === key ? plain : text; };

const VIEWS = {
  store: () => import('./views/store.js'), health: () => import('./views/health.js'),
  vibration: () => import('./views/vibration.js'), motors: () => import('./views/motors.js'),
  thermal: () => import('./views/thermal.js'), calibrate: () => import('./views/calibrate.js'),
  care: () => import('./views/care.js'), spools: () => import('./views/spools.js'),
  terminal: () => import('./views/terminal.js'), pantry: () => import('./views/pantry.js'),
  panel: () => import('./views/panel.js'),
  attention: () => import('./views/attention.js'), usage: () => import('./views/usage.js'),
};

// Pages that show add-ons' pages for the same thing as tabs; the same list as in panels.py.
const PLACES = ['vibration', 'motors', 'thermal', 'calibrate', 'care', 'spools'];

// options: { view, kind, id, path, language, go, quiet, shown }
// `shown` is called when the view has taken the place of the one before.
// `quiet` is for the dashboard: without a login or connection it says so in one line.
export function mount(el, options) {
  const ends = [];
  let alive = true;
  let turn = 0;               // counts attempts to show the view; only the last one may draw
  let downSince = 0;          // the service or the network is away; the page tries again by itself
  const leave = () => ends.splice(0).forEach((fn) => fn());
  setRouter(options.go);

  // Links inside the views belong to Mainsail's router, unless a new tab is wanted.
  const click = (e) => {
    const a = e.target.closest?.('a[href^="/"]');
    if (!a || a.target || e.defaultPrevented || e.button || e.ctrlKey || e.metaKey || e.shiftKey) return;
    e.preventDefault();
    options.go(a.getAttribute('href'));
  };
  el.addEventListener('click', click);
  const fill = (...content) => { el.inert = false; put(el, ...content); };

  async function show() {
    leave();
    const mine = ++turn;
    const current = () => alive && mine === turn;
    const onLeave = (fn) => { if (current()) ends.push(fn); else fn(); };
    // Everything a view starts through ctx ends with it.
    const ctx = { on: (name, fn) => onLeave(on(name, fn)), onLeave, alive: current };
    const waits = options.quiet || (el.childElementCount && !el.inert) ? [] : [
      setTimeout(() => fill(h('p', { class: 'dim' }, say('ui.loading', 'Loading…'))), 500),
      setTimeout(() => fill(note('warn', h('strong', {}, say('ui.slow', 'Still waiting for the printer.')), h('br'),
        /\.local$/.test(location.hostname) ? say('ui.slow_name', 'Names ending in .local can fail on a weak wireless network. Open this page by the printer’s IP address.')
          : say('ui.slow_text', 'Check the network connection.'))), 6000)];
    onLeave(() => waits.forEach(clearTimeout));
    try {
      await loadLanguage(options.language);
      const session = online(options.path) ? { logged_in: true } : await api('session');
      if (!current()) return;
      if (!session.logged_in) {
        fill(options.quiet ? h('a', { href: '#/installed' }, t('login.short')) : gate(session.set_up, show));
        return;
      }
      await use(options.path);
      if (!current()) return;
      // /vibration/with-<add-on> is the add-on's page beside ours; /store/panel/<add-on> stands alone.
      const beside = /^with-(.+)$/.exec(options.id || '')?.[1];
      const alone = options.view === 'store' && options.kind === 'panel';
      const view = await VIEWS[beside || alone ? 'panel' : options.view]();
      const make = (!alone && view[options.kind]) || view.default;
      const content = await make(ctx, beside || options.id);
      if (PLACES.includes(options.view) && (beside || !options.id)) content.querySelector('.page-head')?.after(placeTabs(ctx, options.view, beside));
      downSince = 0;
      if (current()) { fill(content); options.shown?.(); }
    } catch (err) {
      if (!current()) return;
      if (err.status === 401) { show(); return; }        // usually `login_needed` was faster
      const away = err.code === 'offline' || err.status >= 502;
      const starting = err.status >= 502;     // the web server answers, only the service behind it does not
      const text = away ? say(starting ? 'error.service' : 'error.network', 'The printer does not answer.') : errorText(err);
      if (away) {
        downSince ||= Date.now();
        const timer = setTimeout(show, 2500);
        onLeave(() => clearTimeout(timer));
        if (!options.quiet && Date.now() - downSince < 25000) {
          fill(note('', h('strong', {}, say(starting ? 'ui.starting' : 'ui.no_line', 'Waiting for the printer')), h('br'), say('ui.by_itself', 'The page opens by itself.')));
          return;
        }
      } else downSince = 0;
      if (!err.code) console.error(err);
      fill(options.quiet ? h('span', { class: 'dim' }, text)
        : empty('alert', t('error.page'), away ? `${text} ${say('ui.by_itself', '')}` : text, button(t('ui.retry'), show, { kind: 'main' })));
    } finally { waits.forEach(clearTimeout); }
  }
  const relogin = on('login_needed', () => { if (alive) show(); });
  show();

  // `next`: another view follows here. The old one stays in sight until that is ready.
  return (next) => {
    alive = false;
    leave();
    relogin();
    el.removeEventListener('click', click);
    if (next) el.inert = true; else put(el);
    rest();
  };
}

function gate(known, done) {
  const code = h('input', { autocomplete: 'off', required: true, placeholder: 'xxxx-xxxx-xxxx' });
  const password = h('input', { type: 'password', required: true, minlength: known ? null : '8',
    autocomplete: known ? 'current-password' : 'new-password' });
  const error = h('div', {});
  return page('Klippantry', null, null, h('form', { class: 'panel gate', onsubmit: async (e) => {
    e.preventDefault();
    try {
      await api('session', { action: known ? 'login' : 'setup', password: password.value, code: code.value });
      emit('login');
      done();
    } catch (err) { put(error, note('bad', errorText(err))); }
  } },
  h('p', {}, t(known ? 'login.lead' : 'login.setup_lead')),
  !known && h('label', { class: 'field' }, h('span', {}, t('login.code')), code, h('small', {}, t('login.code_hint'))),
  h('label', { class: 'field' }, h('span', {}, t(known ? 'login.password' : 'login.new_password')), password),
  error, h('div', {}, h('button', { class: 'btn main', type: 'submit' }, icon('lock', 16), t(known ? 'login.enter' : 'login.create')))));
}
