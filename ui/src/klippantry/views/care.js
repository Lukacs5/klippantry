// Maintenance: what is due, by printing hours, days or metres of filament.
import { h, go, sameprinter, t, icon, button, ask, S, setting, set, page, note, num, ago, prompt, confirm, hasSection, toast, update } from '../core.js';

const DAY = 86400;
// After work on the mechanics the old resonance measurement no longer fits.
export const MECHANICAL = ['belt-check', 'linear-rail-care', 'idlers-bearings', 'screws-grubs'];
const SHAPER = 'input-shaper-rerun';
const PARTS = [['print_hours', 'hours'], ['days', 'days'], ['filament_km', 'km']];

let totals = null; let mine = () => false;         // whose totals these are
export async function loadTotals() {
  const still = sameprinter();
  try {
    const { job_totals: j } = await ask('server.history.totals');
    if (!still()) return null;
    mine = still; totals = { hours: j.total_print_time / 3600, km: j.total_filament_used / 1e6 };
  } catch { if (!still()) return null; totals = null; }      // no printer or history switched off
  if (totals && !setting('careSince')) set({ careSince: now() });
  // Marked while the history did not answer: counted from here on.
  const blank = totals && Object.entries(setting('care')).filter(([, d]) => d.hours == null);
  if (blank?.length) set({ care: { ...setting('care'), ...Object.fromEntries(blank.map(([id, d]) => [id, { ...now(), time: d.time }])) } });
  return totals;
}
const now = () => { const all = mine() ? totals : null; return { time: Date.now() / 1000, hours: all?.hours ?? null, km: all?.km ?? null }; };

const fits = (task) => !(task.applies_to === 'probe' && !['probe', 'bltouch', 'smart_effector', 'beacon', 'cartographer', 'scanner'].some(hasSection));
export const tasks = () => [...S.care.filter(fits), ...setting('careCustom')];
export const intervalOf = (task) => setting('careIntervals')[task.id] || task.interval;

// share: 1 = due now. `since` is the last time it was done, or our first day.
export function stateOf(task) {
  const done = setting('care')[task.id];
  const since = done || setting('careSince');
  const every = intervalOf(task);
  const current = now();
  const rows = !since ? [] : PARTS.filter(([field]) => every[field] > 0).map(([field, unit]) => {
    const used = unit === 'days' ? (current.time - since.time) / DAY
      : current[unit] == null || since[unit] == null ? null : current[unit] - since[unit];
    return used == null ? null : { unit, used: Math.max(0, used), every: every[field] };
  }).filter(Boolean);
  const share = Math.max(0, ...rows.map((r) => r.used / r.every));
  const care = setting('care');
  const after = task.id === SHAPER && MECHANICAL.find((id) => care[id] && care[id].time > (done?.time || 0));
  return { done, rows, after, share: after ? Math.max(1, share) : share, due: share >= 1 || !!after };
}

const visible = () => tasks().filter((x) => !setting('careHidden').includes(x.id));
export const dueTasks = () => visible().filter((x) => stateOf(x).due);

export function markDone(id) {
  set({ care: { ...setting('care'), [id]: now() } });
}

const titleOf = (id) => tasks().find((x) => x.id === id)?.title || id;

