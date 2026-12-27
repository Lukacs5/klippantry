// A G-code command with its parameters and a button, and the console it answers in.
import { h, t, button, S, confirm, gcode, isBusy, isWorking, showError, toast, num } from './core.js';

const drivers = () => Object.keys(S.status).filter((n) => /^tmc\d+ /.test(n)).sort().map((x) => x.split(' ').slice(1).join(' '));
// Nothing to ask about: they only read, or belong to a question Klipper has asked.
const QUIET = /^(GET_POSITION|DUMP_TMC|ACCELEROMETER_QUERY|LOAD_CELL_(?:READ|DIAGNOSTIC|TEST_TAP)|TESTZ|ACCEPT|ABORT)/;
const unit = (p) => (p.unit === 'C' ? '°C' : p.unit);

// { name, label, default, min, max, choices, switch, unit, hint } as an input.
export function inputFor(p, value = p.default) {
  const choices = p.choices || (p.switch ? ['0', '1'] : p.name === 'stepper' ? drivers() : p.name === 'axis' ? ['X', 'Y'] : null);
  if (choices?.length) return h('select', {}, choices.map((v) => h('option', { value: v, selected: v === String(value) }, p.switch ? t(v === '1' ? 'ui.on' : 'ui.off') : v)));
  return h('input', { type: p.min != null || typeof p.default === 'number' ? 'number' : 'text', value: String(value ?? ''), min: p.min, max: p.max, step: p.whole ? 1 : 'any' });
}
export const fieldFor = (p, input) => h('label', { class: 'field' }, h('span', {}, p.label, p.unit && ` (${unit(p)})`), input,
  p.hint ? h('small', {}, p.hint) : p.min != null && h('small', {}, t('calibrate.range', { min: num(p.min, p.min % 1 ? 3 : 0), max: num(p.max, p.max % 1 ? 3 : 0) })));
// Says what is wrong and returns true.
export function refused(inputs) {
  const wrong = inputs.find((el) => !el.value.trim() || (el.validity && !el.validity.valid) || /[\n;]/.test(el.value));
  if (wrong) { wrong.focus(); toast(wrong.validationMessage || t('calibrate.fill'), 'bad'); }
  return !!wrong;
}

// Commands that share one console. `idle()`: may something be started now?
const asked = () => !!S.status.manual_probe?.is_active;
export const idle = () => S.klippy === 'ready' && !isBusy() && !S.measuring && !isWorking() && !asked();
// While Klipper waits for the paper test, only its answers may be sent.
const ANSWER = /^(TESTZ|ACCEPT|ABORT|GET_POSITION)\b/i;
const answering = () => idle() || S.klippy === 'ready' && !isBusy() && !S.measuring && asked();
export function commands(ctx) {
  const log = h('div', { class: 'console', role: 'log' });
  const locks = [];
  const lock = () => { for (const [b, free] of locks) b.disabled = !free(); };
  // Locks a button whenever it cannot be used.
  const guard = (b, free = idle) => { locks.push([b, free]); b.disabled = !free(); return b; };
  ctx.on('gcode', (line) => { if (/^(B|T\d*):/.test(line)) return; say(line.replace(/^\/\/ /gm, ''), line.startsWith('!!')); });
  for (const e of ['klippy', 'status', 'run', 'measuring', 'refreshed']) ctx.on(e, lock);
  const say = (line, bad) => { log.append(h('div', { class: bad ? 'err' : '' }, line)); while (log.childElementCount > 400) log.firstChild.remove(); log.scrollTop = log.scrollHeight; };
  const send = (line) => { say(`> ${line}`); return gcode(line).catch(showError); };

  // c: { label, gcode, params, ask, always }; `ask` is the question instead of the usual one, `always` a command for a busy printer.
  function command(c) {
    const inputs = Object.fromEntries(c.params.map((p) => [p.name, inputFor(p)]));
    const text = () => c.gcode.replace(/\{(\w+)\}/g, (m, n) => inputs[n]?.value.trim() ?? m);
    const shown = h('code', {}, text());
    for (const el of Object.values(inputs)) el.addEventListener('input', () => { shown.textContent = text(); });
    const run = button(c.go || t('ui.run'), async () => {
      if (refused(Object.values(inputs))) return;
      const line = text(); const save = /^(SAVE_CONFIG|RESTART)/.test(line);
      if (!c.always && !QUIET.test(line) && !await confirm(c.ask || t(save ? 'calibrate.question_save' : 'calibrate.question', { code: line }), { yes: t('ui.run') })) return;
      send(line);
    }, { icon: 'play', kind: 'main small' });
    guard(run, c.always ? () => S.klippy === 'ready' && !isBusy() : ANSWER.test(c.gcode) ? answering : idle);
    return h('div', { class: 'row between top' }, h('div', { class: 'grow stack tight' }, h('strong', {}, c.label), h('div', {}, shown), c.more,
      c.params.length > 0 && h('div', { class: 'tiles', style: { '--tile': '150px' } }, c.params.map((p) => fieldFor(p, inputs[p.name])))), run);
  }
  return { command, guard, send, log };
}
