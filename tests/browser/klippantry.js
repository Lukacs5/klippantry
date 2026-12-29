// A Klippantry of its own for every test, and the steps that many tests share.
import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { test as base, expect } from '@playwright/test';

export { expect };
export const PASSWORD = 'throwaway-1234';
const root = fileURLToPath(new URL('../..', import.meta.url));
const python = process.env.PYTHON || (existsSync(`${root}/.venv/bin/python`) ? `${root}/.venv/bin/python` : 'python3');

class Klippantry {
  log = '';

  constructor(args) {
    this.process = spawn(python, ['-m', 'tests.pretend', ...args], { cwd: root });
    for (const out of [this.process.stdout, this.process.stderr]) out.on('data', (d) => { this.log += d; });
  }

  async start() {
    await expect.poll(() => {
      if (this.process.exitCode !== null) throw new Error(`Klippantry did not start:\n${this.log}`);
      return this.log;
    }, 'Klippantry says where it runs').toContain('"code"');
    Object.assign(this, JSON.parse(this.log.split('\n').find((l) => l.startsWith('{'))));
  }

  /** What the pretended printer was asked, its restarts and its configuration files. */
  async printer(id = 'a') { return (await (await fetch(`${this.address}/pretend`)).json())[id]; }

  /** Moonraker calls with this name, as a list of their parameters. */
  async asked(method, id = 'a') { return (await this.printer(id)).asked.filter(([m]) => m === method).map(([, p]) => p); }

  async change(what) { await fetch(`${this.address}/pretend`, { method: 'POST', body: JSON.stringify(what) }); }
}

export const test = base.extend({
  /** Arguments for tests/pretend.py: test.use({ options: ['--printers', '2'] }) */
  options: [[], { option: true }],

  klippantry: async ({ options }, use, info) => {
    const service = new Klippantry(options);
    await service.start();
    await use(service);
    if (info.status !== info.expectedStatus) {
      const asked = await service.printer().then((p) => p.asked.map((a) => JSON.stringify(a)).join('\n'), String);
      await info.attach('klippantry.log', { body: service.log, contentType: 'text/plain' });
      await info.attach('what-the-printer-was-asked.txt', { body: asked, contentType: 'text/plain' });
    }
    service.process.kill();
  },

  baseURL: async ({ klippantry }, use) => use(klippantry.address),

  // An error on a page fails the test, even when everything looks right.
  page: async ({ page }, use) => {
    const errors = [];
    page.on('pageerror', (e) => errors.push(String(e.stack || e)));
    page.on('console', (m) => {
      // A refusal the test provokes is logged by the browser, too.
      if (m.type() === 'error' && !m.text().startsWith('Failed to load resource')) errors.push(m.text());
    });
    await use(page);
    expect(errors, 'errors on the page').toEqual([]);
  },
});

/** Given ... : the first visit, with the password set. */
export const firstVisit = (page, klippantry, path = '/store') => test.step('Given a new Klippantry with a password set', async () => {
  await page.goto(path);
  await page.getByLabel('Setup code').fill(klippantry.code);
  await page.getByLabel('New password').fill(PASSWORD);
  await page.getByRole('button', { name: 'Create password' }).click();
  await expect(page.getByLabel('Setup code')).toBeHidden();
});

export const heading = (page, name) => page.getByRole('heading', { name, level: 1, exact: true });
