// Workflows: add-ons and calibrations one after the other, ready made or put together here.
import '../flow.css';
import { h, go, put, t, ct, icon, button, sureButton, S, setting, set, page, note, ago, prompt, update } from '../core.js';
import { infill } from '../infill.js';
import { needsOf } from '../hardware.js';
import { missing, wrongKind } from './calibrate.js';
import { conflictsOf, isAutomatic, tabs } from './store.js';

// A step is the name of a calibration or an add-on, or {either: [[…], […]]}: one branch of several.
const own = () => setting('flows');
const all = () => [...(S.flows?.flows || []), ...own()];
const rules = () => S.flows?.rules || [];
const branches = (step) => step.either || [[step]];
export const names = (steps) => steps.flatMap((s) => branches(s).flat());
export const flowsWith = (id) => all().filter((f) => names(f.steps).some((x) => x === id || about(x)?.addon === id));

function about(id) {
  const g = S.guides.find((x) => x.id === id);
  if (g) return { ...g, guide: g, href: `#/calibrate/${id}` };
  const e = S.catalog[id];
  return e && { id, title: e.name, goal: ct(e, 'summary'), category: e.category, addon: id, href: `#/addon/${id}` };
}

const doneAt = (id) => setting('calibrated')[id];

// open, install, hardware, other (not for this kind of printer), done or again
function stateOf(id, order) {
  const x = about(id);
  if (x.guide && wrongKind(x.guide)) return { state: 'other' };
  const at = doneAt(id);
  if (x.addon && !(x.addon in S.installed)) return { state: 'install' };
  const lacks = x.guide ? missing(x.guide).map((s) => (s.startsWith('tmc') ? '[tmc… stepper_x]' : `[${s}]`)) : needsOf(S.catalog[id]).filter((n) => n.state === 'missing').map((n) => t(`hw.${n.short}`));
  if (lacks.length) return { state: 'hardware', lacks };
  if (!x.guide) return { state: 'done' };
  if (!at) return { state: 'open' };
  const newer = rules().find((r) => r.then === id && order.includes(r.first) && doneAt(r.first) > at);
  return newer ? { state: 'again', newer } : { state: 'done', at };
}

// Which branch was taken: the one with the most that is done or installed.
function taken(step) {
  const score = branches(step).map((b) => b.filter((id) => doneAt(id)).length * 10 + b.filter((id) => about(id)?.addon in S.installed).length);
  const best = Math.max(...score);
  return best > 0 && score.filter((n) => n === best).length === 1 ? score.indexOf(best) : -1;
}

function progress(steps) {
  const order = names(steps).filter(about);
  const list = steps.map((step) => {
    const found = branches(step).map((b) => b.filter(about).map((id) => ({ id, ...stateOf(id, order) }))).filter((b) => b.length);
    const finished = (b) => b.every((x) => x.state === 'done' || x.state === 'other');
    return { found, done: found.some(finished), skip: found.length > 0 && found.every((b) => b.every((x) => x.state === 'other')) };
  }).filter((s) => s.found.length);
  const count = list.filter((s) => !s.skip);
  return { list, next: count.find((s) => !s.done), done: count.filter((s) => s.done).length, all: count.length };
}

// ---- the list ------------------------------------------------------------------------
export function flows(ctx) {
  const box = h('div', { class: 'flows' });
  const draw = () => update(box, all().map((f) => {
    const p = progress(f.steps);
    return h('a', { class: 'panel flow-card', href: `#/flow/${f.id}` },
      h('div', { class: 'row between' }, h('h2', {}, f.title), p.all > 0 && h('span', { class: `tag ${p.done === p.all ? 'good' : ''}` }, t('flow.progress', { done: p.done, all: p.all }))),
      f.goal && h('p', { class: 'dim' }, f.goal),
      h('ol', { class: 'strip' }, p.list.map((s) => h('li', { class: s === p.next ? 'next' : s.skip ? 'skip' : '' }, h('span', { class: 'either' }, s.found.map((b) => b.map(({ id }) =>
        infill(h('i', { title: about(id).title }), about(id).category, id)))), h('small', {}, s.done && !s.skip && icon('check', 12), s.found.map((b) => about(b[0].id).title).join(` ${t('ui.or')} `))))));
  }));
  draw();
  for (const name of ['installed', 'config', 'settings']) ctx.on(name, draw);
  return page(t('nav.store'), null, button(t('flow.new'), create, { kind: 'main', icon: 'plus' }), tabs(ctx, 'flows'), box);
}

