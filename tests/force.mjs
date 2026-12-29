// The load cell page's numbers. Run: node tests/force.mjs
import assert from 'node:assert/strict';
import { FRESH, Force, reading, steady, calibration, safety, accuracy } from '../ui/src/klippantry/force.js';
import { S } from '../ui/src/klippantry/core.js';
import { loadCells } from '../ui/src/klippantry/hardware.js';

// ---- a cell with 54 counts per gram that creeps 30 g a minute, noise of 1.5 g, 80 samples a second
let seed = 7;
const random = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
const noise = (g) => g * Math.sqrt(-2 * Math.log(random())) * Math.cos(2 * Math.PI * random());
function signal({ from = 0, seconds, rate = 80, creep = 30, extra = () => 0, start = -13544, sd = 1.5 }) {
  return Array.from({ length: seconds * rate }, (_, i) => {
    const time = from + i / rate;
    return [time, null, Math.round(start + 54 * (creep * time / 60 + noise(sd) + extra(time))), 0];
  });
}
const near = (a, b, by, what) => assert.ok(Math.abs(a - b) <= by, `${what}: ${a} is not ${b} ± ${by}`);
const press = (at, long, grams) => (t) => (t >= at && t < at + long ? grams * Math.sin(Math.PI * (t - at) / long) : 0);
const run = (rows, options = { perGram: 54 }) => {
  const touches = []; const f = new Force(options, (x) => touches.push(x));
  for (let i = 0; i < rows.length; i += 9) f.add(rows.slice(i, i + 9));
  return { f, touches };
};

// Creep alone is no touch, however far it gets, and it is told apart from the load.
for (const creep of [30, -30, 0]) {
  const { f, touches } = run(signal({ seconds: 50, creep }));
  assert.deepEqual(touches, []);
  near(f.creep, creep, 2, 'creep'); near(f.noise, 1.5, 0.4, 'noise'); near(f.rate, 80, 1, 'rate');
}
// Touches in both directions: the highest moment counts, not what is left afterwards.
{
  const push = press(10, 0.4, 280); const pull = press(14, 0.3, -120);
  const { f, touches } = run(signal({ seconds: 30, extra: (t) => push(t) + pull(t) }));
  assert.deepEqual(touches.map((x) => x.kind), ['touch', 'touch']);
  near(touches[0].peak, 280, 8, 'peak'); near(touches[1].peak, -120, 8, 'peak'); near(touches[0].seconds, 0.4, 0.06, 'length');
  near(touches[0].left, 0, 3, 'left'); near(f.creep, 30, 4, 'creep beside touches');
}
// Two quick touches stay two.
assert.equal(run(signal({ seconds: 14, extra: (t) => press(10, 0.2, 200)(t) + press(10.45, 0.2, 200)(t) })).touches.length, 2);
// A weight on the scale: held is what lies there, and something is left behind.
{
  const { touches: [x] } = run(signal({ seconds: 20, creep: 0, extra: (t) => (t < 5 ? 0 : t < 12 ? 535 : 20) }));
  near(x.held, 535, 3, 'held'); near(x.left, 20, 4, 'left'); near(x.seconds, 7, 0.2, 'length');
}
// Held is measured from the base line of each moment, also while that runs away.
{
  const { touches: [x] } = run(signal({ seconds: 25, creep: 5 * 60, extra: (t) => (t >= 8 && t < 18 ? 100 : 0) }));
  near(x.held, 100, 3, 'held while drifting'); near(x.peak, 100, 8, 'peak while drifting');
}
// One lone sample is a fault of the wiring, a shift for good is the new normal.
{
  const { f, touches } = run(signal({ seconds: 60, creep: 0, extra: (t) => (t === 10 ? 17000 : 0) + (t > 20 ? 1000 : 0) }));
  assert.deepEqual(touches.map((x) => x.kind), ['spike', 'stayed']);
  near(touches[1].left, 1000, 4, 'shift'); near(f.creep, 0, 2, 'creep after a shift');
}
// A nozzle heating up drags the signal along by up to 35 g a second: still no touch, and real ones stand out.
for (const heat of [-1900, 1900]) {
  const warm = (t) => { const x = Math.max(0, t - 5) / 20; return heat * (1 - (1 + x) * Math.exp(-x)); };      // the block warms first, then the head
  assert.deepEqual(run(signal({ seconds: 120, creep: 0, extra: warm })).touches, [], 'heating');
  const { touches } = run(signal({ seconds: 60, creep: 0, extra: (t) => warm(t) + press(12, 0.4, 280)(t) + press(30, 0.4, 280)(t) }));
  assert.deepEqual(touches.map((x) => x.kind), ['touch', 'touch'], 'touches while heating');
  for (const x of touches) near(x.peak, 280, 15, 'peak while heating');
}
// A small lone peak is noise.
assert.deepEqual(run(signal({ seconds: 20, creep: 0, extra: (t) => (t === 10 ? 15 : 0) })).touches, []);
// A slow sensor, one without calibration, one mounted the other way round.
assert.equal(run(signal({ seconds: 20, rate: 10, extra: press(10, 1, 300) })).touches.length, 1);
near(run(signal({ seconds: 20, extra: press(10, 0.4, 280) }), {}).touches[0].peak, 280 * 54, 600, 'counts');
near(run(signal({ seconds: 20, extra: press(10, 0.4, 280) }), { perGram: 54, sign: -1 }).touches[0].peak, -280, 8, 'inverted');
// A tare by Klipper changes the force it reports, not the picture; a gap starts anew.
{
  const rows = signal({ seconds: 10, creep: 0 });
  rows.forEach((r, i) => { r[1] = i > 400 ? 0 : 500; });
  const { f, touches } = run(rows); assert.deepEqual(touches, []);
  f.zero(); near(f.now, 0, 3, 'zero');
  f.add(signal({ from: 30, seconds: 2, creep: 0 })); assert.equal(f.lost, 1); assert.ok(f.rows[0][0] >= 30);
}

