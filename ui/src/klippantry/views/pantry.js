// Safety copies, access and the settings file. Looks and menu are Mainsail's settings.
import { h, t, button, api, S, sameprinter, set, setting, page, note, confirm, prompt, showError, toast, dialog, locale, update } from '../core.js';

const stamp = (name) => {
  const [, y, m, d, hh, mm] = name.match(/^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)/);
  return new Date(+y, m - 1, +d, +hh, +mm).toLocaleString(locale(), { dateStyle: 'medium', timeStyle: 'short' });
};

// What is different now, file by file.
export async function compare(name, refresh) {
  const still = sameprinter();
  let files;
  try { ({ files } = await api('backups', { action: 'compare', name })); } catch (err) { showError(err); return; }
  if (!still()) return;
  const count = (f, kind) => f.lines.filter((l) => l?.[0] === kind).length;
  const MOST = 400;
  const chosen = await dialog(t('compare.title', { when: stamp(name) }), files.length ? [h('p', { class: 'dim' }, t('compare.text')),
    files.map((f) => h('details', { class: 'compare', open: files.length === 1 },
      h('summary', {}, h('strong', {}, f.file), ' ', h('small', {}, f.state === 'changed' ? t('compare.lines', { less: count(f, '-'), more: count(f, '+') }) : t(`compare.${f.state}`))),
      h('pre', { class: 'diff' }, f.lines.slice(0, MOST).map((l) => (l ? h('span', { class: { '-': 'out', '+': 'in' }[l[0]] || null }, h('i', {}, l[2] ?? l[1]), `${l[0]} ${l[3]}`) : h('hr')))),
      f.lines.length > MOST && h('small', {}, t('compare.long', { n: MOST })),
      f.state !== 'new' && button(t('compare.file'), (e) => { const box = e.target.closest('dialog'); box.chosen = f.file; box.dispatchEvent(new Event('cancel')); }, { icon: 'undo', kind: 'small' })))]
    : h('p', {}, t('compare.same')), [{ label: t('ui.close'), value: '' }, files.length > 1 && { label: t('settings.restore'), value: true, kind: 'main' }].filter(Boolean));
  if (chosen && still()) restoreBackup(name, refresh, chosen === true ? null : chosen);
}

export async function restoreBackup(name, refresh, only = null) {
  const still = sameprinter();
  if (!await confirm(only ? t('compare.file_question', { file: only, when: stamp(name) }) : t('settings.restore_question', { when: stamp(name) }), { yes: t('settings.restore'), danger: true }) || !still()) return;
  try {
    const r = await api('backups', { action: 'restore', name, ...(only && { file: only }) });
    if (!still()) return;
    await refresh?.();
    if (!r.changed.length) { toast(t('settings.restored_none')); return; }
    if (await dialog(t('settings.restored'), [h('p', {}, t('settings.restored_text')), h('ul', { class: 'plain' }, r.changed.map((f) => h('li', {}, h('code', {}, f)))),
      r.left.length > 0 && note('warn', t('settings.restored_left', { files: r.left.join(', ') }))],
      [{ label: t('ui.later'), value: false }, { label: t('settings.restart'), value: true, kind: 'main' }]) && still()) await api('restart', {});
  } catch (err) { showError(err); }
}

