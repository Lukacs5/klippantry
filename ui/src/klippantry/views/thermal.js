// Heat bends frames: two bed meshes tell how much, a small sum tells why.
import { h, put, t, icon, button, api, S, page, note, empty, num, date, prompt, confirm, hasSection, showError, sensorName, update } from '../core.js';
import { heatmap, surface } from '../charts.js';
import { meshDifference, bow, range } from '../signal.js';
import { toolRows } from './motors.js';

// Typical sections; good for the size of the effect, not for a drawing.
// a: area mm2, i: second moment mm4, h: height mm, e: N/mm2, k: 1e-6/K
const RAILS = { mgn7: { a: 28, i: 42, h: 5 }, mgn9: { a: 47, i: 125, h: 6.5 }, mgn12: { a: 78, i: 330, h: 8 } };
const BEAMS = { 1515: { a: 95, i: 1800, h: 15 }, 2020: { a: 160, i: 6800, h: 20 }, 2040: { a: 290, i: 47000, h: 40 }, 3030: { a: 320, i: 28000, h: 30 } };
const STEEL = { e: 200000, k: 10.5 }; const ALU = { e: 69000, k: 23.4 };

// Two bars that want to grow differently but are screwed together bend.
export function bend(rail, beam, length, dT) {
  const d = rail.h / 2 + beam.h / 2;
  const stiff = STEEL.e * rail.i + ALU.e * beam.i;
  const curve = (ALU.k - STEEL.k) * 1e-6 * dT * d / (stiff * (1 / (STEEL.e * rail.a) + 1 / (ALU.e * beam.a)) + d * d);
  return curve * length * length / 8;
}

