// The live accelerometer: spectra of short pieces of the signal, matched with
// the moves Klipper executed at that very moment. No page elements in here.
import { fft } from './signal.js';

const DELAY = 1.2;          // seconds; Klipper reports moves a little late
const SPAN = 0.32;          // seconds in one spectrum
const KEEP = 12;            // seconds of moves to remember
export const HARMONICS = [1, 2, 4];     // of one turn of the coil currents (four full steps)

// How the X and Y motors turn when the head moves, and their coil turns per mm.
export function motorsOf(config) {
  const kind = (config?.printer?.kinematics || '').replace('limited_', '');
  const turn = { cartesian: [(v) => v[0], (v) => v[1]], corexy: [(v) => v[0] + v[1], (v) => v[0] - v[1]],
    corexz: [(v) => v[0] + v[2], (v) => v[1]], hybrid_corexy: [(v) => v[0] - v[1], (v) => v[1]] }[kind];
  if (!turn) return [];
  return ['stepper_x', 'stepper_y'].map((name, i) => {
    const c = config[name] || {};
    const gear = (c.gear_ratio || []).reduce((a, [p, q]) => a * p / q, 1);
    return { name, speed: turn[i], perMm: gear * (c.full_steps_per_rotation || 200) / 4 / (c.rotation_distance || 40) };
  });
}

export class Scope {
  constructor(motors, onSlice) {
    Object.assign(this, { motors, onSlice, samples: [], moves: [], size: 0, rate: 0 });
    this.clear();
  }

  clear() { this.bins = { x: new Map(), y: new Map() }; }

  addMoves(moves) {
    for (const m of moves) if (m[1] > 0) this.moves.push(m);
  }

  addSamples(rows) {
    for (const r of rows) {
      if (!r) continue;               // Beacon marks clipped samples like this
      const last = this.samples[this.samples.length - 1];
      if (last && !(r[0] > last[0] && r[0] - last[0] < 0.05)) this.samples = [];   // a gap or a restart
      this.samples.push(r);
    }
    if (!this.size && this.samples.length > 400) {
      const n = this.samples.length;
      this.rate = (n - 1) / (this.samples[n - 1][0] - this.samples[0][0]);
      this.size = 2 ** Math.round(Math.log2(this.rate * SPAN));
      this.window = Float64Array.from({ length: this.size }, (_, i) => 0.5 - 0.5 * Math.cos(2 * Math.PI * i / (this.size - 1)));
      this.gain = 2 / this.window.reduce((a, b) => a + b, 0);
    }
    if (!this.size) return;
    let from = 0;
    const newest = this.samples[this.samples.length - 1]?.[0];
    while (from + this.size <= this.samples.length && newest - this.samples[from + this.size - 1][0] >= DELAY) {
      this.slice(from);
      from += this.size / 2;
    }
    if (from) {
      this.samples.splice(0, from);
      const old = this.samples[0]?.[0] - KEEP;
      this.moves = this.moves.filter((m) => m[0] + m[1] > old);
    }
  }

  // Amplitude per frequency, all three directions together, in mm/s².
  slice(from) {
    const { size, window } = this; const power = new Float64Array(size / 2);
    for (let axis = 1; axis <= 3; axis++) {
      let mean = 0;
      for (let i = 0; i < size; i++) mean += this.samples[from + i][axis] / size;
      const re = new Float64Array(size); const im = new Float64Array(size);
      for (let i = 0; i < size; i++) re[i] = (this.samples[from + i][axis] - mean) * window[i];
      fft(re, im);
      for (let i = 0; i < size / 2; i++) power[i] += re[i] ** 2 + im[i] ** 2;
    }
    const amp = power.map((p) => Math.sqrt(p) * this.gain);
    const start = this.samples[from][0]; const end = this.samples[from + size - 1][0];
    const motion = this.motion(start, end); const binHz = this.rate / size;
    const lines = this.motors.map((m) => Math.abs(m.speed(motion.v)) * m.perMm);
    this.collect(amp, binHz, motion);
    this.onSlice({ time: start, amp, binHz, motion, lines });
  }

  // Velocity in the middle, and whether it stayed the same all the time.
  motion(start, end) {
    const during = this.moves.filter((m) => m[0] < end && m[0] + m[1] > start);
    const middle = (start + end) / 2;
    const at = (m, time) => m[5].map((r) => r * (m[2] + m[3] * Math.max(0, Math.min(m[1], time - m[0]))));
    const now = during.find((m) => m[0] <= middle && m[0] + m[1] >= middle);
    const v = now ? at(now, middle) : [0, 0, 0];
    const speed = Math.hypot(...v);
    let covered = 0;
    const same = speed > 1 && during.every((m) => {
      const a = Math.max(start, m[0]); const b = Math.min(end, m[0] + m[1]);
      covered += b - a;
      return [a, b].every((time) => Math.hypot(...at(m, time).map((x, i) => x - v[i])) < 0.02 * speed);
    });
    return { v, speed, steady: same && covered > 0.98 * (end - start) };
  }

  // Straight X or Y at one speed: how far do the motors' own waves shake the head?
  collect(amp, binHz, { v, speed, steady }) {
    if (!steady || !this.motors.length) return;
    const axis = Math.abs(v[0]) > 0.999 * speed ? 'x' : Math.abs(v[1]) > 0.999 * speed ? 'y' : null;
    if (!axis) return;
    const motor = this.motors.find((m) => Math.abs(m.speed(v)) > 0.5 * speed);
    const base = Math.abs(motor.speed(v)) * motor.perMm;
    let sum = 0;
    for (const n of HARMONICS) {
      const f = base * n; const at = f / binHz;
      if (f < 10 || at > amp.length - 3) continue;
      const top = Math.max(...amp.slice(Math.floor(at) - 1, Math.ceil(at) + 2));
      sum += (top / (2 * Math.PI * f) ** 2 * 1000) ** 2;      // mm/s² → µm
    }
    if (!sum) return;
    const step = speed < 50 ? 2 : 5; const key = Math.round(speed / step) * step;
    const bin = this.bins[axis].get(key) || { n: 0, mean: 0 };
    bin.n += 1; bin.mean += (Math.sqrt(sum) - bin.mean) / bin.n;
    this.bins[axis].set(key, bin);
  }

  points(axis) {
    return [...this.bins[axis]].map(([speed, bin]) => [speed, bin.mean]).sort((a, b) => a[0] - b[0]);
  }
}
