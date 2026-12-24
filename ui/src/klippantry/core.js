// Shared base: DOM helper, translations, server calls, live state, dialogs.
import { ICONS } from './icons.js';

// ---- DOM --------------------------------------------------------------------
// Text always goes in as text, never as HTML: catalog entries and printer
// messages are written by other people.
export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value == null || value === false) continue;
    if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
    else if (key === 'class') el.className = value;
    else if (key === 'style' && typeof value === 'object') {
      for (const [k, v] of Object.entries(value)) el.style.setProperty(k, v);
    } else if (key in el && typeof value !== 'string') el[key] = value;
    else if (key === 'value') el.value = value;
    else if (key === 'href') el.setAttribute('href', pathOf(value));
    else el.setAttribute(key, value === true ? '' : value);
  }
  add(el, children);
  return el;
}

// The views name each other as '#/addon/kamp'; Mainsail's router has real paths.
const UNDER = ['addon', 'plan', 'job', 'installed', 'flows', 'flow'];
export const pathOf = (target) => (target.startsWith('#/')
  ? `/${UNDER.includes(target.slice(2).split('/')[0]) ? 'store/' : ''}${target.slice(2)}` : target);
let router = () => {};
export const setRouter = (fn) => { router = fn; };
export const go = (target) => router(pathOf(target));

export function add(el, children) {
  for (const child of [children].flat(Infinity)) {
    if (child == null || child === false) continue;
    el.append(child.nodeType ? child : String(child));
  }
  return el;
}

export function put(el, ...children) {
  el.replaceChildren();
  return add(el, children);
}

export function icon(name, size = 18) {
  const el = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  for (const [k, v] of Object.entries({
    viewBox: '0 0 24 24', width: size, height: size, fill: 'none',
    stroke: 'currentColor', 'stroke-width': 1.75, 'stroke-linecap': 'round',
    'stroke-linejoin': 'round', 'aria-hidden': 'true', class: 'icon',
  })) el.setAttribute(k, v);
  el.innerHTML = ICONS[name] || ICONS.box;   // our own constant, not user data
  return el;
}

export const button = (label, onclick, opts = {}) => h('button', {
  type: 'button', class: `btn ${opts.kind || ''}`, onclick,
  disabled: !!opts.disabled, title: opts.title,
  'aria-label': label ? null : opts.title,
}, opts.icon && icon(opts.icon, 16), label);

// Asks before a click does something that moves, heats or deletes.
export const sureButton = (label, question, onyes, opts = {}) =>
  button(label, async () => {
    if (await confirm(question, { yes: opts.yes || label, danger: opts.danger })) onyes();
  }, opts);

// ---- translations -----------------------------------------------------------
let words = {};
let fallback = {};
let catalogWords = {};
let language = 'en';
export let languages = { en: 'English' };

export async function loadLanguage(lang) {
  const get = (name) => fetch(`/klippantry-i18n/${name}.json`).then((r) => (r.ok ? r.json() : {}), () => ({}));
  if (!Object.keys(fallback).length) {
    [fallback, languages] = await Promise.all([get('en'), get('languages')]);
  }
  if (!languages[lang]) lang = 'en';
  words = lang === 'en' ? fallback : await get(lang);
  catalogWords = lang === 'en' ? {} : await get(`catalog.${lang}`);
  language = lang;
}

export function t(key, vars) {
  let text = words[key] ?? fallback[key] ?? key;
  if (vars) text = text.replace(/\{(\w+)\}/g, (m, name) => vars[name] ?? m);
  return text;
}

// Catalog texts can be translated in i18n/catalog.<lang>.json: {id: {summary}}
export const ct = (item, field) => catalogWords[item.id]?.[field] ?? item[field];
export const locale = () => language;
export const num = (value, digits = 0) => Number(value).toLocaleString(locale(), {
  minimumFractionDigits: digits, maximumFractionDigits: digits });
export const date = (seconds) => new Date(seconds * 1000).toLocaleString(locale(),
  { dateStyle: 'medium', timeStyle: 'short' });

