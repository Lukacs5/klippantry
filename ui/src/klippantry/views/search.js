// Finds pages, add-ons, calibrations, macros and sections of the configuration by name.
import { h, put, t, ct, icon, api, S, confirm, pathOf, sameprinter, showError } from '../core.js';
import { loadCells } from '../hardware.js';
import { panelLink, panelName, panels } from '../panel.js';

const MOST = 40;
let box;

// given: { pages: [{title, to}], macros: [{name, description}], go, run(name), edit(file, line), busy() }
// Returns a function that closes it.
export function search(given) {
  if (box) return () => {};
  const field = h('input', { type: 'search', placeholder: t('search.hint'), 'aria-label': t('search.title'), role: 'combobox', 'aria-expanded': 'true', 'aria-controls': 'kp-found', autocomplete: 'off', spellcheck: 'false' });
  const list = h('div', { class: 'found', id: 'kp-found', role: 'listbox', 'aria-label': t('search.title') });
  let sections = []; let shown = []; let at = 0;
  let ended = false;
  const still = sameprinter();
  const here = box = h('dialog', { class: 'kp dialog finder' }, h('div', { class: 'row' }, icon('search'), field), list, h('small', { class: 'dim' }, t('search.keys')));
  const close = () => { here.close(); here.remove(); if (box === here) box = null; };

  const all = () => [
    ...given.pages.map((p) => ({ kind: 'page', title: p.title, act: () => given.go(p.to) })),
    ...panels().map((id) => ({ kind: 'page', title: panelName(id), act: () => given.go(pathOf(panelLink(id))) })),
    ...(loadCells().length ? [{ kind: 'calibrate', title: t('loadcell.title'), more: t('loadcell.goal'), act: () => given.go('/calibrate/load-cell') }] : []),
    ...S.guides.map((g) => ({ kind: 'calibrate', title: ct(g, 'title'), more: ct(g, 'goal'), act: () => given.go(`/calibrate/${g.id}`) })),
    ...Object.values(S.catalog).map((a) => ({ kind: 'addon', title: a.name, more: ct(a, 'summary'), tag: a.id in S.installed && t('store.installed'), act: () => given.go(`/store/addon/${a.id}`) })),
    ...given.macros.map((m) => ({ kind: 'macro', title: m.name, more: m.description, act: () => run(m.name) })),
    ...sections.map((s) => ({ kind: 'section', title: `[${s.name}]`, more: `${s.file}:${s.line}`, act: () => given.edit(s.file, s.line) })),
  ];
  async function run(name) {
    const busy = given.busy();
    if (!await confirm(t(busy ? 'search.run_printing' : 'search.run', { name }), { yes: t('search.run_yes'), danger: busy }) || ended || !still()) return;
    if (given.busy() && !busy) run(name); else given.run(name);       // a print has begun meanwhile: ask again
  }

  // Every word must be found; a title that starts with it comes first.
  function find() {
    const words = field.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
    const items = all();
    if (!words.length) return items.filter((x) => x.kind === 'page');
    const rate = (x) => {
      const title = x.title.toLowerCase().replace(/^\[/, ''); const text = `${title} ${(x.more || '').toLowerCase()}`;
      let sum = 0;
      for (const w of words) {
        if (!text.includes(w)) return -1;
        sum += title === w ? 40 : title.startsWith(w) ? 20 : title.split(/[\s_\-/]+/).some((p) => p.startsWith(w)) ? 12 : title.includes(w) ? 6 : 1;
      }
      return sum + { page: 5, calibrate: 3, macro: 2, section: 1, addon: x.tag ? 3 : 0 }[x.kind];
    };
    return items.map((x) => [rate(x), x]).filter(([r]) => r >= 0).sort((a, b) => b[0] - a[0]).map(([, x]) => x);
  }
  function draw() {
    shown = find().slice(0, MOST); at = Math.min(at, Math.max(0, shown.length - 1));
    put(list, shown.length ? shown.map((x, i) => h('div', { class: 'hit', id: `kp-hit-${i}`, role: 'option', 'aria-selected': String(i === at), onclick: () => choose(i), onmousemove: () => mark(i) },
      h('div', {}, h('strong', {}, x.title), x.more && h('small', {}, x.more)), x.tag && h('span', { class: 'tag good' }, x.tag), h('small', { class: 'kind' }, t(`search.${x.kind}`)))) : h('p', { class: 'dim' }, t('search.none')));
    field.setAttribute('aria-activedescendant', shown.length ? `kp-hit-${at}` : '');
  }
  function mark(i, scroll) {
    if (i === at) return;
    list.children[at]?.setAttribute('aria-selected', 'false'); at = i;
    list.children[at]?.setAttribute('aria-selected', 'true');
    field.setAttribute('aria-activedescendant', `kp-hit-${at}`);
    if (scroll) list.children[at]?.scrollIntoView({ block: 'nearest' });
  }
  function choose(i) { const x = shown[i]; if (!x) return; close(); if (still()) x.act(); }

  field.addEventListener('input', () => { at = 0; draw(); list.scrollTop = 0; });
  field.addEventListener('keydown', (e) => {
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (step && shown.length) { e.preventDefault(); mark((at + step + shown.length) % shown.length, true); }
    else if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); choose(at); }
  });
  here.addEventListener('cancel', (e) => { e.preventDefault(); close(); });
  here.addEventListener('click', (e) => { if (e.target === here) close(); });
  document.body.append(here);
  here.showModal(); draw(); field.focus();
  api('sections').then((r) => { if (still() && here.isConnected) { sections = r.items; draw(); } }, (err) => { if (err.status !== 401 && err.code !== 'offline') showError(err); });
  return () => { ended = true; if (here.isConnected) close(); };
}
