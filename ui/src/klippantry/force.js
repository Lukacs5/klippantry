// A load cell's signal: touches, the slow creep below them, and the numbers of a calibration.
// Everything counts from a base line that follows the creep. No page elements in here.
const BASE = 1.5;           // seconds the base line looks back
const KEEP = 60;            // seconds of signal and creep to remember
const STAYS = 20;           // seconds until a load counts as the new normal
export const FRESH = 60;    // seconds a reading without load is good for: then the creep counts as weight
const mean = (list) => list.reduce((a, b) => a + b, 0) / list.length;
export function median(list) {
  const s = [...list].sort((a, b) => a - b); const m = s.length >> 1;
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

export class Force {
  // perGram: counts per gram, 0 if not calibrated: then everything is in counts. sign: -1 for an inverted sensor.
  constructor({ perGram = 0, sign = 1, trigger = 75 } = {}, onTouch = () => {}) {
    Object.assign(this, { perGram, sign, trigger, onTouch });
    this.reset();
  }

  reset() { Object.assign(this, { rows: [], calm: [], blocks: [], block: [], touch: null, ready: false, zeroAt: null, base: null, slope: 0, noise: 0, rate: 0, lost: 0 }); }

  scale(counts) { return this.sign * counts / (this.perGram || 1); }

  // [time, force, counts, tare]; Klipper's own force jumps with every tare, so only the counts are used.
  add(rows) {
    for (const [time, , counts] of rows) {
      const last = this.rows[this.rows.length - 1];
      if (last && (time <= last[0] || time - last[0] > 1)) { const { lost } = this; this.reset(); this.lost = lost + 1; }
      this.one(time, this.scale(counts));
    }
  }

  // What stands out of the noise. A probe must feel less than its trigger force, so nothing above half of that is noise.
  get limit() {
    const noisy = Math.max(6 * this.noise, this.perGram ? 10 : 50);
    return this.perGram ? Math.min(noisy, Math.max(this.trigger / 2, 4 * this.noise)) : noisy;
  }

  one(time, value) {
    const last = this.rows[this.rows.length - 1]?.[0] ?? time;
    this.rows.push([time, value]);
    while (this.rows[0][0] < time - KEEP) this.rows.shift();
    if (!this.ready) {              // half a second to learn the base and the noise
      this.calm.push([time, value]);
      this.settle(time);
      this.ready = this.calm.length > 5 && time - this.calm[0][0] >= 0.5;
      return;
    }
    const t = this.touch;
    if (t) t.base += this.slope * (time - last);        // the heat does not wait for the touch to end
    const away = value - this.base;
    if (!t && Math.abs(away) > this.limit) {
      this.touch = { time, base: this.base, peak: away, values: [[time, value, away]], calm: 0 };
    } else if (t) {
      const load = value - t.base;      // against the base line of this moment, which moves on
      t.values.push([time, value, load]);
      if (Math.abs(load) > Math.abs(t.peak)) t.peak = load;
      this.release(time, value);
    } else {
      this.calm.push([time, value]);
      this.settle(time);
    }
  }

  settle(time) {
    while (this.calm[0][0] < time - BASE) this.calm.shift();
    const values = this.calm.map((r) => r[1]);
    this.base = median(values);
    // While the nozzle heats up the signal runs away by many grams a second: then the base line runs along.
    const half = values.length >> 1; const middle = (this.calm[0][0] + time) / 2;
    if (time - this.calm[0][0] > BASE * 0.6) {
      const slope = (median(values.slice(half)) - median(values.slice(0, half))) / (time - this.calm[0][0]) * 2;
      this.slope = Math.abs(slope) > 2 * this.noise ? slope : 0;
    }
    this.base += this.slope * (time - middle);
    // Differences of neighbours do not see the creep; 0.954 makes a standard deviation of their median.
    if (values.length > 5) this.noise = median(values.slice(1).map((v, i) => Math.abs(v - values[i]))) * 1.4826 / Math.SQRT2;
    const span = this.calm[this.calm.length - 1][0] - this.calm[0][0];
    if (span > 0) this.rate = (this.calm.length - 1) / span;
    if (this.block.length && time - this.block[0][0] >= 1) {
      this.blocks.push([mean(this.block.map((r) => r[0])), median(this.block.map((r) => r[1]))]);
      this.block = [];
      while (this.blocks[0][0] < time - KEEP) this.blocks.shift();
    }
    this.block.push(this.calm[this.calm.length - 1]);
  }

  // A touch ends where the signal comes back near its base, or stays somewhere else for good.
  release(time, value) {
    const t = this.touch;
    const near = Math.abs(value - t.base) < Math.max(this.limit, Math.abs(t.peak) * 0.1);
    t.calm = near ? t.calm + 1 : 0;
    const back = t.calm >= Math.max(2, Math.round(this.rate * 0.1));
    const stays = !back && time - t.time > STAYS;
    if (!back && !stays) return;
    const during = t.values.slice(0, back ? t.values.length - t.calm : undefined);
    const tail = t.values.filter((r) => r[0] > time - (back ? 0.1 : 1)).map((r) => r[1]);
    const seconds = during[during.length - 1][0] - t.time;
    const strong = during.map((r) => r[2]).filter((v) => Math.abs(v) > Math.abs(t.peak) / 2);
    // One lone sample is no touch: nothing solid lets go within a few milliseconds.
    const kind = stays ? 'stayed' : during.length < 2 ? 'spike' : 'touch';
    this.touch = null; this.calm = []; this.block = [];
    // The creep starts anew on the other side of a jump.
    if (stays) this.blocks = [];
    for (const r of t.values.filter((x) => x[0] > time - (back ? 0.1 : 1))) this.calm.push(r);
    this.base = median(tail);
    if (kind === 'spike' && Math.abs(t.peak) < 3 * this.limit) return;      // only noise
    this.onTouch({ kind, time: t.time, peak: t.peak, held: median(strong), seconds, left: this.base - t.base });
  }

  // What is shown: the load now, against the zero the reader has set.
  get now() { const n = Math.max(1, Math.round(this.rate * 0.05)); return this.rows.length ? mean(this.rows.slice(-n).map((r) => r[1])) - (this.zeroAt ?? 0) : null; }

  // The load above the base line, so without the creep.
  get load() { return this.rows.length && this.base != null ? this.now + (this.zeroAt ?? 0) - (this.touch ? this.touch.base : this.base) : null; }

  zero() { if (this.base != null) this.zeroAt = this.base; }

  // Creep per minute: the median slope between seconds without a touch; null until there is enough to tell.
  get creep() {
    const b = this.blocks; if (b.length < 8) return null;
    const half = b.length >> 1;
    return median(b.slice(0, b.length - half).map((p, i) => (b[i + half][1] - p[1]) / (b[i + half][0] - p[0]))) * 60;
  }
}

// The mean of the last second in counts, when it was and how steady; null if data is missing in it.
export function reading(rows, seconds = 1) {
  if (!rows.length) return null;
  const time = rows[rows.length - 1][0];
  const last = rows.filter((r) => r[0] > time - seconds);
  const hole = last.some((r, i) => r[0] - (i ? last[i - 1][0] : time - seconds) > seconds * 0.26);
  if (last.length < 5 || hole) return null;
  const counts = last.map((r) => r[2]);
  return { time, counts: mean(counts), spread: Math.max(...counts) - Math.min(...counts) };
}

// Whether nobody pushes and nothing swings. noise: as a standard deviation in counts; span: what may be left of a swing
export const steady = (now, noise, span = 0) => now.spread <= Math.max(noise * 12, span, 50);

// counts per gram from two readings and the weight between them, or what is wrong with them
export function calibration(empty, loaded, grams) {
  if (loaded.time - empty.time > FRESH) return { error: 'old' };
  if (!(grams >= 10 && grams <= 25000)) return { error: 'weight' };
  const away = loaded.counts - empty.counts;
  const wobble = Math.max(empty.spread, loaded.spread);
  if (Math.abs(away) < Math.max(100, wobble * 2)) return { error: 'same' };
  const perGram = Math.abs(away) / grams;
  if (perGram < 1) return { error: 'same' };
  return { perGram, down: away < 0, error: null };
}

// How far the present rest load is from the zero of the configuration, in grams and as a share of the limit.
export function safety(counts, cfg) {
  if (!cfg.counts_per_gram || cfg.reference_tare_counts == null) return null;
  const grams = (counts - cfg.reference_tare_counts) / cfg.counts_per_gram;
  const limit = cfg.force_safety_limit || 2000;
  return { grams, limit, share: Math.abs(grams) / limit };
}

// Klipper's answer to PROBE_ACCURACY
export function accuracy(line) {
  const m = /accuracy results:.*range (-?[\d.]+).*standard deviation (-?[\d.]+)/s.exec(line);
  return m && { range: +m[1], deviation: +m[2] };
}