async function create() {
  const [title] = await prompt(t('flow.new'), [{ label: t('flow.name') }]) || [];
  if (title?.trim()) add(title.trim(), []);
}
function add(title, steps, goal = '') {
  const id = `my-${Date.now().toString(36)}`;
  set({ flows: [...own(), { id, title, goal, steps }] });
  S.editFlow = id;
  go(`#/flow/${id}`);
}

// ---- one workflow --------------------------------------------------------------------
export default function flow(ctx, id) {
  const given = all().find((f) => f.id === id);
  if (!given) return page(t('flow.unknown'), null, button(t('flow.all'), () => go('#/flows')));
  const mine = own().includes(given);
  let edit = mine && S.editFlow === id;
  const chain = h('ol', { class: 'flow' });
  const side = h('div', { class: 'stack' });
  const actions = h('div', { class: 'row' });
  const query = { text: '' };      // typed in the search, kept while steps are added
  const steps = () => all().find((f) => f.id === id)?.steps || [];
  const save = (next) => { set({ flows: own().map((f) => (f.id === id ? { ...f, steps: next } : f)) }); };

  const move = (from, to) => { const next = [...steps()]; next.splice(to, 0, ...next.splice(from, 1)); save(next); };
  // Two neighbours become the branches of one step, and apart again.
  const join = (i) => save(steps().flatMap((s, n) => (n === i ? [] : n === i - 1 ? [{ either: [...branches(s), ...branches(steps()[i])] }] : [s])));
  const split = (i) => save(steps().flatMap((s, n) => (n === i ? branches(s).flat() : [s])));

  function card(x, next, chosen) {
    const e = about(x.id); const addon = S.catalog[e.addon];
    const label = { open: 'flow.start', again: 'flow.again', install: 'store.install', hardware: 'flow.look', done: 'flow.look', other: 'flow.look' }[x.state];
    const target = x.state === 'install' ? (isAutomatic(addon) ? `#/plan/${e.addon}` : `#/addon/${e.addon}`) : e.href;
    return h('div', { class: `flow-step ${x.state} ${next ? 'next' : ''} ${chosen === false ? 'off' : ''}` },
      infill(h('span'), e.category, x.id),
      h('div', { class: 'stack tight' }, h('a', { class: 'title', href: e.href, onclick: () => { S.flow = id; } }, e.title), h('span', { class: 'dim' }, e.goal),
        h('div', { class: 'row' },
          x.state === 'done' && h('span', { class: 'tag good' }, x.at ? t('flow.done', { when: ago(x.at) }) : t('store.installed')),
          x.state === 'again' && h('span', { class: 'tag warn' }, t('flow.changed', { name: about(x.newer.first).title })),
          x.state === 'other' && h('span', { class: 'tag' }, t('calibrate.not_here')),
          x.state === 'hardware' && h('span', { class: 'tag warn' }, t('calibrate.missing', { list: x.lacks.join(', ') })),
          e.guide && addon && h('a', { class: `tag ${x.state === 'install' ? 'live' : ''}`, href: `#/addon/${e.addon}` }, addon.name),
          e.minutes && h('span', { class: 'tag' }, e.minutes < 90 ? t('flow.minutes', { n: e.minutes }) : t('flow.hours', { n: Math.round(e.minutes / 60) })))),
      !edit && h('a', { class: `btn small ${next && chosen !== false ? 'main' : ''}`, href: target, onclick: () => { S.flow = id; } }, t(label)));
  }

  function draw() {
    const list = steps(); const p = progress(list); const order = names(list).filter(about);
    const at = (x) => list.findIndex((s) => names([s]).includes(x));
    const wrong = rules().filter((r) => at(r.then) >= 0 && at(r.first) > at(r.then));
    // Two that exclude each other may only stand in one either-or step.
    const clash = order.flatMap((a, i) => order.slice(i + 1).filter((b) => at(a) !== at(b)).map((b) => {
      const [x, y] = [about(a).addon, about(b).addon];
      const found = x && y && x !== y && conflictsOf(S.catalog[x]).find((c) => c.id === y);
      return found && { a: x, b: y, reason: found.reason };
    })).filter(Boolean).filter((c, i, l) => l.findIndex((d) => d.a === c.a && d.b === c.b) === i);

    update(actions, edit ? button(t('flow.finish'), () => { edit = false; S.editFlow = null; draw(); }, { kind: 'main' })
      : mine ? [button(t('ui.edit'), () => { edit = true; draw(); }), sureButton(t('flow.remove'), t('flow.remove_sure', { name: given.title }), () => { set({ flows: own().filter((f) => f.id !== id) }); go('#/flows'); })]
        : button(t('flow.copy'), () => add(t('flow.copy_of', { name: given.title }), steps(), given.goal)));

    update(chain, list.map((step, i) => {
      const s = p.list.find((x) => x.found.flat().some((y) => names([step]).includes(y.id)));
      if (!s) return null;
      const chosen = taken(step); const many = s.found.length > 1;
      const next = s === p.next;
      return h('li', { class: `${many ? 'fork' : ''} ${s.done ? 'done' : ''}`, draggable: edit, 'data-v': edit && `${i} ${JSON.stringify(list)}`,
        ondragstart: (e) => { e.dataTransfer.setData('text/plain', String(i)); e.dataTransfer.effectAllowed = 'move'; },
        ondragover: (e) => { if (edit) { e.preventDefault(); e.currentTarget.classList.add('over'); } },
        ondragleave: (e) => e.currentTarget.classList.remove('over'),
        ondrop: (e) => { e.preventDefault(); const from = Number(e.dataTransfer.getData('text/plain')); if (edit && from !== i) move(from, i); else draw(); } },
      many && h('small', { class: 'fork-title' }, t('flow.either')),
      h('div', { class: 'branches', style: { '--n': s.found.length } }, s.found.map((b, n) => h('div', { class: 'branch' }, b.map((x, k) => {
        const first = b.find((y) => y.state !== 'done' && y.state !== 'other') || b[0];
        return [k > 0 && h('i', { class: 'down' }), card(x, next && x === first, chosen < 0 ? undefined : chosen === n)];
      })))),
      edit && h('div', { class: 'row flow-tools' },
        button('', () => move(i, i - 1), { icon: 'up', kind: 'small', title: t('flow.up'), disabled: !i }),
        button('', () => move(i, i + 1), { icon: 'down', kind: 'small', title: t('flow.down'), disabled: i === list.length - 1 }),
        i > 0 && button(t('flow.join'), () => join(i), { kind: 'small' }),
        many && button(t('flow.split'), () => split(i), { kind: 'small' }),
        button(t('installed.remove'), () => save(list.filter((_, n) => n !== i)), { kind: 'small' })));
    }), !list.length && h('li', {}, h('p', { class: 'dim' }, t('flow.empty'))));

    update(side,
      wrong.length > 0 && note('warn', h('strong', {}, t('flow.order')), h('ul', { class: 'plain' }, wrong.map((r) => h('li', {}, t('flow.before', { first: about(r.first).title, then: about(r.then).title }), ' ', r.reason))),
        mine && button(t('flow.sort'), () => save(sorted(steps())), { kind: 'small' })),
      clash.map((c) => note('bad', h('strong', {}, t('flow.clash', { a: S.catalog[c.a].name, b: S.catalog[c.b].name })), h('p', {}, c.reason))),
      edit && picker(order, query, (x) => save([...steps(), x])),
      !edit && h('section', { class: 'panel' }, h('h2', {}, t('flow.why')),
        h('dl', { class: 'flow-why' }, order.map((x) => {
          const why = new Map();
          for (const r of rules()) if (r.then === x && order.includes(r.first) && !wrong.includes(r)) why.set(r.reason, [...(why.get(r.reason) || []), about(r.first).title]);
          return why.size > 0 && [h('dt', {}, about(x).title), h('dd', {}, h('ul', { class: 'plain' }, [...why].map(([reason, first]) =>
            h('li', {}, t('flow.after', { names: first.join(', ') }), ' ', reason))))];
        }))));
  }
  draw();
  for (const name of ['installed', 'config', 'settings']) ctx.on(name, draw);
  return page(given.title, null, [h('a', { class: 'btn', href: '#/flows' }, t('flow.all')), actions], given.goal && h('p', { class: 'dim' }, given.goal),
    h('div', { class: 'split flow-split' }, chain, side));
}

