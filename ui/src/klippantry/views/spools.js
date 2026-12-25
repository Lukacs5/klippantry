import { h, t, button, api, S, page, note, empty, num, showError, icon, update } from '../core.js';
import { toolRows } from './motors.js';

const LINKS = ['spoolman', 'nfc2klipper', 'spoolsense-middleware', 'happy-hare', 'afc-klipper-add-on'];
export const spoolName = (s) => [s.filament?.vendor?.name, s.filament?.name || s.filament?.material].filter(Boolean).join(' ') || `#${s.id}`;
export const spoolColor = (s) => `#${(s.filament?.color_hex || s.filament?.multi_color_hexes?.split(',')[0] || '888888').slice(0, 6)}`;

export default async function spools(ctx) {
  const root = h('div', { class: 'stack' });
  async function load() {
    let data;
    try { data = await api('spools'); } catch {
      update(root, empty('spools', t('spools.none'), h('span', { style: { display: 'block', 'text-wrap': 'balance' } }, t('spools.none_hint')),
        S.catalog.spoolman && h('a', { class: 'btn main', href: '#/addon/spoolman' }, t('spools.get'))));
      return;
    }
    const active = data.status?.spool_id;
    const list = data.spools.filter((s) => !s.archived).sort((a, b) => (b.id === active) - (a.id === active) || (b.last_used || '').localeCompare(a.last_used || ''));
    const pick = async (id) => { try { await api('spools', { spool_id: id }); await load(); } catch (err) { showError(err); } };
    update(root, data.error && note('bad', t('spools.error')), list.length ? h('div', { class: 'tiles' }, list.map((s) => {
      const full = s.initial_weight || s.filament?.weight; const share = full ? Math.max(0, Math.min(1, (s.remaining_weight || 0) / full)) : null;
      return h('section', { class: 'panel', 'data-v': s.id }, h('header', {}, h('div', { class: 'row' }, reel(spoolColor(s), share ?? 1), h('div', {}, h('h3', {}, spoolName(s)), h('small', {}, `#${s.id} · ${s.filament?.material || '?'}`)))),
        h('div', { class: 'row between num' }, h('span', { class: 'big' }, s.remaining_weight != null ? num(s.remaining_weight) : '?', h('small', {}, ' g')), s.remaining_length != null && h('small', {}, t('spools.length', { m: num(s.remaining_length / 1000) }))),
        share != null && h('div', { class: `meter ${share < 0.1 ? 'bad' : share < 0.2 ? 'warn' : ''}` }, h('i', { style: { width: `${share * 100}%` } })),
        s.id === active ? h('div', { class: 'row between' }, h('span', { class: 'tag good' }, icon('check', 13), t('spools.active')), button(t('spools.unload'), () => pick(null), { kind: 'small' })) : button(t('spools.use'), () => pick(s.id), { kind: 'small' }));
    })) : empty('spools', t('spools.empty'), t('spools.empty_hint')));
  }
  await load();
  ctx.on('active_spool_set', load);
  return page(t('nav.spools'), t('spools.lead'), null, root,
    h('section', { class: 'panel', style: { 'max-width': '50rem' } },
      h('h2', {}, t('spools.nfc')), h('p', { style: { 'max-width': 'none', 'text-wrap': 'balance' } }, t('spools.nfc_text')), h('ul', { class: 'plain' }, ['uid', 'openprinttag', 'bambu'].map((k) => h('li', {}, t(`spools.nfc_${k}`)))), h('div', { class: 'list' }, toolRows(LINKS))));
}

// A spool seen from the side: the colored ring gets thinner as it runs out.
export function reel(color, share, size = 44) {
  const wound = 9 + 10 * share;
  const box = h('span', { class: 'reel' });
  box.innerHTML = `<svg viewBox="0 0 44 44" width="${size}" height="${size}" aria-hidden="true"><circle cx="22" cy="22" r="21" fill="var(--raised)" stroke="var(--line)"/><circle cx="22" cy="22" r="${wound}" fill="${/^#[0-9a-f]{6}$/i.test(color) ? color : '#888888'}" stroke="var(--line)"/><circle cx="22" cy="22" r="7" fill="var(--surface)" stroke="var(--line)"/></svg>`;
  return box;
}
