// Updates of add-ons and of the system, all through Moonraker's own update manager.
import { h, go, t, icon, button, api, ask, S, confirm, note, sameprinter, showError, toast } from './core.js';
import { hasUpdate, loadUpdates } from './live.js';

// Moonraker's record for an add-on: by the section's name, else by the project.
export function updateOf(e) {
  const known = S.updates?.version_info;
  if (!known || e.builtin || !(e.id in S.installed)) return null;
  const name = (e.update_manager || '').match(/\[update_manager\s+([^\]]+)\]/)?.[1].trim();
  const project = e.repo.replace(/\.git$|\/$/, '').split('/').slice(-2).join('/').toLowerCase();
  const id = known[name] ? name : Object.keys(known).find((k) => `${known[k].owner}/${known[k].repo_name}`.toLowerCase() === project);
  return id ? { id, info: known[id], waiting: !!hasUpdate(known[id]) } : null;
}
export const waiting = () => Object.values(S.catalog).filter((e) => updateOf(e)?.waiting);

export const versions = (u) => (u.package_count != null
  ? t('updates.packages', { n: u.package_count })
  : h('span', { class: 'mono' }, u.version || '?', hasUpdate(u) && ` → ${u.remote_version || ''}`));

let begin = () => {};
const place = (c) => h('small', { class: 'mono' }, c.printer && `${c.printer}: `, `${c.file}:${c.line} [${c.section}]`);
// Steps of a project's runbook.
export const runbook = (steps, several) => h('ol', { class: 'runbook' }, steps.map((s) => h('li', {}, several && s.part && h('strong', {}, `${s.part}: `), s.text,
  s.link && [' ', h('a', { href: s.link, target: '_blank', rel: 'noopener noreferrer' }, t('updates.guide'))], s.command && h('pre', {}, s.command))));
// What the new version does to the configuration, and what the project says about it.
function ahead(part, several) {
  const ours = part.notes.filter((n) => n.ours), others = part.notes.filter((n) => !n.ours);
  const text = (n) => h('p', { class: 'pre' }, n.text);
  return h('div', { class: 'stack tight' }, several && h('h3', {}, part.name),
    part.unknown && note('warn', t('updates.unknown'), h('br'), h('small', {}, part.unknown)),
    part.before.length > 0 && note('warn', h('strong', {}, t('updates.before')), runbook(part.before)),
    part.changes.length > 0 && h('div', { class: 'stack tight' }, h('strong', {}, t('updates.adapts')), part.changes.map((c) => h('div', { class: 'stack tight' },
      place(c), h('pre', { class: 'change' }, h('del', {}, c.old), '\n', h('ins', {}, c.new)), c.what && h('small', {}, c.what)))),
    part.by_hand.length > 0 && note('warn', h('strong', {}, t('updates.by_hand')), part.by_hand.map((c) => h('p', {}, place(c), h('br'), c.what))),
    ours.length > 0 && h('details', { open: ours.length < 4 }, h('summary', {}, t('updates.notes_ours', { n: ours.length })), ours.map(text)),
    others.length > 0 && h('details', {}, h('summary', {}, t('updates.notes_others', { n: others.length })), others.map(text)));
}
// One part, or all without a name. Klippantry keeps the configuration, looks afterwards and undoes a bad one.
export async function startUpdate(body, question, yes = t('updates.do')) {
  const still = sameprinter();
  try {
    const known = body.back ? { lost: [], parts: [] } : await api('update' + (body.name ? `?name=${encodeURIComponent(body.name)}` : ''));
    const lost = (names) => names.length > 0 && note('warn', t('updates.pending', { names: names.join(', ') }));
    if (!await confirm(h('div', { class: 'stack' }, h('p', {}, question), lost(known.lost), known.parts.length > 0 && h('div', { class: 'ahead stack' }, known.parts.map((p) => ahead(p, !body.name))), h('p', { class: 'dim' }, t('updates.safe'))), { yes }) || !still()) return;
    let r = await api('update', { ...body, lost: known.lost });
    if (r.lost) {
      if (!await confirm(lost(r.lost), { yes }) || !still()) return;
      r = await api('update', { ...body, lost: r.lost });
      if (r.lost) return;
    }
    go(`#/job/${r.id}`);
  } catch (err) { showError(err); }
}
async function runUpdate(method, params, question, yes = t('updates.do')) {
  if (!await confirm(question, { yes })) return;
  begin();
  try { await ask(method, params); await loadUpdates(); toast(t('updates.finished'), 'good'); } catch (err) { showError(err); }
}
// What Moonraker prints while it updates; appears with the first line.
export function updateLog(ctx) {
  const log = h('div', { class: 'console', hidden: true });
  begin = () => { log.hidden = false; };
  ctx.on('update_response', (r) => { log.hidden = false; log.append(`${r.application}: ${r.message}\n`); log.scrollTop = log.scrollHeight; });
  return log;
}

export function updateRow(id, u) {
  const trouble = u.is_valid === false || u.corrupt || u.is_dirty;
  const commits = u.commits_behind || [];
  return h('div', { class: 'row between top' }, h('div', { class: 'grow stack tight' }, h('strong', {}, id), versions(u),
    trouble && h('small', {}, icon('alert', 13), ' ', u.is_dirty ? t('updates.dirty') : t('updates.broken'), ' ', (u.warnings || []).slice(0, 2).join(' ')),
    commits.length > 0 && h('details', { 'data-id': `commits ${id}` }, h('summary', {}, t('updates.changes', { n: u.commits_behind_count || commits.length })),
      h('ul', { class: 'plain' }, commits.slice(0, 25).map((c) => h('li', {}, c.subject))))),
  h('div', { class: 'row' }, hasUpdate(u) ? button(t('updates.update'), () => startUpdate({ name: id }, t(id === 'system' ? 'updates.question_system' : 'updates.question', { name: id })), { kind: 'main small', icon: 'download' })
    : h('span', { class: 'tag good' }, icon('check', 13), t('updates.current')),
  trouble && u.package_count == null && button(t('updates.repair'), () => runUpdate('machine.update.recover', { name: id, hard: false }, t('updates.repair_question', { name: id }), t('updates.repair')), { kind: 'small' }),
  u.rollback_version && u.rollback_version !== u.version && u.rollback_version !== '?' && button(t('updates.back'), () => startUpdate({ name: id, back: true }, t('updates.back_question', { name: id, version: u.rollback_version }), t('updates.back')), { kind: 'small', icon: 'undo', title: u.rollback_version })));
}