export function ago(seconds) {
  const diff = seconds - Date.now() / 1000;
  const fmt = new Intl.RelativeTimeFormat(locale(), { numeric: 'auto' });
  for (const [unit, size] of [['day', 86400], ['hour', 3600], ['minute', 60]]) {
    if (Math.abs(diff) >= size) return fmt.format(Math.round(diff / size), unit);
  }
  return fmt.format(0, 'minute');
}

// ---- events and state ---------------------------------------------------------
const handlers = {};
export function on(name, fn) {
  (handlers[name] ||= new Set()).add(fn);
  return () => handlers[name].delete(fn);
}
export function emit(name, data) {
  for (const fn of [...(handlers[name] || [])]) fn(data);
}

export const S = {        // everything the server told us
  catalog: {}, installed: {}, usedBy: {}, status: {}, objects: [], jobs: [],
  guides: [], care: [], gcode: [], settings: {}, klippy: 'disconnected',
  online: false, measuring: null, updates: null,
};

export const DEFAULTS = {
  care: {}, careCustom: [], careSince: null, careIntervals: {}, careHidden: [], calibrated: {}, favorites: [],
  liveReference: null, travel: true, flows: [],
};
export const setting = (name) => S.settings[name] ?? DEFAULTS[name];

// Saved a moment later, but always for the printer they were made for.
let unsaved = null;
function save() {
  if (!unsaved) return;
  const { timer, address, text } = unsaved;
  unsaved = null;
  clearTimeout(timer);
  request(address, text, 'PUT').catch(showError);
}
export function set(changes) {
  Object.assign(S.settings, changes);
  emit('settings', changes);
  clearTimeout(unsaved?.timer);
  unsaved = { timer: setTimeout(save, 400), address: url('settings'), text: JSON.stringify(S.settings) };
}

// ---- server -------------------------------------------------------------------
export class ApiError extends Error {
  constructor(code, info, status) {
    super(code);
    Object.assign(this, { code, info: info || {}, status });
  }
}

// Several printers can share one Klippantry; everything but the login belongs to one of them.
export const ROOT = '/klippantry/api/';
let printer = '';
export function setPrinter(id) {
  save();
  // An open question was about the other printer.
  document.querySelectorAll('dialog.kp.dialog').forEach((d) => d.dispatchEvent(new Event('cancel')));
  S.devicePlan = S.jobBack = null;
  printer = id;
}
export const url = (path) => ROOT + (/^(session|printers)$/.test(path) ? path : `p/${encodeURIComponent(printer)}/${path}`);

export const api = (path, body, method, limit) => request(url(path), body && JSON.stringify(body), method, limit);

// Reading never takes long; without a limit a lost packet leaves the page empty for minutes.
async function request(address, text, method, limit = text || method ? 0 : 30000) {
  const opts = { method: method || (text ? 'POST' : 'GET'), headers: { 'X-Klippantry': '1' } };
  if (text) opts.body = text;
  if (limit) opts.signal = globalThis.AbortSignal?.timeout?.(limit);
  let res;
  try {
    res = await fetch(address, opts);
  } catch {
    throw new ApiError('offline');
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401) emit('login_needed');
    throw new ApiError(data.error || `http_${res.status}`, data.info, res.status);
  }
  return data;
}

export const ask = async (method, params) => (await api('ask', { method, params })).result;

export function errorText(err) {
  if (err instanceof ApiError) {
    const key = `error.${err.code}`;
    const text = t(key, err.info);
    return text === key ? t('error.other', { code: err.code }) : text;
  }
  return String(err?.message || err);
}
export const showError = (err) => {
  if (!(err instanceof ApiError)) console.error(err);
  toast(errorText(err), 'bad');
};

export function socketUrl(path) {
  const address = new URL(path.startsWith('pty/') ? ROOT + path : url(path), location.href);
  address.protocol = address.protocol.replace('http', 'ws');
  return address.href;
}

