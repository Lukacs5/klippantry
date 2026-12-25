import { h, put, t, icon, button, S, page, note, empty, num, confirm, gcode, isBusy, isWorking, showError, update } from '../core.js';
import { keep } from './tune.js';

const off = () => S.klippy !== 'ready' || isBusy() || isWorking();

export const drivers = () => Object.keys(S.status).filter((n) => /^tmc\d+ /.test(n)).sort();
const LINKS = ['klipper-tmc-autotune', 'chopper-autotune', 'chopper-resonance-tuner', 'klipper-phase-correction', 'motors-sync'];

export default function motors(ctx) {
  const list = h('div', { class: 'tiles', style: { '--tile': '340px' } });
  const output = h('div', { class: 'console', hidden: true });
  const cards = {};
  let dumping = 0;

  function card(id) {
    const [chip, ...rest] = id.split(' '); const stepper = rest.join(' ');
    const cfg = S.config[id.toLowerCase()] || S.config[id] || {};
    const live = h('div', { class: 'row' });
    const planned = h('output', { class: 'num' });
    const start = S.status[id].run_current || cfg.run_current || 0.5;
    // Never offer more than half above what the owner configured.
    const top = Math.max(start, (cfg.run_current || start) * 1.5);
    const slider = h('input', { type: 'range', min: '0.1', max: top.toFixed(2), step: '0.01', value: start.toFixed(2), 'aria-label': t('motors.current', { name: stepper }), oninput: () => show() });
    const show = () => { planned.textContent = `${num(+slider.value, 2)} A`; };
    show();
    const values = h('div', { class: 'row between' });
    const draw = () => {
      const s = S.status[id]; if (!s) return;
      update(values, h('div', {}, h('div', { class: 'big' }, num(s.run_current ?? 0, 2), h('small', {}, ' A')), h('small', {}, t('motors.run'), cfg.run_current && Math.abs(cfg.run_current - s.run_current) > 0.02 ? ` (${t('motors.configured', { a: num(cfg.run_current, 2) })})` : '')),
        s.hold_current != null && h('div', {}, h('div', { class: 'big' }, num(s.hold_current, 2), h('small', {}, ' A')), h('small', {}, t('motors.hold'))),
        s.temperature != null && h('div', {}, h('div', { class: 'big' }, num(s.temperature), h('small', {}, ' °C')), h('small', {}, t('motors.temp'))));
      const flags = Object.entries(s.drv_status || {});
      update(live, s.drv_status == null ? h('span', { class: 'tag' }, t('motors.off')) : flags.filter(([k]) => /^(ot|otpw|s2g|s2vs|uv_cp|ol|cs_actual|stst|stealth)/.test(k)).map(([k, v]) => {
        const hot = /^(ot|otpw|s2g|s2vs|uv_cp)/.test(k);
        return h('span', { class: `tag ${hot && v ? 'bad' : ''}`, title: t(`flag.${k.replace(/[ab]$/, '')}`) }, `${k} ${v}`);
      }));
    };
    draw();
    cards[id] = draw;
    return h('section', { class: 'panel' }, h('header', {}, h('h2', {}, stepper), h('span', { class: 'tag' }, chip.toUpperCase())), values, live,
      h('div', { class: 'stack tight' }, h('div', { class: 'row between' }, h('span', {}, t('motors.try')), planned), slider,
        h('div', { class: 'row locks' }, button(t('motors.apply'), async () => {
          const a = (+slider.value).toFixed(2);
          if (await confirm(t('motors.question', { name: stepper, a }), { yes: t('motors.apply') })) gcode(`SET_TMC_CURRENT STEPPER=${stepper} CURRENT=${a}`).catch(showError);
        }, { kind: 'main small', disabled: off() }),
        button(t('tune.save'), () => keep(id, { run_current: +(+slider.value).toFixed(3) }), { kind: 'small', disabled: off() }),
        button(t('motors.registers'), () => { output.hidden = false; output.replaceChildren(); dumping = Date.now(); gcode(`DUMP_TMC STEPPER=${stepper}`).catch(showError); output.scrollIntoView({ block: 'nearest' }); }, { kind: 'small', icon: 'table' }))));
  }
  let built = '';
  const locks = () => { for (const b of list.querySelectorAll('.locks .btn:not(:last-child)')) b.disabled = off(); };
  function build() {
    const all = drivers();
    const now = JSON.stringify(all.map((id) => [id, S.config[id.toLowerCase()] || S.config[id]]));
    if (now === built) return;
    built = now;
    if (all.length) return put(list, all.map(card));
    const message = empty('motors', t('motors.none'), t('motors.none_hint'));
    message.style.gridColumn = '1 / -1';
    message.style.padding = '0';
    put(list, message);
  }
  build();
  ctx.on('config', build); ctx.on('refreshed', build);
  ctx.on('status', (d) => { for (const id of Object.keys(d)) cards[id]?.(); locks(); }); ctx.on('klippy', locks); ctx.on('refreshed', locks); ctx.on('run', locks);
  ctx.on('gcode', (line) => { if (Date.now() - dumping < 6000) output.append(`${line.replace(/^\/\/ /gm, '')}\n`); });
  return page(t('nav.motors'), t('motors.lead'), null, drivers().length > 0 && note('', t('motors.not_saved')), list, output,
    h('section', { class: 'panel', style: { 'max-width': '50rem' } }, h('h2', {}, t('motors.tools')), h('div', { class: 'list' }, toolRows(LINKS))));
}

export const toolRows = (ids) => ids.map((id) => S.catalog[id]).filter(Boolean).map((e) => h('div', { class: 'row between' },
  h('div', { class: 'grow' }, h('a', { href: `#/addon/${e.id}` }, h('strong', {}, e.name)), h('br'), h('small', {}, e.summary)),
  e.id in S.installed ? h('span', { class: 'tag good' }, icon('check', 13), t('store.installed')) : h('a', { class: 'btn small', href: `#/addon/${e.id}` }, t('ui.look'))));