export default async function thermal(ctx) {
  const result = h('div', { class: 'stack' }); const saved = h('section', { class: 'panel' });
  let items = []; let cold = ''; let hot = ''; let solid = false;

  async function load() {
    items = (await api('measurements')).items.filter((m) => m.kind === 'mesh');
    if (!items.some((m) => m.id === cold)) cold = items[1]?.id || '';
    if (!items.some((m) => m.id === hot)) hot = items[0]?.id || '';
    drawSaved(); drawResult();
  }
  const title = (m) => m.label || date(m.time);
  const warm = (m) => { const v = Object.entries(m.temps || {}).filter(([n]) => !n.startsWith('tmc')); return v.map(([n, x]) => `${sensorName(n)} ${num(x)}°`).join(' · '); };

  function drawSaved() {
    const pick = (value, onpick, label) => h('label', { class: 'field grow', style: { 'flex-basis': '205px' } }, h('span', {}, label), h('select', { onchange: (e) => { onpick(e.target.value); drawResult(); } },
      items.map((m) => h('option', { value: m.id, selected: m.id === value }, title(m)))));
    update(saved, h('header', { style: { 'flex-wrap': 'wrap' } }, h('h2', {}, t('thermal.meshes')), button(t('thermal.remember'), async () => {
      const v = await prompt(t('thermal.remember'), [{ label: t('vibration.label'), placeholder: t('thermal.label_example') }]);
      if (v) try { await api('mesh', { label: v[0] }); await load(); } catch (err) { showError(err); }
    }, { icon: 'plus', kind: 'main small', disabled: !hasSection('bed_mesh') || S.klippy !== 'ready' })),
    items.length > 1 && h('div', { class: 'row top' }, pick(cold, (v) => { cold = v; }, t('thermal.cold')), pick(hot, (v) => { hot = v; }, t('thermal.hot'))),
    items.length ? h('div', { class: 'list' }, items.map((m) => h('div', { class: 'row between', 'data-v': m.id }, h('div', { class: 'grow' }, title(m), h('br'), h('small', {}, t('thermal.range', { mm: num(range(m.mesh.matrix), 3) }), ' · ', warm(m))),
      button('', async () => { if (await confirm(t('vibration.delete_question'), { yes: t('ui.delete'), danger: true })) { await api('measurements', { action: 'delete', id: m.id }).catch(showError); load(); } }, { icon: 'trash', title: t('ui.delete'), kind: 'quiet small' }))))
      : h('p', { class: 'dim' }, t('thermal.none')));
  }

  function drawResult() {
    const a = items.find((m) => m.id === cold); const b = items.find((m) => m.id === hot);
    const shape = (mesh) => (solid ? surface(mesh) : heatmap(mesh));
    const toggle = button(t(solid ? 'thermal.flat' : 'thermal.solid'), () => { solid = !solid; drawResult(); }, { icon: 'layers', kind: 'small' });
    if (!b) { put(result, h('section', { class: 'panel' }, empty('thermal', t('thermal.empty'), t('thermal.empty_text')))); return; }
    if (!a || a === b) { put(result, h('section', { class: 'panel' }, h('header', {}, h('h2', {}, title(b)), toggle), shape(b.mesh))); return; }
    const diff = meshDifference(a.mesh, b.mesh);
    if (!diff) { put(result, note('warn', t('thermal.no_overlap'))); return; }
    const x = bow(diff.matrix, 'x'); const y = bow(diff.matrix, 'y'); const all = range(diff.matrix);
    const strong = Math.max(Math.abs(x || 0), Math.abs(y || 0));
    const value = (label, v) => h('div', {}, h('div', { class: 'big', style: { 'font-size': 'clamp(1.25rem, 6.8cqi, 2.5rem)' } }, v == null ? '?' : `${v > 0 ? '+' : ''}${num(v, 3)}`, h('small', {}, ' mm')), h('small', {}, label));
    put(result, h('section', { class: 'panel' }, h('header', {}, h('h2', {}, t('thermal.change')), toggle),
      h('div', { class: 'row between', style: { 'container-type': 'inline-size' } }, value(t('thermal.bow_x'), x), value(t('thermal.bow_y'), y), value(t('thermal.total'), all)),
      shape(diff), note(all < 0.05 ? 'good' : strong > all * 0.4 ? 'warn' : '', h('p', {}, t(all < 0.05 ? 'thermal.small' : strong > all * 0.4 ? 'thermal.bowed' : 'thermal.other')), all >= 0.05 && h('p', {}, t('thermal.advice')))),
    h('div', { class: 'tiles', style: { '--tile': 'max(320px, 40%)', gap: 'var(--gap)' } }, [a, b].map((m) => h('section', { class: 'panel' }, h('h3', {}, title(m)), shape(m.mesh)))));
  }

  // ---- why it bends
  const select = (map, value) => h('select', { onchange: () => sum() }, Object.keys(map).map((k) => h('option', { value: k, selected: k === value }, k.toUpperCase())));
  const rail = select(RAILS, 'mgn12'); const beam = select(BEAMS, '2020');
  const length = h('input', { type: 'number', value: '350', min: '50', max: '1500', oninput: () => sum() }); const rise = h('input', { type: 'number', value: '30', min: '1', max: '100', oninput: () => sum() });
  const answer = h('div', { class: 'big' }); const picture = h('div', {});
  function sum() {
    const f = bend(RAILS[rail.value], BEAMS[beam.value], +length.value || 0, +rise.value || 0);
    put(answer, `≈ ${num(f, 2)}`, h('small', {}, ' mm'));
    const up = Math.min(34, f * 90);
    // Drawn with numbers only, so nothing from outside gets into the markup.
    picture.innerHTML = `<svg viewBox="0 0 420 90" width="100%" height="90" aria-hidden="true"><path d="M20 62Q210 ${62 - 2 * up} 400 62" fill="none" stroke="var(--line)" stroke-width="16"/><path d="M20 73Q210 ${73 - 2 * up} 400 73" fill="none" stroke="var(--accent)" stroke-width="6"/><path d="M20 78H400" stroke="var(--ink-2)" stroke-dasharray="4 5"/></svg>`;
  }
  sum();
  await load();
  ctx.on('klippy', drawSaved); ctx.on('config', drawSaved); ctx.on('refreshed', drawSaved);
  const thermalIds = Object.values(S.catalog).filter((e) => e.category === 'thermal').map((e) => e.id);
  const tools = toolRows(thermalIds);
  const middle = Math.ceil(tools.length / 2);
  return page(t('nav.thermal'), t('thermal.lead'), h('a', { class: 'btn', href: '#/calibrate/thermal-drift' }, icon('calibrate', 16), t('thermal.how')),
    h('div', { class: 'split' }, result, h('div', { class: 'stack' }, saved,
      h('section', { class: 'panel' }, h('h2', {}, t('thermal.why')), h('p', {}, t('thermal.why_text')), picture, answer,
        h('div', { class: 'tiles', style: { '--tile': 'max(120px, 40%)', gap: 'var(--gap)' } }, [['rail', rail], ['beam', beam], ['length', length], ['rise', rise]].map(([k, el]) => h('label', { class: 'field' }, h('span', {}, t(`thermal.${k}`)), el))),
        h('small', {}, t('thermal.estimate'))))),
    h('section', { class: 'panel' }, h('h2', {}, t('thermal.tools')),
      h('div', { class: 'row top', style: { gap: '20px 28px' } }, [tools.slice(0, middle), tools.slice(middle)].map((rows) =>
        rows.length > 0 && h('div', { class: 'list grow', style: { 'flex-basis': '360px' } }, rows)))));
}
