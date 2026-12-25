// Missing devices and their reversible configuration changes.
import { h, put, t, date, button, api, go, note, S, isBusy, errorText, showError } from '../core.js';

export const printing = (data) => isBusy() || data.printing.includes(data.printer);
export const running = (data) => data.running || S.jobs.some((j) => j.state === 'running');
export const ours = (data, group) => data[group].filter((m) => m.printer === data.printer);
export const commented = (m) => m.marker === '#';
const SENSOR = /^(adxl345|lis2dw|lis3dh|mpu9250|icm20948|resonance_tester)\b/;
const file = (m) => m.file.split('/').pop();
export const occurrence = (m) => ['missing', m.printer, m.section, m.path, m.since || m.returned || m.marker].join('-');

function message(m) {
  return h('div', { class: 'stack tight grow usb-message' },
    h('strong', {}, m.name, ' · ', t('boards.since', { when: date(m.since) })),
    h('code', {}, m.path), h('small', {}, t('boards.cable')));
}

export function restart(m) {
  const data = S.boards;
  if (!data || S.klippy === 'ready' || printing(data) || running(data)) return;
  if (ours(data, 'back').some((b) => occurrence(b) === occurrence(m))) api('restart', {}).catch(showError);
}

// Buttons act on these very objects: rows are drawn again when one of them was replaced.
const born = new WeakMap(); let count = 0;
export function mark(data, item) {
  if (!born.has(data)) born.set(data, ++count);
  return `${born.get(data)} ${JSON.stringify(item) ?? ''}`;
}

export function deviceRows(data, review) {
  const locked = printing(data) || running(data);
  return [
    ours(data, 'missing').map((m) => h('div', { class: 'row between', 'data-v': mark(data, m) }, message(m),
      !locked && button(t('ui.look'), () => review(m), { kind: 'small' }))),
    ours(data, 'back').map((m) => h('div', { class: 'row between', 'data-v': mark(data, m) }, t('boards.back', m),
      !locked && S.klippy !== 'ready' && button(t('boards.restart'), () => restart(m), { kind: 'small' }))),
    ours(data, 'off').map((m) => h('div', { class: 'row between', 'data-v': mark(data, m) },
      h('div', { class: 'stack tight' }, commented(m) ? [h('strong', {}, m.name), t('boards.known', { file: file(m) })]
        : [m.connected && h('strong', {}, t('boards.back', m)), t('boards.offline', m)], h('code', {}, m.path)),
      !locked && m.connected && button(t('boards.on'), () => review(m, 'on'), { kind: 'small' }))),
  ];
}

function lines(part) {
  const text = part.text.replace(/\r?\n$/, '').split(/\r?\n/).map((s, i) => (part.line + i) + '  ' + s);
  return [h('code', {}, part.file), h('pre', { class: 'console' }, text.join('\n'))];
}

export function recovery(data, m, action, finish) {
  const box = h('dialog', { class: 'kp dialog boards' });
  const body = h('div', { class: 'stack' });
  const actions = h('div', { class: 'row end' });
  const error = h('div', {});
  const wait = () => finish(true);
  const close = () => { box.close(); box.remove(); };
  const cancel = button(t(m.since ? 'boards.wait_for' : 'ui.cancel'), wait);
  let saving = false;

  async function preview(mode) {
    actions.inert = true;
    const request = { file: m.file, line: m.line, section: m.section, path: m.path, action: mode, name: m.name };
    try {
      const plan = await api('boards/preview', request);
      if (!box.isConnected) return;
      const restore = mode === 'on';
      const remove = mode === 'remove' && m.managed;
      // Nothing else needs a sensor that is gone, so these are ticked already.
      const selected = new Set(plan.refs.map((part, i) => (SENSOR.test(part.section) && !part.protected ? i : -1)).filter((i) => i >= 0));
      put(body, commented(m) && h('p', {}, t('boards.known', { file: file(m) })), !restore && plan.refs.length > 0 && note('warn', t('boards.refs')),
        plan.refs.map((part, i) => h('div', { class: 'stack tight' },
          h('label', { class: 'check' }, !restore && !part.protected && h('input', { type: 'checkbox', checked: selected.has(i),
            onchange: (e) => e.target.checked ? selected.add(i) : selected.delete(i) }),
          '[' + part.section + '] · ' + part.file + ':' + (part.reference || part.line)),
          h('details', {}, h('summary', {}, t('ui.look')), lines(part)))),
        h('p', {}, t(commented(m) ? 'boards.uncomment' : restore ? 'boards.restore_lines' : remove ? 'boards.delete_file' : 'boards.comment')),
        lines(plan.main), h('small', {}, t('boards.change')));
      put(actions, cancel, button(t(restore ? 'boards.on' : remove ? 'boards.remove' : 'boards.off'), async () => {
        saving = actions.inert = true;
        try {
          const endpoint = remove ? 'boards/remove' : 'boards/switch';
          const job = await api(endpoint, { ...request, revision: plan.revision, refs: [...selected] });
          if (box.isConnected) { finish(false); go('#/job/' + job.id); }
        } catch (err) {
          saving = actions.inert = false;
          put(error, note('bad', errorText(err)));
        }
      }, { kind: remove ? 'danger' : 'main' }));
    } catch (err) { put(error, note('bad', errorText(err))); }
    actions.inert = false;
  }

  put(box, h('div', { class: 'stack' }, h('h2', {}, commented(m) ? t('boards.known_title', m) : [data.name, ' · [', m.section, ']']),
    m.since && message(m), body, error, actions));
  put(actions, cancel, !action && !m.protected && [
    button(t('boards.off'), () => preview('off')), button(t('boards.removed'), () => preview('remove'))]);
  document.body.append(box);
  box.addEventListener('cancel', (e) => { e.preventDefault(); if (!saving) wait(); });
  box.showModal();
  cancel.focus();
  if (action) preview(action);
  function update(fresh) {
    const group = m.since ? 'missing' : m.marker ? 'off' : action === 'off' ? 'used' : 'managed';
    const current = ours(fresh, group).some((item) => item.path === m.path && item.section === m.section
      && item.since === m.since && item.connected === m.connected);
    if (!saving && (!current || printing(fresh) || running(fresh))) finish(false);
  }
  return { close, update, recovery: true };
}
