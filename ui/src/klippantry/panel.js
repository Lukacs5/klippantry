// Which add-ons have a page of their own here, and where it is.
import { h, t, S, update } from './core.js';

export const panelOf = (id) => S.panels?.[id];
export const panelName = (id) => panelOf(id).title || S.catalog[id]?.name || id;
export const panels = (place) => Object.keys(S.panels || {}).filter((id) => id in S.installed && (!place || S.panels[id].places?.includes(place)))
  .sort((a, b) => panelName(a).localeCompare(panelName(b)));
// It lives beside the page it belongs to; without one, in the store.
export const panelLink = (id, place = panelOf(id).places?.[0]) => (place ? `#/${place}/with-${id}` : `#/panel/${id}`);

// Our own page and those of the add-ons for the same thing, side by side. Nothing is replaced.
export function placeTabs(ctx, place, current) {
  const row = h('nav', { class: 'chips store-tabs' });
  const draw = () => {
    const list = panels(place);
    row.hidden = !list.length;
    update(row, h('a', { class: 'chip', href: `#/${place}`, 'aria-current': current ? null : 'page' }, t('panel.own')),
      list.map((id) => h('a', { class: 'chip', href: panelLink(id, place), 'aria-current': id === current ? 'page' : null }, panelName(id))));
  };
  draw(); ctx.on('installed', draw); ctx.on('refreshed', draw);
  return row;
}
