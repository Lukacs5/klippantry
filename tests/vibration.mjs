// The live spectrum, the advice and the hardware check. Run: node tests/vibration.mjs
import assert from 'node:assert/strict';
import { Scope, motorsOf } from '../ui/src/klippantry/scope.js';
import { advice } from '../ui/src/klippantry/advice.js';
import { S } from '../ui/src/klippantry/core.js';
import { hints, letsThrough } from '../ui/src/klippantry/signal.js';
import { need, accelerometers, chipName, probes } from '../ui/src/klippantry/hardware.js';

// ---- a head at 44 mm/s whose motors shake it by 4 µm at 55 Hz
const config = { printer: { kinematics: 'corexy' }, stepper_x: { rotation_distance: 40 }, stepper_y: { rotation_distance: 40 } };
const motors = motorsOf(config);
assert.deepEqual(motors.map((m) => m.speed([3, 2, 0])), [5, 1]);
assert.equal(44 * motors[0].perMm, 55);
assert.equal(motorsOf({ ...config, stepper_x: { rotation_distance: 40, gear_ratio: [[2, 1]] } })[0].perMm, 2.5);
assert.deepEqual(motorsOf({ printer: { kinematics: 'delta' } }), []);

const slices = [];
const scope = new Scope(motors, (s) => slices.push(s));
const signal = (time) => 0.004 * (2 * Math.PI * 55) ** 2 * Math.sin(2 * Math.PI * 55 * time);
const samples = Array.from({ length: 3200 * 6 }, (_, i) => { const time = 10 + i / 3200; return [time, 100 + (time > 12 && time < 15 ? signal(time) : 0), 0, 9800]; });
scope.addMoves([[12, 3, 44, 0, [0, 0, 0], [1, 0, 0]], [15, 0.5, 44, -88, [0, 0, 0], [0, 1, 0]]]);
for (let i = 0; i < samples.length; i += 320) scope.addSamples(samples.slice(i, i + 320));
assert.equal(scope.size, 1024);
const [[speed, um]] = scope.points('x');
assert.equal(speed, 44);
assert.ok(Math.abs(um - 4) < 0.6, `${um} µm`);
assert.deepEqual(scope.points('y'), []);          // slowing down is no steady speed
const moving = slices.find((s) => s.motion.steady);
assert.deepEqual(moving.lines, [55, 55]);
assert.ok(slices.every((s) => s.motion.speed <= 44.001));
scope.addSamples([null, [99, 0, 0, 0]]);           // clipped sample, then a gap
assert.equal(scope.samples.length, 1);

// ---- what to do next
const base = { kinematics: 'corexy', accelerometers: [], probes: [], tester: null, shaper: null, maxAccel: 10000, center: [175, 175], repaired: 0, missing: () => true, drivers: true };
const ids = (more) => advice({ ...base, ...more }).map((a) => a.id);
assert.deepEqual(ids({}), ['no_accel']);
assert.match(advice({ ...base, probes: [{ name: 'Beacon' }] })[0].copy, /accel_chip: beacon\nprobe_points: 175, 175, 20/);
const set = { shaper_type: 'mzv', shaper_freq_x: 68.6, shaper_freq_y: 35.8 };
const off = { file: 'inputShaper.cfg', sections: ['adxl345', 'resonance_tester'] };
assert.deepEqual(ids({ off }), ['accel_off']);
assert.deepEqual(ids({ shaper: set }), ['shaper_set']);
assert.deepEqual(advice({ ...base, off, shaper: set })[0].vars, { list: 'X MZV 68.6 Hz, Y MZV 35.8 Hz', file: 'inputShaper.cfg' });
assert.deepEqual(ids({ shaper: { shaper_type: 'mzv', shaper_freq_x: 0 } }), ['no_accel']);
const chip = { accelerometers: [{ section: 'adxl345' }] };
assert.deepEqual(ids(chip), ['no_tester']);
const ready = { ...chip, tester: { accel_chip: 'adxl345' } };
assert.deepEqual(ids(ready), ['noise', 'belts', 'shaper', 'motors']);
const done = { ...ready, noise: { worst: 20 }, belts: { time: 5, similarity: 95, shift: 1 }, foundAt: 6,
  found: { x: { name: 'mzv', freq: 52.4, vibrations: 1, maxAccel: 12000 }, y: { name: 'ei', freq: 40, vibrations: 2, maxAccel: 9000 } },
  shaper: { shaper_type: 'mzv', shaper_freq_x: 52.4, shaper_type_y: 'ei', shaper_freq_y: 40 } };
