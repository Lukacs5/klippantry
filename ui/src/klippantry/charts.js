// Charts: line, 2D heat map and a 3D surface. SVG and canvas, no library.
import { h, add, put, num, t, button } from './core.js';

const NS = 'http://www.w3.org/2000/svg';
const s = (tag, props, ...kids) => {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(props || {})) if (v != null) el.setAttribute(k, v);
  return add(el, kids);
};

export function ticks(min, max, count = 5) {
  if (!(max > min)) return [min];
  const raw = (max - min) / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((v) => v >= raw);
  const out = [];
  for (let v = Math.ceil(min / step) * step; v <= max + step * 1e-6; v += step) out.push(+v.toPrecision(12));
  return out;
}

const short = (v) => {
  const a = Math.abs(v);
  if (a >= 1e4 || (a > 0 && a < 1e-2)) return v.toExponential(1).replace('e+', 'e');
  return num(v, a < 1 ? 2 : a < 10 ? 1 : 0);
};

// series: [{name, color, points: [[x, y]], area, dash, dots, share}]; `share` runs from 0 to 1 = full height
// refs:   [{x, label}] vertical marker lines
export function lineChart({ series, xLabel, yLabel, xUnit = '', yUnit = '', refs = [], height = 300,
  xFormat = (v) => num(v, v % 1 ? 1 : 0), yFormat = short, title }) {
  const root = h('figure', { class: 'chart' });
  const hidden = new Set();
  let asTable = false;

  function draw() {
    const width = Math.max(280, root.clientWidth || 720);
    const shown = series.filter((x) => !hidden.has(x.name) && x.points.length);
    const all = shown.flatMap((x) => x.points);
    const legend = h('div', { class: 'legend' }, series.length > 1 && series.map((x) => h('button', {
      type: 'button', class: hidden.has(x.name) ? 'off' : '', 'aria-pressed': String(!hidden.has(x.name)),
      onclick: () => { hidden.has(x.name) ? hidden.delete(x.name) : hidden.add(x.name); draw(); },
    }, h('i', { style: { background: x.dash ? `repeating-linear-gradient(90deg, ${x.color} 0 ${x.thin ? 2 : 5}px, transparent 0 ${x.thin ? 5 : 8}px)` : x.color } }), x.name)),
    button(asTable ? t('chart.graph') : t('chart.table'), () => { asTable = !asTable; draw(); }, { kind: 'quiet small', icon: 'table' }));
    if (!all.length) { put(root, title && h('figcaption', {}, title), legend); return; }
    if (asTable) { put(root, title && h('figcaption', {}, title), legend, table(shown)); return; }

    const right = shown.some((x) => x.share);
    const m = { l: 58, r: right ? 48 : 16, t: refs.length ? 30 : 14, b: 42 };
    const iw = width - m.l - m.r; const ih = height - m.t - m.b;
    let x0 = Infinity; let x1 = -Infinity; let y1 = -Infinity; let y0 = 0;
    for (const [x] of all) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); }
    for (const [, y] of shown.flatMap((x) => (x.share ? [] : x.points))) { y1 = Math.max(y1, y); y0 = Math.min(y0, y); }
    if (x0 === x1) { x0 -= 1; x1 += 1; }
    if (!(y1 > y0)) y1 = y0 + 1;
    const full = y1;
    y1 += (y1 - y0) * 0.06;
    const px = (x) => m.l + ((x - x0) / (x1 - x0)) * iw;
    const py = (y) => m.t + ih - ((y - y0) / (y1 - y0)) * ih;
    const svg = s('svg', { viewBox: `0 0 ${width} ${height}`, width, height, role: 'img', 'aria-label': title || yLabel });
    for (const y of ticks(y0, y1, 4)) {
      svg.append(s('line', { x1: m.l, x2: width - m.r, y1: py(y), y2: py(y), class: 'grid' }),
        s('text', { x: m.l - 8, y: py(y) + 4, 'text-anchor': 'end' }, yFormat(y)));
    }
    if (right) for (const v of [0, 0.5, 1]) svg.append(s('text', { x: width - m.r + 8, y: py(v * full) + 4 }, `${num(v * 100)}%`));
    for (const x of ticks(x0, x1, width < 500 ? 4 : 8)) {
      svg.append(s('text', { x: px(x), y: m.t + ih + 18, 'text-anchor': 'middle' }, xFormat(x)));
    }
    svg.append(s('text', { x: m.l + iw / 2, y: height - 6, 'text-anchor': 'middle', class: 'axis' }, xLabel),
      s('text', { transform: `translate(13 ${m.t + ih / 2}) rotate(-90)`, 'text-anchor': 'middle', class: 'axis' }, yLabel));
    let lastRef = -Infinity;
    for (const ref of [...refs].sort((a, b) => a.x - b.x)) {
      if (ref.x < x0 || ref.x > x1) continue;
      const x = px(ref.x); const clear = x - lastRef > 90;
      svg.append(s('line', { x1: x, x2: x, y1: m.t, y2: m.t + ih, class: 'ref' }));
      if (clear) {
        const end = x > width - 90;
        svg.append(s('text', { x, y: m.t - 9, 'text-anchor': end ? 'end' : 'middle', class: 'ref-label' }, ref.label));
        lastRef = x;
      }
    }
    for (const x of shown) {
      const d = x.points.map(([a, b], i) => `${i ? 'L' : 'M'}${px(a).toFixed(1)} ${py(x.share ? b * full : b).toFixed(1)}`).join('');
      if (x.area) {
        const p = x.points;
        svg.append(s('path', { d: `${d}L${px(p[p.length - 1][0])} ${py(Math.max(0, y0))}L${px(p[0][0])} ${py(Math.max(0, y0))}Z`, fill: x.color, 'fill-opacity': 0.1 }));
      }
      svg.append(s('path', { d, class: 'line', stroke: x.color, 'stroke-dasharray': x.dash ? (x.dash === true ? '6 4' : x.dash) : null, style: x.thin ? 'stroke-width:1.2' : null }));
      if (x.dots) for (const [a, b] of x.points) svg.append(s('circle', { cx: px(a), cy: py(b), r: 4.5, fill: x.color, class: 'dot' }));
    }
    const cross = s('line', { y1: m.t, y2: m.t + ih, class: 'cross', visibility: 'hidden' });
    const tip = h('div', { class: 'tip', hidden: true });
    svg.append(cross);
    const move = (ev) => {
      const box = svg.getBoundingClientRect();
      const at = x0 + (((ev.clientX - box.left) / box.width * width) - m.l) / iw * (x1 - x0);
      if (at < x0 || at > x1) { leave(); return; }
      const rows = shown.map((x) => [x, nearest(x.points, at)]);
      const snap = rows[0][1][0];
      cross.setAttribute('x1', px(snap)); cross.setAttribute('x2', px(snap));
      cross.setAttribute('visibility', 'visible');
      put(tip, h('strong', {}, `${xFormat(snap)}${xUnit && ` ${xUnit}`}`), rows.map(([x, p]) =>
        h('div', {}, h('i', { style: { background: x.color } }), h('span', {}, x.name), h('b', {}, x.share ? `${num(p[1] * 100)}%` : `${yFormat(p[1])}${yUnit && ` ${yUnit}`}`))));
      tip.hidden = false;
      const left = px(snap) / width * box.width;
      tip.style.left = `${left}px`;
      tip.classList.toggle('flip', left > box.width / 2);
    };
    const leave = () => { tip.hidden = true; cross.setAttribute('visibility', 'hidden'); };
    svg.addEventListener('pointermove', move);
    svg.addEventListener('pointerleave', leave);
    put(root, title && h('figcaption', {}, title), legend, h('div', { class: 'plot' }, svg, tip));
  }

  function table(shown) {
    const xs = [...new Set(shown.flatMap((x) => x.points.map((p) => p[0])))].sort((a, b) => a - b);
    const step = Math.max(1, Math.ceil(xs.length / 200));
    return h('div', { class: 'table-scroll' }, h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, xLabel), shown.map((x) => h('th', {}, x.name)))),
      h('tbody', {}, xs.filter((_, i) => i % step === 0).map((x) => h('tr', {}, h('td', {}, xFormat(x)),
        shown.map((q) => h('td', {}, q.share ? `${num(nearest(q.points, x)[1] * 100)}%` : yFormat(nearest(q.points, x)[1]))))))));
  }
  let known = 0;
  new ResizeObserver(() => {
    if (Math.abs(root.clientWidth - known) > 2) { known = root.clientWidth; draw(); }
  }).observe(root);
  return root;
}

