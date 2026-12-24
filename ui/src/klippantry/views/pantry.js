// Safety copies, access and the settings file. Looks and menu are Mainsail's settings.
import { h, put, t, button, api, S, page, note, confirm, prompt, showError, toast, dialog, locale } from '../core.js';

const stamp = (name) => {
  const [, y, m, d, hh, mm] = name.match(/^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)/);
  return new Date(+y, m - 1, +d, +hh, +mm).toLocaleString(locale(), { dateStyle: 'medium', timeStyle: 'short' });
};

export async function restoreBackup(name, refresh) {
  if (!await confirm(t('settings.restore_question', { when: stamp(name) }), { yes: t('settings.restore'), danger: true })) return;
  try {
    const r = await api('backups', { action: 'restore', name });
    await refresh?.();
    if (!r.changed.length) { toast(t('settings.restored_none')); return; }
    if (await dialog(t('settings.restored'), [h('p', {}, t('settings.restored_text')), h('ul', { class: 'plain' }, r.changed.map((f) => h('li', {}, h('code', {}, f))))],
      [{ label: t('ui.later'), value: false }, { label: t('settings.restart'), value: true, kind: 'main' }])) await api('restart', {});
  } catch (err) { showError(err); }
}

export default function pantry() {
  const panel = (key, ...content) => h('section', { class: 'panel' }, h('h2', {}, t(`settings.${key}`)), content);


  // ---- copies of the printer configuration
  const copies = h('div', { class: 'stack' });
  async function drawCopies() {
    let items;
    try { ({ items } = await api('backups')); } catch (err) { showError(err); return; }
    put(copies, items.length ? h('div', { class: 'list' }, items.slice(0, 12).map((b) => h('div', { class: 'row between' },
      h('div', {}, stamp(b.name), h('br'), h('small', {}, reason(b.name), ' · ', t('settings.files', { n: b.files }))),
      button(t('settings.restore'), () => restoreBackup(b.name, drawCopies), { icon: 'undo', kind: 'small' })))) : h('p', { class: 'dim' }, t('settings.no_backups')));
  }
  const reason = (name) => {
    const word = name.slice(16); const label = (id) => S.catalog[id]?.name || id;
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
    panel('backups', h('div', {}, button(t('settings.backup_now'), async () => { try { await api('backups', { action: 'create' }); toast(t('settings.backup_done'), 'good'); drawCopies(); } catch (err) { showError(err); } }, { icon: 'shield' })), copies),
    h('div', { class: 'stack' },
      panel('access', location.protocol !== 'https:' && note('warn', t('settings.http')),
        h('div', { class: 'row' }, button(t('settings.password'), password, { icon: 'lock' }), button(t('settings.logout'), async () => { await api('session', { action: 'logout' }).catch(showError); location.reload(); }, { icon: 'logout' }))),
      panel('file', h('p', { class: 'dim' }, t('settings.file_text')), h('div', { class: 'row' }, button(t('settings.export'), save, { icon: 'download' }), button(t('settings.import'), () => file.click(), { icon: 'upload' }), file,
        button(t('settings.reset'), async () => { if (await confirm(t('settings.reset_question'), { yes: t('settings.reset'), danger: true })) { await api('settings', {}, 'PUT').catch(showError); location.reload(); } }, { icon: 'undo' }))),
      panel('about', h('p', {}, t('settings.about_text', { version: S.version })), h('p', { class: 'dim' }, t('settings.about_catalog', { n: Object.keys(S.catalog).length }))))));
}
