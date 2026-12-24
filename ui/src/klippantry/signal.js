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