export default async function care(ctx) {
  const body = h('div', { class: 'stack' });
  await loadTotals();

  async function interval(task) {
    const every = intervalOf(task);
    const values = await prompt(t('care.interval_title', { name: task.title }), PARTS.map(([field, unit]) => ({
      label: t(`care.every_${unit}`), type: 'number', min: '0', step: 'any', value: every[field] ?? '', hint: unit === 'hours' ? t('care.interval_hint') : null })));
    if (!values) return;
    const fresh = Object.fromEntries(PARTS.map(([field], i) => [field, +values[i] > 0 ? +values[i] : null]));
    set({ careIntervals: { ...setting('careIntervals'), [task.id]: fresh } });
  }
  async function own(task) {
    const values = await prompt(t(task ? 'care.edit' : 'care.add'), [
      { label: t('care.name'), value: task?.title }, { label: t('care.how'), value: (task?.how || []).join('\n'), rows: 4 },
      ...(task ? [] : PARTS.map(([, unit]) => ({ label: t(`care.every_${unit}`), type: 'number', min: '0', step: 'any' })))]);
    if (!values || !values[0].trim()) return;
    const base = task || { id: `own-${Date.now()}`, own: true, interval: Object.fromEntries(PARTS.map(([f], i) => [f, +values[i + 2] > 0 ? +values[i + 2] : null])) };
    const fresh = { ...base, title: values[0].trim(), how: values[1].split('\n').filter((x) => x.trim()) };
    set({ careCustom: [...setting('careCustom').filter((x) => x.id !== fresh.id), fresh] });
  }

  function row(task) {
    const s = stateOf(task);
    const lines = s.rows.map((r) => t(`care.used_${r.unit}`, { used: num(r.used, r.unit === 'km' ? 2 : 0), every: num(r.every, r.every % 1 ? 1 : 0) }));
    return h('div', { class: 'stack tight' },
      h('div', { class: 'row between top care-task' },
        h('div', { class: 'grow stack tight' }, h('h3', {}, task.title),
          h('small', {}, s.done ? t('care.last', { when: ago(s.done.time) }) : t('care.never'), lines.length > 0 && ` · ${lines.join(' · ')}`),
          s.after && h('small', {}, icon('alert', 13), ' ', t('care.after', { name: titleOf(s.after) }))),
        h('div', { class: 'row' }, s.due && h('span', { class: 'tag warn' }, icon('clock', 13), t('care.due')),
          button(t('care.done'), () => { markDone(task.id); toast(t('care.noted'), 'good'); }, { kind: s.due ? 'main small' : 'small', icon: 'check' }))),
      s.rows.length > 0 && h('div', { class: `meter ${s.share >= 1 ? 'bad' : s.share > 0.8 ? 'warn' : ''}` }, h('i', { style: { width: `${Math.min(1, s.share) * 100}%` } })),
      h('details', { 'data-id': task.id }, h('summary', {}, t('care.details')), h('div', { class: 'stack' },
        task.why && h('p', {}, task.why), task.how.length > 0 && h('ol', { class: 'plain' }, task.how.map((x) => h('li', {}, x))),
        task.when && h('p', {}, h('strong', {}, t('care.signs')), ' ', task.when),
        task.interval_basis && h('small', {}, t('care.basis'), ' ', task.interval_basis, ' ',
          (task.sources || []).filter((u) => u.startsWith('https://')).map((u) => [h('a', { href: u, target: '_blank', rel: 'noopener noreferrer' }, new URL(u).hostname), ' '])),
        h('div', { class: 'row' }, task.id === SHAPER && h('a', { class: 'btn small', href: '#/vibration' }, icon('vibration', 16), t('nav.vibration')),
          button(t('care.interval'), () => interval(task), { icon: 'clock', kind: 'small' }),
          task.own && button(t('ui.edit'), () => own(task), { icon: 'edit', kind: 'small' }),
          task.own ? button(t('ui.delete'), async () => { if (await confirm(t('care.delete_question', { name: task.title }), { yes: t('ui.delete'), danger: true })) set({ careCustom: setting('careCustom').filter((x) => x.id !== task.id) }); }, { icon: 'trash', kind: 'small' })
            : button(t('care.not_mine'), () => set({ careHidden: [...setting('careHidden'), task.id] }), { icon: 'hidden', kind: 'small' })))));
  }

  function draw() {
    const list = visible().sort((a, b) => stateOf(b).share - stateOf(a).share);
    const due = list.filter((x) => stateOf(x).due); const later = list.filter((x) => !stateOf(x).due);
    const gone = tasks().filter((x) => setting('careHidden').includes(x.id));
    update(body, !totals && note('', t('care.no_history')),
      h('section', { class: 'panel' }, h('h2', {}, t('care.now')), due.length ? h('div', { class: 'list' }, due.map(row)) : h('p', { class: 'dim' }, t('care.nothing_due'))),
      h('section', { class: 'panel' }, h('h2', {}, t('care.later')), h('div', { class: 'list wide' }, later.map(row))),
      gone.length > 0 && h('section', { class: 'panel' }, h('h2', {}, t('care.hidden')), h('div', { class: 'row' }, gone.map((x) =>
        button(x.title, () => set({ careHidden: setting('careHidden').filter((id) => id !== x.id) }), { v: x.id, kind: 'small', icon: 'eye', title: t('care.show_again') })))));
  }
  draw();
  ctx.on('settings', draw);
  return page(t('nav.care'), null, [totals && h('span', { class: 'num dim' }, `${num(totals.hours)} h · ${num(totals.km, 2)} km`),
    button(t('care.add'), () => own(), { icon: 'plus' })], body);
}