export default function pantry() {
  const panel = (key, ...content) => h('section', { class: 'panel' }, h('h2', {}, t(`settings.${key}`)), content);

  // ---- copies of the printer configuration
  const copies = h('div', { class: 'stack' }); const FEW = 12, KEEP = 5; let all = false;
  async function drawCopies() {
    let items;
    try { ({ items } = await api('backups')); } catch (err) { showError(err); return; }
    const shown = all ? items : items.slice(0, FEW);
    update(copies, items.length ? h('div', { class: 'list' }, shown.map((b) => h('div', { class: 'row between', 'data-v': b.name },
      h('div', {}, stamp(b.name), h('br'), h('small', {}, reason(b), ' · ', t('settings.files', { n: b.files }))),
      h('div', { class: 'row' }, button(t('settings.compare'), () => compare(b.name, drawCopies), { kind: 'small' }),
        button(t('settings.restore'), () => restoreBackup(b.name, drawCopies), { icon: 'undo', kind: 'small' }),
        button('', () => remove([b.name], t('settings.backup_delete_question', { when: stamp(b.name) })), { icon: 'trash', title: t('ui.delete'), kind: 'quiet small' }))))) : h('p', { class: 'dim' }, t('settings.no_backups')),
    h('div', { class: 'row' }, items.length > shown.length && button(t('settings.backup_show', { n: items.length }), () => { all = true; drawCopies(); }, { kind: 'small' }),
      items.length > KEEP && button(t('settings.backup_keep', { n: KEEP }), () => remove(items.slice(KEEP).map((b) => b.name), t('settings.backup_delete_old', { n: items.length - KEEP })), { icon: 'trash', kind: 'small', v: items.map((b) => b.name).join() })));
  }
  async function remove(names, question) {
    if (!await confirm(question, { yes: t('ui.delete'), danger: true })) return;
    try { toast(t('settings.backup_deleted', { n: (await api('backups', { action: 'delete', names })).deleted.length }), 'good'); } catch (err) { showError(err); }
    drawCopies();
  }
  const reason = ({ name, title = '' }) => {
    const word = name.slice(16); const label = (id) => S.catalog[id]?.name || id;
    // Backups of older versions do not say what they were made for.
    if (/^before-install(-\d+)?$/.test(word)) return title ? t('backup.install', { name: title }) : t('backup.before_install');
    if (/^before-remove(-\d+)?$/.test(word)) return title ? t('backup.remove', { name: title }) : t('backup.before_remove');
    if (/^before-board-config/.test(word)) return t('backup.board', { name: title }).trim();
    if (/^before-probe-config/.test(word)) return t('backup.probe', { name: title }).trim();
    if (/^before-undo/.test(word)) return t('backup.undo', { name: title && `(${title})` }).trim();
    if (/^before-track/.test(word)) return t('backup.track', { name: title }).trim();
    if (/^before-tune/.test(word)) return t('backup.tune', { name: title }).trim();
    if (/^auto(-\d+)?$/.test(word)) return t('backup.auto');
    if (/^manual/.test(word)) return t('backup.manual');
    if (/^before-restore/.test(word)) return t('backup.restore');
    if (/^before-removing-/.test(word)) return t('backup.remove', { name: label(word.slice(16)) });
    return t('backup.install', { name: label(word.replace(/^before-/, '')) });
  };
  drawCopies();

  // ---- settings as a file
  const file = h('input', { type: 'file', accept: 'application/json,.json', hidden: true, onchange: async () => {
    try {
      const data = JSON.parse(await file.files[0].text());
      if (data?.app !== 'klippantry' || typeof data.settings !== 'object') throw new Error(t('settings.bad_file'));
      if (!await confirm(t('settings.import_question'), { yes: t('settings.import') })) return;
      await api('settings', data.settings, 'PUT'); location.reload();
    } catch (err) { toast(err instanceof SyntaxError ? t('settings.bad_file') : String(err.message), 'bad'); }
    file.value = '';
  } });
  const save = () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify({ app: 'klippantry', settings: S.settings }, null, 1)], { type: 'application/json' }));
    h('a', { href: url, download: 'klippantry-settings.json' }).click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  async function password() {
    const v = await prompt(t('settings.password'), [{ label: t('settings.password_old'), type: 'password' }, { label: t('login.new_password'), type: 'password', hint: t('settings.password_hint') }]);
    if (!v) return;
    try { await api('session', { action: 'change', password: v[0], new: v[1] }); toast(t('settings.password_done'), 'good'); } catch (err) { showError(err); }
  }

  return page('Klippantry', null, null, h('div', { class: 'split' },
    panel('backups', h('p', { class: 'dim' }, t('settings.backups_text')), h('div', {}, button(t('settings.backup_now'), async () => { try { await api('backups', { action: 'create' }); toast(t('settings.backup_done'), 'good'); drawCopies(); } catch (err) { showError(err); } }, { icon: 'shield' })),
      h('label', { class: 'check' }, h('input', { type: 'checkbox', checked: setting('autoBackup') !== false, onchange: (e) => set({ autoBackup: e.target.checked }) }), t('settings.backup_auto')), copies),
    h('div', { class: 'stack' },
      panel('access', location.protocol !== 'https:' && note('warn', t('settings.http')),
        h('div', { class: 'row' }, button(t('settings.password'), password, { icon: 'lock' }), button(t('settings.logout'), async () => { await api('session', { action: 'logout' }).catch(showError); location.reload(); }, { icon: 'logout' }))),
      panel('file', h('p', { class: 'dim' }, t('settings.file_text')), h('div', { class: 'row' }, button(t('settings.export'), save, { icon: 'download' }), button(t('settings.import'), () => file.click(), { icon: 'upload' }), file,
        button(t('settings.reset'), async () => { if (await confirm(t('settings.reset_question'), { yes: t('settings.reset'), danger: true })) { await api('settings', {}, 'PUT').catch(showError); location.reload(); } }, { icon: 'undo' }))),
      panel('about', h('p', {}, t('settings.about_text', { version: S.version })), h('p', { class: 'dim' }, t('settings.about_catalog', { n: Object.keys(S.catalog).length }))))));
}
