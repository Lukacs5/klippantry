import { h, go, put, t, icon, button, api, url, ask, S, page, note, empty, confirm, showError, dialog, date } from '../core.js';
import { hasUpdate, loadUpdates, refresh } from '../live.js';
import { updateLog, updateOf, updateRow, runUpdate, versions } from '../updates.js';
import { categoryIcon, tabs } from './store.js';
import { restoreBackup } from './pantry.js';
import { terminal, waiting } from '../term.js';

const name = (id) => S.catalog[id]?.name || id;

export function installed(ctx) {
  const updates = h('section', { class: 'panel' });
  const mine = h('section', { class: 'panel' });
  const log = updateLog(ctx);
  let details = {};

  function drawUpdates() {
    const list = Object.entries(S.updates?.version_info || {}).sort(([a, x], [b, y]) => hasUpdate(y) - hasUpdate(x) || a.localeCompare(b));
    const waiting = list.filter(([, u]) => hasUpdate(u)).length;
    put(updates, h('header', {}, h('h2', {}, t('updates.title')), h('div', { class: 'row' },
      button(t('updates.check'), async () => { try { await ask('machine.update.refresh', {}); await loadUpdates(); } catch (err) { showError(err); } }, { icon: 'refresh', kind: 'small' }),
      waiting > 1 && button(t('updates.all'), () => runUpdate('machine.update.full', undefined, t('updates.all_question', { n: waiting })), { kind: 'main small', icon: 'download' }))),
    S.updatesError ? note('warn', t('updates.unavailable'), h('br'), h('small', {}, S.updatesError)) : list.length ? h('div', { class: 'list' }, list.map(([id, u]) => updateRow(id, u))) : h('p', { class: 'dim' }, t('updates.none')), log);
  }

  // ---- add-ons and who needs whom
  function drawMine() {
    const list = Object.keys(S.installed).map((id) => S.catalog[id]).filter(Boolean)
      .sort((a, b) => !!updateOf(b)?.waiting - !!updateOf(a)?.waiting || a.name.localeCompare(b.name));
    put(mine, h('header', {}, h('h2', {}, t('installed.addons', { n: list.length }))),
      list.length ? h('div', { class: 'list' }, list.map((e) => {
        const needs = e.requires.flatMap((d) => d.id.split('|')).filter((x) => x in S.installed);
        const users = (S.usedBy[e.id] || []).filter((x) => x in S.installed);
        return h('div', { class: 'row between top' }, h('div', { class: 'grow stack tight' },
          h('a', { href: `#/addon/${e.id}`, class: 'row' }, icon(categoryIcon(e.category), 16), h('strong', {}, e.name)),
          updateOf(e)?.waiting && h('small', {}, h('span', { class: 'tag live' }, t('store.update')), ' ', versions(updateOf(e).info)),
          h('small', {}, t(`installed.by_${S.installed[e.id]}`), details[e.id]?.version && ` · ${details[e.id].version}`),
          needs.length > 0 && h('small', {}, icon('down', 13), ' ', t('installed.needs', { names: needs.map(name).join(', ') })),
          users.length > 0 && h('small', {}, icon('up', 13), ' ', t('installed.needed_by', { names: users.map(name).join(', ') }))),
        (!e.builtin || S.installed[e.id] === 'klippantry') && button(t('installed.remove'), () => remove(e.id), { icon: 'trash', kind: 'small' }));
      })) : empty('installed', t('installed.none'), t('installed.none_hint'), h('a', { class: 'btn main', href: '#/store' }, t('nav.store'))));
  }
  async function remove(id) {
    try {
      const p = await api(`remove?id=${encodeURIComponent(id)}`);
      const stops = [p.needed_by.length > 0 && note('bad', t('remove.needed', { names: p.needed_by.map(name).join(', ') })),
        p.own_sections.length > 0 && note('warn', t('remove.sections'), h('ul', { class: 'plain' }, p.own_sections.map((s) => h('li', {}, h('code', {}, `[${s.section}]`), ` ${s.file.split('/').pop()}:${s.line}`)))),
        !p.automatic && note('', t('remove.manual'))].filter(Boolean);
      const ok = await dialog(t('remove.title', { name: p.name }), stops.length ? stops : [h('p', {}, t('remove.what')), p.folder && h('p', { class: 'dim' }, t('remove.folder', { folder: p.folder })), p.uninstaller && h('p', { class: 'dim' }, t('remove.script', { script: p.uninstaller }))],
        stops.length ? [{ label: t('ui.close'), value: false }] : [{ label: t('ui.cancel'), value: false }, { label: t('installed.remove'), value: true, kind: 'danger' }]);
      if (ok) go(`#/job/${(await api('remove', { id })).id}`);
    } catch (err) { showError(err); }
  }
  ctx.on('updates', () => { drawUpdates(); drawMine(); }); ctx.on('installed', drawMine);
  drawUpdates(); drawMine(); loadUpdates();
  api('installed').then((r) => { S.installed = r.installed; details = r.details; if (ctx.alive()) drawMine(); }, showError);

  const jobs = S.jobs.length > 0 && h('section', { class: 'panel' }, h('h2', {}, t('job.recent')), h('div', { class: 'list' }, [...S.jobs].reverse().map((j) =>
    h('a', { class: 'row between', href: `#/job/${j.id}` }, h('span', {}, t(`job.kind_${j.kind}`), ' ', j.title), jobTag(j)))));
  return page(t('nav.store'), t('installed.lead'), null, tabs(ctx, 'installed'), h('div', { class: 'split' }, mine, h('div', { class: 'stack' }, updates, jobs)));
}

