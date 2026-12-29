import { test, expect, firstVisit } from '../virtual.js';
import { FILE, choose, openPages, remove, start } from '../shared.js';

const step = test.step;

test('S4 S5 Install an add-on into a real Klipper and remove it', { tag: ['@S4', '@S5'] }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry);
  const before = await klippantry.files();
  await choose(page);
  await start(page);
  await step('Then Klippantry reports that the add-on is installed', () => expect(page.getByText('Installed. Klipper is running.')).toBeVisible({ timeout: 60_000 }));
  await step('And Klipper is ready and knows the new command', async () => {
    expect(await klippantry.state()).toBe('ready');
    expect(await klippantry.moonraker('printer/gcode/help')).toHaveProperty('SET_SKEW');
    expect((await klippantry.files())[FILE]).toContain('[skew_correction]');
  });
  await remove(page);
  await step('Then Klippantry reports that it is removed', () => expect(page.getByText('Removed. Klipper is running.')).toBeVisible({ timeout: 60_000 }));
  await step('And Klipper is ready without it', async () => {
    expect(await klippantry.state()).toBe('ready');
    expect(await klippantry.moonraker('printer/gcode/help')).not.toHaveProperty('SET_SKEW');
  });
  await step('And only the include line stays in the configuration', async () => {
    const after = await klippantry.files();
    const { 'printer.cfg': main, ...others } = after;
    const { 'printer.cfg': old, ...same } = before;
    expect(others).toEqual(same);
    const lines = (text) => text.split('\n').filter((l) => l.trim());
    expect(lines(main).filter((l) => !l.includes('[include klippantry/'))).toEqual(lines(old));
  });
});

test('S6 Undo an installation that a real Klipper refuses', { tag: '@S6' }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry);
  const before = await klippantry.files();
  await choose(page);
  await step('And I add an option that Klipper does not know', () => page.getByRole('textbox', { name: 'Add this configuration' })
    .fill('[skew_correction]\nnot_an_option: 1\n'));
  await start(page);
  await step('Then Klippantry reports that the changes were undone', () => expect(page.getByText('It did not work, so the changes were undone.')).toBeVisible({ timeout: 90_000 }));
  await step('And every configuration file is as it was', async () => expect(await klippantry.files()).toEqual(before));
  await step('And Klipper is ready', () => expect.poll(() => klippantry.state()).toBe('ready'));
});

test('S7 Refuse an installation during a real print', { tag: '@S7' }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry);
  const before = await klippantry.files();
  await choose(page);
  await step('And a print starts meanwhile', async () => {
    await klippantry.sh('for i in $(seq 60); do echo "G4 P1000"; done > ~/printer_data/gcodes/wait.gcode');
    await expect.poll(() => klippantry.moonraker('printer/print/start?filename=wait.gcode', true).catch(String)).toBe('ok');
    await expect.poll(async () => (await klippantry.status('print_stats')).state).toBe('printing');
  });
  await start(page);
  await step('Then I am told that the printer is printing', () => expect(page.getByText('The printer is printing. Nothing is changed until it has finished.')).toBeVisible());
  await step('And the print goes on and no file has changed', async () => {
    expect((await klippantry.status('print_stats')).state).toBe('printing');
    expect(await klippantry.files()).toEqual(before);
  });
});

test('E3 Emergency stop stops a real Klipper, and it can be started again', { tag: '@E3' }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry);
  await step('When I press Emergency Stop', () => page.getByRole('button', { name: 'Emergency Stop' }).click());
  await step('Then Klipper has shut down', () => expect.poll(() => klippantry.state()).toBe('shutdown'));
  await step('When Klipper is restarted', () => klippantry.moonraker('printer/firmware_restart', true));
  await step('Then it is ready again', () => expect.poll(() => klippantry.state(), { timeout: 60_000 }).toBe('ready'));
});

test('Every page opens with a real Klipper', { tag: ['@V1', '@M1', '@H1', '@C6', '@K3', '@D1', '@S1'] }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry, '/klippantry-settings');
  await openPages(page);
});
