// A real Klipper and Moonraker on a pretended controller, in a container of its own for every test.
// Klippantry runs inside it, because it edits files and restarts services on the printer's computer.
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { fileURLToPath } from 'node:url';
import { test as base, expect } from './klippantry.js';

export * from './klippantry.js';
// Pinned: the project rebuilds its image often. Klipper f80637c, Moonraker e094259, December 2026.
const IMAGE = 'ghcr.io/pedrolamas/docker-klipper-virtual-mcu@sha256:1223efe765027a4b990fa114442a0c9b0720815ddcb60bdad7e617f341c30211';
const root = fileURLToPath(new URL('../..', import.meta.url));
const docker = async (...args) => (await promisify(execFile)('docker', args, { maxBuffer: 64e6 })).stdout.trim();

const FILES = `
import json, pathlib
folder = pathlib.Path.home() / "printer_data/config"
print(json.dumps({str(p.relative_to(folder)): p.read_text() for p in sorted(folder.rglob("*"))
                  if p.is_file() and not p.name.startswith(".")}))`;

class VirtualPrinter {
  async start() {
    this.id = await docker('run', '--detach', '--rm', '--publish', '127.0.0.1::7177', '--volume', `${root}:/klippantry:ro`, IMAGE);
    await expect.poll(() => this.state(), { message: 'Klipper becomes ready', timeout: 60_000 }).toBe('ready');
    await docker('exec', '--detach', '--env', 'PYTHONDONTWRITEBYTECODE=1', '--workdir', '/klippantry', this.id, 'sh', '-c',
      'exec ~/moonraker-env/bin/python -m tests.serve --host 0.0.0.0 --port 7177 --data /tmp/store > /tmp/klippantry.log 2>&1');
    await expect.poll(() => this.sh('cat /tmp/klippantry.log'), 'Klippantry starts').toContain('"code"');
    this.code = JSON.parse((await this.sh('grep code /tmp/klippantry.log'))).code;
    this.address = `http://${await docker('port', this.id, '7177')}`;
  }

  sh(command) { return docker('exec', this.id, 'sh', '-c', command); }

  /** Asks Moonraker itself, past Klippantry. */
  async moonraker(path, post = false) {
    const reply = JSON.parse(await this.sh(`curl --silent ${post ? '--request POST' : ''} 'http://127.0.0.1:7125/${path}'`));
    if (reply.error) throw new Error(`Moonraker, ${path}: ${reply.error.message}`);
    return reply.result;
  }

  async state() { return this.moonraker('server/info').then((i) => i.klippy_state, () => 'no answer'); }

  gcode(script) { return this.moonraker(`printer/gcode/script?script=${encodeURIComponent(script)}`, true); }

  async status(object) { return (await this.moonraker(`printer/objects/query?${encodeURIComponent(object)}`)).status[object]; }

  /** The configuration, {file: text}. */
  async files() { return JSON.parse(await docker('exec', this.id, 'python3', '-c', FILES)); }

  stop() { return docker('rm', '--force', this.id); }
}

export const test = base.extend({
  klippantry: async ({}, use, info) => {
    const printer = new VirtualPrinter();
    try {
      await printer.start();
      await use(printer);
    } finally {
      if (printer.id && info.status !== info.expectedStatus) {
        for (const [name, command] of [['klippantry.log', 'cat /tmp/klippantry.log'],
          ['klippy.log', 'tail -n 400 ~/printer_data/logs/klippy.log'], ['moonraker.log', 'tail -n 200 ~/printer_data/logs/moonraker.log']]) {
          await info.attach(name, { body: await printer.sh(command).catch(String), contentType: 'text/plain' });
        }
      }
      if (printer.id) await printer.stop();
    }
  },
});
