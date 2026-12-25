import { h, t, api, url, update, page, button, note, ago, locale, num, showError, openFile } from '../core.js';

function stopRow(stop) {
  const { reason, time, printing, mcu, extra, flags, line } = stop;
  const when = time == null ? t('health.unknown') : new Date(time * 1000).toLocaleString(locale());
  return h('div', {},
    h('div', { class: 'row between' },
      h('strong', {}, [mcu, reason.title, extra].filter(Boolean).join(' · ')),
      h('small', {}, when, printing != null && ' · ', printing != null && t(printing ? 'health.printing' : 'health.idle'))),
    h('p', {}, reason.meaning, flags?.length > 0 && ' ' + flags.map((f) => t(`health.${f}`)).join(', ')),
    h('details', { 'data-id': [time, line].join('/') }, h('summary', {}, t('health.checks')), h('div', { class: 'stack tight' },
      h('ol', { class: 'plain' }, reason.checks.map((text) => h('li', {}, text))),
      reason.link && h('a', { href: reason.link, target: '_blank', rel: 'noopener noreferrer' }, t('health.docs')),
      h('pre', { class: 'console' }, line))));
}

// The lines a finding speaks of; files outside the configuration folder cannot be opened.
const places = ({ winner, loser, file }) => {
  const found = [winner, loser, file].filter((x) => x && !x.startsWith('..'));
  return found.length > 0 && h('div', { class: 'row' }, found.map((x) => {
    const [, name, line] = /^(.*?)(?::(\d+))?$/.exec(x);
    return button(x, () => openFile(name, +(line || 1)), { kind: 'small', icon: 'edit', v: x });
  }));
};

function readings({ boards = {}, host, seconds }) {
  const missing = t('health.missing');
  const percent = (rate) => rate == null ? missing : t('health.percent', { rate: num(rate, 1) });
  const errors = (stats, key) => {
    const bytes = stats[`bytes_${key}`];
    if (bytes == null) return missing;
    return stats[key] == null ? num(bytes) : t('health.ratio', { bytes: num(bytes), rate: num(stats[key], 2) });
  };
  const labels = ['board', 'written', 'retries', 'errors', 'peak_awake', 'peak_load'].map((key) => t(`health.${key}`));
  const rows = Object.entries(boards).map(([name, s]) => h('tr', {}, [
    name, s.bytes_write == null ? missing : num(s.bytes_write),
    errors(s, 'retransmit'), errors(s, 'invalid'), percent(s.awake), percent(s.load),
  ].map((value, i) => h(i === 0 ? 'th' : 'td', { 'data-label': labels[i] }, value))));
  const values = [
    host.sysload != null && t('health.host_load', { load: host.sysload }),
    host.cpu_count && t('health.cores', { count: host.cpu_count }),
    host.memavail != null && t('health.low_ram', { mib: num(host.memavail / 1024) }),
    host.print_stall != null && t('health.stalls_count', { count: host.print_stall }),
    host.temperature != null && t('health.cpu', { temp: host.temperature }),
    host.memory != null && t('health.ram', { mib: num(host.memory / 1024) }),
    host.free != null && t('health.space', { mib: num(host.free / 1048576) }),
    host.wifi && t('health.wireless', { name: host.wifi }),
    host.signal != null && t('health.dbm', { signal: host.signal }),
  ];
  return h('section', { class: 'panel' }, h('h2', {}, t('health.links')),
    h('small', {}, seconds == null ? t('health.no_stats') : t('health.window', { seconds })),
    rows.length > 0 && h('div', { class: 'table-scroll health-readings' }, h('table', {},
      h('thead', {}, h('tr', {}, labels.map((label) => h('th', {}, label)))), h('tbody', {}, rows))),
    h('div', { class: 'row', style: { gap: '4px 16px' } }, values.filter(Boolean).map((value) => h('span', {}, value))));
}

export default async function health(ctx) {
  const body = h('div', { class: 'stack' });
  let request = 0;
  async function read() {
    const current = ++request;
    const { findings, stops, stats, checked } = await api('health');
    if (current !== request) return;
    update(body,
      findings.length ? findings.map((f) => f.level === 'hint'
        ? h('div', { class: 'row' }, h('small', {}, t(`health.${f.id}`, f)), places(f)) : note(f.level, t(`health.${f.id}`, f), places(f)))
        : h('p', {}, t('health.clear')),
      h('section', { class: 'panel' }, h('h2', {}, t('health.last')),
        stops.length ? h('div', { class: 'list' }, stops.map(stopRow)) : h('p', { class: 'dim' }, t('health.none'))),
      readings(stats),
      h('div', { class: 'row' },
        h('a', { class: 'btn', href: url('health/report'), target: '_self', download: '' }, t('health.report')),
        h('small', {}, t('health.review')), h('small', {}, t('health.checked', { when: ago(checked) }))));
  }
  const refresh = () => read().catch(showError);
  ctx.on('klippy', refresh);
  await read();
  return page(t('nav.health'), null, button(t('health.refresh'), refresh), body);
}
