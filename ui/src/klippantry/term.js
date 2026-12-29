// xterm.js, loaded only when a terminal is really opened.
import { h, socketUrl, t, button, note } from './core.js';

let loading;
const script = (src) => new Promise((ok, fail) => {
  document.head.append(h('script', { src, onload: ok, onerror: () => fail(new Error(src)) }));
});
function load() {
  loading ||= (async () => {
    document.head.append(h('link', { rel: 'stylesheet', href: '/vendor/xterm.css' }));
    await script('/vendor/xterm.js');
    await script('/vendor/xterm-fit.js');
  })();
  return loading;
}

export function waiting(job, term) {
  const text = job.question;
  if (!text) return note('', t('job.input_hint'));
  const password = /password|passphrase|passwd|\[sudo\]/i.test(text);
  const choices = /[[(]\s*y\s*\/\s*n\s*[\])]/i.test(text);
  const answer = (value) => {
    if (term.send(value + '\r')) actions.inert = true;
  };
  const actions = term && h('div', { class: 'row' }, choices && !password
    ? [button(t('ui.yes'), () => answer('y')), button(t('ui.no'), () => answer('n'))]
    : button(t('job.focus'), () => term.focus()));
  return note('warn', h('strong', { role: 'alert' }, t('job.waiting')), h('pre', {}, text), password && h('p', {}, t('job.password_hint')), actions);
}

// Connects a terminal to a websocket path. Returns the element.
export async function terminal(ctx, path, { tall, onclose } = {}) {
  await load();
  const box = h('div', { class: `term ${tall ? 'tall' : ''}` });
  if (!ctx.alive()) return { box, send: () => {} };
  const term = new window.Terminal({ fontSize: 13, cursorBlink: true, scrollback: 5000,
    fontFamily: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
    theme: { background: '#101514', foreground: '#dfe7e4', cursor: '#dfe7e4' } });
  const fit = new window.FitAddon.FitAddon();
  term.loadAddon(fit);
  const ws = new WebSocket(socketUrl(path));
  ws.binaryType = 'arraybuffer';
  const size = () => {
    if (!box.clientWidth) return;
    fit.fit();
    if (ws.readyState === 1) ws.send(JSON.stringify({ rows: term.rows, cols: term.cols }));
  };
  ws.onopen = size;
  ws.onmessage = (e) => term.write(typeof e.data === 'string' ? e.data : new Uint8Array(e.data));
  ws.onclose = () => { term.write(`\r\n\x1b[2m${t('terminal.closed')}\x1b[0m\r\n`); onclose?.(); };
  const encoder = new TextEncoder();
  term.onData((text) => { if (ws.readyState === 1) ws.send(encoder.encode(text)); });
  const watch = new ResizeObserver(size);
  requestAnimationFrame(() => { if (!ctx.alive()) return; term.open(box); size(); watch.observe(box); term.focus(); });
  ctx.onLeave(() => { watch.disconnect(); ws.onclose = null; ws.close(); term.dispose(); });
  return { box, focus: () => term.focus(), send: (text) => {
    if (ws.readyState !== 1) return false;
    ws.send(encoder.encode(text));
    term.focus();
    return true;
  } };
}