// bars: [{label, title, parts: {key: value}}], series: [{key, name, color}] from the bottom up
export function stackedBars({ bars, series, format, title, height = 220 }) {
  const root = h('figure', { class: 'chart' });
  function draw() {
    const width = Math.max(260, root.clientWidth || 420);
    const m = { l: 52, r: 4, t: 8, b: 24 }; const ih = height - m.t - m.b;
    const sums = bars.map((b) => series.reduce((a, x) => a + (b.parts[x.key] || 0), 0));
    const top = Math.max(...sums) * 1.05 || 1; const step = (width - m.l - m.r) / bars.length;
    const svg = s('svg', { viewBox: `0 0 ${width} ${height}`, width, height, role: 'img', 'aria-label': title });
    const tip = h('div', { class: 'tip', hidden: true });
    for (const y of ticks(0, top, 4)) {
      const at = m.t + ih * (1 - y / top);
      svg.append(s('line', { x1: m.l, x2: width - m.r, y1: at, y2: at, class: 'grid' }), s('text', { x: m.l - 8, y: at + 4, 'text-anchor': 'end' }, format(y)));
    }
    bars.forEach((b, i) => {
      const x = m.l + step * i; const w = Math.min(26, step * 0.66); let y = m.t + ih;
      const full = series.filter((q) => b.parts[q.key] > 0);
      full.forEach((q, k) => {
        const size = b.parts[q.key] / top * ih; const last = k === full.length - 1; y -= size;
        const left = x + (step - w) / 2; const r = last ? Math.min(4, size) : 0; const high = Math.max(1, size - (k ? 2 : 0));
        svg.append(s('path', { d: `M${left} ${y + high}V${y + r}q0 ${-r} ${r} ${-r}h${w - 2 * r}q${r} 0 ${r} ${r}V${y + high}Z`, fill: q.color }));
      });
      svg.append(s('text', { x: x + step / 2, y: height - 7, 'text-anchor': 'middle' }, width / bars.length < 30 && i % 2 ? '' : b.label));
      const hit = s('rect', { x, y: 0, width: step, height, fill: 'transparent' });
      hit.addEventListener('pointerenter', () => {
        put(tip, h('strong', {}, b.title), full.length ? [...full].reverse().map((q) => h('div', {}, h('i', { style: { background: q.color } }), h('span', {}, q.name), h('b', {}, format(b.parts[q.key])))) : h('div', {}, '–'));
        tip.hidden = false; tip.style.left = `${x + step / 2}px`; tip.classList.toggle('flip', x > width / 2);
      });
      svg.append(hit);
    });
    svg.addEventListener('pointerleave', () => { tip.hidden = true; });
    put(root, title && h('figcaption', {}, title), series.length > 1 && h('div', { class: 'legend' }, series.map((q) => h('span', { class: 'row' }, h('i', { style: { background: q.color } }), q.name))), h('div', { class: 'plot' }, svg, tip));
  }
  let known = 0;
  new ResizeObserver(() => { if (Math.abs(root.clientWidth - known) > 2) { known = root.clientWidth; draw(); } }).observe(root);
  return root;
}