// ---- calibration, safety, Klipper's accuracy line
const empty = reading(signal({ seconds: 3, creep: 0 })); const loaded = reading(signal({ seconds: 3, creep: 0, extra: () => 535 }));
near(calibration(empty, loaded, 535).perGram, 54, 0.2, 'counts per gram');
assert.equal(calibration(empty, reading(signal({ seconds: 3, creep: 0, extra: () => -535 })), 535).down, true);
assert.equal(calibration(empty, empty, 535).error, 'same');
for (const grams of [0, 5, NaN, 1e6]) assert.equal(calibration(empty, loaded, grams).error, 'weight');
assert.equal(reading(signal({ seconds: 3 }).slice(0, 20)), null);
// Only a whole second counts: not a few samples after a gap, not one with a hole. Slow sensors have few, but all of them.
const quiet = signal({ seconds: 3, creep: 0 });
assert.equal(reading([...quiet, ...signal({ from: 4.8, seconds: 0.1, creep: 0 })]), null);
assert.equal(reading(quiet.filter((r) => r[0] < 2.3 || r[0] > 2.7)), null);
for (const rate of [5, 10, 80, 320]) assert.ok(reading(signal({ seconds: 3, rate })), `${rate} samples a second`);
// A touch that has just ended, or a wild sample, is still in the mean: such a second is not steady.
assert.ok(steady(reading(quiet), 1.5 * 54));
for (const extra of [press(2.2, 0.4, 280), (t) => (t === 2.5 ? 17000 : 0)]) assert.ok(!steady(reading(signal({ seconds: 3, creep: 0, extra })), 1.5 * 54));
// The creep of a minute at most between the two readings.
assert.equal(calibration(empty, { ...loaded, time: empty.time + FRESH }, 535).error, null);
assert.equal(calibration(empty, { ...loaded, time: empty.time + FRESH + 1 }, 535).error, 'old');
const cfg = { counts_per_gram: 54, reference_tare_counts: 85515, force_safety_limit: 1000 };
near(safety(-13544, cfg).grams, -1834, 1, 'cold zero, hot head'); assert.ok(safety(-13544, cfg).share > 1);
assert.equal(safety(0, { counts_per_gram: 54 }), null); assert.equal(safety(0, { counts_per_gram: 54, reference_tare_counts: 0 }).limit, 2000);
assert.deepEqual(accuracy('// probe accuracy results: maximum 0.079, minimum 0.063, range 0.0159, average 0.072, median 0.072, standard deviation 0.0057'), { range: 0.0159, deviation: 0.0057 });
assert.equal(accuracy('// probe at 1,2 is z=3'), null);

// ---- the sections, with the names as they were written
S.config = { load_cell_probe: {}, 'load_cell scale': {}, load_cellar: {} }; S.sections = ['load_cell Scale', 'load_cell_probe'];
assert.deepEqual(loadCells(), ['load_cell Scale', 'load_cell_probe']);
console.log('force: ok');
