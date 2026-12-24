// Pictures for the add-on categories: infill patterns, the way a slicer draws
// them, on flat filament colors. Made here instead of shipping image files.
const W = 400; const H = 240; const INK = '#17191a';
const COLOR = { resonance: '#ff8a5c', motors: '#f2c230', thermal: '#ee6352', 'probe-bed': '#8fc9ec', calibration: '#c3d94e',
  filament: '#f39bc0', macros: '#c9b28a', toolchanger: '#ffab40', accessories: '#fbe27a', ui: '#8fb0ff', remote: '#79cfc0',
  system: '#b8bdba', firmware: '#a7c49a' };

const range = (from, to, step) => { const list = []; for (let v = from; v <= to; v += step) list.push(v); return list; };
const poly = (points, close) => `M${points.map((p) => p.map((v) => v.toFixed(1)).join(' ')).join('L')}${close ? 'z' : ''}`;
const ring = (x, y, r) => `M${x - r} ${y}a${r} ${r} 0 1 0 ${2 * r} 0a${r} ${r} 0 1 0 ${-2 * r} 0`;
const ngon = (x, y, r, n, turn = 0) => poly([...Array(n)].map((_, i) => {
  const a = turn + i * 2 * Math.PI / n; return [x + r * Math.cos(a), y + r * Math.sin(a)];
}), true);

function hilbert(order, size) {
  const n = 2 ** order; const step = size / n; const points = [];
  for (let d = 0; d < n * n; d++) {
    let x = 0; let y = 0; let t = d;
    for (let s = 1; s < n; s *= 2) {
      const rx = 1 & (t / 2); const ry = 1 & (t ^ rx);
      if (!ry) { if (rx) { x = s - 1 - x; y = s - 1 - y; } [x, y] = [y, x]; }
      x += s * rx; y += s * ry; t = Math.floor(t / 4);
    }
    points.push([(x + 0.5) * step, (y + 0.5) * step]);
  }
  return poly(points);
}

const wave = (y, high, long, shift = 0) => poly(range(-10, W + 10, 6).map((x) => [x, y + high * Math.sin((x / long + shift) * 2 * Math.PI)]));
const DRAW = {
  resonance: () => range(-20, H + 20, 15).map((y) => poly(range(-10, W + 10, 4).map((x) =>
    [x, y - 34 * Math.exp(-(((x - 210) / 70) ** 2)) * Math.cos((x - 210) / 13)]))).join(''),
  motors: () => range(16, 330, 26).map((r, i) => (i % 2 ? ring(290, 130, r) : ngon(290, 130, r, 24))).join('')
    + range(0, 23, 1).map((i) => { const a = i * Math.PI / 12; return poly([[290 + 94 * Math.cos(a), 130 + 94 * Math.sin(a)], [290 + 120 * Math.cos(a), 130 + 120 * Math.sin(a)]]); }).join(''),
  // Gyroid: the lines of one cut, with the phase turning from row to row.
  thermal: () => range(-30, H + 30, 24).map((y, i) => wave(y, 15, 96, i % 2 ? 0.5 : 0)).join(''),
  'probe-bed': () => range(20, W, 40).map((x) => `M${x} 0V${H}`).join('') + range(20, H, 40).map((y) => `M0 ${y}H${W}`).join('')
    + range(20, W, 40).flatMap((x) => range(20, H, 40).map((y) => ring(x, y, 7))).join(''),
  calibration: () => range(10, 300, 22).map((r) => ngon(150, 120, r, 4, Math.PI / 4)).join(''),
  filament: () => range(20, 420, 13).map((r) => ring(120, 190, r)).join(''),
  macros: () => range(-H, W, 17).map((x) => `M${x} ${H}L${x + H} 0`).join(''),
  toolchanger: () => range(-H, W + H, 44).map((x) => `M${x} 0L${x + H * 0.577} ${H}M${x} 0L${x - H * 0.577} ${H}`).join('') + range(0, H, 38.1).map((y) => `M0 ${y}H${W}`).join(''),
  accessories: () => range(0, 47, 1).map((i) => { const a = i * Math.PI / 24; const r = i % 2 ? 60 : 34; return poly([[200 + r * Math.cos(a), 150 + r * Math.sin(a)], [200 + 420 * Math.cos(a), 150 + 420 * Math.sin(a)]]); }).join('') + ring(200, 150, 20),
  // Cubic: cubes seen from a corner.
  ui: () => range(-1, 6, 1).flatMap((row) => range(-1, 9, 1).map((col) => {
    const x = col * 52 + (row % 2 ? 26 : 0); const y = row * 45;
    return ngon(x, y, 30, 6, Math.PI / 2) + `M${x} ${y}V${y + 30}M${x} ${y}L${x - 26} ${y - 15}M${x} ${y}L${x + 26} ${y - 15}`;
  })).join(''),
  remote: () => range(0, 5, 1).flatMap((row) => range(0, 6, 1).map((col) => range(14, 60, 15).map((r) =>
    `M${col * 72 - r} ${row * 60}a${r} ${r} 0 0 1 ${2 * r} 0`).join(''))).join(''),
  system: () => range(-1, 7, 1).flatMap((row) => range(-1, 10, 1).map((col) => ngon(col * 45 + (row % 2 ? 22.5 : 0), row * 39, 26, 6, Math.PI / 2))).join(''),
  firmware: () => hilbert(4, 256) + hilbert(4, 256).replace(/([ML])([\d.]+) ([\d.]+)/g, (m, c, x, y) => `${c}${Number(x) + 256} ${y}`),
};

// Those that repeat without a seam also serve as a page background: [drawing, width, height].
const TILE = { gyroid: ['thermal', 96, 48], honeycomb: ['system', 45, 78], cubic: ['ui', 52, 90],
  triangles: ['toolchanger', 44, 76.2], grid: ['probe-bed', 40, 40], lines: ['macros', 17, 17] };
export const patterns = Object.keys(TILE);
export function pattern(name, color) {
  const [drawing, w, h] = TILE[name] || TILE.lines;
  return svg(DRAW[drawing](), color, 1.2, w, h);
}
const svg = (d, color, width, w = W, h = H) => `url("data:image/svg+xml,${encodeURIComponent(`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}"><path d="${d}" fill="none" stroke="${color}" stroke-width="${width}" stroke-linejoin="round" stroke-linecap="round"/></svg>`)}")`;

const made = {};
function picture(category) {
  if (made[category]) return made[category];
  return made[category] = svg((DRAW[category] || DRAW.macros)(), INK, 4);
}

// The same add-on always gets the same cut of its pattern.
function seed(text) {
  let n = 7;
  for (const c of text) n = (n * 31 + c.charCodeAt(0)) >>> 0;
  return n;
}

export function infill(el, category, id) {
  el.classList.add('infill');
  el.style.setProperty('background-color', COLOR[category] || COLOR.system);
  el.style.setProperty('background-image', picture(category));
  if (id) el.style.setProperty('background-position', `${seed(id) % 100}% ${seed(`${id}y`) % 100}%`);
  return el;
}
