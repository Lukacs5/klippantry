// The sums of the guided calibrations. Run: node tests/tuning.mjs
import assert from 'node:assert/strict';
import { settle, feed } from '../ui/src/klippantry/tuning.js';

const curve = (f, n) => Array.from({ length: n }, (_, s) => [s, f(s)]);
const near = (a, b, d = 0.05) => assert.ok(Math.abs(a - b) <= d, `${a} is not ${b}`);
// 25 to 200 °C at 2.5 °C/s, 4 °C too far, then ± 0.5 °C
const heat = curve((s) => (s <= 70 ? 25 + 2.5 * s : 200 + 4 * Math.exp(-((s - 74) ** 2) / 40) + 0.5 * Math.sin(s)), 200);
const r = settle(heat, 200);
near(r.overshoot, 4, 0.6); near(r.rise, 70, 1); near(r.swing, 0.5); near(r.offset, 0, 0.1);
assert.equal(settle(heat.slice(0, 100), 200), null, 'held too shortly');
assert.equal(settle(heat, 250), null, 'never got there');
const warm = settle(curve(() => 199.5, 100), 200);
assert.equal(warm.overshoot, null); assert.equal(warm.rise, null); near(warm.offset, -0.5);

// Klipper's own example: 70 mm, 20 left after 50 asked is exact; too little fed asks for less way per turn.
near(feed({ before: 70, after: 20, asked: 50, distance: 22.678 }).distance, 22.678, 1e-6);
const less = feed({ before: 70, after: 22, asked: 50, distance: 22.678 });
near(less.distance, 21.7709, 1e-4); near(less.error, -0.04, 1e-9); assert.equal(less.odd, false);
assert.equal(feed({ before: 70, after: 45, asked: 50, distance: 22 }).odd, true);
for (const bad of [{ after: 70 }, { after: 80 }, { after: NaN }, { asked: 0 }, { distance: undefined }]) assert.equal(feed({ before: 70, after: 20, asked: 50, distance: 22, ...bad }), null);
console.log('Guided calibrations: ok');
