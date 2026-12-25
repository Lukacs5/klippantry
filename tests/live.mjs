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

const { use, online } = await import('../ui/src/klippantry/live.js');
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

// Until the other printer is loaded, nobody may take the old one for it.
sockets.at(-1).readyState = 1;
assert.equal(online('/printers/a'), true);
slow = { '/klippantry/api/printers': [40] };
const change = use('/printers/b');
await wait(5);
assert.equal(online('/printers/b'), false);
assert.equal(online('/printers/a'), false);
await change;
sockets.at(-1).readyState = 1;
assert.equal(online('/printers/b'), true);

// After a broken line what is shown is old until it has been read again.
S.lost = true;
slow = { '/klippantry/api/p/b/state': [20] };
sockets.at(-1).onopen();
assert.equal(online('/printers/b'), false);
await wait(40);
assert.equal(online('/printers/b'), true);

// What comes in while the state is on its way is newer than the state.
S.lost = true;
slow = { '/klippantry/api/p/b/state': [20] };
sockets.at(-1).onopen();
await wait(5);
sockets.at(-1).onmessage({ data: JSON.stringify({ type: 'klippy', data: 'startup' }) });
await wait(40);
assert.equal(S.klippy, 'startup');
console.log('Switching printers: ok');