// Keeps the present order wherever the rules leave a choice.
function sorted(steps) {
  const rest = [...steps]; const result = [];
  while (rest.length) {
    const free = rest.findIndex((s) => !rules().some((r) => names([s]).includes(r.then) && rest.some((o) => o !== s && names([o]).includes(r.first))));
    result.push(...rest.splice(Math.max(0, free), 1));
  }
  return result;
}

function picker(used, query, choose) {
  const search = h('input', { type: 'search', value: query.text, placeholder: t('flow.search'), 'aria-label': t('flow.search') });
  const list = h('div', { class: 'list' });
  const items = [...S.guides.map((g) => about(g.id)), ...Object.keys(S.catalog).filter((id) => !S.guides.some((g) => g.addon === id)).map(about)];
  const draw = () => {
    const words = search.value.toLowerCase().trim().split(/\s+/);
    const found = items.filter((x) => !used.includes(x.id) && words.every((w) => `${x.title} ${x.goal} ${S.catalog[x.addon]?.name || ''}`.toLowerCase().includes(w)));
    put(list, found.slice(0, 8).map((x) => h('div', { class: 'row between' }, h('div', { class: 'grow' }, h('strong', {}, x.title), h('br'), h('small', {}, S.catalog[x.addon]?.name || t('nav.calibrate'))),
      button(t('flow.add'), () => choose(x.id), { kind: 'small' }))), found.length > 8 && h('small', {}, t('rel.more', { n: found.length - 8 })));
  };
  search.addEventListener('input', () => { query.text = search.value; draw(); });
  draw();
  return h('section', { class: 'panel', 'data-v': used.join() }, h('h2', {}, t('flow.add_step')), search, list);
}

// On a calibration's page: where it stands in the workflow you came from.
export function trail(id) {
  const f = all().find((x) => x.id === S.flow && names(x.steps).includes(id));
  if (!f) return null;
  const p = progress(f.steps); const at = p.list.findIndex((s) => s.found.flat().some((x) => x.id === id));
  const branch = p.list[at].found.find((b) => b.some((x) => x.id === id));
  const after = branch[branch.findIndex((x) => x.id === id) + 1] || p.list.slice(at + 1).find((s) => !s.skip)?.found.flat()[0];
  return h('nav', { class: 'trail' }, h('a', { href: `#/flow/${f.id}` }, f.title), h('span', {}, t('flow.step', { n: at + 1, all: p.list.length })),
    after && h('a', { class: 'btn small', href: about(after.id).href }, t('flow.next', { name: about(after.id).title })));
}