// ---- printer helpers ------------------------------------------------------------
export const printState = () => S.status.print_stats?.state || '';
export const isBusy = () => ['printing', 'paused'].includes(printState());
// How much of the file is done, 0 to 1; the slicer's own M73 value comes first.
export const printShare = () => S.status.display_status?.progress || S.status.virtual_sdcard?.progress || 0;
export const hasSection = (name) => {
  const settings = S.config || {};
  return name in settings || Object.keys(settings).some((k) => k.startsWith(`${name} `));
};

export async function gcode(script) {
  await api('gcode', { script });
  toast(t('gcode.sent', { script: script.split('\n')[0] }));
}

// ---- messages and dialogs -------------------------------------------------------
let toasts;
// With `seen` it stays until it is clicked or closed.
export function toast(text, kind = '', seen = null) {
  toasts ||= document.body.appendChild(h('div', { class: 'kp toasts', role: 'status' }));
  const el = h('div', { class: `toast ${kind}` },
    icon(kind === 'bad' ? 'alert' : kind === 'good' ? 'check' : 'info', 16), h('span', {}, text),
    seen && button(t('ui.close'), null, { kind: 'small' }));
  toasts.append(el);
  if (seen) el.addEventListener('click', (e) => { if (e.target.closest('a, button')) { el.remove(); seen(); } });
  else setTimeout(() => el.remove(), kind === 'bad' ? 9000 : 4500);
}

export function dialog(title, content, actions) {
  return new Promise((resolve) => {
    const box = h('dialog', { class: 'kp dialog' });
    const close = (value) => { box.close(); box.remove(); resolve(value); };
    add(box, [h('h2', {}, title), h('div', { class: 'dialog-body' }, content),
      h('div', { class: 'row end' }, actions.map((a) =>
        button(a.label, () => close(typeof a.value === 'function' ? a.value() : a.value),
          { kind: a.kind })))]);
    box.addEventListener('cancel', (e) => { e.preventDefault(); close(null); });
    document.body.append(box);
    box.showModal();
  });
}

export const confirm = (text, { yes, danger } = {}) => dialog(t('ui.are_you_sure'), h('p', {}, text), [
  { label: t('ui.cancel'), value: false },
  { label: yes || t('ui.yes'), value: true, kind: danger ? 'danger' : 'main' }]);

export async function prompt(title, fields) {
  const inputs = fields.map((f) => h(f.rows ? 'textarea' : 'input', {
    type: f.type || 'text', value: String(f.value ?? ''), rows: f.rows,
    min: f.min, max: f.max, step: f.step, placeholder: f.placeholder }));
  const ok = await dialog(title, fields.map((f, i) =>
    h('label', { class: 'field' }, h('span', {}, f.label), inputs[i],
      f.hint && h('small', {}, f.hint))),
  [{ label: t('ui.cancel'), value: false }, { label: t('ui.save'), value: true, kind: 'main' }]);
  return ok ? inputs.map((i) => i.value) : null;
}

export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {                 // plain http pages have no clipboard API
    const parent = document.querySelector('dialog.kp[open]') || document.body;
    const area = parent.appendChild(h('textarea', { value: text }));
    area.select();
    document.execCommand('copy');
    area.remove();
  }
  toast(t('ui.copied'), 'good');
}

export const empty = (iconName, title, text, action) => h('div', { class: 'empty' },
  icon(iconName, 32), h('h3', {}, title), text && h('p', {}, text), action);

export const note = (kind, ...content) => h('div', { class: `note ${kind}` },
  icon({ bad: 'alert', warn: 'alert', good: 'check' }[kind] || 'info', 18), h('div', {}, content));

// No introduction under the title: who opens these pages knows Klipper.
export const page = (title, lead, actions, ...content) => h('div', { class: 'page' },
  h('header', { class: 'page-head' }, h('h1', {}, title), actions && h('div', { class: 'row' }, actions)), content);

// Klipper calls it 'temperature_sensor chamber_air'; people say 'Chamber air'.
export function sensorName(id) {
  const known = t(`temp.${id}`);
  if (known !== `temp.${id}`) return known;
  const name = (id.split(' ').slice(1).join(' ') || id).replace(/_/g, ' ');
  return name.charAt(0).toUpperCase() + name.slice(1);
}