function nearest(points, x) {
  let lo = 0; let hi = points.length - 1;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (points[mid][0] < x) lo = mid; else hi = mid; }
  return Math.abs(points[lo][0] - x) <= Math.abs(points[hi][0] - x) ? points[lo] : points[hi];
}

// ---- colors for heights ----------------------------------------------------------
const hex = (c) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16));
const mix = (a, b, f) => `rgb(${hex(a).map((v, i) => Math.round(v + (hex(b)[i] - v) * f)).join(' ')})`;
const isDark = () => !document.documentElement.classList.contains('theme--light');
// Low is blue, high is red, level is gray.
export function heightColor(value, limit) {
  const f = Math.max(-1, Math.min(1, limit ? value / limit : 0));
  const middle = isDark() ? '#383838' : '#efefef';
  return f < 0 ? mix(middle, isDark() ? '#338ced' : '#257de0', -f) : mix(middle, isDark() ? '#eb6263' : '#ec4647', f);
}

// Light enough for dark text?
const bright = (rgb) => rgb.match(/\d+/g).reduce((sum, v, i) => sum + [0.2126, 0.7152, 0.0722][i] * (v / 255) ** 2.2, 0) > 0.18;
const mean = (rows) => rows.flat().reduce((a, b) => a + b, 0) / rows.flat().length;
const span = (rows) => rows.flat().reduce(([lo, hi], v) => [Math.min(lo, v), Math.max(hi, v)], [Infinity, -Infinity]);