const jobTag = (j) => h('span', { class: `tag ${{ done: 'good', failed: 'bad', rolled_back: 'warn', running: 'live' }[j.state]}` }, t(`job.${j.state}`));

export async function job(ctx, id) {
  const get = () => S.jobs.find((j) => j.id === id);
  if (!get()) await refresh();
  if (!get()) return page(t('error.no_such_job'), null, h('a', { class: 'btn', href: '#/installed' }, t('store.tab_installed')));
  const head = h('div', { class: 'stack' });
  const term = await terminal(ctx, `pty/job/${id}`);
  function draw() {
    const j = get();
    if (!j) { put(head, note('warn', t('error.no_such_job'))); return; }
    put(head, h('div', { class: 'row' }, jobTag(j), j.step && h('span', {}, j.step), h('small', {}, date(j.started)),
      j.state === 'running' && button(t('job.cancel'), async () => { if (await confirm(t(j.kind === 'firmware' ? 'boards.stop' : 'job.cancel_question'), { danger: true, yes: t('job.cancel') })) api('cancel', { id }).catch(showError); }, { icon: 'x', kind: 'small' })),
    j.state === 'running' && waiting(j, term),
    j.state === 'done' && note(j.message ? 'warn' : 'good', t(j.message ? 'job.done_not_ready' : `job.done_${j.kind}`), j.kind === 'build'
      ? h('a', { class: 'btn', download: j.result, href: url('boards/file?job=' + j.id) }, t('boards.download', { file: j.result }))
      : j.result && h('pre', {}, j.result), j.message && h('pre', {}, j.message),
    j.message && j.backup && button(t('settings.restore'), () => restoreBackup(j.backup)), ' ', S.jobBack?.id === j.id ? h('a', { class: 'btn main', href: S.jobBack.href }, t('probe.continue')) : h('a', { href: '#/installed' }, t('store.tab_installed'))),
    j.state === 'rolled_back' && note('warn', h('strong', {}, t('job.rolled_back_long')), h('pre', {}, j.message)),
    S.jobBack?.id === j.id && ['rolled_back', 'failed'].includes(j.state) && h('p', {}, h('a', { class: 'btn', href: S.jobBack.href }, t('probe.back'))),
    j.state === 'failed' && note('bad', h('strong', {}, t('job.failed_long')), h('pre', {}, j.message)),
    j.interrupted && h('p', {}, button(t('settings.restore'), () => restoreBackup(j.backup), { icon: 'undo', kind: 'main' })));
  }
  draw(); ctx.on('job', draw); ctx.on('refreshed', draw);
  return page(`${t(`job.kind_${get().kind}`)} ${get().title}`, null, null, head, term.box);
}
