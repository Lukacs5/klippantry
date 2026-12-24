import { h, t, button, page } from '../core.js';
import { terminal as open } from '../term.js';

const HELPERS = [['logs', 'tail -n 100 -f ~/printer_data/logs/klippy.log'], ['space', 'df -h ~'], ['temp', 'vcgencmd measure_temp || cat /sys/class/thermal/thermal_zone0/temp'],
  ['usb', 'ls -l /dev/serial/by-id/'], ['network', 'ip -brief address'], ['top', 'top']];

export default async function terminal(ctx) {
  const holder = h('div', {});
  const term = await open(ctx, 'pty/terminal', { tall: true });
  holder.append(term.box);
  // Ctrl+C also drops what is typed right after it, so the command waits a little.
  const run = (command) => { term.send('\x03'); setTimeout(() => { if (ctx.alive()) term.send(`${command}\n`); }, 200); };
  return page(t('nav.terminal'), t('terminal.lead'), null,
    h('div', { class: 'row' }, HELPERS.map(([key, command]) => button(t(`terminal.${key}`), () => run(command), { kind: 'small', title: command }))),
    holder);
}