export function heatmap({ matrix, min, max, limit }) {
  const root = h('figure', { class: 'chart heat' });
  const mid = mean(matrix);
  const [lo, hi] = span(matrix);
  const top = limit || Math.max(hi - mid, mid - lo) || 0.01;
  const ny = matrix.length; const nx = matrix[0].length; const cell = 60;
  const svg = s('svg', { viewBox: `0 0 ${nx * cell} ${ny * cell}`, role: 'img' });
  const info = h('div', { class: 'heat-info' }, t('chart.point_at'));
  matrix.forEach((row, y) => row.forEach((v, x) => {
    const at = [min[0] + (max[0] - min[0]) * (nx > 1 ? x / (nx - 1) : 0), min[1] + (max[1] - min[1]) * (ny > 1 ? y / (ny - 1) : 0)];
    const say = () => put(info, `X ${num(at[0])}  Y ${num(at[1])}: `, h('b', {}, `${num(v, 3)} mm`));
    const fill = heightColor(v - mid, top);
    svg.append(s('g', {}, s('rect', { x: x * cell + 1, y: (ny - 1 - y) * cell + 1, width: cell - 2, height: cell - 2, rx: 3, fill }),
      nx <= 9 && s('text', { x: (x + 0.5) * cell, y: (ny - 0.5 - y) * cell + 4, 'text-anchor': 'middle', class: bright(fill) ? 'on-color' : 'on-gray' }, num(v, 3))));
    svg.lastChild.addEventListener('pointerenter', say);
  }));
  return add(root, [svg, info, scale(top)]);
}

const scale = (top) => h('div', { class: 'heat-scale' }, h('span', {}, `−${num(top, 3)} mm`),
  h('i', { style: { background: `linear-gradient(90deg, ${heightColor(-1, 1)}, ${heightColor(0, 1)}, ${heightColor(1, 1)})` } }), h('span', {}, `+${num(top, 3)} mm`));

