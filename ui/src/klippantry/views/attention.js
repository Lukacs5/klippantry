// For the dashboard: what waits for the owner, one line each.
import { h, t, icon, S, api, ago, update } from '../core.js';
import { hasUpdate, loadUpdates } from '../live.js';
import { boardAttention } from './boards.js';
import { dueTasks, loadTotals } from './care.js';

const FAULTS = /^(ot|otpw|s2ga|s2gb|s2vsa|s2vsb|uv_cp)$/;

export default async function attention(ctx) {
  const root = h('div', { class: 'list' });
  const row = (kind, text, href, more) => h('a', { class: 'row between', href },
    h('span', { class: `tag ${kind}` }, icon('alert', 14), text), more && h('small', {}, more));
  let shaper = null; let health = null;
  // Why Klipper stopped, and what is wrong with the computer (a weak power supply, a full card).
  const look = async () => { try { health = await api('health'); draw(); } catch { /* the Health page says more */ } };

  function draw() {
    const rows = [];
    for (const [id, s] of Object.entries(S.status)) {
      const faults = id.startsWith('tmc') ? Object.keys(s.drv_status || {}).filter((k) => FAULTS.test(k)) : [];
      if (faults.length) rows.push(['bad', id.split(' ').slice(1).join(' '), '/motors', faults.join(' ')]);
    }
    const stop = ['shutdown', 'error'].includes(S.klippy) && health?.stops[0];
    if (stop) rows.push(['bad', stop.reason.title, '/health', stop.mcu || t('nav.health')]);
    for (const f of health?.findings || []) if (f.level === 'bad' || f.id === 'disk') rows.push(['bad', t(`health.${f.id}`, f), '/health']);
    const job = S.jobs.find((j) => j.state === 'running');
    if (job?.question) rows.unshift(['warn', t('job.answer', { name: job.title }), '#/job/' + job.id]);
    else if (job) rows.push(['live', job.title, `#/job/${job.id}`, job.step]);
    const updates = Object.entries(S.updates?.version_info || {}).filter(([, u]) => hasUpdate(u)).map(([id]) => id);
    if (updates.length) rows.push(['live', t('updates.count', { n: updates.length }), '#/installed', updates.slice(0, 4).join(', ')]);
    for (const task of dueTasks()) rows.push(['warn', task.title, '/care', t('care.due')]);
    const s = S.config?.input_shaper || {};
    const axes = ['x', 'y'].filter((a) => s[`shaper_freq_${a}`] > 0)
      .map((a) => `${a.toUpperCase()} ${s[`shaper_type_${a}`] || s.shaper_type || 'mzv'} ${s[`shaper_freq_${a}`]} Hz`);
    if (axes.length || shaper) rows.push(['', t('nav.vibration'), '/vibration', [axes.join(', '), shaper && ago(shaper.time)].filter(Boolean).join(' · ')]);
    const notices = boardAttention().flat(Infinity);
    update(root, rows.map((r) => row(...r)), notices, !rows.length && !notices.length && h('span', { class: 'tag good' }, icon('check', 14), t('home.all_good')));
  }
  ctx.on('boardState', draw); ctx.on('klippy', look); look();
  await loadTotals();
  draw();
  api('measurements').then(({ items }) => { shaper = items.find((m) => m.kind.startsWith('shaper')); draw(); }, () => {});
  if (!S.updates) loadUpdates();
  for (const name of ['updates', 'job', 'settings', 'config', 'klippy', 'refreshed']) ctx.on(name, draw);
  ctx.on('status', (d) => { if (Object.keys(d).some((k) => k.startsWith('tmc'))) draw(); });
  return root;
}
