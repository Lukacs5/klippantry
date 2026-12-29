import { test, expect, firstVisit } from '../klippantry.js';
import { FILE, choose, remove, start } from '../shared.js';

const step = test.step;

test('S1 Search and filter the store', { tag: '@S1' }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry);
  const found = page.getByRole('status').filter({ hasText: /add-on/ });
  const all = await step('And all add-ons are listed', async () => {
    await expect(found).toHaveText(/^\d{3} add-ons/);
    return parseInt(await found.textContent(), 10);
  });
  await step('When I search for "skew"', () => page.getByRole('searchbox').fill('skew'));
  await step('Then fewer are listed, "Skew correction" among them', async () => {
    await expect.poll(async () => parseInt(await found.textContent(), 10)).toBeLessThan(all / 4);
    await expect(page.getByRole('link', { name: /^Skew correction \(built-in\)/ })).toBeVisible();
  });
  await step('When I clear the search and choose the category Motors', async () => {
    await page.getByRole('searchbox').fill('');
    await page.getByRole('button', { name: /^Motors/ }).click();
  });
  await step('Then "Klipper TMC Autotune" is listed and "Skew correction" is not', async () => {
    await expect(page.getByRole('link', { name: /^Klipper TMC Autotune/ })).toBeVisible();
    await expect(page.getByRole('link', { name: /^Skew correction \(built-in\)/ })).toBeHidden();
  });
});

test('S3 See the plan before anything is changed', { tag: '@S3' }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry);
  await choose(page);
  await step('Then the plan lists one step and the configuration it adds', async () => {
    await expect(page.getByRole('heading', { name: 'Steps in this order (1)' })).toBeVisible();
    await expect(page.getByRole('textbox', { name: 'Add this configuration' })).toHaveValue(/\[skew_correction\]/);
  });
  await step('And it cannot start before I trust the author', () => expect(page.getByRole('button', { name: 'Install now' })).toBeDisabled());
  await step('And the printer has not been touched', async () => {
    const { files, restarts } = await klippantry.printer();
    expect(Object.keys(files)).toEqual(['printer.cfg']);
    expect(restarts).toEqual([]);
  });
});

test('S4 S5 Install an add-on and remove it', { tag: ['@S4', '@S5'] }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry);
  const before = (await klippantry.printer()).files['printer.cfg'];
  await choose(page);
  await start(page);
  await step('Then Klippantry reports that the add-on is installed', () => expect(page.getByText('Installed. Klipper is running.')).toBeVisible());
  await step('And its configuration is in place and Klipper was restarted', async () => {
    const { files, restarts } = await klippantry.printer();
    expect(files[FILE]).toContain('[skew_correction]');
    expect(files['printer.cfg']).toContain('[include klippantry/');
    expect(restarts).toEqual(['klipper-a']);
  });
  await remove(page);
  await step('Then Klippantry reports that it is removed', () => expect(page.getByText('Removed. Klipper is running.')).toBeVisible());
  await step('And only the include line stays in the configuration', async () => {
    const { files } = await klippantry.printer();
    expect(files[FILE]).toBeUndefined();
    expect(files['printer.cfg'].replace(/^.*\[include klippantry\/\*\.cfg\]\n+/m, '')).toContain(before.trim());
  });
});

test('S6 Undo an installation that Klipper refuses', { tag: '@S6' }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry);
  const { files: before } = await klippantry.printer();
  await step('And Klipper will not start with the next change', () => klippantry.change({ fail: 'Option \'nonsense\' is not valid' }));
  await choose(page);
  await start(page);
  await step('Then Klippantry reports that the changes were undone', () => expect(page.getByText('It did not work, so the changes were undone.')).toBeVisible());
  await step('And every configuration file is as it was', async () => expect((await klippantry.printer()).files).toEqual(before));
});

test('S7 Refuse an installation during a print', { tag: '@S7' }, async ({ page, klippantry }) => {
  await firstVisit(page, klippantry);
  await choose(page);
  await step('And a print starts meanwhile', () => klippantry.change({ printing: 'printing' }));
  await start(page);
  await step('Then I am told that the printer is printing', () => expect(page.getByText('The printer is printing. Nothing is changed until it has finished.')).toBeVisible());
  await step('And the printer has not been touched', async () => {
    const { files, restarts } = await klippantry.printer();
    expect(Object.keys(files)).toEqual(['printer.cfg']);
    expect(restarts).toEqual([]);
  });
});