assert.deepEqual(ids({ ...done, missing: () => false, maxAccel: 9000 }), []);
assert.deepEqual(advice({ ...base, ...done, missing: () => false })[0].vars, { now: 10000, to: 9000 });
assert.deepEqual(ids({ ...done, repaired: 9, missing: () => false }), ['belts_old', 'shaper_old']);
assert.deepEqual(ids({ ...done, shaper: { ...done.shaper, shaper_freq_y: 55 }, maxAccel: 1, missing: () => false }), ['shaper_unsaved']);
assert.deepEqual(ids({ ...done, shaper: { ...done.shaper, shaper_freq_y: 55 }, used: { y: { name: 'ei', freq: 40 } }, maxAccel: 1, missing: () => false }), ['shaper_running']);
assert.ok(!ids({ ...ready, kinematics: 'cartesian' }).includes('belts'));

// ---- what a curve hints at
{
  const bump = (c, h, w) => (f) => h / (1 + ((f - c) / w) ** 2);
  const make = (x, y, z) => { const at = (list) => Array.from({ length: 100 }, (_, i) => [5 + i * 1.5, list.reduce((a, b) => a + b(5 + i * 1.5), 1)]);
    const s = { psd_x: at(x), psd_y: at(y), psd_z: at(z) };
    return { type: 'psd', names: [...Object.keys(s), 'psd_xyz'], shapers: [], series: { ...s, psd_xyz: s.psd_x.map(([f, v], i) => [f, v + s.psd_y[i][1] + s.psd_z[i][1]]) } }; };
  const of = (...a) => hints(...a).map((x) => x.id);
  const main = bump(74, 1000, 4);
  assert.deepEqual(of(make([main], [], []), 'x'), ['clean']);
  const stray = hints(make([main], [bump(96.5, 150, 3)], [bump(96.5, 260, 3)]), 'x');
  assert.deepEqual(stray.map((x) => x.id), ['stray']); assert.equal(stray[0].vars.dirs, 'Z + Y');
  assert.deepEqual(of(make([], [main], [bump(120, 400, 3)]), 'y', { bed: true }), ['stray_bed']);
  assert.deepEqual(of(make([bump(74, 1000, 16)], [], []), 'x'), ['broad']);
  assert.deepEqual(of(make([main, bump(56, 600, 3)], [], []), 'x'), ['twin']);
  assert.deepEqual(of(make([main], [], []), 'x', { before: 85 }), ['lower']);
  assert.deepEqual(of(make([main], [], []), 'x', { before: 60 }), ['higher']);
  assert.deepEqual(of(make([main], [], []), 'x', { before: 73 }), ['clean', 'steady']);
}

// ---- what a shaper lets through; numbers from Klipper itself (ZV 74.2, MZV 70.0, at 26.2 Hz)
for (const name of ['zv', 'mzv', 'ei', '2hump_ei', '3hump_ei']) {
  assert.equal(+letsThrough(name, 70, 0).toFixed(3), 1);
  assert.ok(letsThrough(name, 70, 70) < 0.07, name);
}
assert.ok(Math.abs(letsThrough('zv', 74.2, 26.2) - 0.812) < 0.001 && Math.abs(letsThrough('mzv', 70, 26.2) - 0.732) < 0.001);
assert.equal(letsThrough('smooth_zv', 70, 70), null);

// ---- needed hardware against the configuration
S.config = { printer: { kinematics: 'corexy' }, 'adxl345 hotend': { cs_pin: 'scanner:PA3' }, scanner: { sensor: 'cartographer' }, 'probe_eddy_current btt_eddy': {}, 'tmc2209 stepper_x': {} };
assert.deepEqual(accelerometers().map(chipName), ['ADXL345 (Cartographer)']);
assert.deepEqual(probes().map((p) => p.name), ['Cartographer', 'BTT Eddy']);
const state = (text) => need(text).state;
assert.equal(state('Accelerometer (ADXL345, LIS2DW or similar) configured in Klipper'), 'here');
assert.equal(state('Trinamic drivers with SPI or UART on X/Y'), 'here');
assert.equal(state('TMC2130 drivers (SPI)'), 'missing');
assert.equal(state('Beacon eddy current probe (USB)'), 'missing');
assert.equal(state('LDC1612 eddy probe (BTT Eddy, Cartographer, Mellow Fly, etc.)'), 'here');
assert.equal(state('printed flap/diverter'), 'open');
S.config = {};
assert.equal(state('ADXL345'), 'open');            // Klipper is off: we cannot tell
console.log('Vibration: ok');
