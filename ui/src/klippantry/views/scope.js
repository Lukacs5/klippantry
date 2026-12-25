// The accelerometer while the printer moves: spectrum, its history, and what
// the motors' own waves do to the head at each speed.
import { h, put, t, button, S, setting, set, num, date, confirm, isBusy, toast, socketUrl, note, update } from '../core.js';
import { lineChart, ticks, COLORS } from '../charts.js';
import { accelerometers, chipName } from '../hardware.js';
import { Scope, motorsOf, HARMONICS } from '../scope.js';

const ROWS = 180;
const RAMP = { dark: ['#1a2322', '#0e3d7e', '#2370cd', '#84b9f3', '#cce3fd'], light: ['#ffffff', '#b6d5f8', '#519ced', '#1757ac', '#0e3d7e'] };
const rgb = (c) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16));

export function livePanel(ctx) {
  const root = h('section', { class: 'panel' });
  let socket = null; let scope = null; let top = 500; let slices = []; let peak = 1; let charted = 0; let chosen = '';
  let auto = false; let highest = null;       // auto: runs along with a measurement

  function stop() {
    if (socket) { socket.onclose = null; socket.close(); }
    socket = null;
    draw();
  }
  root.follow = (on, chip) => {
    if (on === auto) return;
    auto = on;
    if (!on) { stop(); scope = null; put(result); top = 500; draw(); return; }
    if (socket) stop();
    top = 200;
    const own = accelerometers().find((c) => c.section === chip) || accelerometers()[0];
    if (own) start(chosen = own.section);
  };
  ctx.onLeave(() => { if (socket) { socket.onclose = null; socket.close(); } });
  ctx.on('klippy', (state) => { if (state !== 'ready' && socket) stop(); else if (!socket) draw(); });
  ctx.on('config', () => { if (!socket) draw(); });

  async function start(section) {
    if (!auto && isBusy() && !await confirm(t('live.question'), { yes: t('live.start') })) return;
    if (!ctx.alive()) return;
    scope = new Scope(motorsOf(S.config), take);
    slices = []; peak = 1; charted = 0; highest = null;
    const mine = socket = new WebSocket(socketUrl(`live?sensor=${encodeURIComponent(section)}`));
    mine.onmessage = (event) => {
      const { q, params, error } = JSON.parse(event.data);
      if (error) { toast(error.message || String(error), 'bad'); stop(); } else if (q === 'accel') scope.addSamples(params.data || []);
      else if (q) scope.addMoves(params.data || []);
    };
    mine.onclose = (e) => { if (mine === socket) { if (!auto) toast(t(e.code === 4009 ? 'live.too_many' : 'live.ended'), 'bad'); stop(); } };
    draw();
  }

  // Homing shakes too; the measurement itself starts with a clean picture.
  root.fresh = () => { highest = null; peak = 1; slices = []; waterfall.width = 0; };

  // ---- drawing
  const canvas = h('canvas', { class: 'scope', role: 'img', 'aria-label': t('live.title') });
  const facts = h('div', { class: 'row readouts' });
  const result = h('div', { class: 'stack' });
  const waterfall = document.createElement('canvas');
  let queued = false;

  function take(slice) {
    slices.push(slice);
    highest = slice.amp.map((v, i) => Math.max(v, highest?.[i] || 0));
    if (slices.length > ROWS) slices.shift();
    paintRow(slice);
    if (!queued) { queued = true; requestAnimationFrame(() => { queued = false; paint(); }); }
    if (!auto && slice.motion.steady && Date.now() - charted > 1500) { charted = Date.now(); drawResult(); }
  }
  const binsOf = (s) => Math.min(s.amp.length, Math.ceil(top / s.binHz));

  function paintRow(s) {
    const bins = binsOf(s);
    if (waterfall.width !== bins || waterfall.height !== ROWS) { waterfall.width = bins; waterfall.height = ROWS; }
    const c = waterfall.getContext('2d');
    c.globalCompositeOperation = 'copy';
    c.drawImage(waterfall, 0, 1);
    c.globalCompositeOperation = 'source-over';
    const skip = Math.ceil(5 / s.binHz);
    peak = Math.max(peak * 0.995, ...s.amp.slice(skip, bins));
    const ramp = RAMP[document.documentElement.classList.contains('theme--light') ? 'light' : 'dark'].map(rgb);
    const img = c.createImageData(bins, 1);
    for (let x = 0; x < bins; x++) {
      const f = x < skip ? 0 : Math.max(0, 1 + Math.log10(s.amp[x] / peak) / 2.2) * (ramp.length - 1);    // two decades and a bit
      const i = Math.min(ramp.length - 2, Math.floor(f));
      for (let k = 0; k < 3; k++) img.data[x * 4 + k] = ramp[i][k] + (ramp[i + 1][k] - ramp[i][k]) * Math.min(1, f - i);
      img.data[x * 4 + 3] = 255;
    }
    c.putImageData(img, 0, 0);
  }

  function paint() {
    const w = canvas.clientWidth; const hgt = canvas.clientHeight; const dpr = devicePixelRatio || 1;
    const s = slices[slices.length - 1];
    if (!w || !s) return;
    if (canvas.width !== Math.round(w * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(hgt * dpr); }
    const c = canvas.getContext('2d'); const css = getComputedStyle(canvas);
    const ink = css.getPropertyValue('--ink-2'); const grid = css.getPropertyValue('--line-soft');
    c.setTransform(dpr, 0, 0, dpr, 0, 0); c.clearRect(0, 0, w, hgt);
    const split = Math.round(hgt * 0.42); const px = (f) => f / top * w;
    c.font = `12px ${css.fontFamily}`;
    c.imageSmoothingEnabled = false;
    c.drawImage(waterfall, 0, 0, waterfall.width, ROWS, 0, split + 20, px(waterfall.width * s.binHz), hgt - split - 20);
    // spectrum of this moment on the same frequency axis
    for (const f of ticks(0, top, w < 500 ? 4 : 8)) {
      c.strokeStyle = grid; c.beginPath(); c.moveTo(px(f), 0); c.lineTo(px(f), split); c.stroke();
      c.fillStyle = ink; c.textAlign = f === 0 ? 'left' : px(f) > w - 20 ? 'right' : 'center'; c.fillText(`${num(f)}${f === 0 ? ' Hz' : ''}`, px(f), split + 14);
    }
    const skip = Math.ceil(5 / s.binHz); const bins = binsOf(s);
    const py = (a) => split * Math.min(1, Math.max(0, -Math.log10(a / peak / 1.3) / 2.6));
    if (auto && highest) {            // grows into the shape of the final graph
      c.fillStyle = css.getPropertyValue('--s1'); c.globalAlpha = 0.25; c.beginPath(); c.moveTo(px(skip * s.binHz), split);
      for (let i = skip; i < bins; i++) c.lineTo(px(i * s.binHz), py(highest[i]));
      c.lineTo(px((bins - 1) * s.binHz), split); c.fill(); c.globalAlpha = 1;
    }
    c.strokeStyle = css.getPropertyValue('--s1'); c.lineWidth = 2; c.lineJoin = 'round'; c.beginPath();
    for (let i = skip; i < bins; i++) c[i === skip ? 'moveTo' : 'lineTo'](px(i * s.binHz), py(s.amp[i]));
    c.stroke();
    // where the motors' own waves must show up at this speed, now and in the past
    const colors = [css.getPropertyValue('--s2'), css.getPropertyValue('--s3')];
    const rowH = (hgt - split - 20) / ROWS;
    if (!auto) scope.motors.forEach((m, k) => HARMONICS.forEach((n) => {
      const f = s.lines[k] * n;
      c.strokeStyle = c.fillStyle = colors[k]; c.lineWidth = 1;
      if (f > 5 && f < top) {
        c.setLineDash([4, 3]); c.beginPath(); c.moveTo(px(f), 14); c.lineTo(px(f), split); c.stroke(); c.setLineDash([]);
        c.textAlign = 'center'; c.fillText(`${k && s.lines[0] === s.lines[1] ? '' : `H${n}`}`, px(f), 11);
      }
      c.globalAlpha = 0.75;
      slices.forEach((old, i) => {
        const at = old.lines[k] * n;
        if (at > 5 && at < top) c.fillRect(px(at) - 0.75, split + 20 + (slices.length - 1 - i) * rowH, 1.5, Math.max(1, rowH));
      });
      c.globalAlpha = 1;
    }));
    const box = (value, unit, label) => h('div', {}, h('div', { class: 'big' }, value, h('small', {}, ` ${unit}`)), h('small', {}, label));
    const level = Math.sqrt(s.amp.slice(skip).reduce((a, v) => a + v * v, 0) / 3);     // Hann window: 1.5 bins wide, sine → rms
    put(facts, box(num(s.motion.speed), 'mm/s', t('live.speed')), box(num(level / 1000, 2), 'm/s²', t('live.level')),
      !auto && scope.motors.map((m, i) => box(num(s.lines[i], 1), 'Hz', t('live.motor', { name: m.name.split('_')[1].toUpperCase() }))));
  }

  function drawResult() {
    const now = { x: scope?.points('x') || [], y: scope?.points('y') || [] };
    const old = setting('liveReference');
    const series = ['x', 'y'].flatMap((a) => [
      { name: t('live.moves', { axis: a.toUpperCase() }), color: COLORS[a], points: now[a], dots: true },
      { name: `${t('live.moves', { axis: a.toUpperCase() })}, ${t('live.kept')}`, color: COLORS[a], points: old?.[a] || [], dash: true, dots: true }]).filter((x) => x.points.length);
    const measured = now.x.length + now.y.length > 0;
    if (!series.length) { put(result, h('p', { class: 'dim' }, t(scope && !scope.motors.length ? 'live.no_motors' : 'live.waiting'))); return; }
    put(result, h('header', { class: 'row between' }, h('h3', {}, t('live.by_speed')), h('div', { class: 'row' },
      button(t('live.keep'), () => { set({ liveReference: { ...now, time: Date.now() / 1000 } }); scope.clear(); drawResult(); }, { kind: 'small', disabled: !measured }),
      measured && button(t('live.clear'), () => { scope.clear(); drawResult(); }, { kind: 'small' }),
      old && button(t('live.forget'), () => { set({ liveReference: null }); drawResult(); }, { kind: 'small' }))),
    lineChart({ series, xLabel: t('live.head_speed'), yLabel: t('live.shake'), xUnit: 'mm/s', yUnit: 'µm', height: 260 }),
    old && h('small', {}, t('live.kept_at', { date: date(old.time) })));
  }

  const legend = () => h('div', { class: 'legend' }, scope.motors.map((m, i) => h('span', { class: 'row' }, h('i', { style: { background: `var(--s${i + 2})` } }), t('live.waves', { name: m.name }))));

  function draw() {
    const chips = accelerometers();
    if (!chips.length || S.klippy !== 'ready') { root.hidden = true; return; }
    root.hidden = false;
    if (auto) { update(root, h('header', {}, h('h2', {}, t('live.title'))), h('p', { class: 'dim' }, t('live.measuring')), socket ? [facts, canvas] : h('p', { class: 'dim' }, t('live.ended'))); return; }
    if (!chips.some((c) => c.section === chosen)) chosen = chips[0].section;
    const pick = chips.length > 1 && h('select', { style: { width: 'auto' }, disabled: !!socket, 'aria-label': t('live.sensor'), onchange: (e) => { chosen = e.target.value; } },
      chips.map((c) => h('option', { value: c.section, selected: c.section === chosen }, chipName(c))));
    const range = h('select', { style: { width: 'auto' }, 'aria-label': t('vibration.freq'), onchange: (e) => { top = +e.target.value; slices = []; waterfall.width = 0; } },
      [200, 500, 1000, 1500].map((f) => h('option', { value: f, selected: f === top }, `0–${num(f)} Hz`)));
    update(root, h('header', {}, h('h2', {}, t('live.title')), h('div', { class: 'row' }, pick, range,
      socket ? button(t('live.stop'), stop, { icon: 'stop' }) : button(t('live.start'), () => start(chosen), { icon: 'play', kind: 'main' }))),
    socket ? [facts, scope.motors.length > 0 && legend(), canvas] : h('p', { class: 'dim' }, t('live.about')),
    isBusy() && socket && note('warn', t('live.printing')), result);
    if (socket || setting('liveReference') || scope) drawResult();
  }
  draw();
  return root;
}
