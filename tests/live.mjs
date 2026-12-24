// Switching printers while answers are still on their way. Run: node tests/live.mjs
import assert from 'node:assert/strict';

const calls = [];
const sockets = [];
const wait = (ms) => new Promise((ok) => setTimeout(ok, ms));
let slow = {};                          // address → milliseconds
globalThis.document = { querySelectorAll: () => [] };
globalThis.location = { href: 'http://pi:7177/' };
globalThis.WebSocket = class { constructor(address) { this.address = address; sockets.push(this); } close() { this.closed = true; } };
globalThis.fetch = async (address, options) => {
  calls.push([options.method, address, options.body]);
  const queue = slow[address];
  await wait(queue?.length ? queue.shift() : 1);
  const printer = address.split('/')[4];
  const data = address.endsWith('/printers') ? [{ id: 'a', path: '/printers/a' }, { id: 'b', path: '/printers/b' }]
    : address.endsWith('/state') ? { catalog: [], settings: { owner: printer }, klippy: 'disconnected' } : {};
  return { ok: true, status: 200, json: async () => data };
};

const { use } = await import('../ui/src/klippantry/live.js');
const { S, url, set } = await import('../ui/src/klippantry/core.js');
const open = () => sockets.filter((s) => !s.closed).map((s) => s.address);

// The answer for A comes after the one for B, first the list, then the state.
for (const late of ['/klippantry/api/printers', '/klippantry/api/p/a/state']) {
  slow = { [late]: [40] };
  const first = use('/printers/a');
  await wait(5);
  await Promise.all([first, use('/printers/b')]);
  assert.equal(url('restart'), '/klippantry/api/p/b/restart');
  assert.equal(S.settings.owner, 'b');
  assert.deepEqual(open(), ['ws://pi:7177/klippantry/api/p/b/ws']);
}

// A setting changed just before the switch still belongs to the old printer.
set({ favorites: ['x'] });
await use('/printers/a');
await wait(450);
const saved = calls.filter(([method]) => method === 'PUT');
assert.equal(saved.length, 1);
assert.equal(saved[0][1], '/klippantry/api/p/b/settings');
assert.deepEqual(JSON.parse(saved[0][2]), { owner: 'b', favorites: ['x'] });
assert.equal(S.settings.owner, 'a');
console.log('Switching printers: ok');