// A bed seen from the side; drag to turn. Heights are exaggerated on purpose.
export function surface({ matrix, limit }) {
  const root = h('figure', { class: 'chart surface' });
  const canvas = h('canvas', { tabindex: '0', 'aria-label': t('chart.surface') });
  const mid = mean(matrix); const [lo, hi] = span(matrix);
  const top = limit || Math.max(hi - mid, mid - lo) || 0.01;
  const ny = matrix.length; const nx = matrix[0].length;
  let turn = -0.6; let tilt = 0.95;
  function draw() {
    const w = canvas.clientWidth; const hgt = canvas.clientHeight; const dpr = devicePixelRatio || 1;
    if (!w) return;
    canvas.width = w * dpr; canvas.height = hgt * dpr;
    const c = canvas.getContext('2d'); c.scale(dpr, dpr);
    const size = Math.min(w, hgt * 1.7) * 0.62;
    const spot = (x, y, z) => {
      const a = x / (nx - 1 || 1) - 0.5; const b = y / (ny - 1 || 1) - 0.5;
      const rx = a * Math.cos(turn) - b * Math.sin(turn); const ry = a * Math.sin(turn) + b * Math.cos(turn);
      const up = (z / top) * 0.16;
      return [w / 2 + rx * size, hgt / 2 - (ry * Math.cos(tilt) + up * Math.sin(tilt)) * size, ry];
    };
    const faces = [];
    for (let y = 0; y < ny - 1; y++) for (let x = 0; x < nx - 1; x++) {
      const zs = [[x, y], [x + 1, y], [x + 1, y + 1], [x, y + 1]].map(([i, j]) => [i, j, matrix[j][i] - mid]);
      const pts = zs.map((p) => spot(...p));
      faces.push({ pts, depth: pts.reduce((a, p) => a + p[2], 0), z: zs.reduce((a, p) => a + p[2], 0) / 4 });
    }
    faces.sort((a, b) => b.depth - a.depth);
    const edge = isDark() ? 'rgb(0 0 0 / .45)' : 'rgb(0 0 0 / .18)';
    for (const f of faces) {
      c.beginPath(); f.pts.forEach(([x, y], i) => (i ? c.lineTo(x, y) : c.moveTo(x, y))); c.closePath();
      c.fillStyle = heightColor(f.z, top); c.fill(); c.strokeStyle = edge; c.lineWidth = 1; c.stroke();
    }
    c.fillStyle = getComputedStyle(root).color; c.font = '12px system-ui';
    for (const [label, x, y] of [['X0 Y0', 0, 0], [`X+`, nx - 1, 0], ['Y+', 0, ny - 1]]) {
      const [a, b] = spot(x, y, -top * 1.6); c.fillText(label, a - 10, b + 12);
    }
  }
  canvas.addEventListener('pointerdown', (e) => canvas.setPointerCapture(e.pointerId));
  canvas.addEventListener('pointermove', (e) => {
    if (!e.buttons) return;
    turn += e.movementX * 0.01; tilt = Math.max(0.15, Math.min(1.5, tilt - e.movementY * 0.008)); draw();
  });
  canvas.addEventListener('keydown', (e) => {
    const by = { ArrowLeft: -0.1, ArrowRight: 0.1 }[e.key];
    if (by) { turn += by; draw(); e.preventDefault(); }
  });
  new ResizeObserver(draw).observe(canvas);
  return add(root, [canvas, h('div', { class: 'heat-info' }, t('chart.drag')), scale(top)]);
}

// ---- spectrogram -------------------------------------------------------------------
// rows: [{time, power: Float64Array}], freqs up to maxFreq
export function spectrogram({ rows, binHz, maxFreq }) {
  const root = h('figure', { class: 'chart' });
  const bins = Math.min(rows[0].power.length, Math.floor(maxFreq / binHz));
  const canvas = h('canvas', { width: bins, height: rows.length, class: 'spectro' });
  const info = h('div', { class: 'heat-info' }, t('chart.point_at'));
  let peak = 0;
  for (const r of rows) for (let i = 1; i < bins; i++) peak = Math.max(peak, r.power[i]);
  const c = canvas.getContext('2d'); const img = c.createImageData(bins, rows.length);
  const ramp = (isDark() ? ['#1a2322', '#0e3d7e', '#2370cd', '#84b9f3', '#cce3fd'] : ['#ffffff', '#b6d5f8', '#519ced', '#1757ac', '#0e3d7e']).map(hex);
  rows.forEach((r, y) => {
    for (let x = 0; x < bins; x++) {
      const f = Math.sqrt(r.power[x] / peak) * (ramp.length - 1);
      const i = Math.min(ramp.length - 2, Math.floor(f));
      const o = ((rows.length - 1 - y) * bins + x) * 4;
      for (let k = 0; k < 3; k++) img.data[o + k] = ramp[i][k] + (ramp[i + 1][k] - ramp[i][k]) * Math.min(1, f - i);
      img.data[o + 3] = 255;
    }
  });
  c.putImageData(img, 0, 0);
  canvas.addEventListener('pointermove', (e) => {
    const b = canvas.getBoundingClientRect();
    const f = (e.clientX - b.left) / b.width * bins * binHz;
    const r = rows[Math.min(rows.length - 1, Math.max(0, Math.floor((1 - (e.clientY - b.top) / b.height) * rows.length)))];
    put(info, `${num(f)} Hz, ${num(r.time, 1)} s`);
  });
  return add(root, [h('figcaption', {}, t('chart.spectrogram')), canvas,
    h('div', { class: 'spectro-axis' }, ticks(0, bins * binHz, 6).map((v) => h('span', {}, `${num(v)} Hz`))), info]);
}

export const COLORS = { x: 'var(--s1)', y: 'var(--s2)', z: 'var(--s3)', sum: 'var(--ink-2)', a: 'var(--s1)', b: 'var(--s2)', c: 'var(--s3)' };
