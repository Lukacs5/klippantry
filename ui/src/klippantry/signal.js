// Reading Klipper's accelerometer files and saying what they mean.

export function parseCsv(text) {
  const lines = text.trim().split(/\r?\n/);
  const head = lines[0].replace(/^#/, '').split(',').map((x) => x.trim());
  const rows = lines.slice(1).filter((l) => l && !l.startsWith('#')).map((l) => l.split(',').map(Number));
  if (head[0] === 'time' && head.includes('accel_x')) return { type: 'raw', rows };
  if (head[0] !== 'freq') return { type: 'unknown' };
  const cut = head.indexOf('shapers:');
  const names = head.slice(1, cut < 0 ? undefined : cut);
  const column = (i) => rows.map((r) => [r[0], r[i]]).filter((p) => Number.isFinite(p[1]));
  const series = Object.fromEntries(names.map((n, i) => [n, column(i + 1)]));
  const shapers = cut < 0 ? [] : head.slice(cut + 1).map((label, i) => {
    const m = label.match(/^(\w+)\(([\d.]+)\)$/);
    return { name: m ? m[1] : label, freq: m ? +m[2] : null, values: column(cut + 1 + i) };
  });
  return { type: 'psd', names, series, shapers };
}

export const total = (data) => data.series.psd_xyz || Object.values(data.series)[0];

export function peakOf(points, from = 5) {
  let best = [0, -Infinity];
  for (const p of points) if (p[0] >= from && p[1] > best[1]) best = p;
  return best;
}

// Local maxima above a share of the highest one, strongest first.
export function peaks(points, share = 0.15, gap = 6) {
  const top = peakOf(points)[1];
  const found = [];
  for (let i = 2; i < points.length - 2; i++) {
    const v = points[i][1];
    if (points[i][0] < 5 || v < top * share) continue;
    if (v >= points[i - 1][1] && v >= points[i - 2][1] && v > points[i + 1][1] && v > points[i + 2][1]) found.push(points[i]);
  }
  found.sort((a, b) => b[1] - a[1]);
  const kept = [];
  for (const p of found) if (kept.every((k) => Math.abs(k[0] - p[0]) >= gap)) kept.push(p);
  return kept;
}

// What SHAPER_CALIBRATE printed.
export function readShaperLog(log) {
  const text = (log || []).join('\n');
  const axes = {}; let axis = null; let m;
  for (const line of text.split('\n')) {
    if ((m = line.match(/parameters for (\w) axis/))) axis = axes[m[1]] = { shapers: [] };
    else if (axis && (m = line.match(/Fitted shaper '(\w+)' frequency = ([\d.]+) Hz \(vibrations = ([\d.]+)%, smoothing ~= ([\d.]+)\)/))) {
      axis.shapers.push({ name: m[1], freq: +m[2], vibrations: +m[3], smoothing: +m[4] });
    } else if (axis && (m = line.match(/smoothing with '(\w+)', suggested max_accel <= (\d+)/))) {
      const s = axis.shapers.find((x) => x.name === m[1]); if (s) s.maxAccel = +m[2];
    } else if ((m = line.match(/Recommended shaper_type_(\w) = (\w+), shaper_freq_\w = ([\d.]+)/))) {
      (axes[m[1]] ||= { shapers: [] }).best = { name: m[2], freq: +m[3] };
    }
  }
  return axes;
}

// Two belt curves on one frequency grid: how alike are they?
export function compareBelts(a, b) {
  const at = (points, x) => {
    let i = 1; while (i < points.length - 1 && points[i][0] < x) i++;
    const [p, q] = [points[i - 1], points[i]];
    return p[1] + (q[1] - p[1]) * Math.max(0, Math.min(1, (x - p[0]) / (q[0] - p[0] || 1)));
  };
  const from = Math.max(10, a[0][0], b[0][0]);
  const to = Math.min(a[a.length - 1][0], b[b.length - 1][0]);
  const va = []; const vb = [];
  for (let f = from; f <= to; f += 0.5) { va.push(at(a, f)); vb.push(at(b, f)); }
  const avg = (v) => v.reduce((x, y) => x + y, 0) / v.length;
  const ma = avg(va); const mb = avg(vb);
  let top = 0; let da = 0; let db = 0;
  va.forEach((x, i) => { top += (x - ma) * (vb[i] - mb); da += (x - ma) ** 2; db += (vb[i] - mb) ** 2; });
  const pa = peakOf(a, 10); const pb = peakOf(b, 10);
  return {
    similarity: Math.max(0, top / Math.sqrt(da * db || 1)) * 100,
    peakA: pa, peakB: pb, shift: pb[0] - pa[0],
    strength: Math.max(pa[1], pb[1]) / Math.max(1e-9, Math.min(pa[1], pb[1])),
  };
}

// ---- raw samples -> spectrum --------------------------------------------------------
export function fft(re, im) {
  const n = re.length;
  for (let i = 1, j = 0; i < n; i++) {
    let bit = n >> 1;
    for (; j & bit; bit >>= 1) j ^= bit;
    j ^= bit;
    if (i < j) { [re[i], re[j]] = [re[j], re[i]]; [im[i], im[j]] = [im[j], im[i]]; }
  }
  for (let len = 2; len <= n; len <<= 1) {
    const ang = -2 * Math.PI / len;
    for (let k = 0; k < len / 2; k++) {
      const wr = Math.cos(ang * k); const wi = Math.sin(ang * k);
      for (let i = k; i < n; i += len) {
        const j = i + len / 2;
        const xr = re[j] * wr - im[j] * wi; const xi = re[j] * wi + im[j] * wr;
        re[j] = re[i] - xr; im[j] = im[i] - xi; re[i] += xr; im[i] += xi;
      }
    }
  }
}

export function analyseRaw(rows) {
  const span = rows[rows.length - 1][0] - rows[0][0];
  const rate = (rows.length - 1) / span;
  let size = 1; while (size < rate / 2) size <<= 1;      // about half a second
  if (rows.length < size) return null;
  const win = Float64Array.from({ length: size }, (_, i) => 0.5 - 0.5 * Math.cos(2 * Math.PI * i / (size - 1)));
  const norm = 2 / (rate * win.reduce((a, w) => a + w * w, 0));
  const half = size / 2; const binHz = rate / size;
  const sum = [1, 2, 3].map(() => new Float64Array(half)); const slices = [];
  for (let start = 0; start + size <= rows.length; start += half) {
    const power = new Float64Array(half);
    for (let ax = 0; ax < 3; ax++) {
      let avg = 0;
      for (let i = 0; i < size; i++) avg += rows[start + i][ax + 1];
      avg /= size;
      const re = new Float64Array(size); const im = new Float64Array(size);
      for (let i = 0; i < size; i++) re[i] = (rows[start + i][ax + 1] - avg) * win[i];
      fft(re, im);
      for (let i = 0; i < half; i++) { const p = (re[i] ** 2 + im[i] ** 2) * norm; power[i] += p; sum[ax][i] += p; }
    }
    slices.push({ time: rows[start][0] - rows[0][0], power });
  }
  const points = (arr) => Array.from(arr, (v, i) => [i * binHz, v / slices.length]).slice(1);
  return { rate, binHz, slices, x: points(sum[0]), y: points(sum[1]), z: points(sum[2]) };
}

// ---- bed meshes ------------------------------------------------------------------------
export function meshAt(mesh, x, y) {
  const { matrix, min, max } = mesh; const ny = matrix.length; const nx = matrix[0].length;
  const fx = Math.max(0, Math.min(nx - 1, (x - min[0]) / (max[0] - min[0]) * (nx - 1)));
  const fy = Math.max(0, Math.min(ny - 1, (y - min[1]) / (max[1] - min[1]) * (ny - 1)));
  const i = Math.min(nx - 2, Math.floor(fx)); const j = Math.min(ny - 2, Math.floor(fy));
  const u = fx - i; const v = fy - j;
  return (matrix[j][i] * (1 - u) + matrix[j][i + 1] * u) * (1 - v) + (matrix[j + 1][i] * (1 - u) + matrix[j + 1][i + 1] * u) * v;
}

export function meshDifference(cold, hot) {
  const min = [0, 1].map((k) => Math.max(cold.min[k], hot.min[k]));
  const max = [0, 1].map((k) => Math.min(cold.max[k], hot.max[k]));
  if (max[0] <= min[0] || max[1] <= min[1]) return null;
  const nx = Math.min(9, Math.max(cold.matrix[0].length, hot.matrix[0].length));
  const ny = Math.min(9, Math.max(cold.matrix.length, hot.matrix.length));
  const matrix = Array.from({ length: ny }, (_, j) => Array.from({ length: nx }, (_, i) => {
    const x = min[0] + (max[0] - min[0]) * i / (nx - 1); const y = min[1] + (max[1] - min[1]) * j / (ny - 1);
    return meshAt(hot, x, y) - meshAt(cold, x, y);
  }));
  return { matrix, min, max };
}

// Height of a parabola fitted along one direction, ends to middle, in mm.
// A steel rail on an aluminium beam bends like this when it warms up.
export function bow(matrix, along = 'x') {
  const rows = along === 'x' ? matrix : matrix[0].map((_, i) => matrix.map((r) => r[i]));
  const n = rows[0].length;
  if (n < 3) return null;
  const line = Array.from({ length: n }, (_, i) => rows.reduce((a, r) => a + r[i], 0) / rows.length);
  // Least squares with orthogonal polynomials on evenly spaced points.
  const u = line.map((_, i) => 2 * i / (n - 1) - 1);
  const m2 = u.reduce((a, x) => a + x * x, 0) / n;
  const q = u.map((x) => x * x - m2);
  const c = line.reduce((a, v, i) => a + v * q[i], 0) / q.reduce((a, v) => a + v * v, 0);
  return -c;      // middle minus ends: positive = middle is higher
}

export const range = (matrix) => { const all = matrix.flat(); return Math.max(...all) - Math.min(...all); };

// What the shape of a resonance curve hints at. Suspicions, never proof.
//   data  a 'psd' file, axis 'x' | 'y', bed: this axis carries the bed
//   before  main peak of an earlier run, in Hz
// → [{ id, vars }], most telling first
export function hints(data, axis, { bed = false, before = 0 } = {}) {
  const sum = total(data); const tops = peaks(sum, 0.25).slice(0, 5); const out = [];
  if (!tops.length || !data.series[`psd_${axis}`]) return out;
  const near = (points, f) => points.reduce((a, p) => (Math.abs(p[0] - f) < Math.abs(a[0] - f) ? p : a))[1];
  const share = (f) => {
    const v = Object.fromEntries(['x', 'y', 'z'].map((k) => [k, data.series[`psd_${k}`] ? near(data.series[`psd_${k}`], f) : 0]));
    const all = v.x + v.y + v.z || 1;
    return Object.fromEntries(Object.entries(v).map(([k, n]) => [k, n / all]));
  };
  const strays = []; const own = [];
  for (const [f, v] of tops) (share(f)[axis] < 0.4 ? strays : own).push([f, v]);
  for (const [f] of strays) {
    const dirs = Object.entries(share(f)).filter(([k, n]) => k !== axis && n >= 0.25).sort((a, b) => b[1] - a[1]).map(([k]) => k.toUpperCase());
    out.push({ id: bed ? 'stray_bed' : 'stray', vars: { f, dirs: dirs.join(' + '), axis: axis.toUpperCase() } });
  }
  if (own.length) {
    const [f, v] = own.reduce((a, p) => (p[1] > a[1] ? p : a));
    const at = sum.findIndex((p) => p[0] === f); let lo = at; let hi = at;
    while (lo > 0 && sum[lo - 1][1] > v / 2) lo--;
    while (hi < sum.length - 1 && sum[hi + 1][1] > v / 2) hi++;
    if ((sum[hi][0] - sum[lo][0]) / f > 0.3) out.push({ id: 'broad', vars: { f } });
    const twin = own.find((p) => p[0] !== f && p[1] > 0.35 * v && Math.max(p[0], f) / Math.min(p[0], f) < 1.6);
    if (twin) out.push({ id: 'twin', vars: { a: Math.min(f, twin[0]), b: Math.max(f, twin[0]) } });
    const low = own.find((p) => p[0] < 25);
    if (low) out.push({ id: 'low', vars: { f: low[0] } });
    if (before) {
      const change = Math.round((f / before - 1) * 100);
      if (change <= -8) out.unshift({ id: 'lower', vars: { f, before, d: -change } });
      else if (change >= 8) out.unshift({ id: 'higher', vars: { f, before, d: change } });
      else out.push({ id: 'steady', vars: { f, before } });
    }
  }
  if (!out.some((x) => x.id !== 'steady')) out.unshift({ id: 'clean', vars: {} });
  return out;
}

// How much vibration a shaper lets through, 0 to 1. Calculated here with the
// formulas of Klipper's shaper_defs.py: Klipper builds of 2026 write these
// columns of the file on another frequency grid than the rows they stand in.
const TOLERANCE = 0.05; const TESTED = [0.075, 0.1, 0.15];
function pulses(name, freq, dr = 0.1) {
  const df = Math.sqrt(1 - dr * dr); const K = Math.exp(-dr * Math.PI / df); const td = 1 / (freq * df);
  const series = (rows) => rows.map((c) => c.reduceRight((a, b) => a * dr + b, 0));
  if (name === 'zv') return [[1, K], [0, 0.5 * td]];
  if (name === 'zvd') return [[1, 2 * K, K * K], [0, 0.5 * td, td]];
  if (name === 'mzv') {
    const k = Math.exp(-0.75 * dr * Math.PI / df); const a = 1 - Math.SQRT1_2;
    return [[a, (Math.SQRT2 - 1) * k, a * k * k], [0, 0.375 * td, 0.75 * td]];
  }
  if (name === 'ei') {
    const a = 0.25 * (1 + TOLERANCE);
    return [[a, 0.5 * (1 - TOLERANCE) * K, a * K * K], [0, 0.5 * td, td]];
  }
  const t = { '2hump_ei': [[0], [0.49890, 0.16270, -0.54262, 6.16180], [0.99748, 0.18382, -1.58270, 8.17120], [1.49920, -0.09297, -0.28338, 1.85710]],
    '3hump_ei': [[0], [0.49974, 0.23834, 0.44559, 12.4720], [0.99849, 0.29808, -2.36460, 23.3990], [1.49870, 0.10306, -2.01390, 17.0320], [1.99960, -0.28231, 0.61536, 5.40450]] }[name];
  const a = { '2hump_ei': [[0.16054, 0.76699, 2.26560, -1.22750], [0.33911, 0.45081, -2.58080, 1.73650], [0.34089, -0.61533, -0.68765, 0.42261], [0.15997, -0.60246, 1.00280, -0.93145]],
    '3hump_ei': [[0.11275, 0.76632, 3.29160, -1.44380], [0.23698, 0.61164, -2.57850, 4.85220], [0.30008, -0.19062, -2.14560, 0.13744], [0.23775, -0.73297, 0.46885, -2.08650], [0.11244, -0.45439, 0.96382, -1.46000]] }[name];
  return t && [series(a), series(t).map((x) => x / freq)];
}
export function letsThrough(name, freq, at) {
  const p = freq > 0 && pulses(name, freq);
  if (!p) return null;
  const [A, T] = p; const sum = A.reduce((a, b) => a + b, 0); const end = T[T.length - 1];
  return Math.max(...TESTED.map((dr) => {
    const w = 2 * Math.PI * at; const wd = w * Math.sqrt(1 - dr * dr); let s = 0; let c = 0;
    A.forEach((v, i) => { const x = v * Math.exp(-dr * w * (end - T[i])); s += x * Math.sin(wd * T[i]); c += x * Math.cos(wd * T[i]); });
    return Math.hypot(s, c) / sum;
  }));
}
