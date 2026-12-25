// The drawing of the bed screws. Run: node tests/panels.mjs
import assert from 'node:assert/strict';
import { minutes, screwsOf } from '../ui/src/klippantry/panels/bed-screws.js';

assert.equal(minutes('01:20'), 80);
assert.equal(minutes('00:05'), 5);
assert.deepEqual(screwsOf({ screw1: [30, 35], screw1_name: 'front left', screw2: [200, 35], screw4: [1, 1] }),
  [{ id: 'screw1', at: [30, 35], name: 'front left' }, { id: 'screw2', at: [200, 35], name: '2' }]);
assert.deepEqual(screwsOf(undefined), []);
