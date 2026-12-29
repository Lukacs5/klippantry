import { h, go, t, icon, button, api, url, ask, S, page, note, empty, confirm, showError, dialog, date, update } from '../core.js';
import { hasUpdate, loadUpdates, refresh } from '../live.js';
import { runbook, startUpdate, updateLog, updateOf, updateRow, versions } from '../updates.js';
import { categoryIcon, tabs } from './store.js';
import { panelLink, panelOf } from '../panel.js';
import { restoreBackup } from './pantry.js';
import { terminal, waiting } from '../term.js';
import { oldBoards } from './boards.js';

const name = (id) => S.catalog[id]?.name || id;

export function installed(ctx) {
  const updates = h('section', { class: 'panel' });
  const mine = h('section', { class: 'panel installed-addons' });
  const log = updateLog(ctx);
  let details = {}; let newer = null; // null: still asking

  function drawUpdates() {
    const list = Object.entries(S.updates?.version_info || {}).sort(([a, x], [b, y]) => hasUpdate(y) - hasUpdate(x) || a.localeCompare(b));
    const waiting = list.filter(([, u]) => hasUpdate(u)).length;
    update(updates, h('header', {}, h('h2', {}, t('updates.title')), h('div', { class: 'row' },
      button(t('updates.check'), async () => { try { await Promise.all([ask('machine.update.refresh', {}).then(loadUpdates), look(true)]); } catch (err) { showError(err); } }, { icon: 'refresh', kind: 'small' }),
      waiting > 1 && button(t('updates.all'), () => startUpdate({}, t('updates.all_question', { n: waiting })), { kind: 'main small', icon: 'download', v: waiting }))),
    S.updatesError ? note('warn', t('updates.unavailable'), h('br'), h('small', {}, S.updatesError)) : list.length ? h('div', { class: 'list' }, list.map(([id, u]) => updateRow(id, u))) : h('p', { class: 'dim' }, t('updates.none')), log);
  }

  // ---- add-ons and who needs whom
  async function look(again) {
    try { const r = await api(`newer${again ? '?again=1' : ''}`); if (ctx.alive()) { newer = r; drawMine(); } } catch (err) { if (!newer && ctx.alive()) { newer = {}; drawMine(); } if (again) throw err; }
  }
  const behind = (e) => !!(updateOf(e)?.waiting || !updateOf(e) && newer?.[e.id]?.newer);
  // Every add-on says one of: newer there is, up to date, or not known and why.
  function freshness(e) {
    const known = updateOf(e); const own = newer?.[e.id];
    if (known) {
      if (known.waiting) return h('small', {}, h('span', { class: 'tag live' }, t('store.update')), ' ', versions(known.info));
      const odd = known.info.corrupt || !known.info.remote_version || known.info.remote_version === '?';
      return h('small', {}, odd ? h('span', { class: 'tag' }, t('newer.unknown')) : h('span', { class: 'tag good' }, icon('check', 13), t('updates.current')));
    }
    if (e.builtin) return h('small', {}, t('newer.builtin'));
    if (!newer || !S.updates && !S.updatesError) return h('small', {}, t('newer.asking'));
    if (!own) return h('small', {}, h('span', { class: 'tag' }, t('newer.unknown')), ' ', t('newer.no_folder'));
    if (own.newer === null) return h('small', {}, h('span', { class: 'tag' }, t('newer.unknown')), ' ', t('newer.no_answer'));
    return h('small', { class: 'freshness', title: t('newer.checked', { when: date(own.checked) }) }, own.newer
      ? [h('span', { class: 'tag live' }, t('newer.yes')), own.changes && h('a', { href: own.changes, target: '_blank', rel: 'noreferrer' }, t('newer.changes'))]
      : h('span', { class: 'tag good' }, icon('check', 13), t('updates.current')), own.can_track && h('span', {}, t('newer.not_listed')));
  }
  async function track(e) {
    if (!await confirm(t('newer.track_question', { name: e.name }), { yes: t('newer.track') })) return;
    try { go(`#/job/${(await api('newer', { id: e.id })).id}`); } catch (err) { showError(err); }
  }
  function drawMine() {
    const list = Object.keys(S.installed).map((id) => S.catalog[id]).filter(Boolean)
      .sort((a, b) => behind(b) - behind(a) || a.name.localeCompare(b.name));
    update(mine, h('header', {}, h('h2', {}, t('installed.addons', { n: list.length }))),
      list.length ? h('div', { class: 'list' }, list.map((e) => {
        const needs = e.requires.flatMap((d) => d.id.split('|')).filter((x) => x in S.installed);
        const users = (S.usedBy[e.id] || []).filter((x) => x in S.installed);
        return h('div', { class: 'row between top' }, h('div', { class: 'grow stack tight' },
          h('a', { href: `#/addon/${e.id}`, class: 'row' }, icon(categoryIcon(e.category), 16), h('strong', {}, e.name)),
          freshness(e),
          h('small', {}, t(`installed.by_${S.installed[e.id]}`), details[e.id]?.version && ` · ${details[e.id].version}`),
          needs.length > 0 && h('small', {}, icon('down', 13), ' ', t('installed.needs', { names: needs.map(name).join(', ') })),
          users.length > 0 && h('small', {}, icon('up', 13), ' ', t('installed.needed_by', { names: users.map(name).join(', ') }))),
        h('div', { class: 'row end' }, !updateOf(e) && newer?.[e.id]?.can_track && button(t('newer.track'), () => track(e), { kind: newer[e.id].newer ? 'main small' : 'small' }), panelOf(e.id) && h('a', { class: 'btn small', href: panelLink(e.id) }, t('panel.open')), (!e.builtin || S.installed[e.id] === 'klippantry') && button(t('installed.remove'), () => remove(e.id), { icon: 'trash', kind: 'small' })));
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
  drawUpdates(); drawMine(); loadUpdates(); look();
  api('installed').then((r) => { if (ctx.alive()) { S.installed = r.installed; details = r.details; drawMine(); } }, showError);

  const jobs = S.jobs.length > 0 && h('section', { class: 'panel' }, h('h2', {}, t('job.recent')), h('div', { class: 'list' }, [...S.jobs].reverse().map((j) =>
    h('a', { class: 'row between', href: `#/job/${j.id}` }, h('span', {}, t(`job.kind_${j.kind}`), ' ', j.title), jobTag(j)))));
  return page(t('nav.store'), t('installed.lead'), null, tabs(ctx, 'installed'), h('div', { class: 'split' }, mine, h('div', { class: 'stack' }, updates, jobs)));
}

const jobTag = (j) => h('span', { class: `tag ${{ done: 'good', failed: 'bad', rolled_back: 'warn', running: 'live' }[j.state]}` }, t(`job.${j.state}`));

// What is left to do by hand after an update.
function advice(j, old) {
  const has = (what) => j.advice?.includes(what);
  const boards = h('a', { class: 'btn main', href: '#/calibrate' }, t('boards.title'));
  return [has('flash') && (j.state === 'done' ? boards : j.state === 'rolled_back' && note('', h('p', {}, t('updates.flash', { name: j.part })),
    h('div', { class: 'row' }, button(t('updates.flash_keep'), () => startUpdate({ name: j.part, keep: true, back: j.back }, t('updates.flash_question', { name: j.part }), t('updates.flash_keep')), { icon: 'download' })))),
  has('old_firmware') && !has('flash') && j.state === 'done' && (!old || old.boards.length > 0) && note('', h('p', {}, t('updates.old_firmware')), old?.boards.length ? oldBoards(old) : h('div', { class: 'row' }, h('a', { class: 'btn', href: '#/calibrate' }, t('boards.title')))),
  has('install') && note('warn', h('p', {}, t('updates.installer')), h('pre', {}, 'cd ~/klippantry && ./install.sh')),
  has('reload') && j.state === 'done' && button(t('updates.reload'), () => location.reload(), { icon: 'refresh', kind: 'main' })];
}

// Where a job was started, or where its result is to be seen.
const backLink = (j) => ['build', 'firmware', 'board_config'].includes(j.kind)
  ? h('a', { class: 'btn', href: '#/calibrate' }, t('job.back_boards'))
  : h('a', { class: 'btn', href: '#/installed' }, t('job.back'));

export async function job(ctx, id) {
  const get = () => S.jobs.find((j) => j.id === id);
  if (!get()) await refresh();
  if (!get()) return page(t('error.no_such_job'), null, h('a', { class: 'btn', href: '#/installed' }, t('store.tab_installed')));
  const head = h('div', { class: 'stack' });
  const term = await terminal(ctx, `pty/job/${id}`);
  let old; let asked;
  // Asked anew after each flashed board: the list gets shorter.
  function findOld(j) {
    const flashed = S.jobs.filter((o) => o.kind === 'firmware' && o.state !== 'running').length;
    if (j?.kind !== 'update' || j.state !== 'done' || !j.advice?.includes('old_firmware') || asked === flashed) return;
    asked = flashed;
    api('boards/outdated', {}).then((answer) => { if (ctx.alive()) { old = answer; draw(); } }, () => {});
  }
  function draw() {
    const j = get();
    findOld(j);
    if (!j) { update(head, note('warn', t('error.no_such_job'))); return; }
    update(head, h('div', { class: 'row' }, jobTag(j), j.step && h('span', {}, j.step), h('small', {}, date(j.started)),
      j.state === 'running' && button(t('job.cancel'), async () => { if (await confirm(t(j.kind === 'firmware' ? 'boards.stop' : j.kind === 'update' ? 'updates.stop' : 'job.cancel_question'), { danger: true, yes: t('job.cancel') })) api('cancel', { id }).catch(showError); }, { icon: 'x', kind: 'small' })),
    j.state === 'running' && !['update', 'track'].includes(j.kind) && waiting(j, term),
    j.state === 'done' && note(j.message ? 'warn' : 'good', t(j.advice?.includes('flash') ? 'updates.flash_now' : j.message ? 'job.done_not_ready' : `job.done_${j.kind}`), j.kind === 'build'
      ? h('a', { class: 'btn', download: j.result, href: url('boards/file?job=' + j.id) }, t('boards.download', { file: j.result }))
      : j.result && h('pre', {}, j.result), j.message && h('pre', {}, j.message),
    j.message && j.backup && button(t('settings.restore'), () => restoreBackup(j.backup)), ' ', S.jobBack?.id === j.id ? h('a', { class: 'btn main', href: S.jobBack.href }, t('probe.continue')) : null),
    j.state === 'rolled_back' && note('warn', h('strong', {}, t('job.rolled_back_long')), h('pre', {}, j.message)),
    S.jobBack?.id === j.id && ['rolled_back', 'failed'].includes(j.state) && h('p', {}, h('a', { class: 'btn main', href: S.jobBack.href }, t('probe.back'))),
    j.kind === 'update' && j.state !== 'running' && advice(j, old),
    j.state === 'failed' && note('bad', h('strong', {}, t('job.failed_long')), h('pre', {}, j.message)),
    j.state === 'done' && j.after?.length > 0 && note('', h('strong', {}, t('updates.after')), runbook(j.after, true)),
    ['rolled_back', 'failed'].includes(j.state) && j.help?.length > 0 && note('', h('strong', {}, t('updates.help')), runbook(j.help)),
    j.interrupted && h('p', {}, button(t('settings.restore'), () => restoreBackup(j.backup), { icon: 'undo', kind: 'main' })));
  }
  draw(); ctx.on('job', draw); ctx.on('refreshed', draw);
  return page(`${t(`job.kind_${get().kind}`)} ${get().title}`, null, backLink(get()), head, term.box);
}
